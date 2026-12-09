"""Kodi side of the built-in Music Assistant speaker (runs as a service).

Ties the Sendspin client and the audio pipeline to Kodi:

- Each MA stream becomes one Kodi playback of the local WAV URL, inside a
  three-item music playlist [previous, stream, next]. The outer items are
  short silent WAVs on the same local server; Kodi opens one when you press
  Previous/Next on the remote, and the server sends that command to MA.
  (Kodi also opens "next" by itself when a stream ends; that is ignored.)
- Kodi pause/resume/stop are sent to MA's queue as controller commands.
- While Kodi plays a video, the speaker reports itself unavailable, so music
  never interrupts a film.
- Now Playing shows MA's title/artist/album/artwork, switched at the moment
  the audible track changes (MA schedules metadata updates).
- Auto-sync compares Kodi's play position with where the audio should be
  and nudges the timeline, so Kodi stays in step with other speakers.

Kodi's Player.play()/stop() block while Kodi opens or closes a stream, so
they run on one worker thread, never on the Sendspin reader thread. The
old stream is always ended (EOF) before a new one is started, so Kodi never
waits on a stream we still hold open.
"""
import json
import logging
import os
import queue
import statistics
import threading
import time
import uuid

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .client import Listener, SendspinClient, sendspin_url
from .stream import AudioPipeline
from .websocket import now_us

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
WINDOW = xbmcgui.Window(10000)
PROP_PORT = 'musicassistant.speaker.port'
PROP_CLIENT = 'musicassistant.speaker.client_id'
PROP_STATE = 'musicassistant.speaker.state'

SYNC_SETTLE_S = 4         # let Kodi settle before measuring
SYNC_SAMPLES = 9
FIRST_SETTLE_S = 2        # a new stream: first correction sooner ...
FIRST_SAMPLES = 5         # ... on fewer samples (start-up errors are large)
SYNC_THRESHOLD_MS = 40
SYNC_MAX_MS = 15000       # beyond this the measurement is wrong, not Kodi
STARTUP_LEARN_S = 30      # corrections this early in a stream are start-up delay


# Sync measurement (tools/measure_sync.py): with MA_SPEAKER_TAP set to a
# file path in Kodi's environment, every chunk received is appended there
# with the local time it is due, the reference the real output is compared
# with. Off (and free) otherwise.
TAP = os.environ.get('MA_SPEAKER_TAP')
_tap_lock = threading.Lock()


def _tap(server_us, local_us, pcm):
    import struct
    with _tap_lock, open(TAP, 'ab') as f:
        f.write(struct.pack('<qqI', server_us, local_us, len(pcm)) + pcm)


class _KodiLogHandler(logging.Handler):
    def emit(self, record):
        level = xbmc.LOGWARNING if record.levelno >= logging.WARNING else (
            xbmc.LOGINFO if record.levelno >= logging.INFO else xbmc.LOGDEBUG)
        xbmc.log(f'[{ADDON_ID}] {self.format(record)}', level)


def _setup_logging(debug):
    root = logging.getLogger('sendspin')
    if not any(isinstance(h, _KodiLogHandler) for h in root.handlers):
        root.addHandler(_KodiLogHandler())
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.propagate = False


log = logging.getLogger('sendspin.kodi')


def setting(key):
    return xbmcaddon.Addon().getSetting(key)


def setting_bool(key, default=True):
    value = setting(key)
    return default if value == '' else value == 'true'


def setting_int(key, default=0):
    try:
        return int(float(setting(key)))
    except (TypeError, ValueError):
        return default


def info_label(name):
    value = xbmc.getInfoLabel(name) or ''
    return '' if value in ('Busy', name) or name in value else value


def client_id():
    """Stable Sendspin id for this Kodi profile (kept in addon_data)."""
    folder = xbmcvfs.translatePath(f'special://profile/addon_data/{ADDON_ID}/')
    path = os.path.join(folder, 'sendspin_client_id')
    try:
        with open(path) as f:
            cid = f.read().strip()
        if cid:
            return cid
    except OSError:
        pass
    cid = 'kodi-ma-' + uuid.uuid4().hex[:12]
    try:
        os.makedirs(folder, exist_ok=True)
        with open(path, 'w') as f:
            f.write(cid)
    except OSError as e:
        log.warning('could not save client id: %s', e)
    return cid


