"""Sendspin protocol client: makes this Kodi a Music Assistant speaker.

Speaks the roles player@v1 (receives timestamped PCM audio), metadata@v1
(now-playing info) and controller@v1 (send play/pause/next/... to the
group) over one WebSocket. Pure Python, no dependencies.

Connection: Music Assistant serves Sendspin on its normal web address at
/sendspin. There the first message is {"type":"auth","token":...} with the
same login token the add-on already uses, so this works on the LAN and
through a reverse proxy alike. A direct ws://host:8927/sendspin URL (MA's
dedicated Sendspin port) works without the auth step.

Sendspin 1.0 encrypts sessions (Noise). Music Assistant still admits the
earlier unencrypted handshake ("legacy client" transition mode, on by
default), which is what this client uses: client/hello first, server/hello
back. Messages and field names otherwise follow the current specification.

Threads: run() is the connection loop and reads messages; a second thread
keeps the clock in sync. Listener callbacks run on the reader thread and
must return quickly (MA drops a client that stops answering pings).
"""
import json
import logging
import queue
import socket
import struct
import threading
import time

from . import noise as noise_mod
from . import websocket as ws_mod
from .timefilter import TimeFilter, measurement_from

log = logging.getLogger(__name__)

AUDIO_TYPE = 4
# One output format: Kodi plays one endless WAV, which cannot change rate or
# channel count mid-stream (nor switch between streams without a gap), so
# list a single format and MA resamples everything to it (spec: a player
# that cannot switch formats gaplessly SHOULD list one rate). 48 kHz by
# default; 44.1 kHz is a setting, for libraries that are mostly CD rate.
PCM_FORMAT = {'codec': 'pcm', 'channels': 2, 'sample_rate': 48000, 'bit_depth': 16}


def pcm_format(rate=48000):
    return dict(PCM_FORMAT, sample_rate=rate)
PLAYER_COMMANDS = ('volume', 'mute', 'set_output_delay')
CONTROLLER_COMMANDS = ('play', 'pause', 'stop', 'next', 'previous', 'volume', 'mute',
                       'repeat_off', 'repeat_one', 'repeat_all', 'shuffle', 'unshuffle',
                       'switch', 'seek', 'seek_relative')


class Listener:
    """Override what you need. Called on the client's reader thread."""

    def on_connected(self, server_name): pass
    def on_disconnected(self, reason): pass
    def on_auth_failed(self, reason): pass
    def on_stream_start(self, fmt): pass
    def on_stream_clear(self, from_server_us): pass
    def on_stream_end(self): pass
    def on_audio(self, server_us, pcm): pass
    def on_metadata(self, metadata): pass
    def on_controller_state(self, state): pass
    def on_group(self, group): pass
    def on_volume(self, volume, muted): pass
    def on_output_delay(self, delay_ms): pass


def sendspin_url(server_url):
    """Music Assistant base URL -> its /sendspin WebSocket URL."""
    url = server_url.strip().rstrip('/')
    if '://' not in url:
        url = 'http://' + url
    scheme, rest = url.split('://', 1)
    ws_scheme = 'wss' if scheme in ('https', 'wss') else 'ws'
    return f"{ws_scheme}://{rest}{'' if rest.endswith('/sendspin') else '/sendspin'}"


