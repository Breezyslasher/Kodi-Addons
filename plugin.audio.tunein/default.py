"""TuneIn radio for Kodi: browse, search, local radio, podcasts, favourites,
and TuneIn sign-in (link code, or username and password)."""

import json
import sys
import time
import urllib.parse
import uuid

import xbmc
import xbmcgui
import xbmcplugin

from lib import kodiutils as ku
from lib.api import ApiError, AuthError, TuneIn, flatten, guide_id_of

BASE = sys.argv[0] if sys.argv else "plugin://plugin.audio.tunein/"
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].lstrip("-").isdigit() else -1
FAVOURITES = "favourites.json"     # kept on this Kodi while signed out
AUTH = "auth.json"                 # {access, refresh, expires, username, method}
PRESET_IDS = "preset_ids.json"     # the account's favourites, for the menus
PLAYING = "tunein.playing"           # home window property the service reads


def url_for(**params):
    return BASE + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})


def serial():
    """This Kodi's device id for TuneIn (made once)."""
    value = ku.get_setting("serial")
    if not value:
        value = str(uuid.uuid4())
        ku.set_setting("serial", value)
    return value


def auth():
    return ku.read_json(AUTH, {}) or {}


def signed_in():
    return bool(auth().get("access"))


def get_api():
    log = ku.log if ku.get_setting_bool("debug_log") else (lambda m: None)
    return TuneIn(log=log, serial=serial(), token=auth().get("access", ""))


def save_sign_in(api, tokens, method):
    tokens["method"] = method
    ku.write_json(AUTH, tokens)
    api.token = tokens["access"]
    ku.set_setting("account", tokens.get("username") or ku.localize(30034))


def end(content="songs", cache=True):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=cache)


def folder(label, url, icon="DefaultFolder.png", thumb=None, plot="", menu=None):
    li = xbmcgui.ListItem(label, offscreen=True)
    li.setArt({"icon": icon, "thumb": thumb or icon})
    if plot:
        li.getMusicInfoTag().setComment(plot)
    if menu:
        li.addContextMenuItems(menu)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, True)


# -- favourites -----------------------------------------------------------------
# Signed in, favourites are the account's TuneIn favourites ("presets"), the
# same as in the TuneIn app; signed out, they are kept on this Kodi.

def favourites():
    return ku.read_json(FAVOURITES, []) or []


def is_favourite(gid):
    if signed_in():
        return gid in (ku.read_json(PRESET_IDS, []) or [])
    return any(f.get("guide_id") == gid for f in favourites())


def fav_menu(outline, gid):
    if not gid or gid[0] not in "sp":                # stations and shows
        return []
    if is_favourite(gid):
        return [(ku.localize(30012), "RunPlugin(%s)" % url_for(action="fav_remove", id=gid,
                                                                   name=outline.get("text")))]
    keep = {k: outline.get(k) for k in ("text", "subtext", "image", "URL", "type", "item", "guide_id")
            if outline.get(k)}
    keep["guide_id"] = gid
    return [(ku.localize(30011), "RunPlugin(%s)" % url_for(action="fav_add", data=json.dumps(keep)))]


# -- listing --------------------------------------------------------------------

def add_outline(outline):
    gid = guide_id_of(outline)
    text = outline.get("text") or ""
    sub = outline.get("subtext") or outline.get("playing") or outline.get("current_track") or ""
    image = outline.get("image") or ""
    menu = fav_menu(outline, gid)
    if outline.get("type") == "audio" and gid:
        li = xbmcgui.ListItem(text, sub, offscreen=True)
        li.setArt({"thumb": image, "icon": image or "DefaultAudio.png"})
        tag = li.getMusicInfoTag()
        tag.setTitle(text)
        tag.setComment(sub)
        tag.setMediaType("song")
        if outline.get("topic_duration"):
            tag.setDuration(int(outline["topic_duration"]))
        li.setProperty("IsPlayable", "true")
        if menu:
            li.addContextMenuItems(menu)
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="play", id=gid, name=text, image=image), li, False)
    elif outline.get("URL"):
        folder(text, url_for(action="browse", url=outline["URL"], title=text), thumb=image or None,
               plot=sub, menu=menu)


def list_body(body, url=None, title=""):
    """A directory page. A page made of several sections (Local Stations,
    Stations, Shows, Explore ...) gets a folder per section; one section,
    or plain outlines, are listed directly."""
    sections = [b for b in body if b.get("children")]
    if len(sections) > 1 and url:
        for i, b in enumerate(body):
            if b.get("children"):
                folder(b.get("text") or "", url_for(action="browse", url=url, section=i,
                                                    title=b.get("text") or title))
            elif b.get("type") in ("link", "audio"):
                add_outline(b)
        return
    for _section, outline in flatten(body):
        add_outline(outline)