def speaker_name():
    name = setting('sendspin_player_name').strip()
    if name:
        return name
    return info_label('System.FriendlyName') or 'Kodi'


def get_token(force_login=False):
    """The add-on's MA login token, logging in with the saved user if needed."""
    from ma_client import login_with_token
    token = '' if force_login else setting('auth_token')
    if token:
        return token
    server, user, password = setting('server_url'), setting('username'), setting('password')
    if not (server and user and password):
        return ''
    if not server.startswith('http'):
        server = 'http://' + server
    _, token = login_with_token(server, user, password)
    xbmcaddon.Addon().setSetting('auth_token', token)
    return token


class _Player(xbmc.Player):
    def __init__(self, bridge):
        super().__init__()
        self.bridge = bridge

    def onAVStarted(self):
        self.bridge.post('av_started')

    def onPlayBackPaused(self):
        self.bridge.post('paused')

    def onPlayBackResumed(self):
        self.bridge.post('resumed')

    def onPlayBackStopped(self):
        self.bridge.post('stopped')

    def onPlayBackEnded(self):
        self.bridge.post('ended')

    def onPlayBackError(self):
        self.bridge.post('ended')


class _Monitor(xbmc.Monitor):
    """Kodi notifications the speaker follows: volume and the player's
    repeat/shuffle buttons."""

    def __init__(self, bridge):
        super().__init__()
        self.bridge = bridge

    def onNotification(self, sender, method, data):
        if method in ('Application.OnVolumeChanged', 'Player.OnPropertyChanged'):
            try:
                self.bridge.post(method.replace('.', '_'), json.loads(data) if data else {})
            except ValueError:
                pass


