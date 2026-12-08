"""Remote view: another Music Assistant player, shown and controlled in Kodi.

When the add-on plays to another player (a speaker in another room), Kodi
plays a silent stream from this module whose Now Playing is that player's:
title, artist, album, art, and the track's length and position. Kodi's own
controls then act on that player:

    pause / resume / stop      -> the player's queue
    Previous / Next            -> its queue (playlist neighbours, as for the
                                  built-in speaker)
    repeat / shuffle buttons   -> its queue's modes
    volume keys and mute       -> its volume (when Kodi's volume is
                                  Music Assistant's, a speaker setting)

Its state is followed by polling Music Assistant once a second: a pause,
track change or stop there shows here. Seeking from Kodi is not offered
(Kodi only seeks streams it can range-request, and then takes the endless
stream's nominal length for its progress bar).
"""
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import xbmc
import xbmcgui

from sendspin.stream import FRAME, RATE, wav_header

log = logging.getLogger('sendspin.remote')

POLL_S = 1.0
START_SETTLE_S = 2.5             # after Kodi starts the view's stream
AWAY_END_S = 10.0                # Kodi off the view this long ends it
HOLD_S = 5.0                     # after a command from Kodi
IDLE_END_S = 600                 # an idle player stops being shown after this
CHUNK_S = 0.1
REQUEST_PROP = 'musicassistant.remote.request'   # set by the add-on: {"player_id": ...}
ACTIVE_PROP = 'musicassistant.remote.player'     # the player shown, for skins


