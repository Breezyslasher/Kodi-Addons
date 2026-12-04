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


def folder(label, thumb="", menu=None, **params):
    li = xbmcgui.ListItem(label)
    if thumb:
        li.setArt({"thumb": thumb, "icon": thumb})
    if menu:
        li.addContextMenuItems(menu)
    xbmcplugin.addDirectoryItem(HANDLE, url(**params), li, True)


def end(content=""):
    if content:
        xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE)


def is_library(res):
    return str(res.get("type", "")).startswith("library-")


PLAYLIST_CTX = {}   # set while listing a library playlist's tracks


def edit_menu(res):
    """Context menu entries for adding to / removing from the library and
    adding to a playlist. Remove needs a library id, so it is offered on
    library items only."""
    if not media_user_token():
        return []
    kind = res.get("type", "")
    lib = kind.startswith("library-")
    base_kind = kind[len("library-"):] if lib else kind
    name = (res.get("attributes") or {}).get("name") or ""
    items = []
    in_lib = ((res.get("relationships") or {}).get("library") or {}).get("data") or []
    if PLAYLIST_CTX.get("id") and lib and base_kind in ("songs", "music-videos"):
        items.append(("Remove from this playlist", "RunPlugin(%s)" % url(
            action="plremove", pl=PLAYLIST_CTX["id"], kind=kind, id=res.get("id", ""), name=name)))
    if lib:
        items.append(("Remove from library", "RunPlugin(%s)" % url(
            action="libremove", kind=base_kind, id=res.get("id", ""), name=name)))
    elif in_lib and in_lib[0].get("id"):
        # A catalogue item already in the library: remove by its library id.
        items.append(("Remove from library", "RunPlugin(%s)" % url(
            action="libremove", kind=base_kind, id=in_lib[0]["id"], name=name)))
    elif base_kind in ("songs", "albums", "playlists", "music-videos"):
        items.append(("Add to library", "RunPlugin(%s)" % url(
            action="libadd", kind=base_kind, id=res.get("id", ""), name=name)))
    if base_kind in ("songs", "music-videos"):
        items.append(("Add to playlist", "RunPlugin(%s)" % url(
            action="pladd", type=kind, id=res.get("id", ""), name=name)))
    return items


def song_entry(res):
    """(plugin url, ListItem) for a song resource."""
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
    menu = edit_menu(res)
    if catalog_id and media_user_token():
        # A song's station is ra.<catalog song id> (calyx, PR #121).
        menu.insert(0, ("Start station from this song", "PlayMedia(%s)" % url(
            action="station", id="ra." + catalog_id, name=a.get("name") or "")))
    if menu:
        li.addContextMenuItems(menu)
    preview = ((a.get("previews") or [{}])[0] or {}).get("url", "")
    return url(action="play", id=res.get("id", ""), cid=catalog_id or "", lib=1 if lib else 0,
               preview=preview), li


def add_song(res):
    u, li = song_entry(res)
    xbmcplugin.addDirectoryItem(HANDLE, u, li, False)


def add_video(res):
    a = res.get("attributes") or {}
    pp = a.get("playParams") or {}
    lib = is_library(res)
    catalog_id = pp.get("catalogId") or ("" if lib else pp.get("id") or res.get("id"))
    li = xbmcgui.ListItem(a.get("name") or "?")
    tag = li.getVideoInfoTag()
    tag.setMediaType("musicvideo")
    tag.setTitle(a.get("name") or "")
    tag.setArtists([a.get("artistName") or ""])
    if a.get("durationInMillis"):
        tag.setDuration(int(a["durationInMillis"] / 1000))
    thumb = art(a, 720)
    li.setArt({"thumb": thumb, "icon": thumb, "fanart": thumb})
    li.setProperty("IsPlayable", "true")
    if edit_menu(res):
        li.addContextMenuItems(edit_menu(res))
    preview = ((a.get("previews") or [{}])[0] or {})
    xbmcplugin.addDirectoryItem(HANDLE, url(
        action="video", id=res.get("id", ""), cid=catalog_id or "", lib=1 if lib else 0,
        preview=preview.get("hlsUrl") or preview.get("url") or ""), li, False)