class Speaker(Listener):
    """One instance per service run; restart() on settings changes."""

    def __init__(self):
        self.monitor = _Monitor(self)
        self.player = _Player(self)
        self.events = queue.Queue()
        self.kodi_jobs = queue.Queue()
        self.client = None
        self.advertiser = None
        self.pipeline = None
        self.client_thread = None
        self.metadata = {}
        self.pending_meta = None       # (due_local_us, metadata)
        self.artwork = None
        self.playing_ours = False
        self.user_paused = False
        self.yielded = False
        self.expect_stop = False       # the next Kodi stop was caused by us
        self.startup_us = 0            # learned: how late Kodi starts a stream
        self.revert_props = 0          # Kodi playlist changes we made ourselves
        self.sync = []
        self.sync_from = 0
        self.adjusted = False          # this stream had its first correction
        self.last_adjust = 0
        self.config = None
        self.next_discovery = 0        # retry finding the server (monotonic s)
        self.group_name = ''
        self.switch_asked = 0
        self.remote = None             # remote_view.RemoteView, made on first use
        self.playing_remote = False    # Kodi plays the remote view's stream
        threading.Thread(target=self._kodi_worker, name='ma-speaker-kodi', daemon=True).start()

    # --------------------------------------------------------------- setup
    def _config(self):
        return (setting('server_url'), setting('username'), setting_bool('speaker_enabled'),
                speaker_name(), setting_int('speaker_lead_ms', 3000),
                44100 if setting('speaker_sample_rate') == '1' else 48000, kodi_volume_mode(),
                server_connects(), setting_bool('speaker_encrypted', False))

    def start(self):
        self.config = self._config()
        server, _, enabled, name, lead = self.config[:5]
        _setup_logging(setting_bool('speaker_debug', False))
        self.next_discovery = 0
        inbound = server_connects()
        if enabled and not server and not inbound:
            server = self._discover()
        if not enabled or not (server or inbound):
            log.info('speaker disabled')
            WINDOW.clearProperty(PROP_PORT)
            return
        lead = max(1000, min(4500, lead))
        token = ''
        if not inbound:
            try:
                token = get_token()
            except Exception as e:
                log.warning('speaker: login failed: %s', e)
        identity = None
        if setting_bool('speaker_encrypted', False):
            # Sendspin 1.0: the id is a key pair kept in addon_data; Music
            # Assistant sees a new speaker, to allow or pair once.
            from .identity import Identity
            folder = xbmcvfs.translatePath(f'special://profile/addon_data/{ADDON_ID}/')
            identity = Identity(os.path.join(folder, 'sendspin_identity.json'))
            cid = identity.client_id
        else:
            cid = client_id()
        delay = setting_int('speaker_delay_ms', 0)
        self.client = SendspinClient(
            sendspin_url(server or 'listen'), cid, name, self, token=token or None,
            software_version=xbmcaddon.Addon().getAddonInfo('version'),
            mac_address=_mac(), lead_time_ms=lead, sample_rate=self.config[5],
            output_delay_ms=max(0, delay), identity=identity)
        self.pipeline = AudioPipeline(self.client.clock, lead_ms=lead, rate=self.config[5])
        self._apply_delay(delay)
        if kodi_volume_mode():
            self.client.volume, self.client.muted = _kodi_volume()
        self.pipeline.on_skip = self._on_skip
        WINDOW.setProperty(PROP_PORT, str(self.pipeline.port))
        WINDOW.setProperty(PROP_CLIENT, cid)
        if inbound:
            # Music Assistant finds this speaker on the network and connects
            # to it (spec 6.1): no server address or login needed.
            from mdns import Advertiser
            port = self.client.listen(8928)
            self.advertiser = Advertiser('_sendspin._tcp.local', name[:63], port,
                                         {'path': '/sendspin', 'name': name},
                                         host='kodi-' + cid[-12:].replace('_', '-'))
            try:
                self.advertiser.start()
                log.info('speaker: waiting for Music Assistant on port %d (advertised as "%s", %s)',
                         port, name, self.advertiser.ip)
            except OSError as e:
                log.warning('speaker: cannot advertise on the network (%s); '
                            'Music Assistant will not find this speaker', e)
                self.advertiser = None
        self.client_thread = threading.Thread(target=self.client.run, name='ma-speaker', daemon=True)
        self.client_thread.start()
        log.info('speaker "%s" (%s) starting, local port %d', name, cid, self.pipeline.port)

    def _apply_delay(self, delay_ms):
        """The delay after Kodi (TV, receiver; ms, positive = it delays the
        sound): Music Assistant compensates a positive one, sending the audio
        earlier (Sendspin output_delay_ms, 0-5000). The spec has no negative
        delay, so that part is applied here, by playing later."""
        if self.client:
            self.client.set_output_delay(max(0, delay_ms))
        if self.pipeline:
            self.pipeline.output_delay_us = min(0, delay_ms) * 1000

    def _discover(self):
        """No server address: use the one Music Assistant on the network,
        saved to the settings (which the add-on's browser uses too). With
        none or several, try again in a minute (the add-on asks which)."""
        from mdns import discover
        servers = discover()
        if len(servers) == 1:
            url = servers[0]['url']
            log.info('speaker: found Music Assistant at %s', url)
            xbmcaddon.Addon().setSetting('server_url', url)
            self.config = self._config()
            return url
        log.info('speaker: %s Music Assistant servers on the network; set the address in settings',
                 len(servers) or 'no')
        self.next_discovery = time.monotonic() + 60
        return ''

    # ------------------------------------------------------- remote view
    def _remote_tick(self):
        raw = WINDOW.getProperty('musicassistant.remote.request')
        if raw:
            WINDOW.clearProperty('musicassistant.remote.request')
            try:
                player_id = json.loads(raw).get('player_id')
            except ValueError:
                player_id = None
            if player_id:
                if self.remote is None:
                    from remote_view import RemoteView
                    self.remote = RemoteView(self, _ma_client, setting('server_url'))
                if self.playing_ours:
                    self.expect_stop = True       # the view replaces our stream
                self.remote.start(player_id)
        if self.remote is not None:
            self.remote.tick(self.player)

    def _switch_group(self):
        """Move this speaker to the next group in Music Assistant's cycle
        (playing groups, then players playing alone, then on its own; spec
        16.1.2). Music Assistant answers with group/update."""
        if not self.client or not self.client.connected:
            return _notify(ADDON.getLocalizedString(30811))
        if 'switch' not in self.client.controller_commands:
            return _notify(ADDON.getLocalizedString(30812))
        self.switch_asked = time.monotonic()
        log.info('speaker: switching group')
        self.client.command('switch')

    def on_group(self, group):
        self.post('group', dict(group))

    def _ev_group(self, group):
        name, state = group.get('group_name') or '', group.get('playback_state')
        changed = name != self.group_name
        self.group_name = name
        WINDOW.setProperty('musicassistant.speaker.group', name)
        if changed:
            log.info('speaker: in group "%s" (%s)', name, state)
        # Say where we went after a switch (a group/update follows it).
        if self.switch_asked and time.monotonic() - self.switch_asked < 10:
            self.switch_asked = 0
            _notify(ADDON.getLocalizedString(30813) % name if state == 'playing'
                    else ADDON.getLocalizedString(30814) % name)

    def remote_playing(self):
        return self.playing_remote

    def kodi_volume_follows(self):
        return kodi_volume_mode()

    def remote_ended(self):
        """The remote view ended: Kodi's volume is this speaker's again."""
        self.playing_remote = False
        if self.client and kodi_volume_mode():
            self.post('set_kodi_volume', self.client.volume, self.client.muted)

    def stop(self):
        if self.remote is not None and self.monitor.abortRequested():
            self.remote.close()
        if self.advertiser:
            self.advertiser.stop()
            self.advertiser = None
        if self.client:
            self.client.stop()
        if self.pipeline:
            if self.playing_ours:
                self.expect_stop = True
            self.pipeline.close()
        self.client = self.pipeline = None
        self.playing_ours = False
        WINDOW.clearProperty(PROP_PORT)
        WINDOW.clearProperty(PROP_STATE)

    def restart(self):
        self.stop()
        self.start()

    # ------------------------------------------------------- service loop
    def run(self):
        self.start()
        while not self.monitor.abortRequested():
            if self.monitor.waitForAbort(0.25):
                break
            self._drain_events()
            self._remote_tick()
            if WINDOW.getProperty('musicassistant.speaker.request') == 'switch':
                WINDOW.clearProperty('musicassistant.speaker.request')
                self._switch_group()
            if self.config != self._config():
                log.info('speaker settings changed, restarting')
                self.restart()
            if not self.client:
                if self.next_discovery and time.monotonic() >= self.next_discovery:
                    self.start()
                continue
            self._apply_delay(setting_int('speaker_delay_ms', 0))
            self._apply_pending_metadata()
            self._auto_sync()
        self.stop()

    def post(self, event, *args):
        self.events.put((event, args))

    def _drain_events(self):
        while True:
            try:
                event, args = self.events.get_nowait()
            except queue.Empty:
                return
            try:
                getattr(self, '_ev_' + event)(*args)
            except Exception as e:
                log.warning('speaker: %s handler failed: %s', event, e)

    def _is_ours(self):
        if not self.pipeline:
            return False
        try:
            playing = self.player.getPlayingFile()
        except RuntimeError:
            return False
        return playing.startswith(f'http://127.0.0.1:{self.pipeline.port}/stream/')

    # ----------------------------------------------- Kodi player events
    def _ev_av_started(self):
        try:
            playing = self.player.getPlayingFile()
        except RuntimeError:
            playing = ''
        self.playing_remote = bool(self.remote and self.remote.active and self.remote.is_ours(playing))
        if self.playing_remote:
            self.playing_ours = False
            self.remote.kodi_started()
            return
        if self.remote and self.remote.active and not self._is_ours():
            self.remote.end(stop_kodi=False)       # Kodi moved on to other media
        if self._is_ours():
            self.expect_stop = False
            self.playing_ours = True
            self.user_paused = False
            self.sync, self.sync_from = [], time.monotonic() + FIRST_SETTLE_S
            self.adjusted = False
            self._update_now_playing()
            return
        self.playing_ours = False
        try:
            video = self.player.isPlayingVideo()
        except RuntimeError:
            video = False
        if video and self.client and setting_bool('speaker_yield_video') and not self.yielded:
            log.info('speaker: Kodi is playing video, stepping aside')
            self.yielded = True
            self.client.set_available(False)

    def _ev_paused(self):
        if self.playing_remote:
            return self.remote.on_paused()
        if self.playing_ours and self.client:
            self.user_paused = True
            self.client.command('pause')

    def _ev_resumed(self):
        if self.playing_remote:
            return self.remote.on_resumed()
        if not (self.playing_ours and self.client):
            return
        if self.pipeline and not self.pipeline.active:
            # The stream ended while paused; hold Kodi until MA restarts it,
            # so the audio Kodi buffered before the pause is never heard.
            self.kodi_jobs.put(('pause',))
        self.user_paused = False
        self.client.command('play')

    def _ev_stopped(self):
        if self.playing_remote:
            self.playing_remote = False
            return self.remote.on_stopped()
        self._back_from_video()
        if not self.playing_ours:
            return
        self.playing_ours = False
        if self.expect_stop or not self.client:
            self.expect_stop = False
            return
        log.info('speaker: stopped in Kodi, stopping Music Assistant')
        self.client.command('stop')

    def _ev_ended(self):
        self._back_from_video()
        if self.playing_ours and not self._is_ours():
            self.playing_ours = False

    def _back_from_video(self):
        if self.yielded and self.client:
            try:
                still_video = self.player.isPlayingVideo()
            except RuntimeError:
                still_video = False
            if not still_video:
                log.info('speaker: video finished, available again')
                self.yielded = False
                self.client.set_available(True)

    # ---------------------------------------------- Sendspin callbacks
    # (reader thread: keep short, hand Kodi work to the worker)
    def on_connected(self, server_name):
        WINDOW.setProperty(PROP_STATE, 'connected')
        if self.pipeline:
            if kodi_volume_mode():
                self.pipeline.set_volume(100, False)   # Kodi's volume does it
            else:
                self.pipeline.set_volume(self.client.volume, self.client.muted)
        if self.yielded:
            self.client.set_available(False)

    def on_disconnected(self, reason):
        WINDOW.setProperty(PROP_STATE, 'disconnected')

    def on_auth_failed(self, reason):
        log.warning('speaker: Music Assistant refused the login (%s); logging in again', reason)
        try:
            token = get_token(force_login=True)
            if token and self.client:
                self.client.token = token
        except Exception as e:
            log.warning('speaker: login failed: %s', e)

    def on_stream_start(self, fmt):
        if fmt.get('sample_rate') and fmt['sample_rate'] != self.pipeline.rate:
            log.warning('speaker: server sends %s Hz, speaker plays %d Hz', fmt['sample_rate'],
                        self.pipeline.rate)
        if self.pipeline.active:
            return            # format update on a running stream
        self.pipeline.start_session(self.startup_us)
        self.kodi_jobs.put(('play',))

    def on_stream_clear(self, from_server_us):
        if from_server_us is not None:
            self.pipeline.clear(from_server_us)
            return
        # Seek or track jump: drop what Kodi buffered by starting afresh.
        self.pipeline.clear()
        if self.pipeline.active:
            self.pipeline.start_session(self.startup_us)
            self.kodi_jobs.put(('play',))

    def on_stream_end(self):
        self.pipeline.clear()
        if self.pipeline.active:
            self.pipeline.end_session()
            # Stop output now (spec), unless the user paused in Kodi: then
            # keep Kodi paused so they can resume from the remote.
            if not self.user_paused:
                self.kodi_jobs.put(('stop',))

    def on_audio(self, server_us, pcm):
        self.pipeline.add_audio(server_us, pcm)
        if TAP:
            _tap(server_us, self.client.clock.client_time(server_us), pcm)

    def on_metadata(self, metadata):
        due = self.client.clock.client_time(metadata.get('timestamp') or 0)
        if metadata.get('timestamp') and due > now_us() + 50_000:
            self.pending_meta = (due, metadata)
        else:
            self.pending_meta = None
            self.metadata = metadata
            self.post('metadata')

    def on_volume(self, volume, muted):
        if kodi_volume_mode():
            # Music Assistant's volume for this speaker is Kodi's volume.
            self.post('set_kodi_volume', volume, muted)
        else:
            self.pipeline.set_volume(volume, muted)

    def on_output_delay(self, delay_ms):
        # Set in Music Assistant: keep it (spec: persisted), as the setting.
        self.post('set_delay', delay_ms)

    def on_controller_state(self, state):
        self.post('controller', dict(state))

    # ------------------------------------------ volume, delay, controls
    def _ev_set_kodi_volume(self, volume, muted):
        cur_volume, cur_muted = _kodi_volume()
        if cur_volume != volume:
            _rpc('Application.SetVolume', volume=int(volume))
        if cur_muted != muted:
            _rpc('Application.SetMute', mute=bool(muted))

    def _ev_set_delay(self, delay_ms):
        if setting_int('speaker_delay_ms', 0) != delay_ms:
            log.info('speaker: Music Assistant set the output delay to %d ms', delay_ms)
            xbmcaddon.Addon().setSetting('speaker_delay_ms', str(int(delay_ms)))

    def _ev_Application_OnVolumeChanged(self, data):
        if self.playing_remote and kodi_volume_mode():
            # Kodi's volume keys act on the player shown.
            return self.remote.on_volume(int(round(float(data.get('volume', 100)))),
                                         bool(data.get('muted', False)))
        if self.client and kodi_volume_mode():
            volume = int(round(float(data.get('volume', self.client.volume))))
            muted = bool(data.get('muted', self.client.muted))
            if (volume, muted) != (self.client.volume, self.client.muted):
                self.client.set_volume(volume, muted)

    def _ev_Player_OnPropertyChanged(self, data):
        """Kodi's repeat/shuffle buttons while our stream plays: they act on
        Music Assistant's queue. Kodi's own playlist stays in order (it holds
        the Previous/Next items around the stream)."""
        prop = data.get('property') or {}
        if self.revert_props:
            self.revert_props -= 1
            return
        if self.playing_remote:
            if 'repeat' in prop:
                self.remote.on_repeat_button()
                self.revert_props += 1
                _rpc('Player.SetRepeat', playerid=0, repeat='off')
            if 'shuffled' in prop:
                self.remote.on_shuffle_button()
                if prop['shuffled']:
                    self.kodi_jobs.put(('remote_play',))    # put the playlist back in order
            return
        if not (self.playing_ours and self.client):
            return
        c = self.client.controller or {}
        if 'repeat' in prop:
            # One press = MA's next mode (off -> all -> one -> off).
            nxt = {'off': 'repeat_all', 'all': 'repeat_one', 'one': 'repeat_off'}[c.get('repeat') or 'off']
            self.client.command(nxt)
            self.revert_props += 1
            _rpc('Player.SetRepeat', playerid=0, repeat='off')
        if 'shuffled' in prop:
            self.client.command('unshuffle' if c.get('shuffle') else 'shuffle')
            if prop['shuffled']:
                # Kodi reordered [previous, stream, next] and unshuffling
                # does not put it back: rebuild it around the same stream.
                self.kodi_jobs.put(('rebuild',))

    def _ev_controller(self, state):
        old = getattr(self, '_last_modes', None)
        modes = (state.get('repeat') or 'off', bool(state.get('shuffle')))
        self._last_modes = modes
        WINDOW.setProperty('musicassistant.speaker.repeat', modes[0])
        WINDOW.setProperty('musicassistant.speaker.shuffle', 'true' if modes[1] else 'false')
        if old is not None and old != modes and self.playing_ours:
            xbmcgui.Dialog().notification(
                'Music Assistant', 'Repeat: %s, shuffle %s' % (modes[0], 'on' if modes[1] else 'off'),
                xbmcgui.NOTIFICATION_INFO, 2500, False)

    def _duration_s(self, kodi_time=None):
        """The track's length on Kodi's clock: Kodi counts from the start of
        the stream, not of the track, so the end of the track lands at the
        stream time it started at plus its length. That way Kodi's progress
        bar and remaining time are right; its elapsed time is too when the
        stream began with this track (a new stream starts for every play,
        skip and seek)."""
        dur = ((self.metadata or {}).get('progress') or {}).get('track_duration') or 0
        pos = self._track_position_ms()
        if not dur or pos is None:
            return None
        if kodi_time is None:
            try:
                kodi_time = self.player.getTime() if self.playing_ours else 0.0
            except RuntimeError:
                kodi_time = 0.0
        return max(1.0, kodi_time - pos / 1000.0 + dur / 1000.0)

    def _track_position_ms(self):
        """The current track's position (spec 17.1.2), or None."""
        m = self.metadata or {}
        prog = m.get('progress')
        if not prog or not self.client:
            return None
        now = self.client.clock.server_time(now_us())
        pos = prog.get('track_progress', 0) + (now - (m.get('timestamp') or now)) * \
            prog.get('playback_speed', 1000) / 1_000_000
        dur = prog.get('track_duration') or 0
        return max(0, min(pos, dur) if dur else pos)

    def _ev_metadata(self):
        self._update_now_playing()

    def _apply_pending_metadata(self):
        pending = self.pending_meta
        if pending and now_us() >= pending[0]:
            self.pending_meta = None
            self.metadata = pending[1]
            self._update_now_playing()

    # ------------------------------------------------- Kodi Now Playing
    def _listitem(self, url='', duration_s=None):
        m = self.metadata or {}
        title = m.get('title') or 'Music Assistant'
        li = xbmcgui.ListItem(label=title, path=url)
        artist = m.get('artist') or ''
        try:
            tag = li.getMusicInfoTag()
            tag.setTitle(title)
            tag.setArtist(artist)
            tag.setAlbum(m.get('album') or '')
            tag.setAlbumArtist(m.get('album_artist') or '')
            if m.get('year'):
                tag.setYear(int(m['year']))
            if m.get('track'):
                tag.setTrack(int(m['track']))
            if duration_s:
                tag.setDuration(int(round(duration_s)))
            tag.setMediaType('song')
        except AttributeError:   # Kodi 19
            li.setInfo('music', {'title': title, 'artist': artist, 'album': m.get('album') or ''})
        art = _artwork_url(m.get('artwork_url'))
        if art:
            li.setArt({'thumb': art, 'icon': art, 'fanart': art})
        return li

    def _update_now_playing(self):
        if not self.playing_ours:
            return
        try:
            self.player.updateInfoTag(self._listitem(self.player.getPlayingFile(), self._duration_s()))
        except Exception as e:
            log.debug('now playing update failed: %s', e)

    # --------------------------------------------------------- Kodi jobs
    def _kodi_worker(self):
        while True:
            job = self.kodi_jobs.get()
            try:
                kind = job[0]
                if kind == 'play':
                    self._play_current()
                elif kind == 'stop':
                    if self._is_ours():
                        self.expect_stop = True
                        self.player.stop()
                elif kind == 'remote_play':
                    if self.remote and self.remote.active:
                        if self.playing_ours:
                            self.expect_stop = True
                        if xbmc.getCondVisibility('Playlist.IsRandom'):
                            self.revert_props += 1
                            _rpc('Player.SetShuffle', playerid=0, shuffle=False)
                        self.remote.play_in_kodi(self.player)
                elif kind == 'remote_stop':
                    try:
                        if self.remote and self.remote.is_ours(self.player.getPlayingFile()):
                            self.player.stop()
                    except RuntimeError:
                        pass
                elif kind == 'remote_pause':
                    # Only on the view's own stream: pause() with nothing
                    # playing would start Kodi's playlist again.
                    try:
                        ours = self.remote and self.remote.is_ours(self.player.getPlayingFile())
                    except RuntimeError:
                        ours = False
                    if ours:
                        self.player.pause()
                elif kind == 'rebuild':
                    if self._is_ours():
                        self.revert_props += 1
                        _rpc('Player.SetShuffle', playerid=0, shuffle=False)
                        self._play_current(rebuild=True)
                elif kind == 'pause':
                    if self._is_ours() and not xbmc.getCondVisibility('Player.Paused'):
                        self.player.pause()
            except Exception as e:
                log.warning('speaker: Kodi %s failed: %s', job[0], e)

    def _play_current(self, rebuild=False):
        pipeline = self.pipeline
        if not pipeline or not pipeline.active:
            return
        if rebuild:
            log.info('speaker: rebuilding Kodi playlist (shuffle pressed)')
        if self.remote and self.remote.active:
            # Music Assistant plays on this Kodi now: it replaces the view.
            self.remote.end(stop_kodi=False)
        # Drop stale 'play' jobs: only the newest session matters.
        while True:
            try:
                nxt = self.kodi_jobs.get_nowait()
            except queue.Empty:
                break
            if nxt[0] != 'play':
                self.kodi_jobs.put(nxt)
                break
        url = pipeline.url()
        playlist = xbmc.PlayList(0)
        playlist.clear()
        # [previous, stream, next]: Kodi's Prev/Next open a neighbour, which
        # our HTTP server turns into the Music Assistant command.
        for path in (pipeline.skip_url('previous'), url, pipeline.skip_url('next')):
            li = self._listitem(path) if path == url else xbmcgui.ListItem('Music Assistant', path=path)
            playlist.add(path, li)
        # Replacing what Kodi plays may report a stop for the old item. A
        # stop we asked for just before (stream end, then a new start: MA's
        # Next) may not have been reported yet, so never clear the flag here.
        self.expect_stop = self.expect_stop or self.player.isPlaying()
        log.info('speaker: playing %s', url)
        self.player.play(playlist, startpos=1)

    def _on_skip(self, command):
        """HTTP thread: Kodi opened the Previous/Next neighbour of a live stream."""
        if self.client:
            log.info('speaker: Kodi %s -> Music Assistant', command)
            self.expect_stop = True      # Kodi reports the old item stopped
            self.client.command(command)

    # ---------------------------------------------------------- auto-sync
    def _auto_sync(self):
        if not (self.playing_ours and self.pipeline and self.pipeline.active):
            return
        if not setting_bool('speaker_auto_sync') or time.monotonic() < self.sync_from:
            return
        if xbmc.getCondVisibility('Player.Paused'):
            return
        try:
            t = self.player.getTime()
        except RuntimeError:
            return
        err = self.pipeline.report_play_position(t, now_us())
        if err is None or abs(err) > SYNC_MAX_MS:
            return
        self.sync.append(err)
        young = self.pipeline.session_age_s < STARTUP_LEARN_S and not self.adjusted
        if len(self.sync) < (FIRST_SAMPLES if young else SYNC_SAMPLES):
            return
        median = statistics.median(self.sync)
        self.sync = []
        if abs(median) >= SYNC_THRESHOLD_MS:
            self.pipeline.adjust(median)
            self.adjusted = True
            self.sync_from = time.monotonic() + SYNC_SETTLE_S
            if self.pipeline.session_age_s < STARTUP_LEARN_S:
                # Mostly Kodi's own start-up time: start later streams
                # with it, so they begin in sync instead of jumping.
                limit = SYNC_MAX_MS * 1000
                self.startup_us = max(-limit, min(limit, self.pipeline.session_delta_us))
        else:
            log.debug('speaker: in sync (%+.0f ms)', median)


