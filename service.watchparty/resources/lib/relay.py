"""
Watch Party relay server (host side).

A small threaded HTTP server that keeps the shared playback state for one
party ("room") in memory. Every member — including the hosting Kodi, which
connects to itself over localhost — talks to it with short JSON POSTs:

    POST /join     {room, name}                    -> {ok, member_id, state, server_time}
    POST /leave    {room, member_id}               -> {ok}
    POST /command  {room, member_id, cmd, ...}     -> {ok, state, server_time}
    POST /poll     {room, member_id, position,
                    paused, file}                  -> {ok, state, server_time}
    GET  /ping                                     -> {ok, app, server_time}

The playback state anchors a position to a server timestamp (set_at), so
any member can compute the expected "now" position as
position + (server_now - set_at) * speed while playing. All requests carry
the room code, which doubles as the access token.

Pure standard library — no Kodi imports — so it is unit-testable outside
Kodi. This file lives in WatchParty (watchparty-relay/); the Kodi addon runs
a copy (tools/vendor-kodi.sh) for the relay it hosts inside Kodi.
"""
import collections
import gzip
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

START_TIME = time.time()
_HERE = os.path.dirname(os.path.abspath(__file__))
_UP = os.path.dirname(_HERE)
# The relay's own copy is WatchParty's watchparty-relay/relay.py; the Kodi
# addon (service.watchparty) runs the same file as resources/lib/relay.py,
# copied there by WatchParty's tools/vendor-kodi.sh. Paths below cover both,
# and the Docker image (/app/relay.py).
ICON_PATHS = (
    os.path.join(_UP, 'icon.png'),                                    # the Kodi addon's icon
    os.path.join(_UP, 'watchparty-browser', 'extension', 'icons', 'icon128.png'),   # WatchParty
    os.path.join(_HERE, 'remote', 'icons', 'icon128.png'),            # the Docker image
)


# The remote (/remote): a web page that runs the room — search, start a
# title for everyone, play / pause / seek / stop — without playing anything
# itself. Its files are remote.html / .js / .css and the browser extension's
# screens (REMOTE_SHARED), looked up in REMOTE_DIRS: (folder, shared files
# only). In WatchParty they're the extension's own files; the Docker image
# and the Kodi addon have them all in one remote/ folder.
REMOTE_SHARED = ('links.js', 'justwatch.js', 'hbomax.js', 'relay.js', 'ui.js', 'screens.js',
                 'room.css', 'icons/icon32.png', 'icons/icon128.png')
REMOTE_DIRS = (
    (os.path.join(_HERE, 'remote'), False),                           # WatchParty, Docker
    (os.path.join(_UP, 'remote'), False),                             # the Kodi addon: resources/remote
    (os.path.join(_UP, 'watchparty-browser', 'extension'), True),     # WatchParty: the extension's files
)
REMOTE_FILE_RE = re.compile(r'^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9]+)?(?:/[A-Za-z0-9_-]+\.[A-Za-z0-9]+)?$')
REMOTE_TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
                '.css': 'text/css; charset=utf-8', '.ttf': 'font/ttf', '.png': 'image/png'}
# What the remote may fetch through the relay, for members only: a web page
# can't call these itself (JustWatch's API and HBO Max's pages don't allow
# other sites' pages). JustWatch: search and title pages; HBO Max: the public
# pages its "(with ASL)" check reads (see the extension's hbomax.js).
REMOTE_FETCH = (
    ('POST', re.compile(r'^https://apis\.justwatch\.com/graphql$')),
    ('GET', re.compile(r'^https://www\.hbomax\.com/[A-Za-z0-9/_.-]*$')),
)
REMOTE_FETCH_HEADERS = {
    # JustWatch rejects default library user agents (WatchParty's tools/justwatch/jw.py)
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0',
    'Origin': 'https://www.justwatch.com',
    'Referer': 'https://www.justwatch.com/',
}
MAX_REMOTE_FETCH = 4 * 1024 * 1024

MEMBER_TIMEOUT = 15.0    # seconds without a poll before a member is pruned
MAX_BODY = 64 * 1024
MAX_ART = 1024 * 1024    # uploaded cover art, per room

# Bumped whenever the protocol gains features. 1 = original release,
# 2 = buffer hold, control lock, library-id item fields,
# 3 = music identity (artist/album) and shared playlists.
PROTOCOL_VERSION = 3


def mask_code(code):
    """Obscure a room code — codes are the access tokens. Nothing of it is
    shown: its first and last characters were, which left a 4-character
    code (Kodi's) 2 characters to guess, 1,024 tries."""
    return '·' * min(max(len(code), 4), 12)


def finite(value, default=None):
    """[value] as a finite float, else [default]: NaN and infinity would
    make every reply's JSON invalid (json.dumps writes them as bare NaN)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


class RateLimiter:
    """Events per key (a client's address) in a sliding window."""

    def __init__(self, limit, window):
        self.limit = limit
        self.window = window
        self._events = collections.defaultdict(collections.deque)
        self._lock = threading.Lock()

    def _trim(self, events, now):
        while events and now - events[0] > self.window:
            events.popleft()

    def blocked(self, key):
        """Whether [key] has used up its events."""
        now = time.time()
        with self._lock:
            events = self._events.get(key)
            if not events:
                return False
            self._trim(events, now)
            if not events:
                del self._events[key]
                return False
            return len(events) >= self.limit

    def hit(self, key):
        """Count an event for [key]; False when it was over the limit."""
        now = time.time()
        with self._lock:
            events = self._events[key]
            self._trim(events, now)
            if len(events) >= self.limit:
                return False
            events.append(now)
            if len(self._events) > 10000:   # forget the oldest keys
                for stale in list(self._events)[:1000]:
                    del self._events[stale]
            return True


# Guessing room codes: a client (by address) gets this many wrong codes per
# window, then every room lookup from it is refused until the window passes.
# Joins are limited too (a member rejoins only after a network blip).
BAD_CODE_LIMIT = 20
JOIN_LIMIT = 30
LIMIT_WINDOW = 600.0
# Connections one address may hold open at once, and how long a connection
# may stay silent (members poll every second): a client that opens many
# connections and sends nothing (slow loris) can't hold the relay's threads.
MAX_CONN_PER_IP = 32
SOCKET_TIMEOUT = 60.0


# Query parameters that carry a credential. Media servers put these in
# both stream and artwork URLs (Plex: X-Plex-Token, Emby: api_key), and
# those URLs reach the relay as ordinary item data.
SECRET_PARAMS = ('x-plex-token', 'x-emby-token', 'token', 'api_key',
                 'apikey', 'api-key', 'auth', 'password', 'session',
                 'sig', 'signature', 'access_token')


def redact_url(value):
    """A URL safe to publish: same address, credentials removed.

    Applied to everything /status.json exposes. The dashboard is
    unauthenticated — it masks room codes, so it must not hand out a
    working media-server token next to them. Redaction happens here
    rather than only in the addon so that older clients, which share
    these URLs verbatim, are covered too.
    """
    if not isinstance(value, str) or '?' not in value \
            or '://' not in value:
        return value
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    try:
        parts = urlsplit(value)
        query = parse_qsl(parts.query, keep_blank_values=True)
    except Exception:
        return ''  # unparseable and possibly credentialed: drop it
    if not any(name.lower() in SECRET_PARAMS for name, _ in query):
        return value
    kept = [(name, val) for name, val in query
            if name.lower() not in SECRET_PARAMS]
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(kept), parts.fragment))