def add_station(res):
    a = res.get("attributes") or {}
    pp = a.get("playParams") or {}
    name = a.get("name") or "?"
    li = xbmcgui.ListItem(name)
    thumb = art(a)
    li.setArt({"thumb": thumb, "icon": thumb, "fanart": thumb})
    li.getMusicInfoTag().setTitle(name)
    li.setProperty("IsPlayable", "true")
    if pp.get("format") == "stream" or a.get("isLive"):
        u = url(action="live", pp=json.dumps(pp), name=name)
    else:
        u = url(action="station", id=pp.get("id") or res.get("id", ""), name=name)
    xbmcplugin.addDirectoryItem(HANDLE, u, li, False)


def add_container(res):
    a = res.get("attributes") or {}
    kind = res.get("type", "")
    lib = 1 if is_library(res) else 0
    label = a.get("name") or "?"
    if a.get("artistName") and "album" in kind:
        label = "%s - %s" % (a["artistName"], label)
    if "album" in kind:
        folder(label, art(a), menu=edit_menu(res), action="album", id=res["id"], lib=lib)
    elif "playlist" in kind:
        folder(label, art(a), menu=edit_menu(res), action="playlist", id=res["id"], lib=lib)
    elif kind == "library-artists":
        folder(label, art(a), action="libartist", id=res["id"])
    elif "artist" in kind:
        folder(label, art(a), action="artist", id=res["id"])


def add_any(items):
    if media_user_token():
        catalog = [r for r in items if not str(r.get("type", "")).startswith("library-")]
        if catalog:
            owned = sum(1 for r in catalog if ((r.get("relationships") or {}).get("library") or {}).get("data"))
            kodiutils.log("%d of %d catalogue item(s) are in your library" % (owned, len(catalog)))
    for res in items:
        if "song" in res.get("type", ""):
            add_song(res)
        elif "music-video" in res.get("type", ""):
            add_video(res)
        elif "station" in res.get("type", ""):
            add_station(res)
        else:
            add_container(res)


# -- menus ------------------------------------------------------------------

def root():
    folder("Search", action="search")
    folder("Charts", action="charts")
    if media_user_token():
        folder("Recently Played", action="recent")
    folder("Radio", action="radio")
    if media_user_token():
        folder("Library", action="library")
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
    for r in (res.get("music-videos") or {}).get("data", []):
        add_video(r)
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


def recent(api, kind=None):
    if not kind:
        folder("Songs", action="recent", kind="tracks")
        folder("Albums, Playlists & Stations", action="recent", kind="played")
        return end()
    add_any(api.recent_tracks() if kind == "tracks" else api.recent_played())
    end("songs")


def radio(api, kind=None, genre=None):
    if not kind:
        folder("Live Radio", action="radio", kind="live")
        if media_user_token():
            folder("Your Station", action="radio", kind="personal")
            folder("Recent Stations", action="radio", kind="recent")
        folder("Stations by Genre", action="radio", kind="genres")
        return end()
    if kind == "genres":
        for g in api.station_genres():
            folder((g.get("attributes") or {}).get("name") or g["id"], action="radio", kind="genre", id=g["id"])
        return end()
    items = {"live": api.live_stations, "personal": api.personal_station,
             "recent": api.recent_stations}.get(kind)
    add_any(items() if items else api.genre_stations(genre))
    end("songs")


def library(api, kind=None):
    if not kind:
        folder("Playlists", action="library", kind="playlists")
        folder("Albums", action="library", kind="albums")
        folder("Artists", action="library", kind="artists")
        folder("Songs", action="library", kind="songs")
        folder("Music Videos", action="library", kind="music-videos")
        return end()
    add_any(api.library(kind))
    end({"songs": "songs", "artists": "artists", "music-videos": "musicvideos"}.get(kind, "albums"))


def artist(api, artist_id, section=None):
    if not section:
        folder("Top Songs", action="artist", id=artist_id, section="top-songs")
        folder("Albums", action="artist", id=artist_id, section="full-albums")
        folder("Music Videos", action="artist", id=artist_id, section="top-music-videos")
        return end()
    add_any(api.artist_view(artist_id, section))
    end({"top-songs": "songs", "top-music-videos": "musicvideos"}.get(section, "albums"))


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