class _Silence:
    """Local HTTP server: an endless silent WAV per view session, and the
    Previous/Next playlist neighbours (opening one is the command)."""

    def __init__(self, on_skip):
        self.number = 0
        self.live = False
        self.skipped = False
        self.on_skip = on_skip
        self._server = ThreadingHTTPServer(('127.0.0.1', 0), self._handler())
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, name='ma-remote-http', daemon=True).start()

    def new_session(self):
        self.number += 1
        self.live, self.skipped = True, False
        base = f'http://127.0.0.1:{self.port}/remote/{self.number}'
        return base + '.wav', base + '/previous.wav', base + '/next.wav'

    def end(self):
        self.live = False

    def close(self):
        self.live = False
        self._server.shutdown()
        self._server.server_close()

    def _handler(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'

            def log_message(self, *a):
                pass

            def do_GET(self):
                parts = self.path.split('?', 1)[0].strip('/').split('/')
                try:
                    number = int(parts[1].split('.')[0])
                except (IndexError, ValueError):
                    return self.send_error(404)
                if len(parts) == 3:                       # previous / next
                    direction = parts[2][:-4]
                    if (self.command == 'GET' and number == outer.number and outer.live
                            and not outer.skipped and direction in ('next', 'previous')):
                        outer.skipped = True
                        outer.on_skip(direction)
                    silence = bytes(2 * RATE * FRAME)
                    self.send_response(200)
                    self.send_header('Content-Type', 'audio/wav')
                    self.send_header('Content-Length', str(44 + len(silence)))
                    self.end_headers()
                    if self.command == 'GET':
                        self.wfile.write(wav_header(len(silence)) + silence)
                    return
                if number != outer.number or not outer.live:
                    return self.send_error(404)
                self.send_response(200)
                self.send_header('Content-Type', 'audio/wav')
                self.send_header('Accept-Ranges', 'none')
                self.end_headers()
                if self.command == 'HEAD':
                    return
                chunk = bytes(int(RATE * CHUNK_S) * FRAME)
                try:
                    self.wfile.write(wav_header() + bytes(RATE * FRAME))   # 1 s to start on
                    start, sent = time.monotonic(), 0
                    while number == outer.number and outer.live:
                        self.wfile.write(chunk)
                        sent += 1
                        time.sleep(max(0.0, start + sent * CHUNK_S - time.monotonic()))
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            do_HEAD = do_GET

        return H


class RemoteView:
    """Owned by the speaker service; all Kodi player calls go through the
    speaker's Kodi worker thread (Player.play/stop block)."""

    def __init__(self, speaker, make_client, server_url):
        self.speaker = speaker
        self.make_client = make_client      # () -> MusicAssistantClient
        self.server_url = server_url
        self.player_id = None
        self.queue_id = None
        self.state = {}
        self.stop_expected_until = 0        # a Kodi stop we cause is reported before this
        self.track_key = None
        self.track_start_s = None
        self._client = None
        self._last_poll = 0
        self.idle_since = None
        self.hold_until = 0
        self.sent = None
        self.kodi_started_at = 0
        self.away_since = None
        self.last_ma_playing = None
        self._silence = _Silence(self._on_skip)
        self._lock = threading.Lock()

    # ------------------------------------------------------------ control
    @property
    def active(self):
        return self.player_id is not None

    def client(self):
        if self._client is None:
            self._client = self.make_client()
        return self._client

    def start(self, player_id):
        """Show `player_id` in Kodi (the add-on asked, after playing to it)."""
        try:
            p = self.client().players.get(player_id) or {}
        except Exception as e:
            log.warning('remote: cannot read player %s: %s', player_id, e)
            return
        self.player_id = player_id
        self.queue_id = p.get('active_source') or player_id
        self.state = {'player': p}
        self.track_key = None
        self.track_start_s = None
        self.idle_since = None
        self.last_ma_playing = None      # first state is copied onto Kodi
        self.away_since = None
        self.started_at = time.monotonic()
        name = p.get('display_name') or p.get('name') or player_id
        log.info('remote: showing "%s" in Kodi', name)
        xbmcgui.Window(10000).setProperty(ACTIVE_PROP, player_id)
        self._poll(force=True)
        self.speaker.kodi_jobs.put(('remote_play',))
        # Kodi's volume keys now act on that player: start from its level.
        if self.speaker.kodi_volume_follows():
            vol, muted = p.get('volume_level'), p.get('volume_muted')
            if vol is not None:
                self.speaker.post('set_kodi_volume', int(vol), bool(muted))

    def end(self, stop_kodi=True):
        """Stop showing the player (not the player itself)."""
        if not self.active:
            return
        log.info('remote: no longer showing %s', self.player_id)
        self.player_id = None
        self._silence.end()
        xbmcgui.Window(10000).clearProperty(ACTIVE_PROP)
        if stop_kodi:
            self.stop_expected_until = time.monotonic() + 3
            self.speaker.kodi_jobs.put(('remote_stop',))
        self.speaker.remote_ended()

    def close(self):
        self.end(stop_kodi=False)
        self._silence.close()

    def kodi_started(self):
        self.kodi_started_at = time.monotonic()

    def is_ours(self, playing_file):
        return playing_file.startswith(f'http://127.0.0.1:{self._silence.port}/remote/')

    # ----------------------------------------- Kodi worker (blocking calls)
    def play_in_kodi(self, player):
        url, prev_url, next_url = self._silence.new_session()
        playlist = xbmc.PlayList(0)
        playlist.clear()
        for path in (prev_url, url, next_url):
            li = self._listitem(path) if path == url else xbmcgui.ListItem('Music Assistant', path=path)
            playlist.add(path, li)
        if player.isPlaying():
            self.stop_expected_until = time.monotonic() + 3
        player.play(playlist, startpos=1)

    # ------------------------------------------------- Music Assistant side
    def tick(self, player):
        """Service loop: follow the player's state (once a second)."""
        if not self.active or time.monotonic() - self._last_poll < POLL_S:
            return
        self._poll()
        if not self.active:
            return
        q = self.state.get('queue') or {}
        p = self.state.get('player') or {}
        st = q.get('state') or p.get('playback_state')
        # Music Assistant reports a paused queue as "idle" for some players
        # (Sendspin ones), the same as a stopped one: idle shows as paused,
        # and the view ends only when nothing is loaded, the player is gone,
        # or it stays idle a long time.
        now = time.monotonic()
        if st == 'playing':
            self.idle_since = None
        elif self.idle_since is None:
            self.idle_since = now
        gone = p.get('available') is False or p.get('powered') is False
        if gone or not q.get('current_item') or (self.idle_since and now - self.idle_since > IDLE_END_S):
            log.info('remote: %s stopped', self.player_id)
            self.end()
            return
        if not self.speaker.remote_playing():
            # Kodi left the view without a stop we saw (not just between two
            # of its streams, as after Next): let it go after a while.
            if self.away_since is None:
                self.away_since = now
            elif now - self.away_since > AWAY_END_S and now - self.started_at > AWAY_END_S:
                self.end(stop_kodi=False)
            return
        self.away_since = None
        paused = xbmc.getCondVisibility('Player.Paused')
        playing = st == 'playing'
        # Edge-triggered: a pause or play made in Music Assistant (its state
        # changed) is copied onto Kodi; Kodi's own changes are never undone
        # by a state Music Assistant has not caught up with yet.
        if now - self.kodi_started_at >= START_SETTLE_S:      # Kodi's output is open
            if playing != self.last_ma_playing and now >= self.hold_until:
                if not playing and not paused:
                    log.info('remote: %s is %s: pausing Kodi', self.player_id, st)
                    self.speaker.kodi_jobs.put(('remote_pause',))
                elif playing and paused:
                    log.info('remote: %s plays: resuming Kodi', self.player_id)
                    self.speaker.kodi_jobs.put(('remote_pause',))     # toggles back
            if now >= self.hold_until or playing == (self.sent == 'play'):
                self.last_ma_playing = playing
        key = self._track_key()
        try:
            kodi_t = player.getTime()
        except RuntimeError:
            kodi_t = 0.0
        if key != self.track_key or self._drifted(kodi_t):
            self.track_key = key
            elapsed = q.get('elapsed_time') or 0
            self.track_start_s = kodi_t - elapsed
            try:
                player.updateInfoTag(self._listitem(player.getPlayingFile()))
            except Exception as e:
                log.debug('remote: now playing update failed: %s', e)

    def _drifted(self, kodi_t):
        """Elapsed time moved against Kodi's clock: a seek or pause there."""
        q = self.state.get('queue') or {}
        if self.track_start_s is None or q.get('state') != 'playing':
            return False
        return abs((kodi_t - self.track_start_s) - (q.get('elapsed_time') or 0)) > 3

    def _poll(self, force=False):
        self._last_poll = time.monotonic()
        try:
            c = self.client()
            p = c.players.get(self.player_id) or {}
            qid = p.get('active_source') or self.queue_id or self.player_id
            try:
                q = c.player_queues.get(qid) or {}
            except Exception:
                q = {}
            self.queue_id = qid if q else self.queue_id
            self.state = {'player': p, 'queue': q}
        except Exception as e:
            log.debug('remote: poll failed: %s', e)

    def _track_key(self):
        item = (self.state.get('queue') or {}).get('current_item') or {}
        return item.get('queue_item_id') or item.get('uri') or item.get('name')

    def _listitem(self, url):
        q = self.state.get('queue') or {}
        p = self.state.get('player') or {}
        item = q.get('current_item') or {}
        media = item.get('media_item') or {}
        title = media.get('name') or item.get('name') or (p.get('display_name') or 'Music Assistant')
        artists = ', '.join(a.get('name', '') for a in media.get('artists') or [] if a.get('name'))
        album = (media.get('album') or {}).get('name') or ''
        li = xbmcgui.ListItem(label=title, path=url)
        tag = li.getMusicInfoTag()
        tag.setTitle(title)
        tag.setArtist(artists)
        tag.setAlbum(album)
        tag.setComment('On %s' % (p.get('display_name') or p.get('name') or self.player_id))
        dur = item.get('duration') or media.get('duration') or 0
        if dur:
            start = self.track_start_s if self.track_start_s is not None else -(q.get('elapsed_time') or 0)
            tag.setDuration(int(max(1, start + dur)))
        tag.setMediaType('song')
        art = None
        try:
            art = self.client().get_media_item_image_url(media or item)
        except Exception:
            pass
        if not art:
            art = (item.get('image') or {}).get('path') if isinstance(item.get('image'), dict) else None
        if art:
            li.setArt({'thumb': art, 'icon': art, 'fanart': art})
        return li

    # -------------------------------------------------------- Kodi events
    def _cmd(self, what, *args, hold=None):
        # After a pause/play from Kodi, Music Assistant takes a moment to show
        # it: until then its old state must not be copied back onto Kodi.
        if hold:
            self.hold_until = time.monotonic() + HOLD_S
            self.sent = hold
        try:
            fn = what(self.client())
            fn(*args)
        except Exception as e:
            log.warning('remote: command failed: %s', e)
        self._last_poll = 0          # show the result soon

    def _ma_playing(self):
        """Is the player playing, counting a command just sent from Kodi?"""
        if time.monotonic() < self.hold_until and self.sent in ('play', 'pause'):
            return self.sent == 'play'
        q = self.state.get('queue') or {}
        return (q.get('state') or (self.state.get('player') or {}).get('playback_state')) == 'playing'

    def on_paused(self):
        # Only a change: Kodi also pauses when it follows the player.
        if not self._ma_playing():
            return
        log.info('remote: Kodi paused -> pause %s', self.player_id)
        self._cmd(lambda c: c.player_queues.pause, self.queue_id, hold='pause')

    def on_resumed(self):
        if self._ma_playing():
            return
        log.info('remote: Kodi resumed -> play %s', self.player_id)
        self._cmd(lambda c: c.player_queues.play, self.queue_id, hold='play')

    def on_stopped(self):
        if time.monotonic() < self.stop_expected_until:
            self.stop_expected_until = 0
            return
        if not self.active:
            return
        # Kodi's Stop stops the player, unless Kodi moved on to other media.
        time.sleep(1.0)
        if xbmc.Player().isPlaying():
            self.end(stop_kodi=False)
            return
        self._cmd(lambda c: c.player_queues.stop, self.queue_id)
        self.end(stop_kodi=False)

    def _on_skip(self, direction):
        """HTTP thread: Kodi opened a Previous/Next neighbour."""
        self.stop_expected_until = time.monotonic() + 3
        self._cmd(lambda c: getattr(c.player_queues, direction), self.queue_id)
        # The silent stream goes on: rebuild the playlist around a new one.
        self.track_key = None
        self.speaker.kodi_jobs.put(('remote_play',))

    def on_volume(self, volume, muted):
        p = self.state.get('player') or {}
        if p.get('volume_level') != volume:
            self._cmd(lambda c: c.players.volume_set, self.player_id, int(volume))
        if bool(p.get('volume_muted')) != muted:
            self._cmd(lambda c: c.players.volume_mute, self.player_id, bool(muted))

    def on_repeat_button(self):
        q = self.state.get('queue') or {}
        nxt = {'off': 'all', 'all': 'one', 'one': 'off'}.get(q.get('repeat_mode') or 'off', 'off')
        self._cmd(lambda c: c.player_queues.repeat, self.queue_id, nxt)
        return nxt

    def on_shuffle_button(self):
        q = self.state.get('queue') or {}
        self._cmd(lambda c: c.player_queues.shuffle, self.queue_id, not q.get('shuffle_enabled'))


def request(player_id):
    """Add-on side: ask the service to show `player_id` in Kodi."""
    xbmcgui.Window(10000).setProperty(REQUEST_PROP, json.dumps({'player_id': player_id, 't': time.time()}))