def root(api):
    folder(ku.localize(30001), url_for(action="favourites"), "DefaultMusicPlaylists.png")
    folder(ku.localize(30002), url_for(action="search"), "DefaultMusicSearch.png")
    if not signed_in():
        li = xbmcgui.ListItem(ku.localize(30030), offscreen=True)
        li.setArt({"icon": "DefaultUser.png", "thumb": "DefaultUser.png"})
        li.getMusicInfoTag().setComment(ku.localize(30031))
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="sign_in"), li, False)
    _title, body = api.browse()
    icons = {"local": "DefaultAddonMusic.png", "music": "DefaultMusicGenres.png",
             "talk": "DefaultAddonPVRClient.png", "sports": "DefaultAddonGame.png",
             "location": "DefaultCountry.png", "language": "DefaultLanguage.png",
             "podcast": "DefaultMusicPlaylists.png"}
    for b in body:
        if b.get("URL"):
            folder(b.get("text") or "", url_for(action="browse", url=b["URL"], title=b.get("text")),
                   icons.get(b.get("key") or "", "DefaultFolder.png"))
    end("files")


def browse(api, url, section=None):
    _title, body = api.browse(url)
    if section is not None:
        try:
            body = body[int(section)].get("children") or []
        except (IndexError, ValueError):
            body = []
    if not body:
        ku.notify(ku.localize(30020))
    list_body(body, url if section is None else None)
    end()


def search(api, query=None):
    query = query or ku.input_text(ku.localize(30002))
    if not query:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    _title, body = api.search(query)
    # Stations first, then shows (podcasts), then the rest (artists, songs).
    order = {"station": 0, "show": 1}
    plain = sorted([b for b in body if b.get("type") in ("link", "audio")],
                   key=lambda b: (order.get(b.get("item"), 2),
                                  query.lower() not in (b.get("text") or "").lower()))
    if not plain and not body:
        ku.notify(ku.localize(30020))
    for b in plain:
        add_outline(b)
    end(cache=False)


def with_account(api, call):
    """Run call() on the account; when TuneIn says the sign-in is no longer
    valid, sign in again with the saved password (if that is how this Kodi
    signed in), else ask the listener to sign in again."""
    try:
        return call()
    except AuthError:
        user, password = ku.get_setting("username"), ku.get_setting("password")
        if auth().get("method") == "password" and user and password:
            save_sign_in(api, api.login(user, password), "password")
            return call()
        forget_sign_in()
        ku.ok_dialog(ku.localize(30035))
        raise


def list_favourites(api):
    if signed_in():
        body = with_account(api, api.presets)
        ku.write_json(PRESET_IDS, [guide_id_of(o) for _s, o in flatten(body) if guide_id_of(o)])
        if not flatten(body):
            ku.notify(ku.localize(30013))
        list_body(body)
        end(cache=False)
        return
    favs = favourites()
    if not favs:
        ku.notify(ku.localize(30013))
    for f in favs:
        add_outline(f)
    end(cache=False)


def fav_add(api, data):
    try:
        outline = json.loads(data)
    except ValueError:
        return
    gid = outline.get("guide_id") or ""
    if signed_in():
        with_account(api, lambda: api.set_favourite(gid, True))
        ids = [i for i in (ku.read_json(PRESET_IDS, []) or []) if i != gid] + [gid]
        ku.write_json(PRESET_IDS, ids)
    else:
        favs = [f for f in favourites() if f.get("guide_id") != gid]
        favs.append(outline)
        ku.write_json(FAVOURITES, favs)
    ku.notify(ku.localize(30014) % outline.get("text", ""))


def fav_remove(api, gid, name=""):
    if signed_in():
        with_account(api, lambda: api.set_favourite(gid, False))
        ku.write_json(PRESET_IDS, [i for i in (ku.read_json(PRESET_IDS, []) or []) if i != gid])
        ku.notify(ku.localize(30015) % (name or gid))
    else:
        favs = favourites()
        gone = [f for f in favs if f.get("guide_id") == gid]
        ku.write_json(FAVOURITES, [f for f in favs if f.get("guide_id") != gid])
        if gone:
            ku.notify(ku.localize(30015) % gone[0].get("text", ""))
    xbmc.executebuiltin("Container.Refresh")


# -- account ----------------------------------------------------------------------

def sign_in(api):
    """Choose: link with a code (enter it at tunein.com/auto on a phone or
    computer) or type a username and password."""
    choice = xbmcgui.Dialog().select(ku.localize(30030), [ku.localize(30036), ku.localize(30037)])
    if choice == 0:
        sign_in_code(api)
    elif choice == 1:
        sign_in_password(api)