def lib_add(api, p):
    api.library_add(p["kind"], p["id"])
    kodiutils.notify("Added to your library: %s" % p.get("name", ""))


def playlist_remove(api, p):
    if not xbmcgui.Dialog().yesno("Apple Music", "Remove \"%s\" from this playlist?" % p.get("name", "")):
        return
    api.playlist_remove(p["pl"], p["id"], p.get("kind") or "library-songs")
    kodiutils.notify("Removed from the playlist: %s" % p.get("name", ""))
    xbmc.executebuiltin("Container.Refresh")


def lib_remove(api, p):
    what = "playlist" if p["kind"] == "playlists" else "item"
    if not xbmcgui.Dialog().yesno("Apple Music", "Remove %s \"%s\" from your library?" % (what, p.get("name", ""))):
        return
    api.library_remove(p["kind"], p["id"])
    kodiutils.notify("Removed from your library: %s" % p.get("name", ""))
    xbmc.executebuiltin("Container.Refresh")


def playlist_add(api, p):
    playlists = api.editable_playlists()
    labels = ["New playlist..."] + [(x.get("attributes") or {}).get("name") or x["id"] for x in playlists]
    choice = xbmcgui.Dialog().select("Add \"%s\" to playlist" % p.get("name", ""), labels)
    if choice < 0:
        return
    track = [{"id": p["id"], "type": p["type"]}]
    if choice == 0:
        name = kodiutils.input_text("New playlist name")
        if not name:
            return
        api.playlist_create(name, track)
        kodiutils.notify("Created playlist %s" % name)
    else:
        api.playlist_add(playlists[choice - 1]["id"], track)
        kodiutils.notify("Added to %s" % labels[choice])


def play_video(api, p):
    """A music video: gamdl's flow -- webPlayback with the catalogue id
    (library videos are played by their catalogue id), songList[0]
    ["hls-playlist-url"], licensed like a song. Falls back to the free
    preview (previews[0].hlsUrl)."""
    catalog_id = p.get("cid", "")
    li = None
    if media_user_token() and catalog_id:
        try:
            data = api.web_playback(catalog_id, False)
            item = data["songList"][0]
            master = item.get("hls-playlist-url")
            kodiutils.log("webPlayback OK (music video): keys %s" % sorted(item))
            if not master:
                raise AppleMusicError("no hls-playlist-url")
            li = isa_item(proxy.mv_master_url(master), proxy.license_url(catalog_id, False))
        except Exception as exc:
            kodiutils.log_error("Full music video failed: %s" % exc)
            kodiutils.notify("Full video failed (%s) - playing the preview" % exc)
    if li is None:
        if not p.get("preview"):
            kodiutils.notify("No preview for this video")
            return xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        li = xbmcgui.ListItem(path=p["preview"])
        li.setMimeType("application/vnd.apple.mpegurl")
        li.setContentLookup(False)
        kodiutils.log("Playing the music video preview")
    li.getVideoInfoTag().setMediaType("musicvideo")
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def preview_item(api, catalog_id, preview):
    if not preview and catalog_id:
        a = api.song(catalog_id).get("attributes") or {}
        preview = ((a.get("previews") or [{}])[0] or {}).get("url", "")
    if not preview:
        return None
    return xbmcgui.ListItem(path=preview)


def resolve_song(api, item_id, catalog_id, lib, preview):
    """The ListItem to play a song: the full track, else the preview."""
    if media_user_token() and kodiutils.get_setting_bool("full_tracks", True):
        try:
            return full_track(api, item_id, catalog_id, lib)
        except Exception as exc:
            kodiutils.log_error("Full track failed: %s" % exc)
            if not kodiutils.get_setting_bool("preview_fallback", True):
                kodiutils.notify("Full track failed: %s" % exc)
                return None
            kodiutils.notify("Full track failed (%s) - playing the preview" % exc)
    li = preview_item(api, catalog_id, preview)
    if li is not None:
        kodiutils.log("Playing the 30-second preview")
    return li


