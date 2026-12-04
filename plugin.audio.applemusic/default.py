"""Apple Music for Kodi: menus and playback (test build)."""

import json
import sys
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from lib import kodiutils, proxy
from lib.api import Api, AppleMusicError, media_user_token

BASE = sys.argv[0]
HANDLE = int(sys.argv[1])
FLAVOR = "28:ctrp256"   # AAC 256 CENC, gamdl's "aac-web"


def url(**params):
    return BASE + "?" + urlencode(params)


def art(attrs, size=600):
    tmpl = ((attrs or {}).get("artwork") or {}).get("url") or ""
    return tmpl.replace("{w}", str(size)).replace("{h}", str(size)).replace("{f}", "jpg")


def folder(label, thumb="", **params):
    li = xbmcgui.ListItem(label)
    if thumb:
        li.setArt({"thumb": thumb, "icon": thumb})
    xbmcplugin.addDirectoryItem(HANDLE, url(**params), li, True)


def end(content=""):
    if content:
        xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE)


def is_library(res):
    return str(res.get("type", "")).startswith("library-")


def add_song(res):
    a = res.get("attributes") or {}
    pp = a.get("playParams") or {}
    lib = is_library(res)
    catalog_id = pp.get("catalogId") or ("" if lib else pp.get("id") or res.get("id"))
    li = xbmcgui.ListItem(a.get("name") or "?")
    tag = li.getMusicInfoTag()
    tag.setMediaType("song")
    tag.setTitle(a.get("name") or "")
    tag.setArtist(a.get("artistName") or "")
    tag.setAlbum(a.get("albumName") or "")
    if a.get("durationInMillis"):
        tag.setDuration(int(a["durationInMillis"] / 1000))
    if a.get("trackNumber"):
        tag.setTrack(int(a["trackNumber"]))
    thumb = art(a)
    li.setArt({"thumb": thumb, "icon": thumb, "fanart": thumb})
    li.setProperty("IsPlayable", "true")
    preview = ((a.get("previews") or [{}])[0] or {}).get("url", "")
    xbmcplugin.addDirectoryItem(HANDLE, url(
        action="play", id=res.get("id", ""), cid=catalog_id or "", lib=1 if lib else 0,
        preview=preview), li, False)


def add_container(res):
    a = res.get("attributes") or {}
    kind = res.get("type", "")
    lib = 1 if is_library(res) else 0
    label = a.get("name") or "?"
    if a.get("artistName") and "album" in kind:
        label = "%s - %s" % (a["artistName"], label)
    if "album" in kind:
        folder(label, art(a), action="album", id=res["id"], lib=lib)
    elif "playlist" in kind:
        folder(label, art(a), action="playlist", id=res["id"], lib=lib)
    elif "artist" in kind:
        folder(label, art(a), action="artist", id=res["id"])


def add_any(items):
    for res in items:
        if "song" in res.get("type", ""):
            add_song(res)
        else:
            add_container(res)


# -- menus ------------------------------------------------------------------

def root():
    folder("Search", action="search")
    folder("Charts", action="charts")
    if media_user_token():
        folder("Library: Playlists", action="library", kind="playlists")
        folder("Library: Albums", action="library", kind="albums")
        folder("Library: Songs", action="library", kind="songs")
    end()


def search(api):
    term = kodiutils.input_text("Search Apple Music")
    if not term:
        return xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    res = api.search(term)
    for kind, label in (("artists", "Artists"), ("albums", "Albums"), ("playlists", "Playlists")):
        for r in (res.get(kind) or {}).get("data", []):
            add_container(r)
    for r in (res.get("songs") or {}).get("data", []):
        add_song(r)
    end("songs")


def charts(api, kind=None):
    if not kind:
        folder("Top Songs", action="charts", kind="songs")
        folder("Top Albums", action="charts", kind="albums")
        folder("Top Playlists", action="charts", kind="playlists")
        return end()
    for chart in api.charts().get(kind, []):
        add_any(chart.get("data", []))
    end("songs" if kind == "songs" else "albums")


def library(api, kind):
    add_any(api.library(kind))
    end("songs" if kind == "songs" else "albums")


# -- playback ---------------------------------------------------------------

def isa_json_drm():
    try:
        raw = xbmcaddon.Addon("inputstream.adaptive").getAddonInfo("version")
        parts = [int("".join(c for c in t if c.isdigit()) or 0) for t in raw.split(".")][:3]
        return tuple(parts + [0] * (3 - len(parts))) >= (22, 1, 5)
    except Exception:
        return False


