#!/usr/bin/env python3
"""Apple Music recon for a future plugin.audio.applemusic.

Answers, from a GitHub runner, the questions that block the design:

  1. Where the web player's developer token lives, and what it is (claims only).
  2. Whether the catalogue API (search, songs, albums, playlists, charts,
     genres) answers with that token alone.
  3. Whether the Apple TV web developer token also works on the Music API.
  4. What webPlayback returns without a user token (the error shape).
  5. With APPLE_MUSIC_MUT set (a repo secret, a media-user-token from a
     signed-in music.apple.com session): the library API, the webPlayback
     response shape, and the HLS master's tags (key formats, codecs).

The repository is public, so its logs are public: nothing secret is ever
printed. Tokens are reduced to their claims, stream URLs to their host, and
playlists to their tag names and attribute keys. Research only; never fails.
"""

import base64
import json
import os
import re
import sys
from urllib.parse import urlsplit

import requests

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
ORIGIN = "https://music.apple.com"
AMP = "https://amp-api.music.apple.com"
SF = "us"
JWT_RE = re.compile(r'(eyJh[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,})')

S = requests.Session()
S.headers["User-Agent"] = UA
MUT = (os.environ.get("APPLE_MUSIC_MUT") or "").strip()


def h(title):
    print("\n## " + title)


def claims(token):
    """A JWT's header and payload, never the signature or the token itself."""
    try:
        head, body, _ = token.split(".")
        dec = lambda p: json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        return {"header": dec(head), "payload": dec(body)}
    except Exception as exc:
        return {"error": str(exc)}


def shape(obj, depth=0, max_depth=4):
    """The keys and types of a JSON value, so a response can be described
    without echoing its contents."""
    if depth >= max_depth:
        return type(obj).__name__
    if isinstance(obj, dict):
        return {k: shape(v, depth + 1, max_depth) for k, v in list(obj.items())[:40]}
    if isinstance(obj, list):
        return [shape(obj[0], depth + 1, max_depth), "len=%d" % len(obj)] if obj else []
    return type(obj).__name__


def show(label, resp, max_depth=4):
    print("- %s: HTTP %s (%s)" % (label, resp.status_code, resp.headers.get("content-type", "")))
    try:
        data = resp.json()
    except ValueError:
        print("  body (first 200 chars): %r" % resp.text[:200])
        return None
    print("  shape: " + json.dumps(shape(data, max_depth=max_depth))[:3000])
    return data


def find_dev_token():
    h("1. Developer token (music.apple.com)")
    r = S.get(ORIGIN + "/%s/browse" % SF, timeout=30)
    print("- browse page: HTTP %s, %d bytes" % (r.status_code, len(r.text)))
    m = JWT_RE.search(r.text)
    if m:
        print("- token found inline in the page markup")
        return m.group(1)
    scripts = re.findall(r'src="(/assets/[^"]+\.js)"', r.text)
    print("- page scripts: %s" % scripts)
    for path in scripts:
        js = S.get(ORIGIN + path, timeout=30)
        print("- %s: HTTP %s, %d bytes, 'eyJh' at %s" % (
            path, js.status_code, len(js.text), [mm.start() for mm in re.finditer("eyJh", js.text)][:5]))
        m = JWT_RE.search(js.text)
        if m:
            print("- token found in %s (%d bytes)" % (re.sub(r"-[\w]+\.js$", "-*.js", path), len(js.text)))
            return m.group(1)
    print("- NO developer token found")
    return None


def amp(token, path, params=None, mut=False):
    headers = {"Authorization": "Bearer " + token, "Origin": ORIGIN, "Referer": ORIGIN + "/"}
    if mut:
        headers["media-user-token"] = MUT
    return S.get(AMP + path, params=params, headers=headers, timeout=30)


def catalogue(token):
    h("2. Catalogue API with the developer token alone")
    data = show("search", amp(token, "/v1/catalog/%s/search" % SF, {
        "term": "radiohead", "types": "songs,albums,playlists,artists,stations", "limit": 2}))
    ids = {}
    try:
        res = data["results"]
        for kind in ("songs", "albums", "playlists", "artists", "stations"):
            if res.get(kind, {}).get("data"):
                ids[kind] = res[kind]["data"][0]["id"]
    except Exception:
        pass
    print("- sample ids: %s" % ids)
    if ids.get("songs"):
        d = show("song", amp(token, "/v1/catalog/%s/songs/%s" % (SF, ids["songs"]),
                             {"extend": "extendedAssetUrls"}), max_depth=6)
        try:
            a = d["data"][0]["attributes"]
            print("  playParams: %s" % a.get("playParams"))
            print("  extendedAssetUrls keys: %s" % list((a.get("extendedAssetUrls") or {}).keys()))
            print("  audioTraits: %s" % a.get("audioTraits"))
            ext = a.get("extendedAssetUrls") or {}
            for kind in ("enhancedHls", "plus"):
                if ext.get(kind):
                    print("- extendedAssetUrls.%s (public, from the catalogue):" % kind)
                    describe_master(ext[kind])
        except Exception:
            pass
    if ids.get("albums"):
        show("album + tracks", amp(token, "/v1/catalog/%s/albums/%s" % (SF, ids["albums"]),
                                   {"include": "tracks"}))
    if ids.get("playlists"):
        show("playlist", amp(token, "/v1/catalog/%s/playlists/%s" % (SF, ids["playlists"])))
    if ids.get("stations"):
        show("station", amp(token, "/v1/catalog/%s/stations/%s" % (SF, ids["stations"])))
    show("charts", amp(token, "/v1/catalog/%s/charts" % SF,
                       {"types": "songs,albums,playlists", "limit": 2}))
    show("genres", amp(token, "/v1/catalog/%s/genres" % SF, {"limit": 3}))
    show("browse grouping (web)", amp(token, "/v1/editorial/%s/groupings" % SF,
                                      {"platform": "web", "name": "music"}), max_depth=3)
    return ids