def sign_in_code(api):
    link = api.begin_link()
    text = ku.localize(30038) % (link["url"], link["code"])
    dialog = xbmcgui.DialogProgress()
    dialog.create(ku.localize(30036), text)
    started = time.time()
    monitor = xbmc.Monitor()
    tokens = None
    try:
        while not tokens:
            left = link["expires"] - (time.time() - started)
            if left <= 0:
                ku.ok_dialog(ku.localize(30039))
                return
            dialog.update(int(100 * left / link["expires"]), text)
            if monitor.waitForAbort(link["interval"]) or dialog.iscanceled():
                return
            tokens = api.finish_link(link["device_code"])
    finally:
        dialog.close()
    ku.set_setting("username", "")
    ku.set_setting("password", "")
    save_sign_in(api, tokens, "code")
    signed_in_done(api)


def sign_in_password(api):
    user = ku.input_text(ku.localize(30032))
    if not user:
        return
    password = ku.input_text(ku.localize(30033), hidden=True)
    if not password:
        return
    try:
        tokens = api.login(user.strip(), password)
    except AuthError:
        ku.ok_dialog(ku.localize(30040))
        return
    ku.set_setting("username", user.strip())
    ku.set_setting("password", password)
    save_sign_in(api, tokens, "password")
    signed_in_done(api)


def signed_in_done(api):
    """Signed in: offer to copy favourites kept on this Kodi to TuneIn."""
    ku.notify(ku.localize(30041) % ku.get_setting("account"))
    local = favourites()
    if local and xbmcgui.Dialog().yesno(ku.ADDON_NAME, ku.localize(30042) % len(local)):
        for f in local:
            try:
                api.set_favourite(f.get("guide_id") or "", True)
            except ApiError as exc:
                ku.log_error("copy favourite %s: %s" % (f.get("guide_id"), exc))
        ku.delete_file(FAVOURITES)
    xbmc.executebuiltin("Container.Refresh")


def forget_sign_in():
    ku.delete_file(AUTH)
    ku.delete_file(PRESET_IDS)
    ku.set_setting("account", "")
    ku.set_setting("username", "")
    ku.set_setting("password", "")


def sign_out(api):
    if signed_in():
        api.sign_out()
    forget_sign_in()
    ku.notify(ku.localize(30043))
    xbmc.executebuiltin("Container.Refresh")


# -- playing ----------------------------------------------------------------------

def play(api, gid, name="", image=""):
    url, media = api.stream_url(gid)
    li = xbmcgui.ListItem(name, path=url, offscreen=True)
    li.setArt({"thumb": image, "icon": image, "fanart": image})
    tag = li.getMusicInfoTag()
    tag.setTitle(name)
    tag.setMediaType("song")
    li.setContentLookup(False)
    if media == "hls" or ".m3u8" in url.split("?", 1)[0]:
        li.setMimeType("application/vnd.apple.mpegurl")
    elif media == "aac":
        li.setMimeType("audio/aac")
    elif media == "mp3":
        li.setMimeType("audio/mpeg")
    # The service shows what a station plays now (song, artist, art).
    xbmcgui.Window(10000).setProperty(PLAYING, json.dumps({"id": gid, "url": url, "name": name,
                                                            "image": image}))
    ku.log("play %s (%s) %s" % (gid, media, url.split("?", 1)[0]))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def router(paramstring):
    params = dict(urllib.parse.parse_qsl(paramstring))
    action = params.get("action")
    api = get_api()
    try:
        if action is None:
            root(api)
        elif action == "browse":
            browse(api, params.get("url"), params.get("section"))
        elif action == "search":
            search(api, params.get("q"))
        elif action == "favourites":
            list_favourites(api)
        elif action == "fav_add":
            fav_add(api, params.get("data", ""))
        elif action == "fav_remove":
            fav_remove(api, params.get("id", ""), params.get("name", ""))
        elif action == "sign_in":
            sign_in(api)
        elif action == "logout":
            sign_out(api)
        elif action == "play":
            play(api, params.get("id", ""), params.get("name", ""), params.get("image", ""))
    except (ApiError, Exception) as exc:  # noqa: BLE001  surface, don't crash Kodi
        ku.log_error("%s failed: %r" % (action, exc))
        ku.notify(ku.localize(30021), icon=xbmcgui.NOTIFICATION_ERROR)
        if action == "play":
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
        elif action not in ("fav_add", "fav_remove", "sign_in", "logout"):
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


if __name__ == "__main__":
    router(sys.argv[2][1:] if len(sys.argv) > 2 else "")