def rooms_stats(rooms, show_codes=False):
    """Dashboard payload for [(code, RoomState), ...].

    Additive: 'item' stays the flat label older clients read, and the
    detail lives alongside it under 'now'.
    """
    now = time.time()
    out = []
    for code, room in sorted(rooms, key=lambda pair: pair[0]):
        snap = room.snapshot()
        item = snap.get('item') or {}
        position = float(snap.get('position') or 0.0)
        if item and not snap.get('paused'):
            position += max(0.0, now - float(snap.get('set_at') or now)) \
                * float(snap.get('speed') or 1.0)
        detail = None
        if item:
            detail = {k: item.get(k) for k in
                      ('title', 'year', 'type', 'show', 'season',
                       'episode', 'ids', 'art', 'duration', 'artist',
                       'album')
                      if item.get(k) not in (None, '', {})}
            detail['art'] = redact_url(detail.get('art') or '') or None
            detail['label'] = item.get('label') or ''
            detail['queue'] = len(item.get('playlist') or []) or None
            detail['queue_pos'] = item.get('playlist_pos')
            detail['repeat'] = item.get('repeat') or 'off'
            detail['shuffled'] = bool(item.get('shuffled'))
            # art the relay holds itself — works for viewers who could
            # never reach the origin, and never carries its credentials
            art_id = snap.get('art_id')
            detail['art_url'] = ('/art/' + art_id) if art_id else None
        out.append({
            'room': code if show_codes else mask_code(code),
            'members': [
                {'name': m.get('name'), 'position': m.get('position'),
                 'paused': m.get('paused'), 'drift': m.get('drift'),
                 'caching': m.get('caching'), 'on_item': m.get('on_item'),
                 'age': round(float(m.get('age') or 0.0), 1),
                 'is_host': m.get('is_host'), 'is_owner': m.get('is_owner'),
                 'file': redact_url(m.get('file') or '')}
                for m in snap.get('members') or []
            ],
            'item': item.get('label') or redact_url(item.get('plugin')
                                                    or item.get('file')
                                                    or '') or None,
            'now': detail,
            'duration': item.get('duration'),
            'paused': bool(snap.get('paused')),
            'position': position,
            'set_at': snap.get('set_at'),
            'seq': snap.get('seq'),
            'locked_by_name': snap.get('locked_by_name'),
            'buffer_hold_name': snap.get('buffer_hold_name'),
            'buffer_hold_since': snap.get('buffer_hold_since') or 0.0,
            'commands_per_min': snap.get('commands_per_min') or 0,
            'corrections': snap.get('corrections') or 0,
        })
    return out


