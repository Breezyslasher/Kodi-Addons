"""Apple Music web endpoints.

Verified by the recon workflow (.github/workflows/applemusic-recon.yml):
  * the Apple TV web developer token, read from tv.apple.com's page, is
    accepted by amp-api.music.apple.com (its claims allow any apple.com
    origin); music.apple.com's own token was not found in its page or bundle
  * the catalogue endpoints used below answer with that token alone
  * webPlayback without a user token fails with failureType 2002

From gamdl's source (glomatico/gamdl, 3.x, gamdl/api/apple_music.py):
  * webPlayback / acquireWebPlaybackLicense on play.itunes.apple.com
  * the request bodies, and the media-user-token sent as a cookie
"""

import json
import re
import time

import requests

from . import kodiutils

AMP = "https://amp-api.music.apple.com"
ORIGIN = "https://music.apple.com"
PLAY = "https://play.itunes.apple.com/WebObjects/MZPlay.woa/wa/"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
TOKEN_FILE = "token.json"
# gamdl's pattern for the token in music.apple.com's index bundle.
MUSIC_TOKEN_RE = re.compile(r'"(eyJ[A-Za-z0-9\-_]+\.eyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+)"')
TV_TOKEN_RE = re.compile(r'"developerToken"\s*:\s*"([A-Za-z0-9_.\-]{20,})"')


class AppleMusicError(Exception):
    pass


APPLETV_SESSION = "special://profile/addon_data/plugin.video.appletv/session.json"
_logged_source = []


def _appletv_token():
    """The media-user-token the Apple TV addon's Apple ID sign-in saved
    (its auth.authorize_media stores it in session.json, tokens.media_user_token).
    It is minted for the tv flow; whether Apple Music accepts it is what the
    test build finds out."""
    try:
        import xbmcvfs
        path = xbmcvfs.translatePath(APPLETV_SESSION)
        with open(path, "r", encoding="utf-8") as handle:
            return ((json.load(handle).get("tokens") or {}).get("media_user_token") or "").strip()
    except Exception:
        return ""


def media_user_token():
    own = kodiutils.get_setting("media_user_token", "").strip()
    tok, source = (own, "this addon's setting") if own else (_appletv_token(), "the Apple TV addon's sign-in")
    if tok and not _logged_source:
        _logged_source.append(source)
        kodiutils.log("media-user-token from %s" % source)
    return tok