def _ma_client():
    from ma_client import MusicAssistantClient
    server = setting('server_url')
    if server and not server.startswith('http'):
        server = 'http://' + server
    return MusicAssistantClient(server, get_token())


def _notify(text):
    xbmcgui.Dialog().notification('Music Assistant', text, xbmcgui.NOTIFICATION_INFO, 3500, False)


def server_connects():
    """Connection setting: Music Assistant connects to this Kodi (it finds
    the speaker on the network) instead of Kodi connecting to the server."""
    return setting('speaker_connection') == '1'


def kodi_volume_mode():
    """Music Assistant's volume for this speaker is Kodi's own volume (the
    remote's volume keys reach Music Assistant), else a separate level."""
    return setting_bool('speaker_kodi_volume', True)


def _rpc(method, **params):
    reply = xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method,
                                            'params': params}))
    try:
        return json.loads(reply).get('result')
    except ValueError:
        return None


def _kodi_volume():
    r = _rpc('Application.GetProperties', properties=['volume', 'muted']) or {}
    return int(round(r.get('volume', 100))), bool(r.get('muted', False))


def _mac():
    mac = info_label('Network.MacAddress')
    return mac if mac.count(':') == 5 and mac != '00:00:00:00:00:00' else None


def _artwork_url(url):
    """MA artwork URLs use the server's own base URL; point them at ours."""
    if not url:
        return None
    server = setting('server_url').rstrip('/')
    if '/imageproxy' in url and server:
        return server + url[url.index('/imageproxy'):]
    return url


def run():
    Speaker().run()