class SendspinClient:
    def __init__(self, url, client_id, name, listener=None, token=None,
                 product='Kodi', software_version=None, mac_address=None,
                 lead_time_ms=3000, buffer_capacity=2_000_000, sample_rate=48000,
                 output_delay_ms=0, identity=None):
        self.url = url
        # Encrypted connections (Sendspin 1.0, spec 7): with an Identity the
        # client_id is its public key; without one, the legacy unencrypted
        # handshake Music Assistant still accepts ("transition mode").
        self.identity = identity
        if identity is not None:
            client_id = identity.client_id
        self.output_delay_ms = max(0, min(5000, int(output_delay_ms)))
        self.listen_port = None      # set by listen(): Music Assistant connects to us
        self._listener = None
        self.format = pcm_format(sample_rate)
        self.client_id = client_id
        self.name = name[:64]
        self.listener = listener or Listener()
        self.token = token
        self.product = product
        self.software_version = software_version
        self.mac_address = mac_address
        self.lead_time_ms = lead_time_ms
        self.buffer_capacity = buffer_capacity

        self.clock = TimeFilter()
        self.volume = 100
        self.muted = False
        self.available = True
        self.active_roles = []
        self.server_name = None
        self.controller_commands = []
        self.controller = {}         # latest server/state controller object

        self._ws = None
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._time_reply = None
        self._time_event = threading.Event()
        self._state_sent = False
        self._streaming = False
        self._header = None          # audio header size: 9 (older MA) or 13
        self._noise = None           # noise.Transport once encrypted
        self._send_lock = threading.Lock()
        self._activated = threading.Event()
        self.server_id = None
        self.matched_psk = None      # 'lt', 'pr' or 'sn' for this session
        self.activities = []
        self._pairing_index = 0
        self._pending_chunk = None   # first chunk held until header is known

    # ------------------------------------------------------------ public API
    def run(self):
        """Connect and keep reconnecting until stop(). Blocks."""
        if self.listen_port is not None:
            return self._serve()
        backoff = 1
        while not self._stop.is_set():
            started = time.monotonic()
            reason = 'stopped'
            try:
                self._session()
            except _AuthError as e:
                reason = str(e)
                self.listener.on_auth_failed(reason)
                self._stop.wait(60)          # wrong token: don't hammer
            except Exception as e:           # network errors, server closes, ...
                reason = str(e) or type(e).__name__
            finally:
                self._teardown(reason)
            if self._stop.is_set():
                break
            if time.monotonic() - started > 30:
                backoff = 1
            log.info('sendspin: reconnecting in %ss (%s)', backoff, reason)
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 30)

    # ----------------------------------------- server-initiated connections
    def listen(self, port=8928):
        """Let Music Assistant connect to us (spec 6.1) instead: bind the
        Sendspin endpoint now, so the port can be advertised. Returns it."""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(('0.0.0.0', port))
        except OSError:
            srv.bind(('0.0.0.0', 0))            # 8928 taken: any free port
        srv.listen(4)
        srv.settimeout(1.0)
        self._listener = srv
        self.listen_port = srv.getsockname()[1]
        return self.listen_port

    def _serve(self):
        incoming = queue.Queue()

        def acceptor():
            while not self._stop.is_set():
                try:
                    sock, addr = self._listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                ws = ws_mod.accept(sock)
                if ws is None:
                    continue
                if self._connected.is_set() or not incoming.empty():
                    # One server at a time: a second one is turned away.
                    try:
                        ws.send_text(json.dumps({'type': 'client/goodbye',
                                                 'payload': {'reason': 'another_server'}}))
                    except ws_mod.WebSocketError:
                        pass
                    ws.close()
                    log.info('sendspin: refused a second server connection from %s', addr[0])
                    continue
                log.info('sendspin: Music Assistant connected from %s', addr[0])
                incoming.put(ws)

        threading.Thread(target=acceptor, name='sendspin-accept', daemon=True).start()
        while not self._stop.is_set():
            try:
                ws = incoming.get(timeout=1.0)
            except queue.Empty:
                continue
            reason = 'stopped'
            try:
                self._session(ws)
            except Exception as e:
                reason = str(e) or type(e).__name__
            finally:
                self._teardown(reason)
        self._listener.close()

    def stop(self):
        self._stop.set()
        ws = self._ws
        if ws:
            try:
                self._send({'type': 'client/goodbye', 'payload': {'reason': 'shutdown'}})
            except Exception:
                pass
            ws.close()

    @property
    def connected(self):
        return self._connected.is_set()

    def set_available(self, available):
        """False while Kodi is busy with something MA must not interrupt."""
        if available != self.available:
            self.available = available
            self._send_state()

    def set_volume(self, volume=None, muted=None):
        """Report a local volume/mute change to MA."""
        if volume is not None:
            self.volume = max(0, min(100, int(volume)))
        if muted is not None:
            self.muted = bool(muted)
        self._send_state()

    def set_output_delay(self, delay_ms):
        """Report a local change of the delay after Kodi (TV, receiver)."""
        delay_ms = max(0, min(5000, int(delay_ms)))
        if delay_ms != self.output_delay_ms:
            self.output_delay_ms = delay_ms
            self._send_state()

    def command(self, command, **args):
        """Send a controller command (play, pause, next, ...) for our group."""
        if command not in CONTROLLER_COMMANDS:
            raise ValueError(command)
        if self.controller_commands and command not in self.controller_commands:
            log.info('sendspin: %s not offered by server right now', command)
            return False
        payload = {'command': command}
        payload.update(args)
        return self._send({'type': 'client/command', 'payload': {'controller': payload}})

    def server_now_us(self):
        return self.clock.server_time(ws_mod.now_us())

    # ------------------------------------------------------------- internals
    def _send(self, message):
        ws = self._ws
        if not ws:
            return False
        try:
            with self._send_lock:      # Noise nonces must go out in order
                if self._noise is not None:
                    for m in self._noise.seal_json(message):
                        ws.send_binary(m)
                else:
                    ws.send_text(json.dumps(message, separators=(',', ':')))
            return True
        except ws_mod.WebSocketClosed:
            return False

    def _hello(self):
        msg = self._hello_message()
        return msg

    def _hello_message(self):
        device = {'product_name': self.product[:64], 'manufacturer': 'Kodi'}
        if self.software_version:
            device['software_version'] = str(self.software_version)[:64]
        if self.mac_address:
            device['mac_address'] = self.mac_address.lower()
        msg = {'type': 'client/hello', 'payload': {
            'client_id': self.client_id,
            'name': self.name,
            'version': 1,
            'device_info': device,
            'supported_roles': ['player@v1', 'controller@v1', 'metadata@v1'],
            'player@v1_support': {
                'supported_formats': [self.format],
                'buffer_capacity': self.buffer_capacity,
                # Older MA (aiosendspin < 10) reads commands here, newer
                # ones from client/state; both ignore the other place.
                'supported_commands': ['volume', 'mute'],
            },
        }}
        if self.identity is not None:
            hello = msg['payload']
            del hello['client_id'], hello['version']
            hello['player@v1_support'].pop('supported_commands')
            # Pairing: the pairing token Kodi shows (11.5). Unpaired access
            # on: Music Assistant can also simply approve this speaker.
            hello['supported_pair_methods'] = {'pairing_psk': {'locations': ['device']}}
            hello['unpaired_access'] = {'enabled': True}
        return msg

    def _player_state(self):
        lead = self.lead_time_ms
        return {
            'volume': self.volume,
            'muted': self.muted,
            # Delay after Kodi's audio output (TV, receiver): MA sends our
            # audio that much earlier (spec "Output delay").
            'output_delay_ms': self.output_delay_ms,
            # Kodi must have `lead` ms of audio in hand before it plays, so
            # ask MA to start streams (and keep live streams) that far ahead.
            'required_lead_time_ms': lead + 500,
            'min_buffer_ms': min(5000, lead + 500),
            'supported_commands': list(PLAYER_COMMANDS),
        }

    def _send_state(self):
        if not self._activated.is_set():
            return False  # spec 8: nothing before the first server/activate
        if not self._state_sent and not self.clock.ready:
            return False  # spec: first state only after clock sync
        msg = {'type': 'client/state', 'payload': {'available': self.available}}
        if 'player@v1' in self.active_roles:
            msg['payload']['player'] = self._player_state()
        ok = self._send(msg)
        self._state_sent = self._state_sent or ok
        return ok

    def _session(self, ws=None):
        accepted = ws is not None
        ws = ws or ws_mod.connect(self.url, timeout=15)
        self._ws = ws
        ws.settimeout(15)
        if self.token and not accepted:
            ws.send_text(json.dumps({'type': 'auth', 'token': self.token,
                                     'client_id': self.client_id}))
            try:
                op, data, _ = ws.recv()
            except ws_mod.WebSocketClosed as e:
                raise _AuthError(f'server closed during login: {e}')
            reply = _loads(data) if op == ws_mod.OP_TEXT else {}
            if reply.get('type') != 'auth_ok':
                raise _AuthError(f"login refused: {reply.get('error') or reply.get('type') or data!r}")
        if self.identity is not None:
            self._encrypted_start(ws)
        else:
            ws.send_text(json.dumps(self._hello()))
            op, data, _ = ws.recv()
            hello = _loads(data) if op == ws_mod.OP_TEXT else {}
            if hello.get('type') != 'server/hello':
                raise ws_mod.WebSocketError(f'expected server/hello, got {str(data)[:120]}')
            p = hello.get('payload') or {}
            self.server_name = p.get('name')
            self.active_roles = p.get('active_roles') or []
            self._activated.set()
            self._session_up()

        ws.settimeout(None)   # MA pings us; reading blocks until data
        while not self._stop.is_set():
            op, data, arrived = ws.recv()
            if self._noise is not None:
                if op != ws_mod.OP_BINARY:
                    raise noise_mod.NoiseError('cleartext message in transport mode')
                pt = self._noise.open(data)
                if pt is None:
                    continue                       # fragment of a larger message
                if pt[0] == 0:
                    msg = _loads(pt[1:].decode('utf-8', 'replace'))
                    if not msg:
                        raise noise_mod.NoiseError('bad JSON message')
                    self._on_json(msg, arrived)
                else:
                    self._on_binary(pt)
            elif op == ws_mod.OP_BINARY:
                self._on_binary(data)
            else:
                self._on_json(_loads(data), arrived)

    def _session_up(self):
        """The session can carry playback: roles are known (legacy hello, or
        the first server/activate of an encrypted session)."""
        log.info('sendspin: connected to %s, roles %s', self.server_name, self.active_roles)
        if 'player@v1' not in self.active_roles:
            log.warning('sendspin: server did not activate the player role')
        if self._connected.is_set():
            self.listener.on_connected(self.server_name)   # roles changed
            return
        self._connected.set()
        self.listener.on_connected(self.server_name)
        threading.Thread(target=self._time_loop, name='sendspin-time', daemon=True).start()

    # ------------------------------------------------- encrypted handshake
    def _encrypted_start(self, ws):
        """client/init, server/init, the two Noise messages, server/hello and
        client/hello (spec 8). Roles come later, with server/activate."""
        ident = self.identity
        init_text = json.dumps({'type': 'client/init', 'payload': {
            'client_id': ident.client_id, 'version': 1, 'suite': noise_mod.SUITE}})
        ws.send_text(init_text)
        op, server_init_text, _ = ws.recv()
        if op != ws_mod.OP_TEXT:
            raise noise_mod.NoiseError('expected server/init')
        init = _loads(server_init_text)
        if init.get('type') == 'server/error':
            raise _AuthError('server refused the connection: %s'
                             % (init.get('payload') or {}).get('reason'))
        p = init.get('payload') or {}
        if init.get('type') != 'server/init' or p.get('version') != 1:
            raise noise_mod.NoiseError('bad server/init')
        self.server_id = p.get('server_id') or ''
        try:
            server_key = noise_mod.b64url_decode(self.server_id)
        except ValueError:
            server_key = b''
        if len(server_key) != 32:
            raise noise_mod.NoiseError('bad server_id')
        prologue = init_text.encode('utf-8') + server_init_text.encode('utf-8')
        op, data, _ = ws.recv()
        hs = _loads(data) if op == ws_mod.OP_TEXT else {}
        if hs.get('type') != 'noise/handshake':
            raise noise_mod.NoiseError('expected noise/handshake')
        self._noise = self._respond(prologue, (hs.get('payload') or {}).get('data', ''),
                                    lambda msg2: ws.send_text(json.dumps({
                                        'type': 'noise/handshake', 'payload': {'data': noise_mod.b64url(msg2)}})),
                                    rehandshake=False)
        # server/hello arrives encrypted; client/hello answers it.
        while True:
            op, data, arrived = ws.recv()
            if op != ws_mod.OP_BINARY:
                raise noise_mod.NoiseError('cleartext message in transport mode')
            pt = self._noise.open(data)
            if pt is not None and pt[0] == 0:
                break
        hello = _loads(pt[1:].decode('utf-8', 'replace'))
        if hello.get('type') != 'server/hello':
            raise noise_mod.NoiseError('expected server/hello')
        self.server_name = (hello.get('payload') or {}).get('name')
        self._send(self._hello())
        log.info('sendspin: encrypted session with %s (%s key)', self.server_name,
                 {'lt': 'paired', 'pr': 'pairing', 'sn': 'unpaired'}[self.matched_psk])

    def _respond(self, prologue, msg1_b64, send_msg2, rehandshake):
        """Answer Noise message 1 with message 2; returns the Transport."""
        ident = self.identity
        try:
            msg1 = noise_mod.b64url_decode(msg1_b64)
        except ValueError:
            raise noise_mod.NoiseError('bad noise/handshake data')
        resp = noise_mod.Responder(ident.private, noise_mod.b64url_decode(self.server_id), prologue)
        payload = _loads(resp.read_message_1(msg1).decode('utf-8', 'replace'))
        want, category = payload.get('psk_id'), payload.get('psk_category')
        if category not in ('lt', 'pr', 'sn') or not isinstance(want, str):
            raise noise_mod.NoiseError('bad Noise message 1 payload')
        psk = None
        if category == 'sn' and want == noise_mod.psk_id(noise_mod.SENTINEL_PSK):
            psk = noise_mod.SENTINEL_PSK
        elif category == 'pr' and want == noise_mod.psk_id(ident.pairing_psk):
            psk = ident.pairing_psk
        elif category == 'lt':
            for sid, rec in ident.records.items():
                if noise_mod.psk_id(rec['psk']) == want:
                    if sid != self.server_id:
                        raise noise_mod.NoiseError('pairing record of another server')
                    psk = rec['psk']
                    ident.touch(sid)
                    break
        if psk is None:
            if rehandshake:
                raise noise_mod.NoiseError('unknown PSK in re-handshake')
            log.info('sendspin: the server named a pairing this speaker does not have; '
                     'continuing unpaired (pair again in Music Assistant)')
            psk, category = noise_mod.SENTINEL_PSK, 'sn'
        msg2, transport = resp.write_message_2(psk)
        send_msg2(msg2)
        self.matched_psk = category
        self._pairing_index = 0
        return transport

    def _rehandshake(self, payload):
        """Server re-keys inside the session (spec 7.8), e.g. after pairing:
        message 2 goes out under the old keys, then the new keys apply."""
        old = self._noise
        new = self._respond(old.h, payload.get('data', ''),
                            lambda msg2: self._send({'type': 'noise/handshake',
                                                     'payload': {'data': noise_mod.b64url(msg2)}}),
                            rehandshake=True)
        with self._send_lock:
            self._noise = new
        log.info('sendspin: session re-keyed (%s)',
                 {'lt': 'paired', 'pr': 'pairing', 'sn': 'unpaired'}[self.matched_psk])

    def _on_activate(self, p):
        """server/activate (encrypted sessions): roles, playback, pairing."""
        acts = p.get('activities') or []
        roles = p.get('active_roles')
        if not isinstance(acts, list):
            raise noise_mod.NoiseError('bad server/activate')
        allowed = [[], ['playback']] if self.matched_psk == 'lt' else \
            [[], ['pairing'], ['playback'], ['playback', 'pairing'], ['pairing', 'playback']]
        if sorted(acts) not in [sorted(a) for a in allowed]:
            self._send({'type': 'client/goodbye', 'payload': {'reason': 'unauthorized'}})
            raise _AuthError('server declared activities this session does not allow')
        self.activities = acts
        if 'pairing' in acts:
            self._pairing_index += 1
            method = (p.get('pairing') or {}).get('method')
            if method != 'pairing_psk' or self.matched_psk != 'pr':
                self._send({'type': 'pair/abort', 'payload': {'reason': 'method_not_supported'}})
            else:
                import os as _os
                self._new_lt_psk = _os.urandom(32)
                self._send({'type': 'client/pair-init', 'payload': {'pairing_index': self._pairing_index}})
                self._send({'type': 'client/pair-finalize', 'payload': {
                    'long_term_psk': noise_mod.b64url(self._new_lt_psk)}})
                log.info('sendspin: pairing with %s', self.server_name)
        if roles is not None or not self._activated.is_set():
            self.active_roles = roles or []
        first = not self._activated.is_set()
        self._activated.set()
        if first and not self.active_roles:
            log.info('sendspin: connected to %s; approve or pair this speaker there '
                     '(no roles yet)', self.server_name)
        if first or self.active_roles:
            self._session_up()
        self._send_state()

    def _teardown(self, reason):
        was_connected = self._connected.is_set()
        self._connected.clear()
        self._time_event.set()
        if self._ws:
            self._ws.close()
            self._ws = None
        if self._streaming:
            self._streaming = False
            self.listener.on_stream_end()
        self._state_sent = False
        self._noise = None
        self._activated.clear()
        self.matched_psk = None
        self.activities = []
        self.clock.reset()
        if was_connected:
            self.listener.on_disconnected(reason)

    # --------------------------------------------------------- clock sync
    def _time_loop(self):
        """Bursts of >= 8 client/time exchanges, one at a time (spec)."""
        while self._connected.is_set() and not self._stop.is_set():
            best = None
            valid = True
            for _ in range(8):
                self._time_event.clear()
                self._time_reply = None
                t1 = ws_mod.now_us()
                if not self._send({'type': 'client/time', 'payload': {'client_transmitted': t1}}):
                    return
                if not self._time_event.wait(1.0) or self._time_reply is None:
                    valid = False
                    break
                p, t4 = self._time_reply
                if p.get('client_transmitted') != t1:
                    valid = False
                    break
                m = measurement_from(t1, p['server_received'], p['server_transmitted'], t4)
                if m[1] > 0 and (best is None or m[1] < best[1]):
                    best = m
            if valid and best:
                self.clock.update(*best)
                if not self._state_sent:
                    self._send_state()
            # Quick bursts until the filter settles, then every 5 s (spec: <= 10 s)
            if not self._stop.wait(0.5 if self.clock.count < 10 else 5):
                continue
            return

    # ------------------------------------------------------------ messages
    def _on_json(self, msg, arrived):
        kind = msg.get('type')
        p = msg.get('payload') or {}
        if kind == 'server/time':
            self._time_reply = (p, arrived)
            self._time_event.set()
        elif kind == 'stream/start':
            if 'player' in p:
                fmt = p['player']
                if not self._streaming:
                    self._header = None
                    self._pending_chunk = None
                self._streaming = True
                self.listener.on_stream_start(fmt)
        elif kind == 'stream/clear':
            roles = p.get('roles')
            if roles is None or 'player' in roles:
                self._pending_chunk = None
                self.listener.on_stream_clear(p.get('from_timestamp'))
        elif kind == 'stream/end':
            roles = p.get('roles')
            if roles is None or 'player' in roles:
                self._streaming = False
                self._pending_chunk = None
                self.listener.on_stream_end()
        elif kind == 'server/state':
            if p.get('metadata') is not None:
                self.listener.on_metadata(p['metadata'])
            if p.get('controller') is not None:
                self.controller = p['controller']
                self.controller_commands = p['controller'].get('supported_commands') or []
                self.listener.on_controller_state(p['controller'])
        elif kind == 'group/update':
            self.listener.on_group(p)
        elif kind == 'server/command':
            cmd = p.get('player') or {}
            if cmd.get('command') == 'volume' and 'volume' in cmd:
                self.volume = max(0, min(100, int(cmd['volume'])))
            elif cmd.get('command') == 'mute' and 'mute' in cmd:
                self.muted = bool(cmd['mute'])
            elif cmd.get('command') == 'set_output_delay' and 'output_delay_ms' in cmd:
                self.output_delay_ms = max(0, min(5000, int(cmd['output_delay_ms'])))
                self.listener.on_output_delay(self.output_delay_ms)
                self._send_state()
                return
            else:
                return
            self.listener.on_volume(self.volume, self.muted)
            self._send_state()   # spec: report state changed by a command
        elif kind == 'server/activate':
            if self.identity is not None:
                self._on_activate(p)
                return
            roles = p.get('active_roles')
            if roles is not None:
                self.active_roles = roles
                self._send_state()
        elif kind == 'noise/handshake' and self._noise is not None:
            self._rehandshake(p)
        elif kind == 'server/pair-finalize' and getattr(self, '_new_lt_psk', None):
            # Server persisted the pairing: so do we (spec 11.5).
            self.identity.add_record(self.server_id, self._new_lt_psk)
            self._new_lt_psk = None
            log.info('sendspin: paired with %s', self.server_name)
        elif kind == 'server/unpair':
            if self.matched_psk == 'lt':
                self.identity.remove_record(self.server_id)
                self._send({'type': 'client/goodbye', 'payload': {'reason': 'unpaired'}})
                raise _AuthError('the server removed its pairing')
        elif kind == 'pair/abort':
            self._new_lt_psk = None
            log.info('sendspin: pairing aborted (%s)', p.get('reason'))

    def _on_binary(self, data):
        if not data or data[0] != AUDIO_TYPE or len(data) < 9 or not self._streaming:
            return
        ts = struct.unpack_from('>q', data, 1)[0]
        if self._header:
            self._deliver(ts, data)
            return
        # Header size unknown yet: newer MA adds a 4-byte send_ahead after
        # the timestamp. Consecutive chunks are contiguous in time, so the
        # header size that makes chunk 1 end where chunk 2 starts is right.
        if self._pending_chunk is None:
            self._pending_chunk = (ts, data)
            return
        ts0, data0 = self._pending_chunk
        gap = ts - ts0
        bps = self.format['sample_rate'] * 4
        best = min((13, 9), key=lambda h: abs((len(data0) - h) * 1_000_000 / bps - gap))
        self._header = best
        log.info('sendspin: audio header is %d bytes', best)
        self._pending_chunk = None
        self._deliver(ts0, data0)
        self._deliver(ts, data)

    def _deliver(self, ts, data):
        pcm = data[self._header:]
        if len(pcm) % 4:
            pcm = pcm[:len(pcm) - len(pcm) % 4]
        self.listener.on_audio(ts, pcm)


class _AuthError(Exception):
    pass


def _loads(text):
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        return {}