def apple_tv_token():
    r = S.get("https://tv.apple.com", headers={"Accept": "text/html"}, timeout=30)
    m = re.search(r'"developerToken"\s*:\s*"([A-Za-z0-9_.\-]{20,})"', r.text)
    return m.group(1) if m else None


def apple_tv_token_cross_test():
    h("3. Does the Apple TV web token work on the Music API?")
    tok = apple_tv_token()
    if not tok:
        print("- could not read the Apple TV token")
        return
    print("- Apple TV token claims: %s" % json.dumps(claims(tok)))
    show("music search with the Apple TV token",
         amp(tok, "/v1/catalog/%s/search" % SF, {"term": "radiohead", "types": "songs", "limit": 1}),
         max_depth=2)


def web_playback(token, song_id, mut):
    headers = {"Authorization": "Bearer " + token, "Origin": ORIGIN, "Referer": ORIGIN + "/",
               "Content-Type": "application/json"}
    if mut:
        headers["media-user-token"] = MUT
    return S.post("https://play.music.apple.com/WebObjects/MZPlay.woa/wa/webPlayback",
                  json={"salableAdamId": song_id, "language": "en-US"}, headers=headers, timeout=30)


def describe_master(url):
    """Tag names and attribute keys of an HLS playlist, no URIs or values
    that could be replayed."""
    print("  stream host: %s, path ends %s" % (urlsplit(url).netloc, urlsplit(url).path[-20:]))
    r = S.get(url, timeout=30)
    print("  playlist: HTTP %s, %d bytes" % (r.status_code, len(r.text)))
    tags = {}
    for line in r.text.splitlines():
        if not line.startswith("#EXT"):
            continue
        name, _, rest = line.partition(":")
        entry = tags.setdefault(name, {"count": 0, "attrs": {}})
        entry["count"] += 1
        for key, val in re.findall(r'([A-Z0-9\-]+)=("[^"]*"|[^,]*)', rest):
            if key in ("URI",):
                val = "<uri:%s>" % (val.strip('"').split(":")[0])
            vals = entry["attrs"].setdefault(key, set())
            if len(vals) < 8:
                vals.add(val)
    for name, entry in tags.items():
        attrs = {k: sorted(v) for k, v in entry["attrs"].items()}
        print("  %s x%d %s" % (name, entry["count"], json.dumps(attrs)[:800]))
    return r.text


def playback(token, ids):
    song = ids.get("songs")
    if not song:
        return
    h("4. webPlayback without a user token")
    d = show("webPlayback (no MUT)", web_playback(token, song, False), max_depth=3)
    if isinstance(d, dict):
        print("  failureType=%r customerMessage=%r" % (d.get("failureType"), d.get("customerMessage")))
    if not MUT:
        h("5. Signed-in checks skipped (no APPLE_MUSIC_MUT secret)")
        return
    h("5. Signed-in checks (APPLE_MUSIC_MUT)")
    show("library songs", amp(token, "/v1/me/library/songs", {"limit": 1}, mut=True), max_depth=3)
    show("recently played", amp(token, "/v1/me/recent/played", {"limit": 1}, mut=True), max_depth=3)
    show("storefront", amp(token, "/v1/me/storefront", mut=True), max_depth=4)
    data = show("webPlayback (MUT)", web_playback(token, song, True), max_depth=6)
    try:
        item = data["songList"][0]
    except Exception:
        return
    print("  song keys: %s" % list(item.keys()))
    for key in ("hls-key-cert-url", "hls-key-server-url", "widevine-cert-url"):
        if key in item:
            print("  %s host: %s" % (key, urlsplit(item[key]).netloc))
    for asset in item.get("assets", []):
        print("  asset flavor=%s keys=%s" % (asset.get("flavor"), list(asset.keys())))
    hls = item.get("hls-playlist-url")
    if hls:
        print("- hls-playlist-url:")
        describe_master(hls)


def main():
    token = find_dev_token()
    if token:
        print("- claims: %s" % json.dumps(claims(token)))
    else:
        token = apple_tv_token()
        print("- falling back to the Apple TV web token for the checks below")
    ids = catalogue(token) if token else {}
    apple_tv_token_cross_test()
    if token:
        playback(token, ids)
    print("\nMUT secret present: %s" % bool(MUT))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("probe error: %s" % type(exc).__name__)  # not the message: it can hold signed URLs
    sys.exit(0)
