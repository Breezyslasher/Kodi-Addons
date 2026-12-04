"""Local playlist and licence proxy between InputStream Adaptive and Apple.

  /master.m3u8  a one-variant master around the song's playlist, since the
                webPlayback asset is a media playlist (gamdl reads its keys
                directly) and ISA's HLS support starts from a master
  /media.m3u8   the song's playlist, rewritten for ISA:
                  - Widevine key lines get a full PSSH and a KEYID (the
                    Apple TV addon found ISA needs both from Apple's keys)
                  - the prefetch placeholder key and FairPlay/PlayReady
                    lines are dropped; the song's key covers every segment
                  - the init segment is routed through /init
                  - relative URIs are made absolute
  /init         the init segment, with an all-zero tenc key id replaced by
                the real one (the Apple TV addon's "kNoKey" fix)
  /license      wraps ISA's raw Widevine challenge in Apple's JSON body
                (gamdl's acquireWebPlaybackLicense call) and returns the
                decoded licence

Everything it does is logged, since this is a test build.
"""

import base64
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests

from . import kodiutils
from .api import Api, UA

PORT = 57813
WV = "urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"
WV_SYSTEM_ID = bytes.fromhex("edef8ba979d64acea3c827dcd51d21ed")

_KEYS = {}            # kid hex -> the key URI exactly as Apple sent it
_LOCK = threading.Lock()


def base():
    return "http://127.0.0.1:%d" % PORT


def master_url(asset_url, adam_id, is_library):
    return "%s/master.m3u8?u=%s&adam=%s&lib=%d" % (base(), quote(asset_url, safe=""),
                                                   quote(adam_id, safe=""), 1 if is_library else 0)


def license_url(adam_id, is_library):
    return "%s/license?adam=%s&lib=%d" % (base(), quote(adam_id, safe=""), 1 if is_library else 0)


def _apple(url):
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return host == "apple.com" or host.endswith(".apple.com")


def pssh_and_kid(uri):
    """(pssh box bytes, kid hex) from a Widevine key's data: URI.

    The payload is either a whole PSSH box or, as gamdl's reconstruct_pssh
    handles, just the key id (30 bytes or fewer)."""
    payload = uri.split(",")[-1]
    raw = base64.b64decode(kodiutils.b64_padded(payload))
    if len(raw) > 30:
        i = raw.find(b"\x12\x10")
        kid = raw[i + 2:i + 18].hex() if i >= 0 and len(raw) >= i + 18 else None
        return raw, kid
    kid = raw[-16:]
    data = b"\x08\x01\x12\x10" + kid
    box = b"pssh" + b"\x00\x00\x00\x00" + WV_SYSTEM_ID + len(data).to_bytes(4, "big") + data
    return (len(box) + 4).to_bytes(4, "big") + box, kid.hex()


def patch_tenc(data, kid_hex):
    """Replace an all-zero default_KID in any tenc box with kid_hex."""
    patched = 0
    out = bytearray(data)
    pos = out.find(b"tenc")
    while pos >= 0:
        k = pos + 12          # 'tenc' + version/flags(4) + reserved(1) + crypt/skip(1) + protected(1) + iv size(1)
        if len(out) >= k + 16 and out[k:k + 16] == b"\x00" * 16 and kid_hex:
            out[k:k + 16] = bytes.fromhex(kid_hex)
            patched += 1
        elif len(out) >= k + 16:
            kodiutils.log("tenc key id left as %s (patch kid %s)" % (bytes(out[k:k + 16]).hex(), kid_hex))
        pos = out.find(b"tenc", pos + 4)
    return bytes(out), patched