def play(api, p):
    li = resolve_song(api, p.get("id", ""), p.get("cid", ""), p.get("lib") == "1", p.get("preview"))
    if li is None:
        kodiutils.notify("Could not play this song")
        return xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play_station(api, p):
    """A song station: play its first next-track now and queue the rest,
    then a "more" entry that fetches the next batch when the queue reaches it."""
    station, name = p.get("id", ""), p.get("name", "")
    songs = api.next_tracks(station, 10)
    kodiutils.log("Station %s: %d next track(s)" % (station, len(songs)))
    if not songs:
        kodiutils.notify("This station returned no songs")
        return xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    first_url, first_li = song_entry(songs[0])
    fp = dict(parse_qsl(first_url.split("?", 1)[1]))
    li = resolve_song(api, fp.get("id", ""), fp.get("cid", ""), fp.get("lib") == "1", fp.get("preview"))
    if li is None:
        return xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    playlist = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
    pos = playlist.getposition()
    queue = [song_entry(s) for s in songs[1:]]
    more = xbmcgui.ListItem("%s (more)" % (name or "Station"))
    more.setProperty("IsPlayable", "true")
    more.getMusicInfoTag().setTitle("%s (more)" % (name or "Station"))
    queue.append((url(action="station", id=station, name=name), more))
    for i, (u, item) in enumerate(queue):
        if pos >= 0:
            playlist.add(u, item, pos + 1 + i)
        else:
            playlist.add(u, item)
    # Show the song, not the station, while it plays.
    tag = li.getMusicInfoTag()
    a = songs[0].get("attributes") or {}
    tag.setTitle(a.get("name") or "")
    tag.setArtist(a.get("artistName") or "")
    tag.setAlbum(a.get("albumName") or "")
    li.setArt({"thumb": art(a), "icon": art(a)})
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play_live(api, p):
    pp = json.loads(p.get("pp") or "{}")
    master, key_server = api.live_asset(pp)
    kodiutils.log("Live station %s: drm=%s" % (pp.get("id"), pp.get("hasDrm")))
    if pp.get("hasDrm"):
        li = isa_item(proxy.live_master_url(master), proxy.live_license_url(key_server))
    else:
        li = isa_item(master, None)
    li.getMusicInfoTag().setTitle(p.get("name") or "")
    xbmcplugin.setResolvedUrl(HANDLE, True, li)
    # Kodi queues the whole folder when one entry is played, so picking one
    # live station queued every one, and a failing station fell through to
    # the next. A live station plays on its own: drop the other stations.
    try:
        playlist = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
        others = [playlist[i].getPath() for i in range(playlist.size())]
        mine = sys.argv[0] + sys.argv[2]
        dropped = 0
        for path in others:
            if "action=live" in path and path != mine:
                playlist.remove(path)
                dropped += 1
        if dropped:
            kodiutils.log("Removed %d other live station(s) from the queue" % dropped)
    except Exception as exc:
        kodiutils.log_error("Could not tidy the queue: %s" % exc)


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
            library(api, p.get("kind"))
        elif action == "libartist":
            add_any(api.library_artist_albums(p["id"]))
            end("albums")
        elif action == "album":
            add_any(api.album_tracks(p["id"], p.get("lib") == "1"))
            end("songs")
        elif action == "playlist":
            if p.get("lib") == "1":
                PLAYLIST_CTX["id"] = p["id"]
            add_any(api.playlist_tracks(p["id"], p.get("lib") == "1"))
            end("songs")
        elif action == "artist":
            artist(api, p["id"], p.get("section"))
        elif action == "video":
            play_video(api, p)
        elif action == "libadd":
            lib_add(api, p)
        elif action == "libremove":
            lib_remove(api, p)
        elif action == "plremove":
            playlist_remove(api, p)
        elif action == "pladd":
            playlist_add(api, p)
        elif action == "play":
            play(api, p)
        elif action == "station":
            play_station(api, p)
        elif action == "live":
            play_live(api, p)
        elif action == "recent":
            recent(api, p.get("kind"))
        elif action == "radio":
            radio(api, p.get("kind"), p.get("id"))
    except Exception as exc:
        kodiutils.log_error("%s failed: %r" % (action, exc))
        kodiutils.notify("Error: %s" % exc, icon=xbmcgui.NOTIFICATION_ERROR)
        if action in ("libadd", "libremove", "pladd", "plremove"):
            pass
        elif action not in ("play", "station", "live", "video"):
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        else:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())


if __name__ == "__main__":
    router(sys.argv[2][1:])