def ensure_widevine():
    """inputstreamhelper's check, once per Kodi session: it took 5 s on a
    play in testing, long enough for Kodi to kill the plugin."""
    home = xbmcgui.Window(10000)
    if home.getProperty("applemusic.widevine_ok") == "1":
        return
    try:
        import inputstreamhelper
        if inputstreamhelper.Helper("hls", drm="com.widevine.alpha").check_inputstream():
            home.setProperty("applemusic.widevine_ok", "1")
    except ImportError:
        pass
    except Exception as exc:
        kodiutils.log_error("inputstreamhelper: %s" % exc)


def isa_item(manifest, lic):
    ensure_widevine()
    li = xbmcgui.ListItem(path=manifest)
    li.setProperty("inputstream", "inputstream.adaptive")
    # Kodi 21's music player (PAPlayer) never calls OpenStream/EnableStream
    # on an inputstream addon (VideoPlayerCodec::Init), and ISA only hands out
    # samples from opened, enabled streams (CSession::GetNextSample), so a
    # song fails there with "Unable to Init Codec". This documented property
    # (STREAM_PROPERTY_INPUTSTREAM_PLAYER, read by CPlayerCoreFactory) sends
    # the item to the video player, which opens the stream.
    li.setProperty("inputstream-player", "videodefaultplayer")
    li.setMimeType("application/vnd.apple.mpegurl")
    li.setContentLookup(False)
    if isa_json_drm():
        li.setProperty("inputstream.adaptive.drm", json.dumps({"com.widevine.alpha": {
            "license": {"server_url": lic, "req_headers": "Content-Type=application%2Foctet-stream"}}}))
        kodiutils.log("DRM: json drm property")
    else:
        li.setProperty("inputstream.adaptive.manifest_type", "hls")
        li.setProperty("inputstream.adaptive.license_type", "com.widevine.alpha")
        li.setProperty("inputstream.adaptive.license_key",
                       "%s|Content-Type=application%%2Foctet-stream|R{SSM}|" % lic)
        kodiutils.log("DRM: legacy properties")
    return li


def full_track(api, item_id, catalog_id, lib):
    use_lib = lib and not catalog_id
    adam = item_id if use_lib else catalog_id
    data = api.web_playback(adam, use_lib)
    song = data["songList"][0]
    flavors = [a.get("flavor") for a in song.get("assets", [])]
    kodiutils.log("webPlayback OK: song keys %s, flavors %s" % (sorted(song), flavors))
    asset = next((a for a in song.get("assets", []) if a.get("flavor") == FLAVOR), None)
    if not asset or not asset.get("URL"):
        raise AppleMusicError("no %s asset (have %s)" % (FLAVOR, flavors))
    return isa_item(proxy.master_url(asset["URL"], adam, use_lib), proxy.license_url(adam, use_lib))


def preview_item(api, catalog_id, preview):
    if not preview and catalog_id:
        a = api.song(catalog_id).get("attributes") or {}
        preview = ((a.get("previews") or [{}])[0] or {}).get("url", "")
    if not preview:
        return None
    return xbmcgui.ListItem(path=preview)


def play(api, p):
    item_id, catalog_id, lib = p.get("id", ""), p.get("cid", ""), p.get("lib") == "1"
    li = None
    if media_user_token() and kodiutils.get_setting_bool("full_tracks", True):
        try:
            li = full_track(api, item_id, catalog_id, lib)
        except Exception as exc:
            kodiutils.log_error("Full track failed: %s" % exc)
            if not kodiutils.get_setting_bool("preview_fallback", True):
                kodiutils.notify("Full track failed: %s" % exc)
                return xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            kodiutils.notify("Full track failed (%s) - playing the preview" % exc)
    if li is None:
        li = preview_item(api, catalog_id, p.get("preview"))
        if li is None:
            kodiutils.notify("No preview for this song")
            return xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        kodiutils.log("Playing the 30-second preview")
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def router(paramstring):
    p = dict(parse_qsl(paramstring))
    action = p.get("action")
    api = Api()
    try:
        if not action:
            root()
        elif action == "search":
            search(api)
        elif action == "charts":
            charts(api, p.get("kind"))
        elif action == "library":
            library(api, p["kind"])
        elif action == "album":
            add_any(api.album_tracks(p["id"], p.get("lib") == "1"))
            end("songs")
        elif action == "playlist":
            add_any(api.playlist_tracks(p["id"], p.get("lib") == "1"))
            end("songs")
        elif action == "artist":
            add_any(api.artist_albums(p["id"]))
            end("albums")
        elif action == "play":
            play(api, p)
    except Exception as exc:
        kodiutils.log_error("%s failed: %r" % (action, exc))
        kodiutils.notify("Error: %s" % exc, icon=xbmcgui.NOTIFICATION_ERROR)
        if action != "play":
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        else:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())


if __name__ == "__main__":
    router(sys.argv[2][1:])
