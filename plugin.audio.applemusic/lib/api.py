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
        # Catalogue requests ask for each item's "library" relationship (the
        # recon found catalogue songs have one: /songs/{id}/library answers
        # "No related resources" without a user token, where an unknown
        # relationship is "Invalid Path Value"), so an item already in the
        # library can offer "Remove from library". Needs the user token.
        if path.startswith("/v1/catalog") and media_user_token():
            params = dict(params or {})
            if "?" not in path:
                params.setdefault("relate", "library")
            user = True
        url = path if path.startswith("http") else AMP + path
        resp = self.s.get(url, params=params, headers=self.headers(user), timeout=30)
        if resp.status_code == 401:
            self.token(refresh=True)
            resp = self.s.get(url, params=params, headers=self.headers(user), timeout=30)
        if resp.status_code == 400 and params and params.get("relate") == "library":
            kodiutils.log("relate=library refused for %s; retrying without" % path.split("?")[0])
            params = {k: v for k, v in params.items() if k != "relate"}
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
            "term": term, "types": "songs,albums,artists,playlists,music-videos", "limit": 25}).get("results", {})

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

    def artist_view(self, artist_id, view):
        """An artist page section: top-songs, full-albums, top-music-videos
        (each answered the recon with the developer token alone)."""
        return self.get_all(self.cat("/artists/%s/view/%s" % (artist_id, view)), {"limit": 25}, pages=2)

    def library_artist_albums(self, artist_id):
        return self.get_all("/v1/me/library/artists/%s/albums" % artist_id, user=True)

    def library(self, kind):
        return self.get_all("/v1/me/library/%s" % kind, {"limit": 100}, user=True, pages=5)

    def song(self, song_id):
        return self.get(self.cat("/songs/%s" % song_id))["data"][0]

    # -- library and playlist edits ------------------------------------------
    # Adding to the library and to a library playlist are documented Apple
    # Music API calls; removing is the web player's DELETE on a library id
    # (Apple developer forums, thread 683035), which the public API lacks.

    def send(self, method, path, params=None, body=None):
        headers = self.headers(user=True, json_body=body is not None)
        resp = self.s.request(method, AMP + path, params=params,
                              data=json.dumps(body) if body is not None else None,
                              headers=headers, timeout=30)
        kodiutils.log("%s %s -> HTTP %s" % (method, path.split("?")[0], resp.status_code))
        if resp.status_code not in (200, 201, 202, 204):
            kodiutils.log_error("%s %s failed: %s" % (method, path, resp.text[:300]))
            raise AppleMusicError("HTTP %s" % resp.status_code)
        try:
            return resp.json() if resp.content else {}
        except ValueError:
            return {}

    def library_add(self, kind, item_id):
        """kind: songs, albums, playlists or music-videos (catalogue ids)."""
        return self.send("POST", "/v1/me/library", params={"ids[%s]" % kind: item_id})

    def library_remove(self, kind, library_id):
        """kind: songs, albums, playlists or music-videos (library ids)."""
        return self.send("DELETE", "/v1/me/library/%s/%s" % (kind, library_id))

    def playlist_remove(self, playlist_id, library_song_id, kind="library-songs"):
        """The web player's DELETE on a playlist's tracks (the route answers
        "Authentication required" without a token; a per-track path is 404).
        Not in the public API, so the outcome is logged."""
        return self.send("DELETE", "/v1/me/library/playlists/%s/tracks" % playlist_id,
                         params={"ids[%s]" % kind: library_song_id, "mode": "all"})

    def editable_playlists(self):
        return [p for p in self.library("playlists")
                if (p.get("attributes") or {}).get("canEdit")]

    def playlist_add(self, playlist_id, tracks):
        """tracks: [{"id": ..., "type": "songs"|"library-songs"|"music-videos"|...}]"""
        return self.send("POST", "/v1/me/library/playlists/%s/tracks" % playlist_id, body={"data": tracks})

    def playlist_create(self, name, tracks):
        return self.send("POST", "/v1/me/library/playlists", body={
            "attributes": {"name": name},
            "relationships": {"tracks": {"data": tracks}}})

    # -- recently played ---------------------------------------------------

    def recent_tracks(self):
        return self.get_all("/v1/me/recent/played/tracks", {"types": "songs,library-songs", "limit": 30},
                            user=True, pages=2)

    def recent_played(self):
        """Recently played albums, playlists and stations."""
        return self.get_all("/v1/me/recent/played", {"limit": 10}, user=True, pages=3)

    # -- radio ---------------------------------------------------------------
    # Endpoints as used by music-assistant (live radio, merged PR #7377) and
    # calyx (next-tracks and station lists, PR #121); the recon confirmed
    # each one answers and needs the user token.

    def live_stations(self):
        return self.get_all(self.cat("/stations"), {"filter[featured]": "apple-music-live-radio"})

    def personal_station(self):
        return self.get_all(self.cat("/stations"), {"filter[identity]": "personal"}, user=True, pages=1)

    def recent_stations(self):
        return self.get_all("/v1/me/recent/radio-stations", {"limit": 10}, user=True, pages=3)

    def station_genres(self):
        return self.get_all(self.cat("/station-genres"), {"limit": 100}, pages=3)

    def genre_stations(self, genre_id):
        return self.get_all(self.cat("/station-genres/%s/stations" % genre_id), {"limit": 25}, pages=4)

    def next_tracks(self, station_id, limit=10):
        """The next songs of a song-based station (POST, empty body)."""
        resp = self.s.post(AMP + "/v1/me/stations/next-tracks/%s" % station_id, params={"limit": limit},
                           headers=self.headers(user=True), timeout=30)
        if resp.status_code not in (200, 201):
            kodiutils.log_error("next-tracks %s -> HTTP %s %s" % (station_id, resp.status_code, resp.text[:200]))
            raise AppleMusicError("station HTTP %s" % resp.status_code)
        return [i for i in resp.json().get("data", []) if "song" in i.get("type", "")]

    def live_asset(self, play_params):
        """A live station's stream (music-assistant: GET play/assets with
        keyFormat=web and the station's playParams, booleans as strings).
        Returns (master url, key server url)."""
        params = {"keyFormat": "web"}
        for k, v in (play_params or {}).items():
            params[k] = ("true" if v else "false") if isinstance(v, bool) else v
        headers = self.headers(user=True)
        headers["music-user-token"] = media_user_token()
        resp = self.s.get(AMP + "/v1/play/assets", params=params, headers=headers, timeout=30)
        if resp.status_code != 200:
            kodiutils.log_error("play/assets -> HTTP %s %s" % (resp.status_code, resp.text[:300]))
            raise AppleMusicError("live radio HTTP %s" % resp.status_code)
        assets = (resp.json().get("results") or {}).get("assets") or []
        if not assets:
            raise AppleMusicError("no live stream")
        kodiutils.log("play/assets OK: asset keys %s" % sorted(assets[0]))
        return assets[0].get("url"), assets[0].get("keyServerUrl")

    def license_live(self, key_server_url, challenge_b64, uri):
        """music-assistant's live licence: the key server from play/assets,
        body {challenge, key-system, uri, event: beats1}, with the user token
        also as x-apple-music-user-token and x-apple-renewal: true."""
        headers = self.headers(user=True, json_body=True)
        headers["x-apple-music-user-token"] = media_user_token()
        headers["x-apple-renewal"] = "true"
        resp = self.s.post(key_server_url, data=json.dumps({
            "challenge": challenge_b64, "key-system": "com.widevine.alpha",
            "uri": uri, "event": "beats1"}), headers=headers, timeout=20)
        try:
            data = resp.json()
        except ValueError:
            raise AppleMusicError("live licence HTTP %s, not JSON" % resp.status_code)
        if data.get("status", 0) != 0 or not data.get("license"):
            kodiutils.log_error("Live licence refused: HTTP %s %s" % (
                resp.status_code, json.dumps({k: v for k, v in data.items() if k != "license"})[:300]))
            raise AppleMusicError("live licence refused")
        return data["license"]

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