class Handler(BaseHTTPRequestHandler):
    api = None

    def log_message(self, *args):
        pass

    def _q(self):
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def _reply(self, code, body=b"", ctype="application/octet-stream", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        q = self._q()
        target = q.get("u", "")
        if not _apple(target):
            return self._reply(403)
        try:
            if path == "/master.m3u8":
                child = "%s/media.m3u8?u=%s" % (base(), quote(target, safe=""))
                text = ("#EXTM3U\n#EXT-X-INDEPENDENT-SEGMENTS\n"
                        '#EXT-X-STREAM-INF:BANDWIDTH=280000,CODECS="mp4a.40.2"\n%s\n' % child)
                return self._reply(200, text.encode(), "application/vnd.apple.mpegurl")
            if path == "/media.m3u8":
                return self._media(target)
            if path == "/init":
                return self._init(target, q.get("kid"))
        except Exception as exc:
            kodiutils.log_error("Proxy %s failed: %r" % (path, exc))
            return self._reply(502)
        return self._reply(404)

    def _media(self, target):
        resp = requests.get(target, headers={"User-Agent": UA}, timeout=30)
        kodiutils.log("Song playlist: HTTP %s, %d bytes" % (resp.status_code, len(resp.text)))
        if resp.status_code != 200:
            return self._reply(resp.status_code)
        lines = resp.text.splitlines()
        # The song's own key, declared where the first key line was. Apple
        # puts segment 1 under a prefetch key (skd://.../P000000000/s1/e1,
        # whose key id is zero in its first 8 bytes and spells "s1/e1");
        # gamdl skips that placeholder and decrypts the whole file with the
        # song's key, so ISA is given the song's key for every segment.
        real = []
        for line in lines:
            s = line.strip()
            if s.startswith("#EXT-X-KEY") and 'KEYFORMAT="%s"' % WV in s:
                uri = re.search(r'URI="([^"]+)"', s).group(1)
                pssh, this_kid = pssh_and_kid(uri)
                placeholder = not this_kid or this_kid.startswith("0" * 16)
                kodiutils.log("Widevine key %s%s" % (this_kid, " (prefetch placeholder, skipped)" if placeholder else ""))
                if not placeholder and this_kid not in [k for k, _, _ in real]:
                    real.append((this_kid, uri, s))
        out, kid, emitted, dropped = [], None, set(), 0
        for line in lines:
            s = line.strip()
            if s.startswith("#EXT-X-KEY") or s.startswith("#EXT-X-SESSION-KEY"):
                dropped += 1
                if not kid and real:
                    kid = real[0][0]
                elif 'KEYFORMAT="%s"' % WV in s:
                    this_kid = pssh_and_kid(re.search(r'URI="([^"]+)"', s).group(1))[1]
                    if this_kid in emitted or not any(k == this_kid for k, _, _ in real):
                        continue
                    kid = this_kid
                else:
                    continue
                if kid in emitted:
                    continue
                emitted.add(kid)
                key_uri, key_line = next((u, l) for k, u, l in real if k == kid)
                with _LOCK:
                    _KEYS[kid] = key_uri
                pssh = pssh_and_kid(key_uri)[0]
                new_uri = "data:text/plain;base64," + base64.b64encode(pssh).decode()
                fixed = re.sub(r'URI="[^"]+"', 'URI="%s"' % new_uri, key_line)
                if "KEYID=" not in fixed:
                    fixed += ",KEYID=0x" + kid
                out.append(fixed)
                continue
            if s.startswith("#EXT-X-MAP"):
                m = re.search(r'URI="([^"]+)"', s)
                if m:
                    init = "%s/init?u=%s&kid=%s" % (base(), quote(urljoin(target, m.group(1)), safe=""), kid or "")
                    s = s.replace(m.group(0), 'URI="%s"' % init)
                out.append(s)
                continue
            if s and not s.startswith("#"):
                out.append(urljoin(target, s))
                continue
            out.append(line)
        kodiutils.log("Song playlist rewritten: Widevine key(s) %s, %d original key line(s) replaced"
                      % (sorted(emitted), dropped))
        self._reply(200, "\n".join(out).encode() + b"\n", "application/vnd.apple.mpegurl")

    def _init(self, target, kid):
        headers = {"User-Agent": UA}
        if self.headers.get("Range"):
            headers["Range"] = self.headers["Range"]
        resp = requests.get(target, headers=headers, timeout=30)
        data, patched = patch_tenc(resp.content, kid)
        kodiutils.log("Init segment: HTTP %s, %d bytes, range %s, patched %d tenc key id(s)"
                      % (resp.status_code, len(data), headers.get("Range"), patched))
        extra = {}
        if resp.headers.get("Content-Range"):
            extra["Content-Range"] = resp.headers["Content-Range"]
        self._reply(resp.status_code, data, resp.headers.get("Content-Type", "audio/mp4"), extra)

    def do_POST(self):
        if urlparse(self.path).path != "/license":
            return self._reply(404)
        q = self._q()
        challenge = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with _LOCK:
            keys = dict(_KEYS)
        uri = None
        for kid, key_uri in keys.items():
            if bytes.fromhex(kid) in challenge:
                uri = key_uri
                kodiutils.log("Licence challenge (%d bytes) for key %s" % (len(challenge), kid))
                break
        if not uri and keys:
            kid, uri = list(keys.items())[-1]
            kodiutils.log("Licence challenge (%d bytes): no known key id in it, using %s" % (len(challenge), kid))
        if not uri:
            kodiutils.log_error("Licence challenge with no Widevine key seen in the playlist")
            return self._reply(500)
        try:
            lic = Handler.api.license(base64.b64encode(challenge).decode(), uri,
                                      q.get("adam", ""), q.get("lib") == "1")
        except Exception as exc:
            kodiutils.log_error("Licence failed: %s" % exc)
            return self._reply(500)
        body = base64.b64decode(lic)
        kodiutils.log("Licence OK, %d bytes" % len(body))
        self._reply(200, body)


class Proxy:
    def __init__(self):
        self.server = None

    def start(self):
        Handler.api = Api()
        self.server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        kodiutils.log("Proxy listening on %s" % base())

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
