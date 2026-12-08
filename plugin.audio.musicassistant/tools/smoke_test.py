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