DASH_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Watch Party relay</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 *{box-sizing:border-box}
 body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
      background:#0b0c0e;color:#e8e8e8;margin:0;padding:24px 16px}
 .page{max-width:1080px;margin:0 auto;background:#14161a;
       border:1px solid #23262c;border-radius:16px;overflow:hidden}
 .mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
 /* top bar */
 .remote{font:600 12px system-ui;color:#0b0c0e;background:#6ea8fe;border-radius:8px;
   padding:8px 12px;text-decoration:none;white-space:nowrap}
 .top{display:flex;justify-content:space-between;align-items:center;
      flex-wrap:wrap;gap:14px;padding:18px 24px;background:#101216;
      border-bottom:1px solid #23262c}
 .brand{display:flex;align-items:center;gap:10px}
 .mark{width:26px;height:26px;border-radius:8px;background:#1d2026;
       border:1px solid #23262c;display:flex;align-items:center;
       justify-content:center;font-size:13px;color:#7ee08a}
 .mark img{width:26px;height:26px;border-radius:8px;display:block}
 .brand h1{font:600 15px/1.1 system-ui;margin:0}
 .pill{display:inline-flex;align-items:center;gap:6px;padding:4px 9px;
       border-radius:99px;font:600 11px ui-monospace,Menlo,monospace;
       letter-spacing:.1em}
 .pill.ok{background:rgba(126,224,138,.12);
          border:1px solid rgba(126,224,138,.3);color:#7ee08a}
 .pill.warn{background:rgba(255,184,107,.12);
            border:1px solid rgba(255,184,107,.3);color:#ffb86b}
 .pill.bad{background:rgba(224,90,122,.12);
           border:1px solid rgba(224,90,122,.35);color:#e05a7a}
 .dot{width:6px;height:6px;border-radius:99px;background:currentColor;
      animation:pulse 2s ease-in-out infinite}
 @keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
 .stats{display:flex;gap:26px;align-items:flex-start;flex-wrap:wrap}
 .stat span{display:block;font-size:10px;letter-spacing:.14em;
            color:#6e7580}
 .stat b{display:block;font:500 13px ui-monospace,Menlo,monospace;
         margin-top:3px}
 .upd{font-size:11px;color:#6e7580;text-align:right;line-height:1.5}
 /* body */
 .body{display:grid;grid-template-columns:1fr 300px}
 .main{padding:24px;display:flex;flex-direction:column;gap:20px;min-width:0}
 .rail{border-left:1px solid #23262c;background:#101216;padding:22px 20px;
       display:flex;flex-direction:column;gap:24px;min-width:0}
 .room{display:flex;flex-direction:column;gap:20px}
 /* now playing */
 .np{display:flex;gap:20px}
 /* real artwork keeps its own shape — square for music covers, tall
    for posters, wide for stills — so only the width is fixed */
 /* width only: no max-height and no object-fit, so the image is never
    fitted into a box it does not match — that is what puts bars down
    the sides of a poster or above and below a wide still */
 /* align-self is essential: .np is a flex row, and flex's default
    align-items:stretch pulls a height:auto image to the row's height,
    which squashes or stretches it out of shape */
 img.art{width:150px;height:auto;border-radius:10px;flex:none;
         display:block;align-self:flex-start}
 div.art{width:150px;height:222px;border-radius:10px;background:#1d2026;
         border:1px dashed #33373f;flex:none;display:flex;
         align-items:center;justify-content:center;color:#3a3f47;
         font-size:30px}
 .npr{display:flex;flex-direction:column;gap:10px;flex:1;min-width:0}
 .codeline{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
 .code{font:700 13px ui-monospace,Menlo,monospace;letter-spacing:.22em}
 .cap{font:500 11px system-ui;color:#6e7580}
 .title{font:600 24px/1.2 system-ui;color:#fff;margin:0;
        text-wrap:pretty;overflow-wrap:anywhere}
 .meta{font:400 13px system-ui;color:#8a919c;overflow-wrap:anywhere}
 .tl{margin-top:auto}
 .tlnum{display:flex;justify-content:space-between;
        font:400 12px ui-monospace,Menlo,monospace}
 .tlnum b{font-weight:400;color:#e8e8e8}
 .tlnum i{font-style:normal;color:#8a919c}
 .track{position:relative;height:34px;margin-top:6px}
 .rail6{position:absolute;top:13px;left:0;right:0;height:6px;
        border-radius:99px;background:#23262c}
 .fill{position:absolute;top:13px;left:0;height:6px;border-radius:99px;
       background:#7ee08a;transition:width .25s linear}
 .anchor{position:absolute;top:6px;width:2px;height:20px;background:#fff;
         border-radius:2px;transition:left .25s linear}
 .mk{position:absolute;top:12px;width:8px;height:8px;border-radius:99px;
     border:2px solid #14161a;background:#9ecbff;margin-left:-4px;
     transition:left .25s linear}
 .mk.off{background:#ffb86b}
 .mkd{position:absolute;top:26px;font:500 10px ui-monospace,Menlo,monospace;
      color:#ffb86b;transform:translateX(-50%)}
 .legend{display:flex;gap:14px;flex-wrap:wrap;font:400 11px system-ui;
         color:#6e7580;margin-top:2px}
 .legend i{display:inline-block;width:7px;height:7px;margin-right:5px;
           background:#fff;font-style:normal}
 .legend i.b{background:#9ecbff;border-radius:99px}
 .legend i.a{background:#ffb86b;border-radius:99px}
 /* members */
 .mhead{display:flex;justify-content:space-between;align-items:baseline;
        gap:10px;border-bottom:1px solid #23262c;padding-bottom:8px}
 .mhead h2{margin:0;font:600 12px system-ui;letter-spacing:.12em;
           color:#8a919c}
 .mhead span{font:400 11px system-ui;color:#6e7580}
 .m{display:flex;gap:14px;align-items:center;padding:12px 4px;
    border-bottom:1px solid #1b1e23}
 .m.buf{background:rgba(255,184,107,.05)}
 .m.stale{opacity:.55}
 .av{width:30px;height:30px;border-radius:99px;flex:none;display:flex;
     align-items:center;justify-content:center;font:600 12px system-ui;
     background:#2a2d33;color:#8a919c}
 .av.sync{background:#2a3f2e;color:#7ee08a}
 .av.norm{background:#25303d;color:#9ecbff}
 .av.buf{background:#3d3325;color:#ffb86b}
 .mi{flex:1;min-width:0}
 .mn{display:flex;align-items:center;gap:8px;flex-wrap:wrap;
     font:500 14px system-ui}
 .badge{font:600 9px ui-monospace,Menlo,monospace;letter-spacing:.1em;
        border-radius:4px;padding:3px 5px}
 .b-host{color:#9ecbff;border:1px solid rgba(158,203,255,.4)}
 .b-buf{color:#ffb86b;border:1px solid rgba(255,184,107,.4)}
 .b-old{color:#8a919c;border:1px solid rgba(138,145,156,.4)}
 .ms{font:400 11px system-ui;color:#6e7580;overflow-wrap:anywhere;
     margin-top:2px}
 .mp{font:500 13px ui-monospace,Menlo,monospace;color:#e8e8e8}
 .md{width:62px;text-align:right;font:500 12px ui-monospace,Menlo,monospace}
 .d-ok{color:#7ee08a}.d-sm{color:#8a919c}.d-big{color:#ffb86b}
 /* rail */
 .rh{font:600 11px system-ui;letter-spacing:.14em;color:#6e7580;
     margin-bottom:10px}
 .bars{display:flex;align-items:flex-end;gap:3px;height:46px}
 .bars div{flex:1;border-radius:2px;background:#2a3f2e;min-height:2px}
 .bars div.peak{background:#3d3325}
 .bars div.last{background:#7ee08a}
 .rcap{font:400 10px system-ui;color:#6e7580;margin-top:6px}
 .kv{display:flex;justify-content:space-between;gap:10px;
     font:400 12px system-ui;color:#8a919c;padding:3px 0}
 .kv b{font:400 12px ui-monospace,Menlo,monospace;color:#e8e8e8}
 .rcard{border:1px solid #23262c;border-radius:10px;padding:12px;
        background:#14161a;margin-bottom:10px}
 .rcard .t{font:400 12px/1.3 system-ui;color:#9ecbff;word-break:break-all;
           margin:6px 0 4px}
 .rcard .s{font:400 11px system-ui;color:#6e7580}
 .rempty{border:1px dashed #23262c;border-radius:10px;padding:12px;
         font:italic 400 12px system-ui;color:#6e7580}
 .note{font:400 10px/1.5 system-ui;color:#4f555e}
 /* states */
 .banner{margin:0 0 4px;padding:12px 14px;border-radius:10px;
         border:1px solid #23262c;background:#101216}
 .banner.bad{border-color:rgba(224,90,122,.35)}
 .banner.warn{border-color:rgba(255,184,107,.35)}
 .banner h3{margin:0 0 4px;font:600 13px system-ui}
 .banner p{margin:0;font:400 11px/1.4 system-ui;color:#8a919c}
 .sweep{height:3px;background:#23262c;border-radius:2px;margin-top:8px;
        overflow:hidden}
 .sweep i{display:block;width:40%;height:100%;background:#e05a7a;
          animation:sweep 1.6s linear infinite}
 @keyframes sweep{from{transform:translateX(-100%)}
                  to{transform:translateX(220%)}}
 .empty{text-align:center;padding:18px 0}
 .empty .o{width:34px;height:34px;border-radius:99px;
           border:1px dashed #3a3f47;margin:0 auto 10px}
 .empty h3{margin:0 0 4px;font:500 13px system-ui}
 .empty p{margin:0;font:400 11px/1.4 system-ui;color:#6e7580}
 .dim{opacity:.5}
 @media (max-width:900px){
   .body{grid-template-columns:1fr}
   .rail{border-left:0;border-top:1px solid #23262c}
 }
 @media (max-width:720px){
   body{padding:0}
   .page{border:0;border-radius:0}
   .main{padding:16px}
   .stats{display:grid;grid-template-columns:1fr 1fr;gap:12px 20px;
          width:100%}
   .upd{text-align:left}
   img.art{width:110px}
   div.art{width:110px;height:163px;font-size:24px}
   .title{font-size:20px}
 }
 @media (prefers-reduced-motion:reduce){
   .dot,.sweep i{animation:none}
   .fill,.anchor,.mk{transition:none}
 }
</style></head><body>
<div class="page">
 <div class="top">
  <div class="brand">
   <span class="mark" id="mark">&#9654;</span>
   <h1>Watch Party relay</h1>
   <span class="pill ok" id="state"><span class="dot"></span><span
     id="statetxt">ONLINE</span></span>
  </div>
  <div class="stats">
   <div class="stat"><span>UPTIME</span><b id="uptime">&mdash;</b></div>
   <div class="stat"><span>PROTOCOL</span><b id="proto">&mdash;</b></div>
   <div class="stat"><span>ROOMS</span><b id="nrooms">0</b></div>
   <div class="stat"><span>POLL RTT</span><b id="rtt">&mdash;</b></div>
   <div class="upd">updated<br><span class="mono" id="updated">&mdash;</span></div>
   <a class="remote" href="/remote">Open the remote &rarr;</a>
  </div>
 </div>
 <div class="body">
  <div class="main" id="main"></div>
  <div class="rail">
   <div>
    <div class="rh">RELAY HEALTH</div>
    <div class="bars" id="bars"></div>
    <div class="rcap" id="rcap">poll round-trip, last 90s</div>
    <div style="margin-top:14px">
     <div class="kv">Commands / min <b id="cpm">0</b></div>
     <div class="kv">Corrective seeks <b id="corr">0</b></div>
     <div class="kv">Members <b id="nmem">0</b></div>
     <div class="kv">State seq <b id="seq">0</b></div>
    </div>
   </div>
   <div>
    <div class="rh">OTHER ROOMS</div>
    <div id="others"></div>
   </div>
   <div class="note">Room codes stay masked &mdash; they are the access
    token for joining. Set WATCHPARTY_SHOW_CODES=1 only on a private
    deployment.</div>
  </div>
 </div>
</div>
<script>
var snap=null,lastGoodAt=0,unreachable=false,clockSkew=0,rtt=[],first=true;
var prevPos={};
function esc(t){var d=document.createElement('div');
 d.textContent=t==null?'':String(t);
 return d.innerHTML.replace(/"/g,'&quot;').replace(/'/g,'&#39;')}
function fmt(s){s=Math.max(0,Math.floor(s||0));
 var h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;
 return (h?h+':':'')+String(m).padStart(h?2:1,'0')+':'+
        String(x).padStart(2,'0')}
function dur(s){s=Math.max(0,Math.floor(s||0));
 var d=Math.floor(s/86400),h=Math.floor(s%86400/3600),
     m=Math.floor(s%3600/60),x=s%60;
 return (d?d+'d ':'')+String(h).padStart(2,'0')+':'+
        String(m).padStart(2,'0')+':'+String(x).padStart(2,'0')}
function clock(t){var d=new Date(t*1000);
 return d.toTimeString().slice(0,8)}
function serverNow(){return Date.now()/1000+clockSkew}
function livePos(r){var p=r.position||0;
 if(r.now&&!r.paused){p+=Math.max(0,serverNow()-(r.set_at||serverNow()))}
 return p}
function initials(n){n=(n||'?').trim();
 var parts=n.split(/[\s._-]+/).filter(Boolean);
 return ((parts[0]||'?')[0]+(parts.length>1?parts[parts.length-1][0]:''))
        .toUpperCase()}
function driftClass(d){if(d==null)return 'd-sm';
 var a=Math.abs(d);return a<0.5?'d-ok':(a<3?'d-sm':'d-big')}
function driftText(d){if(d==null)return '&mdash;';
 return (d>=0?'+':'\u2212')+Math.abs(d).toFixed(1)+'s'}
function memberRow(m,threshold){
 var stale=(m.age||0)>8,cls='m'+(m.caching?' buf':'')+(stale?' stale':'');
 var big=m.drift!=null&&Math.abs(m.drift)>=threshold;
 var av='av '+(m.caching?'buf':(stale?'':(big?'norm':'sync')));
 var badges='';
 if(m.is_host)badges+='<span class="badge b-host">HOST \u00b7 LOCKED</span>';
 else if(m.is_owner)badges+='<span class="badge b-host">OPENED IT</span>';
 if(m.caching)badges+='<span class="badge b-buf">BUFFERING</span>';
 if(stale)badges+='<span class="badge b-old">NO POLL '+
   Math.round(m.age)+'s</span>';
 var sub=m.caching?'buffering &mdash; the party waits':
   (m.on_item?esc(m.file||''):'not on the party item');
 return '<div class="'+cls+'"><div class="'+av+'">'+esc(initials(m.name))+
  '</div><div class="mi"><div class="mn">'+esc(m.name)+badges+
  '</div><div class="ms">'+sub+'</div></div><div class="mp">'+
  (stale?'&mdash;':fmt(m.position))+'</div><div class="md '+
  driftClass(m.drift)+'">'+(stale?'&mdash;':driftText(m.drift))+
  '</div></div>'}
function roomHtml(r,threshold){
 var n=r.now||{},h='';
 if(r.buffer_hold_name){
  var since=r.buffer_hold_since?Math.round(serverNow()-r.buffer_hold_since):0;
  h+='<div class="banner warn"><h3>Buffer hold &mdash; held for '+
    esc(r.buffer_hold_name)+'</h3><p>Everyone paused at '+fmt(r.position)+
    ' \u00b7 '+since+'s so far. Resumes automatically when caching '+
    'clears.</p></div>'}
 // art can be unreachable from wherever the dashboard is open (a LAN
 // media server, or http art on an https page) — fall back to the
 // placeholder instead of leaving a broken image
 var glyph=(n.type=='song'?'&#9834;':'&#9654;');
 // prefer art the relay holds: reachable from anywhere, unlike an
 // origin URL that may point at someone else's LAN
 var src=n.art_url||n.art;
 var art=src?'<img class="art" src="'+esc(src)+'" alt="" '+
   'onerror="this.outerHTML=\\'<div class=&quot;art&quot;>'+glyph+
   '</div>\\'">':'<div class="art">'+glyph+'</div>';
 var pill=r.paused?'<span class="pill warn">&#10073;&#10073; PAUSED</span>':
   '<span class="pill ok">&#9654; PLAYING</span>';
 var title=n.title||r.item||'Nothing playing';
 var bits=[];
 if(n.type)bits.push(esc(n.type));
 if(n.artist)bits.push(esc([].concat(n.artist).join(', ')));
 if(n.album)bits.push(esc(n.album));
 if(n.show)bits.push(esc(n.show)+' S'+esc(n.season)+'E'+esc(n.episode));
 if(n.year)bits.push(esc(n.year));
 if(n.queue)bits.push('queue '+esc((+n.queue_pos||0)+1)+'/'+esc(n.queue));
 if(n.repeat&&n.repeat!='off')bits.push('repeat '+esc(n.repeat));
 if(n.shuffled)bits.push('shuffled');
 if(r.locked_by_name)bits.push('controls locked to '+esc(r.locked_by_name));
 var pos=livePos(r),total=r.duration||n.duration||0;
 var pct=total?Math.min(100,pos/total*100):0;
 var marks='';
 (r.members||[]).forEach(function(m){
   if(!m.on_item||m.drift==null||!total)return;
   var mp=Math.max(0,Math.min(100,(m.position||0)/total*100));
   var big=Math.abs(m.drift)>=threshold;
   marks+='<div class="mk'+(big?' off':'')+'" style="left:'+mp+'%" '+
     'title="'+esc(m.name)+'"></div>';
   if(big)marks+='<div class="mkd" style="left:'+mp+'%">'+
     driftText(m.drift)+'</div>'});
 h+='<div class="np">'+art+'<div class="npr"><div class="codeline">'+
  '<span class="code">'+esc(r.room)+'</span><span class="cap">room code'+
  '</span>'+pill+'</div><h2 class="title">'+esc(title)+'</h2>'+
  '<div class="meta">'+(bits.length?bits.join(' \u00b7 '):'&mdash;')+
  '</div><div class="tl"><div class="tlnum"><b>'+fmt(pos)+'</b><i>'+
  (total?fmt(total):'live')+'</i></div><div class="track">'+
  '<div class="rail6"></div><div class="fill" style="width:'+pct+'%">'+
  '</div>'+(total?'<div class="anchor" style="left:'+pct+'%"></div>':'')+
  marks+'</div><div class="legend"><span><i></i>server anchor</span>'+
  '<span><i class="b"></i>in sync</span><span><i class="a"></i>past '+
  threshold+'s drift</span></div></div></div></div>';
 var ms=r.members||[];
 h+='<div><div class="mhead"><h2>MEMBERS \u00b7 '+ms.length+'</h2>'+
  '<span>pruned after 15s without a poll</span></div>'+
  (ms.length?ms.map(function(m){return memberRow(m,threshold)}).join(''):
   '<div class="rempty" style="margin-top:10px">nobody connected</div>')+
  '</div>';
 return '<div class="room">'+h+'</div>'}
function render(){
 var main=document.getElementById('main');
 document.getElementById('proto').textContent=snap&&snap.protocol?
   'v'+snap.protocol:'\u2014';
 document.getElementById('uptime').textContent=snap?dur(snap.uptime):'\u2014';
 var rooms=(snap&&snap.rooms)||[];
 document.getElementById('nrooms').textContent=rooms.length;
 document.getElementById('updated').textContent=snap?
   clock(snap.server_time):'\u2014';
 var st=document.getElementById('state'),tx=document.getElementById('statetxt');
 var hold=rooms.some(function(r){return r.buffer_hold_name});
 st.className='pill '+(unreachable?'bad':(hold?'warn':'ok'));
 tx.textContent=unreachable?'UNREACHABLE':(hold?'BUFFER HOLD':'ONLINE');
 main.className='main'+(unreachable?' dim':'');
 var h='';
 if(unreachable){
  var ago=Math.round(Date.now()/1000-lastGoodAt);
  h+='<div class="banner bad"><h3>Relay unreachable</h3><p>'+
    (lastGoodAt?'Last good snapshot '+clock(lastGoodAt)+' ('+ago+
     's ago). Retrying every 2s &mdash; data below is frozen.':
     'Retrying every 2s.')+'</p><div class="sweep"><i></i></div></div>'}
 if(!rooms.length&&!unreachable){
  h+='<div class="empty"><div class="o"></div><h3>No active rooms</h3>'+
    '<p>Start a party in Kodi &mdash; it appears here within 2s.</p></div>'}
 var threshold=3;
 if(rooms.length)h+=roomHtml(rooms[0],threshold);
 main.innerHTML=h;
 var totals=rooms.reduce(function(a,r){
   a.c+=r.commands_per_min||0;a.s+=r.corrections||0;
   a.m+=(r.members||[]).length;a.q=Math.max(a.q,r.seq||0);return a},
   {c:0,s:0,m:0,q:0});
 document.getElementById('cpm').textContent=totals.c;
 document.getElementById('corr').textContent=totals.s;
 document.getElementById('nmem').textContent=totals.m;
 document.getElementById('seq').textContent=totals.q;
 var others=rooms.slice(1);
 document.getElementById('others').innerHTML=others.length?
  others.map(function(r){
   var p=r.paused?'<span class="pill warn">PAUSED</span>':
     '<span class="pill ok">PLAYING</span>';
   return '<div class="rcard"><span class="code">'+esc(r.room)+'</span> '+p+
    '<div class="t">'+esc((r.now&&r.now.title)||r.item||'idle')+'</div>'+
    '<div class="s">'+((r.members||[]).length)+' member'+
    ((r.members||[]).length==1?'':'s')+' \u00b7 '+
    fmt(livePos(r))+'</div></div>'}).join(''):
  '<div class="rempty">No other active rooms</div>';
 first=false}
function drawBars(){
 var el=document.getElementById('bars');
 if(!rtt.length){el.innerHTML='';return}
 var peak=Math.max.apply(null,rtt),h='';
 rtt.forEach(function(v,i){
   var cls=i==rtt.length-1?'last':(v>=peak&&peak>0?'peak':'');
   h+='<div class="'+cls+'" style="height:'+
     Math.max(2,Math.round(v/Math.max(peak,1)*46))+'px"></div>'});
 el.innerHTML=h;
 document.getElementById('rcap').textContent=
  'poll round-trip, last 90s \u00b7 peak '+Math.round(peak)+' ms';
 document.getElementById('rtt').textContent=
  Math.round(rtt[rtt.length-1])+' ms'}
async function tick(){
 var t0=performance.now();
 try{
  var r=await fetch('/status.json',{cache:'no-store'});
  var d=await r.json();
  var ms=performance.now()-t0;
  rtt.push(ms);if(rtt.length>45)rtt.shift();
  clockSkew=(d.server_time||0)-Date.now()/1000;
  snap=d;lastGoodAt=Date.now()/1000;unreachable=false;
  drawBars()}
 catch(e){unreachable=true}
 render()}
document.getElementById('mark').innerHTML=
 '<img src="/icon.png" alt="" onerror="this.remove()">';
tick();setInterval(tick,2000);setInterval(render,250);
</script></body></html>
"""


APP_PACKAGE = 'io.github.breezyslasher.watchparty'
INVITE_ROOM_RE = re.compile(r'^[A-Za-z0-9]{3,12}$')
INVITE_HOST_RE = re.compile(r'^[A-Za-z0-9.\-]+(?::[0-9]{1,5})?$|^\[[0-9A-Fa-f:.]+\](?::[0-9]{1,5})?$')

INVITE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Join room {room} · Watch Party</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 *{{box-sizing:border-box}}
 body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#0b0c0e;
      color:#e8e8e8;margin:0;padding:40px 20px;display:flex;justify-content:center}}
 main{{max-width:520px;width:100%}}
 h1{{font-size:22px;font-weight:600;margin:0 0 28px;color:#9aa3b2}}
 .code{{font:800 56px/1 ui-monospace,Menlo,monospace;letter-spacing:.08em;margin:6px 0 30px}}
 .cap{{font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:#7c8594}}
 a.btn{{display:block;text-align:center;padding:18px;border-radius:14px;text-decoration:none;
       font-weight:700;font-size:19px;margin:12px 0}}
 a.primary{{background:#6fa8ff;color:#0b0c0e}}
 a.second{{background:#1b1e24;color:#e8e8e8;border:1px solid #2a2f38}}
 p{{color:#9aa3b2;line-height:1.5;font-size:15px}}
 code{{color:#e8e8e8}}
</style></head><body><main>
<h1>Watch Party</h1>
<div class="cap">You're invited to room</div>
<div class="code">{room}</div>
<a class="btn primary" href="{app_link}">Open in Watch Party</a>
<a class="btn second" href="/remote?room={room}">Join from this browser</a>
<p>The app fills in the room, then press <b>Join room</b>. Without the app,
the browser remote runs the room, or use the browser extension or Kodi with
relay <code>{relay}</code> and room code <code>{room}</code>.</p>
</main></body></html>
"""


def invite_page(room, relay, android, base):
    """The relay's /join/<code> page: a web link that opens the Android app
    on the room (watchparty://join, DeepLink.kt there), or joins from the
    browser. [relay]: this relay's address as members type it. Nothing is
    checked against the rooms: the page only repeats the code it was given.
    [base]: the relay's own URL (Chrome's fallback has to be a full one)."""
    from html import escape
    from urllib.parse import quote
    query = 'relay=%s&room=%s' % (quote(relay, safe=''), room)
    if android:
        # Chrome's intent link: the app, or the browser remote without it
        fallback = quote(base + '/remote?room=' + room, safe='')
        app_link = ('intent://join?%s#Intent;scheme=watchparty;package=%s;'
                    'S.browser_fallback_url=%s;end' % (query, APP_PACKAGE, fallback))
    else:
        app_link = 'watchparty://join?' + query
    return INVITE_HTML.format(room=escape(room), relay=escape(relay),
                              app_link=escape(app_link, quote=True))


class RoomState:
    """Thread-safe state for a single party."""

    def __init__(self, room_code):
        self.lock = threading.Lock()
        self.room_code = room_code
        self.members = {}   # member_id -> dict
        self.seq = 0
        self.item = None    # {'file', 'label', 'plugin', + library ids} or None
        self.position = 0.0
        self.paused = False
        self.speed = 1.0
        self.set_at = time.time()
        self.set_by = None
        self.locked_by = None    # member allowed to control, or None = anyone
        self.buffer_hold = None  # member we auto-paused for, or None
        self.buffer_hold_since = 0.0
        self.command_times = []  # recent command timestamps, for /status
        # cover art bytes uploaded by the announcer, so the dashboard can
        # show art the viewer could never fetch itself (a LAN-only media
        # server) without ever handling that server's credentials
        self.art = None          # (art_id, content_type, bytes)

    # -- members -----------------------------------------------------------

    def join(self, name):
        member_id = uuid.uuid4().hex[:12]
        with self.lock:
            self.members[member_id] = {
                'name': name or 'Kodi',
                'joined': time.time(),
                'last_seen': time.time(),
                'position': 0.0,
                'paused': True,
                'file': '',
                'caching': False,
                'on_item': False,
                'corrections': 0,
            }
        return member_id

    def leave(self, member_id):
        with self.lock:
            self.members.pop(member_id, None)
            self._drop_item_if_empty()

    def _drop_item_if_empty(self):
        """The last member left (or timed out): the title goes with them, so
        whoever joins next starts fresh instead of being sent into whatever
        was playing. Caller holds lock. A relay restart doesn't count: its
        saved rooms load with no members, and members rejoin into them."""
        if self.members or not self.item:
            return
        self.item = None
        self.position = 0.0
        self.paused = False
        self.locked_by = None
        self.buffer_hold = None
        self.art = None
        self.set_at = time.time()
        self.set_by = None
        self.seq += 1

    def touch(self, member_id, position=None, paused=None, file=None,
              caching=None, on_item=None, corrections=None):
        with self.lock:
            m = self.members.get(member_id)
            if m is None:
                return False
            m['last_seen'] = time.time()
            if position is not None:
                m['position'] = finite(position, m['position'])
            if paused is not None:
                m['paused'] = bool(paused)
            if file is not None:
                m['file'] = str(file)
            if caching is not None:
                m['caching'] = bool(caching)
            if on_item is not None:
                m['on_item'] = bool(on_item)
            if corrections is not None:
                try:
                    m['corrections'] = int(corrections)
                except (TypeError, ValueError):
                    pass
            return True

    def _prune(self):
        # caller holds lock
        cutoff = time.time() - MEMBER_TIMEOUT
        stale = [mid for mid, m in self.members.items()
                 if m['last_seen'] < cutoff]
        for mid in stale:
            del self.members[mid]
        if stale:
            self._drop_item_if_empty()
        if self.locked_by and self.locked_by not in self.members:
            self.locked_by = None
        if self.buffer_hold and self.buffer_hold not in self.members:
            self.buffer_hold = None

    def buffer_check(self):
        """Pause the party while a member playing the item is buffering,
        and resume once nobody is. A manual command in between cancels
        the hold, so a deliberate pause is never overridden."""
        with self.lock:
            if not self.item:
                self.buffer_hold = None
                return
            now = time.time()
            caching = [mid for mid, m in self.members.items()
                       if m.get('caching') and m.get('on_item')]
            if caching and not self.paused:
                self.position += max(0.0, now - self.set_at) \
                    * (self.speed or 1.0)
                self.paused = True
                self.set_at = now
                self.set_by = caching[0]
                self.buffer_hold = caching[0]
                self.buffer_hold_since = now
                self.seq += 1
            elif self.buffer_hold and self.paused and not caching:
                self.paused = False
                self.set_at = now
                self.set_by = self.buffer_hold
                self.buffer_hold = None
                self.seq += 1
            elif self.buffer_hold and not self.paused:
                self.buffer_hold = None

    # -- playback ----------------------------------------------------------

    # keys an 'open' command may attach beyond file/label/plugin —
    # library identity so guests can match their own copy, plus the
    # queue the item is playing from
    ITEM_EXTRA_KEYS = ('type', 'ids', 'title', 'year', 'show', 'season',
                       'episode', 'artist', 'album', 'playlist',
                       'playlist_pos', 'repeat', 'shuffled', 'duration',
                       'art')
    MAX_PLAYLIST = 100

    INT_FIELDS = ('year', 'season', 'episode', 'playlist_pos')
    TEXT_FIELDS = ('type', 'title', 'show', 'album', 'repeat', 'art')

    @classmethod
    def _clean_field(cls, key, value):
        """An item field in the type every client expects, else None: a
        member's malformed item ("season": "S01", "ids": []) would
        otherwise break the others, and go unescaped into the dashboard."""
        if value is None:
            return None
        if key in cls.INT_FIELDS:
            if isinstance(value, bool):
                return None
            number = finite(value)
            return int(number) if number is not None and number == int(number) else None
        if key == 'duration':
            number = finite(value)
            return number if number is not None and number >= 0 else None
        if key in cls.TEXT_FIELDS:
            return value[:2000] if isinstance(value, str) else None
        if key == 'shuffled':
            return bool(value)
        if key == 'artist':
            if isinstance(value, str):
                return value[:500]
            if isinstance(value, list):
                return [a[:500] for a in value[:20] if isinstance(a, str)] or None
            return None
        if key == 'ids':
            if not isinstance(value, dict):
                return None
            clean = {}
            for k, v in list(value.items())[:20]:
                if isinstance(k, str) and isinstance(v, (str, int)) \
                        and not isinstance(v, bool):
                    clean[k[:40]] = v if isinstance(v, int) else v[:200]
            return clean or None
        return value

    def _clean_playlist(self, value):
        """Sanitized queue entries (file/label + identity), or []."""
        if not isinstance(value, list):
            return []
        clean = []
        for e in value[:self.MAX_PLAYLIST]:
            if not isinstance(e, dict):
                continue
            entry = {'file': str(e.get('file') or ''),
                     'label': str(e.get('label') or '')}
            for field in ('type', 'ids', 'title', 'year', 'show',
                          'season', 'episode', 'artist', 'album'):
                v = self._clean_field(field, e.get(field))
                if v not in (None, '', {}, []):
                    entry[field] = v
            clean.append(entry)
        return clean if len(clean) >= 2 else []

    def command(self, member_id, cmd, payload):
        """Apply a control command and bump the sequence number.
        Returns True, False (bad command), or 'locked'."""
        now = time.time()
        with self.lock:
            if member_id not in self.members:
                return False
            if self.locked_by and member_id != self.locked_by:
                return 'locked'
            if cmd == 'modes':
                # repeat/shuffle (and a re-shuffled queue) change without
                # touching the playback anchor — position must not jump
                if not self.item:
                    return False
                changes = payload.get('item') or {}
                if not isinstance(changes, dict):
                    return False
                if 'repeat' in changes:
                    self.item['repeat'] = str(changes.get('repeat')
                                              or 'off')
                if 'shuffled' in changes:
                    if changes['shuffled']:
                        self.item['shuffled'] = True
                    else:
                        self.item.pop('shuffled', None)
                playlist = self._clean_playlist(changes.get('playlist'))
                if playlist:
                    self.item['playlist'] = playlist
                    pos = changes.get('playlist_pos')
                    if isinstance(pos, int) and 0 <= pos < len(playlist):
                        self.item['playlist_pos'] = pos
                self.set_by = member_id
                self.seq += 1
                return True
            position = finite(payload.get('position') or 0.0)
            if position is None:
                return False
            position = max(0.0, position)
            if cmd == 'open':
                item = payload.get('item') or {}
                if not isinstance(item, dict) or not item.get('file'):
                    return False
                stored = {'file': str(item['file']),
                          'label': str(item.get('label') or ''),
                          'plugin': str(item.get('plugin') or '')}
                for key in self.ITEM_EXTRA_KEYS:
                    value = item.get(key)
                    if value in (None, '', {}):
                        continue
                    if key == 'playlist':
                        value = self._clean_playlist(value)
                    else:
                        value = self._clean_field(key, value)
                    if value in (None, '', {}, []):
                        continue
                    stored[key] = value
                self.item = stored
                self.position = position
                self.paused = False
                self.speed = 1.0
                # opener may claim sole control of the party
                self.locked_by = member_id if payload.get('lock') else None
            elif cmd == 'play':
                self.position = position
                self.paused = False
            elif cmd == 'pause':
                self.position = position
                self.paused = True
            elif cmd == 'seek':
                self.position = position
            elif cmd == 'stop':
                self.item = None
                self.position = 0.0
                self.paused = False
                self.locked_by = None
            else:
                return False
            self.buffer_hold = None  # a deliberate command wins over a hold
            self.set_at = now
            self.set_by = member_id
            self.seq += 1
            self.command_times.append(now)
            self.command_times = [t for t in self.command_times
                                  if now - t <= 60.0]
            return True

    # -- persistence (used by the standalone relay) ------------------------

    def state_dict(self):
        """Serializable playback state. Members are deliberately not
        included — they re-poll and auto-rejoin within seconds."""
        with self.lock:
            return {'code': self.room_code,
                    'item': dict(self.item) if self.item else None,
                    'position': self.position,
                    'paused': self.paused,
                    'speed': self.speed,
                    'set_at': self.set_at,
                    'seq': self.seq}

    @classmethod
    def from_state(cls, data):
        room = cls(str(data.get('code') or ''))
        item = data.get('item')
        room.item = dict(item) if item else None
        room.position = float(data.get('position') or 0.0)
        room.paused = bool(data.get('paused'))
        room.speed = float(data.get('speed') or 1.0)
        room.set_at = float(data.get('set_at') or time.time())
        room.seq = int(data.get('seq') or 0)
        # locks and holds reference member ids that no longer exist
        room.locked_by = None
        room.buffer_hold = None
        return room

    def set_art(self, member_id, content_type, data):
        """Store cover art for the current item. The id is opaque —
        deriving it from the room code would leak the code on a page
        that deliberately masks it."""
        with self.lock:
            if member_id not in self.members:
                return None
            art_id = uuid.uuid4().hex[:16]
            self.art = (art_id, content_type, data)
            return art_id

    def get_art(self, art_id):
        art = self.art
        if art and art[0] == art_id:
            return art[1], art[2]
        return None, None

    def snapshot(self):
        now = time.time()
        with self.lock:
            self._prune()
            expected = self.position
            if self.item and not self.paused:
                expected += max(0.0, now - self.set_at) * (self.speed or 1.0)
            names = {mid: m['name'] for mid, m in self.members.items()}
            return {
                'seq': self.seq,
                'item': dict(self.item) if self.item else None,
                'position': self.position,
                'paused': self.paused,
                'speed': self.speed,
                'set_at': self.set_at,
                'set_by': self.set_by,
                'locked_by': self.locked_by,
                # names, never ids — the dashboard is world-readable
                'locked_by_name': names.get(self.locked_by),
                'buffer_hold_name': names.get(self.buffer_hold),
                'buffer_hold_since': (self.buffer_hold_since
                                      if self.buffer_hold else 0.0),
                'art_id': self.art[0] if self.art else None,
                'commands_per_min': len(self.command_times),
                'corrections': sum(m.get('corrections') or 0
                                   for m in self.members.values()),
                'members': [
                    {
                        'name': m['name'],
                        'position': m['position'],
                        'paused': m['paused'],
                        'file': m['file'],
                        'caching': m.get('caching', False),
                        'on_item': m.get('on_item', False),
                        'age': max(0.0, now - m['last_seen']),
                        'corrections': m.get('corrections') or 0,
                        # drift only means something on the party's item
                        'drift': (round(float(m['position']) - expected, 2)
                                  if m.get('on_item') and self.item
                                  else None),
                        'is_owner': mid == self.set_by,
                        'is_host': bool(self.locked_by) and
                        mid == self.locked_by,
                    }
                    for mid, m in self.members.items()
                ],
            }


    # What members get back from /join, /poll and /command: only what the
    # apps read. The dashboard keeps the full snapshot() (/status.json);
    # this leaves out its fields (each member's file, position, age,
    # corrections, owner/host flags; locks and holds by name, command and
    # correction counts, art id), which made up most of a poll's reply.
    # Times are rounded to 1 ms: random trailing digits don't compress.
    CLIENT_MEMBER_KEYS = ('name', 'paused', 'caching', 'on_item', 'drift')


def client_view(room):
    snap = room.snapshot()
    return {
        'seq': snap['seq'],
        'item': snap['item'],
        'position': round(float(snap['position']), 3),
        'paused': snap['paused'],
        'speed': snap['speed'],
        'set_at': round(float(snap['set_at']), 3),
        'set_by': snap['set_by'],
        'members': [{k: m[k] for k in RoomState.CLIENT_MEMBER_KEYS}
                    for m in snap['members']],
    }


class _Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'WatchParty'

    def version_string(self):
        return self.server_version   # not "WatchParty/1.0 Python/3.x.y"

    # the RelayServer sets this on the handler class
    room = None
    show_codes = False  # full room codes on /status (they're the tokens)

    # a connection silent this long is dropped (StreamRequestHandler sets it
    # on the socket); members poll every second
    timeout = SOCKET_TIMEOUT

    def log_message(self, fmt, *args):  # silence per-request stderr noise
        pass

    def client_ip(self):
        """The client's address, or None for this machine itself (not
        limited: the hosting Kodi, a local test). Behind a reverse proxy
        or tunnel on this machine or the LAN (cloudflared, nginx) every
        request comes from the proxy, so its forwarded address counts:
        Cloudflare's CF-Connecting-IP, X-Real-IP, or the address the proxy
        appended last to X-Forwarded-For (earlier ones are the client's
        own say)."""
        peer = self.client_address[0] if self.client_address else ''
        try:
            addr = ipaddress.ip_address(peer)
        except ValueError:
            return peer or None
        if addr.is_loopback or addr.is_private:
            forwarded = (self.headers.get('CF-Connecting-IP')
                         or self.headers.get('X-Real-IP')
                         or (self.headers.get('X-Forwarded-For') or '').split(',')[-1])
            forwarded = (forwarded or '').strip()
            if forwarded:
                return forwarded
        return None if addr.is_loopback else peer

    def _limiters(self):
        server = getattr(self, 'server', None)
        if not hasattr(server, 'bad_codes'):
            # a handler driven without _ClosingServer (tests): limits off
            return None, None
        return server.bad_codes, server.joins

    def find_room(self, code, ip):
        """lookup_room, refusing a client that has guessed too many wrong
        codes: a RoomState, or an error string."""
        bad_codes, _ = self._limiters()
        if ip and bad_codes and bad_codes.blocked(ip):
            return 'too many wrong room codes, try again later'
        room = self.lookup_room(code)
        if not isinstance(room, RoomState) and ip and bad_codes:
            bad_codes.hit(ip)
        return room

    def iter_rooms(self):
        """[(code, RoomState), ...] for the dashboard. The embedded relay
        has one room; the standalone registry overrides this."""
        room = self.room
        return [(room.room_code, room)] if room is not None else []

    def lookup_room(self, code):
        """Map a room code to a RoomState, or an error string to reject.

        The embedded (in-Kodi) relay hosts exactly one room; the
        standalone relay overrides this with a multi-room registry.
        """
        room = self.room
        if room is not None and code == room.room_code:
            return room
        return 'wrong room code'

    # Replies worth compressing: a poll's room state is ~1.2-2.3 KB of JSON
    # (mostly the member list) and gzips to ~0.45-0.55 KB. Clients that say
    # Accept-Encoding: gzip get it compressed (the Android app's
    # HttpURLConnection and browsers do by themselves; the Kodi addon asks);
    # older clients get it as before.
    COMPRESS_MIN = 256
    COMPRESSIBLE = ('application/json', 'text/', 'application/javascript',
                    'image/svg+xml')

    def _accepts_gzip(self):
        for part in (self.headers.get('Accept-Encoding') or '').split(','):
            coding, _, params = part.strip().partition(';')
            if coding.strip().lower() in ('gzip', '*'):
                return params.replace(' ', '') not in ('q=0', 'q=0.0',
                                                       'q=0.00', 'q=0.000')
        return False

    def _write(self, code, content_type, body, headers=()):
        """Send a whole response, gzipped when it's worth it and the
        client takes it."""
        gzipped = (len(body) >= self.COMPRESS_MIN
                   and content_type.startswith(self.COMPRESSIBLE)
                   and self._accepts_gzip())
        if gzipped:
            body = gzip.compress(body, compresslevel=6)
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        if content_type.startswith(self.COMPRESSIBLE):
            self.send_header('Vary', 'Accept-Encoding')
        if gzipped:
            self.send_header('Content-Encoding', 'gzip')
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _send(self, code, obj):
        if isinstance(obj.get('server_time'), float):
            obj = dict(obj, server_time=round(obj['server_time'], 3))
        self._write(code, 'application/json',
                    json.dumps(obj).encode('utf-8'))

    def _read_body(self):
        """The request's JSON object, or None (then the connection closes:
        an unread or bad body can't be skipped reliably)."""
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY:
            self.close_connection = True
            return None
        try:
            data = json.loads(self.rfile.read(length).decode('utf-8'))
        except Exception:
            self.close_connection = True
            return None
        return data if isinstance(data, dict) else None

    def _send_file(self, path, content_type, cache='no-cache'):
        try:
            with open(path, 'rb') as f:
                body = f.read()
        except OSError:
            self._send(404, {'ok': False, 'error': 'not found'})
            return
        self._write(200, content_type, body, [('Cache-Control', cache)])

    def _send_remote(self, path):
        """/remote and its files (no directory walking: a name, or one
        folder and a name, with a known extension)."""
        name = path[len('/remote/'):] if path.startswith('/remote/') else 'remote.html'
        ext = os.path.splitext(name)[1]
        if not REMOTE_FILE_RE.match(name) or ext not in REMOTE_TYPES:
            self._send(404, {'ok': False, 'error': 'not found'})
            return
        shared = name in REMOTE_SHARED or (name.startswith('fonts/') and ext == '.ttf')
        for folder, shared_only in REMOTE_DIRS:
            found = os.path.join(folder, *name.split('/'))
            if (shared or not shared_only) and os.path.isfile(found):
                self._send_file(found, REMOTE_TYPES[ext],
                                'max-age=86400' if ext in ('.ttf', '.png') else 'no-cache')
                return
        self._send(404, {'ok': False, 'error': 'not found'})

    def _remote_fetch(self, room, data, now):
        """A JustWatch or HBO Max request from the remote page, made here
        (members only, and only those URLs: see REMOTE_FETCH)."""
        member_id = str(data.get('member_id') or '')
        with room.lock:
            member = member_id in room.members
        if not member:
            self._send(410, {'ok': False, 'error': 'not a member', 'server_time': now})
            return
        url = str(data.get('url') or '')
        method = str(data.get('method') or 'GET').upper()
        if not any(m == method and rx.match(url) for m, rx in REMOTE_FETCH):
            self._send(403, {'ok': False, 'error': 'not an allowed address', 'server_time': now})
            return
        body = data.get('body')
        headers = dict(REMOTE_FETCH_HEADERS)
        if method == 'POST':
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(
            url, data=str(body).encode('utf-8') if method == 'POST' and body is not None else None,
            headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status, text = resp.status, resp.read(MAX_REMOTE_FETCH)
                content_type = resp.headers.get('Content-Type') or ''
        except urllib.error.HTTPError as e:
            status, text, content_type = e.code, e.read(MAX_REMOTE_FETCH), e.headers.get('Content-Type') or ''
        except Exception as e:
            self._send(502, {'ok': False, 'error': 'fetch failed: %s' % e, 'server_time': now})
            return
        self._send(200, {'ok': True, 'status': status, 'content_type': content_type,
                         'body': text.decode('utf-8', 'replace'), 'server_time': time.time()})

    def _send_invite(self, room):
        host = (self.headers.get('X-Forwarded-Host') or self.headers.get('Host') or '').strip()
        if not INVITE_ROOM_RE.match(room) or not INVITE_HOST_RE.match(host):
            self._send(404, {'ok': False, 'error': 'not found'})
            return
        https = (self.headers.get('X-Forwarded-Proto') or '').lower() == 'https'
        relay = ('https://' + host) if https else host
        android = 'android' in (self.headers.get('User-Agent') or '').lower()
        base = ('https://' if https else 'http://') + host
        self._write(200, 'text/html; charset=utf-8',
                    invite_page(room.upper(), relay, android, base).encode('utf-8'),
                    [('Cache-Control', 'no-store')])

    def do_GET(self):
        path = self.path.split('?', 1)[0]
        if path == '/remote' or path.startswith('/remote/'):
            self._send_remote(path)
        elif path == '/ping':
            self._send(200, {'ok': True, 'app': 'watchparty',
                             'protocol': PROTOCOL_VERSION,
                             'server_time': time.time()})
        elif path in ('/', '/status'):
            # the dashboard is the landing page: typing the relay's
            # address into a browser should show the party, not JSON
            self._write(200, 'text/html; charset=utf-8',
                        DASH_HTML.encode('utf-8'))
        elif path.startswith('/join/'):
            self._send_invite(path[len('/join/'):].strip('/'))
        elif path == '/status.json':
            self._send(200, {'ok': True,
                             'rooms': rooms_stats(self.iter_rooms(),
                                                  self.show_codes),
                             'protocol': PROTOCOL_VERSION,
                             'uptime': time.time() - START_TIME,
                             'server_time': time.time()})
        elif path.startswith('/art/'):
            art_id = path[len('/art/'):]
            for _code, room in self.iter_rooms():
                content_type, data = room.get_art(art_id)
                if data:
                    self.send_response(200)
                    self.send_header('Content-Type', content_type)
                    self.send_header('Content-Length', str(len(data)))
                    # ids are per upload, so this can cache hard
                    self.send_header('Cache-Control', 'max-age=3600')
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self._send(404, {'ok': False, 'error': 'no art'})
        elif path == '/icon.png':
            # the addon's icon, or the extension's; with neither, the
            # page falls back to a drawn mark
            body = None
            for icon in ICON_PATHS:
                try:
                    with open(icon, 'rb') as f:
                        body = f.read()
                    break
                except OSError:
                    continue
            if body is None:
                self._send(404, {'ok': False, 'error': 'no icon'})
                return
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'max-age=86400')
            self.end_headers()
            self.wfile.write(body)
        else:
            self._send(404, {'ok': False, 'error': 'not found'})

    def _handle_art_upload(self):
        """Raw image bytes from the announcer — kept out of the JSON
        path because artwork is far larger than a control message."""
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_ART:
            self._send(413, {'ok': False, 'error': 'bad art size'})
            return
        room = self.find_room(str(self.headers.get('X-Room') or ''), self.client_ip())
        if not isinstance(room, RoomState):
            # drain so the connection can be reused
            self.rfile.read(length)
            self._send(403, {'ok': False, 'error': room or 'wrong room'})
            return
        content_type = self.headers.get('Content-Type') or ''
        if not content_type.startswith('image/'):
            self.rfile.read(length)
            self._send(400, {'ok': False, 'error': 'not an image'})
            return
        data = self.rfile.read(length)
        art_id = room.set_art(str(self.headers.get('X-Member') or ''),
                              content_type, data)
        if not art_id:
            self._send(410, {'ok': False, 'error': 'not a member'})
            return
        self._send(200, {'ok': True, 'art': '/art/' + art_id,
                         'server_time': time.time()})

    def do_POST(self):
        try:
            self._post()
        except (ConnectionError, socket.timeout):
            self.close_connection = True
        except Exception:
            # a request the relay didn't expect: answer it, never drop the
            # member's connection with a traceback
            self.close_connection = True
            try:
                self._send(400, {'ok': False, 'error': 'bad request'})
            except Exception:
                pass

    def _post(self):
        if self.path.split('?', 1)[0] == '/art':
            self._handle_art_upload()
            return
        data = self._read_body()
        if data is None:
            self._send(400, {'ok': False, 'error': 'bad request'})
            return
        ip = self.client_ip()
        room = self.find_room(str(data.get('room') or ''), ip)
        if not isinstance(room, RoomState):
            limited = room.startswith('too many')
            self._send(429 if limited else 403, {'ok': False,
                                                 'error': room or 'wrong room code'})
            return

        now = time.time()
        if self.path == '/remote/fetch':
            self._remote_fetch(room, data, now)
            return
        if self.path == '/join':
            _, joins = self._limiters()
            if ip and joins and not joins.hit(ip):
                self._send(429, {'ok': False, 'error': 'too many joins, try again later'})
                return
            member_id = room.join(str(data.get('name') or '')[:64])
            self._send(200, {'ok': True, 'member_id': member_id,
                             'protocol': PROTOCOL_VERSION,
                             'state': client_view(room), 'server_time': now})
            return

        member_id = str(data.get('member_id') or '')
        if self.path == '/leave':
            room.leave(member_id)
            self._send(200, {'ok': True, 'server_time': now})
        elif self.path == '/command':
            result = room.command(member_id, str(data.get('cmd') or ''), data)
            if result == 'locked':
                self._send(403, {'ok': False,
                                 'error': 'controls are locked by the host',
                                 'server_time': now})
                return
            if not result:
                self._send(400, {'ok': False, 'error': 'bad command',
                                 'server_time': now})
                return
            self._send(200, {'ok': True, 'state': client_view(room),
                             'server_time': now})
        elif self.path == '/poll':
            if not room.touch(member_id,
                              position=data.get('position'),
                              paused=data.get('paused'),
                              file=data.get('file'),
                              caching=data.get('caching'),
                              on_item=data.get('on_item'),
                              corrections=data.get('corrections')):
                self._send(410, {'ok': False, 'error': 'not a member',
                                 'server_time': now})
                return
            room.buffer_check()
            self._send(200, {'ok': True, 'state': client_view(room),
                             'server_time': now})
        else:
            self._send(404, {'ok': False, 'error': 'not found'})


class _ClosingServer(ThreadingHTTPServer):
    """A ThreadingHTTPServer whose server_close() also ends the kept-alive
    connections. shutdown() only stops accepting new ones: each open one
    has its own handler thread, which would go on answering its member
    (the app, the browser extension, Kodi) after the Kodi host stopped
    hosting the party.

    request_queue_size: connections waiting to be accepted. socketserver's
    default is 5, and when many members connect at once (everyone
    reconnecting after a relay restart) the rest were reset: a load test
    with 1000 members joining together lost 687 of them.
    """
    daemon_threads = True
    request_queue_size = 512

    def __init__(self, *args, **kwargs):
        self._open = {}      # request -> the address counted for it, or None
        self._per_ip = collections.Counter()
        self._open_lock = threading.Lock()
        self.bad_codes = RateLimiter(BAD_CODE_LIMIT, LIMIT_WINDOW)
        self.joins = RateLimiter(JOIN_LIMIT, LIMIT_WINDOW)
        super().__init__(*args, **kwargs)

    @staticmethod
    def _peer(client_address):
        """The address counted against MAX_CONN_PER_IP, or None: this
        machine (the hosting Kodi, a reverse proxy or tunnel here) isn't."""
        try:
            addr = ipaddress.ip_address(client_address[0])
        except (ValueError, TypeError, IndexError):
            return None
        return None if addr.is_loopback else str(addr)

    def process_request(self, request, client_address):
        peer = self._peer(client_address)
        with self._open_lock:
            if peer and self._per_ip[peer] >= MAX_CONN_PER_IP:
                refused = True
            else:
                refused = False
                self._open[request] = peer
                if peer:
                    self._per_ip[peer] += 1
        if refused:
            self.shutdown_request(request)
            return
        try:
            request.settimeout(SOCKET_TIMEOUT)
        except OSError:
            pass
        super().process_request(request, client_address)

    def handle_error(self, request, client_address):
        """A client that dropped or went silent (a reset, the socket
        timeout) is routine: no traceback for it."""
        import sys
        if isinstance(sys.exc_info()[1], (ConnectionError, socket.timeout)):
            return
        super().handle_error(request, client_address)

    def shutdown_request(self, request):
        with self._open_lock:
            if request in self._open:
                peer = self._open.pop(request)
                if peer and self._per_ip[peer] > 0:
                    self._per_ip[peer] -= 1
                    if not self._per_ip[peer]:
                        del self._per_ip[peer]
        super().shutdown_request(request)

    def server_close(self):
        super().server_close()
        with self._open_lock:
            still_open = list(self._open)
        for sock in still_open:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class RelayServer:
    """Owns the HTTP server and its serve_forever thread."""

    def __init__(self, port, room_code):
        self.room = RoomState(room_code)
        handler = type('BoundHandler', (_Handler,), {'room': self.room})
        self._httpd = _ClosingServer(('0.0.0.0', port), handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        name='watchparty-relay', daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        try:
            self._httpd.shutdown()
            self._httpd.server_close()
        except Exception:
            pass
        self._thread.join(timeout=5)
