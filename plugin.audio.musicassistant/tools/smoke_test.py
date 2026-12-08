"""Smoke test for plugin.audio.musicassistant.

Offline checks always run (player detection, image sizes, and the built-in
speaker's WebSocket, clock filter, audio buffer and Prev/Next handling). Live checks run
against a real Music Assistant server when these are set in the environment:

    MA_URL=https://music.example.com MA_USERNAME=... MA_PASSWORD=... \
        python3 tools/smoke_test.py

Live checks are read-only: login, library, search, players, queues and
artwork. Nothing is played and no player is touched. Credentials are only
read from the environment; never put them in this file.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'resources', 'lib'))

import local_player as L  # noqa: E402
import ma_client as M  # noqa: E402

failures = []


def check(label, ok, detail=''):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{'  ' + detail if detail else ''}")
    if not ok:
        failures.append(label)


# ---------------------------------------------------------------- offline
def kodi_player(pid, name, ip='', mac='', protos=(), available=True, **extra):
    p = {'player_id': pid, 'display_name': name, 'name': name,
         'available': available, 'enabled': True,
         'device_info': {'ip_address': ip, 'mac_address': mac},
         'output_protocols': [{'output_protocol_id': x} for x in protos]}
    p.update(extra)
    return p


players = [
    kodi_player('up74867a5d32ef', 'Kodi (LibreELEC)', '192.168.1.90',
                '74:86:7A:5D:32:EF', ['ap74867a5d32ef', 'spb_74867a5d32ef']),
    kodi_player('upfcf8ae38d943', 'Kodi (LibreELEC)', available=False),
    kodi_player('upkodi1', 'Living Room', protos=['kodi-0123456789ab']),
    kodi_player('heos1', 'Family Room', '192.168.1.50'),
    kodi_player('grouped', 'Den', '192.168.1.77', synced_to='heos1'),
]


def pick(**kw):
    return (L.find_local_player(players, **kw) or {}).get('player_id')


check('detect by IP', pick(ips=['192.168.1.90']) == 'up74867a5d32ef')
check('detect by MAC (any format)', pick(macs=['74-86-7a-5d-32-ef']) == 'up74867a5d32ef')
check('detect by Kodi-Sendspin client id',
      pick(sendspin_ids=['kodi-0123456789ab']) == 'upkodi1')
check('Sendspin id beats IP', pick(sendspin_ids=['kodi-0123456789ab'],
                                   ips=['192.168.1.90']) == 'upkodi1')
check('name match prefers the available twin',
      pick(names=['kodi (libreelec)']) == 'up74867a5d32ef')
check('unknown box -> no player', pick(ips=['10.0.0.9'], macs=['Busy'],
                                       names=['Bedroom']) is None)
check('skips players grouped under another', pick(ips=['192.168.1.77']) is None)
check('Busy / zero MAC ignored', L.norm_mac('Busy') == '' and
      L.norm_mac('00:00:00:00:00:00') == '')
check('image sizes snap to proxy sizes',
      [M.proxy_size(s) for s in (0, 50, 200, 256, 500, 4000)] == [0, 80, 256, 256, 512, 1024])

c = M.MusicAssistantClient('https://ma.example')
check('image uses proxy_id, no token',
      c.get_media_item_image_url({'metadata': {'images': [
          {'type': 'thumb', 'path': '/library/x', 'provider': 'plex--a',
           'remotely_accessible': False, 'proxy_id': 'abc'}]}})
      == 'https://ma.example/imageproxy/abc?size=512')
check('image prefers requested type',
      c.get_media_item_image_url({'metadata': {'images': [
          {'type': 'thumb', 'proxy_id': 't'}, {'type': 'fanart', 'proxy_id': 'f'}]}},
          M.ImageType.FANART) == 'https://ma.example/imageproxy/f?size=512')
check('non-proxied provider path is skipped (no broken URL)',
      c.get_media_item_image_url({'item_id': '1', 'media_type': 'track',
                                  'metadata': {'images': [{'path': '/library/x',
                                                           'remotely_accessible': False}]}})
      is None)

# --------------------------------------------------- built-in speaker (offline)
import io  # noqa: E402
import random  # noqa: E402
import socket  # noqa: E402
import urllib.request  # noqa: E402
import wave  # noqa: E402

from sendspin import stream as ST  # noqa: E402
from sendspin.client import sendspin_url  # noqa: E402
from sendspin.timefilter import TimeFilter  # noqa: E402
from sendspin.websocket import OP_BINARY, OP_TEXT, WebSocket  # noqa: E402

check('sendspin URL from server URL',
      [sendspin_url(u) for u in ('https://ma.example/', 'http://ma:8095', 'ma.local:8095')]
      == ['wss://ma.example/sendspin', 'ws://ma:8095/sendspin', 'ws://ma.local:8095/sendspin'])

a, b = socket.socketpair()
wa, wb = WebSocket(a), WebSocket(b)
payloads = [b'', b'hello', os.urandom(200), os.urandom(70000)]
for p in payloads:
    wa.send_binary(p)
wa.send_text('{"type":"client/time"}')
got = [wb.recv()[:2] for _ in range(len(payloads) + 1)]
check('websocket frames round-trip (masking, 16/64-bit lengths)',
      got == [(OP_BINARY, p) for p in payloads] + [(OP_TEXT, '{"type":"client/time"}')])
a.close(), b.close()

rnd = random.Random(1)
tf, true_offset, drift = TimeFilter(), 5_000_000, 50e-6
for i in range(1, 41):
    t = i * 2_000_000
    tf.update(true_offset + drift * t + rnd.gauss(0, 2000), 5000, t)
err = abs(tf.server_time(100_000_000) - (100_000_000 + true_offset + drift * 100_000_000))
check('clock filter tracks offset + drift', tf.ready and err < 2000, f'error {err:.0f} us')

store = ST.ChunkStore()
one = bytes(range(4)) * (ST.RATE // 100)            # 10 ms of audio
store.add(1_000_000, one)
pcm, filled = store.read(995_000, 960)             # 5 ms early, 20 ms long
check('chunk store pads gaps with silence', len(pcm) == 960 * ST.FRAME and filled == 480
      and pcm[:240 * ST.FRAME] == bytes(240 * ST.FRAME) and pcm[240 * ST.FRAME:][:4] == one[:4])

w = wave.open(io.BytesIO(ST.wav_header(8) + bytes(8)))
check('WAV header is 48 kHz 16-bit stereo',
      (w.getframerate(), w.getsampwidth(), w.getnchannels(), w.getnframes()) == (48000, 2, 2, 2))


class _Clock:
    ready = False


pipe = ST.AudioPipeline(_Clock())
skips = []
pipe.on_skip = skips.append
http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(u, method='GET'):
    return http.open(urllib.request.Request(u, method=method), timeout=3).read()


pipe.start_session()
nxt = pipe.skip_url('next')
_get(nxt, 'HEAD')
_get(nxt)
_get(nxt)
check('Kodi Next sends one skip (HEAD probes ignored)', skips == ['next'], str(skips))
old = pipe.skip_url('previous')
pipe.end_session()
_get(old)
check('stream end (Kodi auto-advance) sends no skip', skips == ['next'], str(skips))
check('skip item is a short silent WAV',
      wave.open(io.BytesIO(_get(pipe.skip_url('next')))).getnframes() > 0)
pipe.start_session(1_500_000)
check('new session starts with learned Kodi delay', pipe.session_delta_us == 1_500_000)
pipe.close()

# 44.1 kHz output (setting): the WAV, the client's format and the timing
pipe44 = ST.AudioPipeline(_Clock(), rate=44100)
pipe44.start_session()
w = wave.open(io.BytesIO(_get(pipe44.skip_url('next'))))
check('44.1 kHz speaker serves 44.1 kHz WAV', w.getframerate() == 44100 and
      abs(w.getnframes() - 2 * 44100) < 2, f'{w.getframerate()} Hz, {w.getnframes()} frames')
check('44.1 kHz timing (1 s = 44100 frames)', ST.us_to_frames(1_000_000, 44100) == 44100
      and ST.frames_to_us(44100, 44100) == 1_000_000)
pipe44.close()
from sendspin.client import SendspinClient  # noqa: E402
fmts = SendspinClient('ws://x/sendspin', 'id', 'n', sample_rate=44100)._hello()['payload'][
    'player@v1_support']['supported_formats']
check('client offers exactly one format (44.1 kHz when chosen)',
      fmts == [{'codec': 'pcm', 'channels': 2, 'sample_rate': 44100, 'bit_depth': 16}], str(fmts))

# Finding Music Assistant on the network (mDNS): a fake responder answers
# the query the way MA's zeroconf does (_mass._tcp, server info in TXT).
import socket  # noqa: E402
import struct  # noqa: E402
import threading  # noqa: E402
import mdns  # noqa: E402


def _dns_name(name):
    return b''.join(bytes([len(p)]) + p.encode() for p in name.split('.')) + b'\0'


def _rr(name, rtype, rdata):
    return name + struct.pack('>HHIH', rtype, 0x8001, 120, len(rdata)) + rdata


def _ma_answer(qid, base_url='http://192.168.1.28:8095'):
    inst = _dns_name('abc123._mass._tcp.local')
    host = _dns_name('musicassistant-abc123.local')
    txt = b''.join(bytes([len(e)]) + e for e in (
        b'server_id=abc123', b'server_version=2.10.4', b'base_url=' + base_url.encode()))
    # The PTR answer points back at the instance name in the record before
    # it (name compression), as real responders do.
    body = (_rr(inst, mdns.T_TXT, txt) + _rr(_dns_name('_mass._tcp.local'), mdns.T_PTR,
            b'\xc0\x0c') + _rr(inst, mdns.T_SRV, struct.pack('>HHH', 0, 0, 8095) + host) +
            _rr(host, mdns.T_A, socket.inet_aton('192.168.1.28')))
    return struct.pack('>HHHHHH', qid, 0x8400, 0, 4, 0, 0) + body


fake = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
fake.bind(('127.0.0.1', 0))
asked = []


def _respond():
    data, addr = fake.recvfrom(2048)
    asked.append(data)
    fake.sendto(_ma_answer(struct.unpack_from('>H', data)[0]), addr)


threading.Thread(target=_respond, daemon=True).start()
found = mdns.discover(timeout=1.0, target=fake.getsockname())
fake.close()
check('mDNS query asks for _mass._tcp PTR', asked and b'\x05_mass\x04_tcp\x05local\x00\x00\x0c' in asked[0])
check('mDNS finds Music Assistant (base_url from TXT)',
      [(f['url'], f['server_id'], f['version']) for f in found] ==
      [('http://192.168.1.28:8095', 'abc123', '2.10.4')], str(found))
rec = mdns.parse_response(_ma_answer(1, base_url=''))
check('mDNS without base_url uses SRV port + A address',
      [f['url'] for f in mdns.servers_from(rec)] == ['http://192.168.1.28:8095'])
rec = [r for r in mdns.parse_response(_ma_answer(1, base_url='')) if r[1] != mdns.T_A]
check('mDNS never uses a loopback sender address',
      mdns.servers_from(rec, sender='127.0.0.1') == [])
check('mDNS: nothing found is an empty list', mdns.discover(timeout=0.3, target=('127.0.0.1', 9)) == [])

# Music Assistant connects to Kodi (spec 6.1): advertised as _sendspin._tcp,
# Sendspin endpoint served here. A fake server plays Music Assistant's part.
adv = mdns.Advertiser('_sendspin._tcp.local', 'Kodi MA test', 8928,
                      {'path': '/sendspin', 'name': 'Kodi MA test'}, host='kodi-test', ip='192.168.1.90')
reply, _ = adv.answer(mdns.build_query('_sendspin._tcp.local'))
rec = mdns.parse_response(reply)
srv = [v for n, t, v in rec if t == mdns.T_SRV]
txt = [v for n, t, v in rec if t == mdns.T_TXT]
check('advertiser answers _sendspin._tcp with port, path and address',
      srv == [('kodi-test.local', 8928)] and txt == [{'path': '/sendspin', 'name': 'Kodi MA test'}]
      and ('kodi-test.local', mdns.T_A, '192.168.1.90') in rec, str(rec))
check('advertiser ignores other services', adv.answer(mdns.build_query('_airplay._tcp.local'))[0] is None)

import json as _json  # noqa: E402
import time  # noqa: E402
from sendspin import websocket as WS  # noqa: E402


from sendspin.client import Listener as _Base  # noqa: E402


class _Rec(_Base):
    def __init__(self):
        self.delays, self.connected = [], threading.Event()

    def on_connected(self, name):
        self.connected.set()

    def on_output_delay(self, ms):
        self.delays.append(ms)


rec_l = _Rec()
cl_in = SendspinClient('ws://unused/sendspin', 'kodi-test-id', 'Kodi MA test', rec_l, output_delay_ms=120)
port = cl_in.listen(0)
threading.Thread(target=cl_in.run, daemon=True).start()
srv_ws = WS.connect(f'ws://127.0.0.1:{port}/sendspin', timeout=5)
srv_ws.settimeout(5)
hello = _json.loads(srv_ws.recv()[1])
check('MA connects to Kodi: client/hello first', hello.get('type') == 'client/hello'
      and hello['payload']['client_id'] == 'kodi-test-id')
srv_ws.send_text(_json.dumps({'type': 'server/hello', 'payload': {'name': 'MA', 'active_roles': [
    'player@v1', 'controller@v1', 'metadata@v1']}}))
check('MA connects to Kodi: session up', rec_l.connected.wait(3))
cl_in.clock.count = 99   # let state go out without a real clock sync
cl_in._send_state()
msgs = []
deadline = time.time() + 3
while time.time() < deadline:
    m = _json.loads(srv_ws.recv()[1])
    msgs.append(m)
    if m.get('type') == 'client/state':
        break
st = [m for m in msgs if m.get('type') == 'client/state'][-1:]
check('state reports output delay and set_output_delay', st and st[0]['payload']['player']['output_delay_ms'] == 120
      and 'set_output_delay' in st[0]['payload']['player']['supported_commands'], str(st)[:200])
srv_ws.send_text(_json.dumps({'type': 'server/command', 'payload': {'player': {
    'command': 'set_output_delay', 'output_delay_ms': 250}}}))
got = None
deadline = time.time() + 3
while time.time() < deadline and got is None:
    m = _json.loads(srv_ws.recv()[1])
    if m.get('type') == 'client/state':
        got = m['payload']['player']['output_delay_ms']
check('MA sets the output delay (kept, reported back)', rec_l.delays == [250] and got == 250,
      f'{rec_l.delays} {got}')
second = WS.connect(f'ws://127.0.0.1:{port}/sendspin', timeout=5)
second.settimeout(5)
bye = _json.loads(second.recv()[1])
check('a second server is turned away', bye.get('type') == 'client/goodbye'
      and bye['payload']['reason'] == 'another_server')
try:
    WS.connect(f'ws://127.0.0.1:{port}/sendspin', timeout=5, headers={'Origin': 'http://evil.example'})
    check('upgrade with an Origin header is refused', False)
except WS.WebSocketError:
    check('upgrade with an Origin header is refused', True)
cl_in.stop()
srv_ws.close()

# ------------------------------------------------------------------- live
url, user, pw = (os.environ.get(k) for k in ('MA_URL', 'MA_USERNAME', 'MA_PASSWORD'))
if not (url and user and pw):
    print('\n(live checks skipped: set MA_URL, MA_USERNAME, MA_PASSWORD)')
else:
    import requests
    print(f'\nLive checks against {url}')
    info, token = M.login_with_token(url, user, pw)
    check('login', bool(token), f"user={info.get('username')}")
    client = M.MusicAssistantClient(url, token)
    check('test_connection', client.test_connection() is True)
    ver = client.server_info.get('server_version', '?')
    check('server info', ver != '?', f'MA {ver}')
    mu = client.music
    for label, fn in [('artists', mu.get_library_artists), ('albums', mu.get_library_albums),
                      ('tracks', mu.get_library_tracks), ('playlists', mu.get_library_playlists)]:
        items = fn(limit=10)
        check(f'library {label}', isinstance(items, list) and items, f'{len(items)} items')
        count = mu.get_library_count(label[:-1])
        check(f'count {label} (pagination)', isinstance(count, int), str(count))
        art = [client.get_media_item_image_url(i) for i in items]
        art = [a for a in art if a]
        loaded = sum(1 for a in art if requests.get(a, timeout=20).headers
                     .get('Content-Type', '').startswith('image'))
        check(f'artwork {label} loads without auth', art and loaded >= len(art) - 1,
              f'{loaded}/{len(art)}')
        check(f'artwork {label} has no token', not any('token=' in a for a in art))
    albums = mu.get_library_albums(limit=1)
    check('album tracks', bool(mu.get_album_tracks(albums[0]['item_id'], albums[0]['provider'])))
    res = mu.search('love')
    check('search', isinstance(res, dict) and any(res.get(k) for k in res))
    plist = client.players.players
    check('players list', bool(plist), f'{len(plist)} players')
    check('player names present', all(p.get('name') or p.get('display_name') for p in plist))
    check('player queues', isinstance(client.player_queues.player_queues, list))
    local = L.find_local_player(plist, ips=['0.0.0.1'])
    check('detection runs on live player data', local is None)

print(f"\n{'ALL PASS' if not failures else f'{len(failures)} FAILED: ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