class Api:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self._sf = None

    # -- tokens ----------------------------------------------------------

    def _scrape_token(self):
        try:
            page = self.s.get(ORIGIN, timeout=20).text
            for path in re.findall(r'/(assets/index[~-][^/"]+\.js)', page):
                m = MUSIC_TOKEN_RE.search(self.s.get(ORIGIN + "/" + path, timeout=30).text)
                if m:
                    kodiutils.log("Developer token: music.apple.com bundle")
                    return m.group(1)
        except Exception as exc:
            kodiutils.log("music.apple.com token scrape failed: %s" % exc)
        page = self.s.get("https://tv.apple.com", headers={"Accept": "text/html"}, timeout=20).text
        m = TV_TOKEN_RE.search(page)
        if m:
            kodiutils.log("Developer token: tv.apple.com page")
            return m.group(1)
        raise AppleMusicError("No developer token found")

    def token(self, refresh=False):
        cached = kodiutils.read_json(TOKEN_FILE, {}) or {}
        if not refresh and cached.get("token") and cached.get("until", 0) > time.time():
            return cached["token"]
        tok = self._scrape_token()
        # Re-read daily; the token itself lasts months.
        kodiutils.write_json(TOKEN_FILE, {"token": tok, "until": time.time() + 86400})
        return tok

    def headers(self, user=False, json_body=False):
        h = {"Authorization": "Bearer " + self.token(), "Origin": ORIGIN,
             "Referer": ORIGIN + "/"}
        mut = media_user_token()
        if user and mut:
            h["Cookie"] = "media-user-token=" + mut
            h["media-user-token"] = mut
        if json_body:
            h["Content-Type"] = "application/json"
        return h

    # -- AMP API ---------------------------------------------------------

    def get(self, path, params=None, user=False):
        url = path if path.startswith("http") else AMP + path
        resp = self.s.get(url, params=params, headers=self.headers(user), timeout=30)
        if resp.status_code == 401:
            self.token(refresh=True)
            resp = self.s.get(url, params=params, headers=self.headers(user), timeout=30)
        if resp.status_code != 200:
            kodiutils.log_error("GET %s -> HTTP %s %s" % (path.split("?")[0], resp.status_code, resp.text[:200]))
            raise AppleMusicError("HTTP %s" % resp.status_code)
        return resp.json()

    def get_all(self, path, params=None, user=False, pages=5):
        """data[] across up to `pages` pages, following Apple's `next`."""
        out = []
        data = self.get(path, params, user)
        out.extend(data.get("data", []))
        while data.get("next") and pages > 1:
            pages -= 1
            data = self.get(data["next"], None, user)
            out.extend(data.get("data", []))
        return out

    def storefront(self):
        if self._sf:
            return self._sf
        sf = kodiutils.get_setting("storefront", "auto").strip().lower() or "auto"
        if sf == "auto":
            sf = "us"
            if media_user_token():
                try:
                    sf = self.get("/v1/me/storefront", user=True)["data"][0]["id"]
                except Exception as exc:
                    kodiutils.log_error("Storefront lookup failed, using us: %s" % exc)
        self._sf = sf
        return sf

    def cat(self, path):
        return "/v1/catalog/%s%s" % (self.storefront(), path)

    def search(self, term):
        return self.get(self.cat("/search"), {
            "term": term, "types": "songs,albums,artists,playlists", "limit": 25}).get("results", {})

    def charts(self):
        return self.get(self.cat("/charts"), {"types": "songs,albums,playlists", "limit": 50}).get("results", {})

    def album_tracks(self, album_id, library=False):
        if library:
            return self.get_all("/v1/me/library/albums/%s/tracks" % album_id, user=True)
        return self.get_all(self.cat("/albums/%s/tracks" % album_id))

    def playlist_tracks(self, playlist_id, library=False):
        if library:
            return self.get_all("/v1/me/library/playlists/%s/tracks" % playlist_id, user=True, pages=10)
        return self.get_all(self.cat("/playlists/%s/tracks" % playlist_id), pages=10)

    def artist_albums(self, artist_id):
        return self.get_all(self.cat("/artists/%s/albums" % artist_id))

    def library(self, kind):
        return self.get_all("/v1/me/library/%s" % kind, {"limit": 100}, user=True, pages=5)

    def song(self, song_id):
        return self.get(self.cat("/songs/%s" % song_id))["data"][0]

    # -- playback (gamdl's flow) ----------------------------------------

    def web_playback(self, item_id, is_library):
        body = {"universalLibraryId": item_id} if is_library else {"salableAdamId": item_id}
        body["language"] = "en-US"
        resp = self.s.post(PLAY + "webPlayback", json=body,
                           headers=self.headers(user=True, json_body=True), timeout=30)
        try:
            data = resp.json()
        except ValueError:
            raise AppleMusicError("webPlayback HTTP %s, not JSON" % resp.status_code)
        if data.get("failureType") or "songList" not in data:
            kodiutils.log_error("webPlayback failed: HTTP %s failureType=%s message=%s keys=%s" % (
                resp.status_code, data.get("failureType"), data.get("customerMessage"), list(data)))
            raise AppleMusicError(data.get("customerMessage") or "webPlayback failed")
        return data

    def license(self, challenge_b64, uri, adam_id, is_library):
        resp = self.s.post(PLAY + "acquireWebPlaybackLicense", json={
            "challenge": challenge_b64,
            "key-system": "com.widevine.alpha",
            "uri": uri,
            "adamId": adam_id,
            "isLibrary": bool(is_library),
            "user-initiated": True,
        }, headers=self.headers(user=True, json_body=True), timeout=30)
        try:
            data = resp.json()
        except ValueError:
            raise AppleMusicError("licence HTTP %s, not JSON" % resp.status_code)
        if data.get("status") != 0 or not data.get("license"):
            kodiutils.log_error("Licence refused: HTTP %s %s" % (
                resp.status_code, json.dumps({k: v for k, v in data.items() if k != "license"})[:300]))
            raise AppleMusicError("licence refused")
        return data["license"]
