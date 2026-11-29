"""Adult Swim for Kodi: router and ListItem building."""

import sys
import urllib.parse

import xbmcgui
import xbmcplugin

from lib import kodiutils as ku
from lib.api import AdultSwim, ApiError

HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else -1
BASE = sys.argv[0] if sys.argv else "plugin://plugin.video.aswim/"
STATE_FILE = "state.json"


def url_for(**kw):
    return BASE + "?" + urllib.parse.urlencode(kw)


def get_api():
    log = ku.log if ku.get_setting_bool("debug_log") else (lambda m: None)
    return AdultSwim(state=ku.read_json(STATE_FILE, {}) or {}, log=log)


def save_state(api):
    ku.write_json(STATE_FILE, api.state)


def end(content="videos", cache=True):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=cache)


def folder(label, url, icon=None, art=None, plot=""):
    li = xbmcgui.ListItem(label, offscreen=True)
    li.setArt(art or {"icon": icon or "DefaultFolder.png"})
    if plot:
        li.getVideoInfoTag().setPlot(plot)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, True)


# -- routes ---------------------------------------------------------------

def root():
    folder(ku.localize(32100), url_for(action="shows"), "DefaultTVShows.png")
    folder(ku.localize(32101), url_for(action="live"), "DefaultTVShows.png")
    end("files")


def shows(api):
    for s in api.shows():
        li = xbmcgui.ListItem(s["title"], offscreen=True)
        li.setArt({"poster": s["poster"], "thumb": s["poster"], "icon": s["poster"], "fanart": s["poster"]})
        tag = li.getVideoInfoTag()
        tag.setMediaType("tvshow")
        tag.setTitle(s["title"])
        tag.setTvShowTitle(s["title"])
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="show", url=s["url"], title=s["title"]), li, True)
    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_LABEL)
    end("tvshows")


def show(api, url, title):
    eps = api.episodes(url)
    if not eps:
        ku.notify(ku.localize(32110))
    for v in eps:
        season, episode = v.get("seasonNumber") or 0, v.get("episodeNumber") or 0
        label = v.get("title") or ""
        if season and episode:
            label = "S%02dE%02d - %s" % (season, episode, label)
        li = xbmcgui.ListItem(label, offscreen=True)
        poster = v.get("poster") or ""
        li.setArt({"thumb": poster, "icon": poster, "fanart": poster})
        tag = li.getVideoInfoTag()
        tag.setMediaType("episode")
        tag.setTitle(v.get("title") or "")
        tag.setTvShowTitle(title or "")
        tag.setPlot(v.get("description") or "")
        if season:
            tag.setSeason(int(season))
        if episode:
            tag.setEpisode(int(episode))
        if v.get("duration"):
            tag.setDuration(int(float(v["duration"])))
        if v.get("tvRating"):
            tag.setMpaa(v["tvRating"])
        if v.get("firstAiring"):
            tag.setFirstAired(v["firstAiring"][:10])
        li.setProperty("IsPlayable", "true")
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="play", id=v["id"]), li, False)
    end("episodes")


def live(api):
    for s in api.live_streams():
        li = xbmcgui.ListItem(s["title"], offscreen=True)
        poster = s.get("poster") or ""
        li.setArt({"thumb": poster, "icon": poster, "fanart": poster, "poster": poster})
        tag = li.getVideoInfoTag()
        tag.setMediaType("video")
        tag.setTitle(s["title"])
        tag.setPlot(s.get("description") or "")
        li.setProperty("IsPlayable", "true")
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="play_live", id=s["stream"]), li, False)
    end("videos", cache=False)


def resolve(url, headers=None, title=""):
    hdr = "&".join("%s=%s" % (k, urllib.parse.quote(v, safe="")) for k, v in (headers or {}).items())
    li = xbmcgui.ListItem(title, path=url, offscreen=True)
    li.setMimeType("application/vnd.apple.mpegurl")
    li.setContentLookup(False)
    if ku.get_setting_bool("use_isa", True):
        li.setProperty("inputstream", "inputstream.adaptive")
        li.setProperty("inputstream.adaptive.manifest_type", "hls")  # ignored on ISA 21+
        if hdr:
            li.setProperty("inputstream.adaptive.manifest_headers", hdr)
            li.setProperty("inputstream.adaptive.stream_headers", hdr)
    elif hdr:
        li.setPath(url + "|" + hdr)
    ku.log("play %s" % url.split("?")[0])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def router(paramstring):
    params = dict(urllib.parse.parse_qsl(paramstring))
    action = params.get("action")
    if action is None:
        return root()
    api = get_api()
    try:
        if action == "shows":
            shows(api)
        elif action == "show":
            show(api, params["url"], params.get("title", ""))
        elif action == "live":
            live(api)
        elif action == "play":
            url, _media, headers = api.stream(params["id"])
            resolve(url, headers)
        elif action == "play_live":
            resolve(api.live_url(params["id"]))
    except (ApiError, Exception) as exc:  # noqa: BLE001  surface, don't crash Kodi
        ku.log_error("%s failed: %r" % (action, exc))
        ku.notify(ku.localize(32111), icon=xbmcgui.NOTIFICATION_ERROR)
        if action in ("play", "play_live"):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
        else:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    finally:
        save_state(api)


if __name__ == "__main__":
    router(sys.argv[2][1:] if len(sys.argv) > 2 else "")
