#!/usr/bin/env python3
"""Drive the add-on's own router against the live Red Bull TV API, without
Kodi, the way Kodi 21 would call it (xbmc.translatePath is gone since Kodi 20).

Walks the main menu, the live stream, Discover and its collections, plays a
clip, an episode and a film, runs a search, and builds the IPTV Manager guide
-- recording what each step returns, and for each play whether the resolved
URL is an HLS playlist whose first variant lists segments that download.
Needs requests; fetches what else Kodi would supply (script.module.routing's
routing.py, python-dateutil) if it is missing, so the shared endpoint-check
runner, which installs only requests, can run it. Exits non-zero on any
failure.
"""

import os
import re
import sys
import tempfile
import traceback
import types
import urllib.parse

import requests


# script.module.routing at a fixed commit (not master): this runs with a token
# that may file issues, so it imports only code that was read.
ROUTING_URL = ("https://raw.githubusercontent.com/tamland/kodi-plugin-routing/"
               "c3fb9eaa60f09504f53e11568308a8b0bbd59382/lib/routing.py")


def _bootstrap():
    """routing.py and dateutil, which Kodi installs from its repository.
    Looked up, not imported: routing needs the Kodi stubs set up below."""
    import importlib.util
    if importlib.util.find_spec("routing") is None:
        libs = tempfile.mkdtemp(prefix="rbtv-libs-")
        r = requests.get(ROUTING_URL, timeout=30)
        r.raise_for_status()
        with open(os.path.join(libs, "routing.py"), "w", encoding="utf-8") as handle:
            handle.write(r.text)
        sys.path.insert(0, libs)
    if importlib.util.find_spec("dateutil") is None:
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "python-dateutil"])


_bootstrap()

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="rbtv-profile-")
PO = open(os.path.join(ADDON, "resources", "language", "resource.language.en_gb", "strings.po"), encoding="utf-8").read()
LOG, RESULT, failures = [], {}, []


def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGDEBUG, xbmc.LOGINFO, xbmc.LOGWARNING, xbmc.LOGERROR, xbmc.LOGFATAL, xbmc.LOGNONE = 0, 1, 2, 3, 4, 5
xbmc.log = lambda msg, level=1: LOG.append(str(msg))
xbmc.getInfoLabel = lambda s: "21.3.0 (21.3.0) Git:20251001-0000000" if s == "System.BuildVersion" else ""
xbmc.getCondVisibility = lambda s: False
xbmc.executebuiltin = lambda s, wait=False: LOG.append("BUILTIN " + s)
xbmc.getLanguage = lambda *a: "English"
xbmc.ENGLISH_NAME, xbmc.ISO_639_1 = 2, 0
xbmc.sleep = lambda ms: None
# Kodi 20+ has no xbmc.translatePath (it moved to xbmcvfs).


class Monitor(object):
    def abortRequested(self):
        return False

    def waitForAbort(self, t=0):
        return False


xbmc.Monitor = Monitor


class Addon(object):
    def __init__(self, *a, **k):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.video.redbull.tv", "name": "Red Bull TV", "path": ADDON, "profile": PROFILE,
                "icon": os.path.join(ADDON, "resources", "icon.png"), "fanart": os.path.join(ADDON, "resources", "fanart.jpg"),
                "version": "3.2.2"}.get(key, "")

    def getSetting(self, key):
        return ""

    def getSettingBool(self, key):
        return False

    def setSetting(self, key, value):
        pass

    def getLocalizedString(self, sid):
        m = re.search(r'msgctxt "#%d"\nmsgid "(.*)"' % sid, PO)
        return m.group(1) if m else "#%d" % sid


_mod("xbmcaddon").Addon = Addon
vfs = _mod("xbmcvfs")
vfs.translatePath = lambda p: p
vfs.exists = os.path.exists
vfs.mkdirs = lambda p: os.makedirs(p, exist_ok=True) or True


class ListItem(object):
    def __init__(self, label="", label2="", path="", offscreen=False):
        self.label, self.path, self.props, self.art, self.info = label, path, {}, {}, {}

    def setPath(self, path):
        self.path = path

    def getPath(self):
        return self.path

    def setArt(self, d):
        self.art.update(d)

    def getArt(self, key):
        return self.art.get(key)

    def setInfo(self, type=None, infoLabels=None):
        self.info.update(infoLabels or {})

    def getVideoInfoTag(self):
        # Kodi 20's InfoTagVideo: each setter records the info label it sets.
        info = self.info
        names = {"setTitle": "title", "setPlot": "plot", "setDuration": "duration",
                 "setPremiered": "premiered", "setGenres": "genre", "setYear": "year",
                 "setMpaa": "mpaa", "setMediaType": "mediatype", "setSeason": "season",
                 "setEpisode": "episode", "setTvShowTitle": "tvshowtitle"}

        class Tag(object):
            def __getattr__(self, name):
                if name in names:
                    return lambda value: info.__setitem__(names[name], value)
                if name == "addVideoStream":
                    return lambda detail: None
                raise AttributeError(name)
        return Tag()

    def setProperty(self, key, value):
        self.props[key] = value

    def setProperties(self, d):
        self.props.update(d)

    def getProperty(self, k):
        return self.props.get(k, "")

    def setMimeType(self, m):
        pass

    def setContentLookup(self, b):
        pass

    def setSubtitles(self, s):
        pass

    def getLabel(self):
        return self.label

    def setLabel(self, label):
        self.label = label

    def setIsFolder(self, b):
        self.props["IsFolder"] = b

    def addContextMenuItems(self, items):
        self.menu = list(getattr(self, "menu", [])) + list(items)


class Dialog(object):
    def ok(self, heading="", message="", **k):
        LOG.append("DIALOG OK %r %r" % (heading, message))
        RESULT["dialog"] = (heading, message)

    def notification(self, *a, **k):
        LOG.append("NOTIFY %r" % (a,))

    def input(self, *a, **k):
        return "snowboard"


class Window(object):
    """The Home window's properties (Test connection's selftest_play mark)."""
    props = {}

    def __init__(self, wid=10000):
        pass

    def getProperty(self, k):
        return self.props.get(k, "")

    def setProperty(self, k, v):
        self.props[k] = v

    def clearProperty(self, k):
        self.props.pop(k, None)


g = _mod("xbmcgui")
g.ListItem, g.Dialog, g.Window = ListItem, Dialog, Window
g.NOTIFICATION_INFO, g.NOTIFICATION_ERROR, g.INPUT_ALPHANUM, g.INPUT_NUMERIC = "info", "error", 0, 1


class Keyboard(object):
    def __init__(self, default="", heading="", hidden=False):
        pass

    def doModal(self):
        pass

    def isConfirmed(self):
        return True

    def getText(self):
        return "snowboard"


g.Keyboard = xbmc.Keyboard = Keyboard
p = _mod("xbmcplugin")
for i, n in enumerate(("SORT_METHOD_UNSORTED", "SORT_METHOD_LABEL_IGNORE_FOLDERS", "SORT_METHOD_TITLE", "SORT_METHOD_EPISODE",
                       "SORT_METHOD_DURATION", "SORT_METHOD_VIDEO_YEAR", "SORT_METHOD_DATE")):
    setattr(p, n, i)
p.setContent = lambda *a, **k: None
p.setPluginCategory = lambda *a, **k: None
p.addSortMethod = lambda *a, **k: None
p.addDirectoryItem = lambda handle=None, url=None, listitem=None, isFolder=False, **k: \
    RESULT.setdefault("items", []).append((url, listitem, isFolder)) or True
p.addDirectoryItems = lambda handle, items, total=0: RESULT.setdefault("items", []).extend(
    (u, li, f) for u, li, f in items) or True
p.endOfDirectory = lambda handle=None, succeeded=True, updateListing=False, cacheToDisc=True: RESULT.update(ok=succeeded)
p.setResolvedUrl = lambda handle=None, succeeded=True, listitem=None: RESULT.update(resolved=succeeded, li=listitem)

sys.path.insert(0, os.path.join(ADDON, "resources", "lib"))
sys.argv = ["plugin://plugin.video.redbull.tv/", "1", ""]
import addon  # noqa: E402


def run(path):
    RESULT.clear()
    url = path if path.startswith("plugin://") else "plugin://plugin.video.redbull.tv" + path
    parts = urllib.parse.urlsplit(url)
    argv = ["plugin://%s%s" % (parts.netloc, parts.path), "1", ("?" + parts.query) if parts.query else ""]
    try:
        addon.run(argv)
    except Exception:  # noqa: BLE001
        RESULT["error"] = traceback.format_exc().strip().splitlines()[-1]
        RESULT["trace"] = traceback.format_exc()
    return RESULT


def report(ok, name, detail):
    print("%s  %-40s %s" % ("OK  " if ok else "FAIL", name[:40], detail))
    if not ok:
        failures.append(name)


# addon.xml must be well-formed XML: Kodi will not install the add-on, and the
# repository build skips it, if it is not (a bare '&' in the news did that).
try:
    import xml.etree.ElementTree as ElementTree
    ElementTree.parse(os.path.join(ADDON, "addon.xml"))
    report(True, "addon.xml is well-formed", "")
except ElementTree.ParseError as exc:
    report(False, "addon.xml is well-formed", str(exc))


def step(name, path, want_items=True):
    res = run(path)
    items = res.get("items") or []
    err = res.get("error") or (("dialog: %s" % " / ".join(map(str, res["dialog"]))) if res.get("dialog") else "")
    # A row Red Bull lists but no longer serves (404) must say 'No Results'.
    empty_ok = not items and res.get("dialog") and res["dialog"][0] == "No Results"
    ok = not res.get("error") and (items or not want_items or empty_ok)
    report(ok, name, "%d entries e.g. %s %s" % (len(items), ", ".join(li.label for _, li, _ in items[:3])[:90],
                                                 err + (" (retired row: says No Results)" if empty_ok else "")))
    if res.get("trace"):
        print("        " + res["trace"].strip().replace("\n", "\n        ")[-700:])
    return items


def check_play(name, path):
    res = run(path)
    li = res.get("li")
    if res.get("error") or not (res.get("resolved") and li is not None and li.path):
        report(False, name, res.get("error") or "not resolved")
        if res.get("trace"):
            print("        " + res["trace"].strip().replace("\n", "\n        ")[-700:])
        return
    try:
        r = requests.get(li.path, timeout=25)
        var = [l for l in r.text.splitlines() if l and not l.startswith("#")]
        v = requests.get(urllib.parse.urljoin(r.url, var[0]), timeout=25) if "#EXT-X-STREAM-INF" in r.text else r
        segs = [l for l in v.text.splitlines() if l and not l.startswith("#")]
        seg = requests.get(urllib.parse.urljoin(v.url, segs[0]), timeout=25, stream=True).status_code if segs else None
        ok = r.ok and r.text.startswith("#EXTM3U") and seg == 200
        report(ok, name, "%s %s segs=%d seg=%s isa=%s" % (r.status_code, urllib.parse.urlsplit(r.url).netloc, len(segs), seg,
                                                        li.props.get("inputstream") or li.props.get("inputstreamaddon")))
    except Exception as exc:  # noqa: BLE001
        report(False, name, "%r" % exc)


root = step("main menu", "/")
# The interpreter is reused between calls (reuselanguageinvoker): a sign-in
# or sign-out in one call must show in the next. A stand-in account file
# (made-up tokens, never sent anywhere: listing the menu calls no account API).
import json as _json  # noqa: E402
acc_file = os.path.join(PROFILE, "account.json")
with open(acc_file, "w") as handle:
    _json.dump({"refresh_token": "made-up", "id_token": "made.up.token"}, handle)
signed = [li.label for _, li, _ in step("menu, signed in", "/")]
os.remove(acc_file)
signed_out = [li.label for _, li, _ in step("menu, signed out", "/")]
report(any("My List" in l for l in signed) and not any("My List" in l for l in signed_out),
       "sign-in is re-read every call", "signed in: My List shown; signed out: gone")
# A search with '/' in it ('AC/DC') must open its groups.
acdc = step("search 'AC/DC'", "/search/" + urllib.parse.quote("AC/DC", safe=""))
for u, li, f in acdc[:1]:
    if "/search/" in u:
        step("  group of 'AC/DC'", u, want_items=False)
for u, li, f in root:
    print("      menu: %-30s -> %s" % (li.label, u.replace("plugin://plugin.video.redbull.tv", "")))
check_play("live: World of Red Bull", "/iptv/play")
chans = step("Live TV (24/7 channels)", "/live")
if len(chans) < 9:
    report(False, "24/7 channels listed", "%d, expected 9" % len(chans))
for u, li, f in chans[1:3]:
    check_play("  24/7: " + li.label, u)
disc = step("Discover", "/product/discover")
clip = episode = film = show = paged = None
for u, li, f in disc[:10]:
    items = step("  " + li.label, u)
    if any("page=2" in iu for iu, ili, iff in items):
        paged = (u, li.label, [iu for iu, ili, iff in items if "page=2" in iu][0])
    for iu, ili, iff in items:
        if "/show/" in iu and not show:
            show = (iu, ili.label, ili)
        if "/play/" in iu:
            if "films" in iu and not film:
                film = (iu, ili.label, ili)
            elif "episode-videos" in iu and not episode:
                episode = (iu, ili.label)
            elif "videos" in iu and not clip:
                clip = (iu, ili.label)
for what, it in (("clip", clip), ("episode", episode)):
    if it:
        check_play("play %s: %s" % (what, it[1][:24]), it[0])
if film:
    # A film plays on select; its page (trailer, related) is in the context menu.
    check_play("play film: " + film[1][:24], film[0])
    page = [cmd for label, cmd in getattr(film[2], "menu", []) if "/extras/" in cmd]
    if page:
        sub = step("  film's Trailer & related: " + film[1][:24], page[0].split("(", 1)[1].rstrip(")"), want_items=True)
        report(not any(li.label.lower().startswith("play film") for u, li, f in sub), "  ...without Play Film",
               ", ".join(li.label for u, li, f in sub))
    else:
        report(False, "film's Trailer & related", "no context menu entry")
else:
    report(False, "play film", "no film in Discover")
# Films in Channels' playlists (marked action 'view') play on select too.
films_seen = films_play = 0
for iu, ili, iff in step("a Channels playlist with films", "/collection/playlists::eb41f1f6-b718-41f2-b8dc-b449a9fb99c6"):
    if "films" in iu:
        films_seen += 1
        films_play += "/play/" in iu
report(films_seen and films_seen == films_play, "films in Channels play on select", "%d of %d" % (films_play, films_seen))
# A show opens on its episodes (seasons from tv-api.redbull.com).
if not show:
    for u, li, f in step("menu: Shows (for a show)", "/product/shows")[:4]:
        for iu, ili, iff in step("  " + li.label, u):
            if "/show/" in iu:
                show = (iu, ili.label, ili)
                break
        if show:
            break
if show:
    eps = step("show: " + show[1][:24], show[0])
    playable = [u for u, li, f in eps if "/play/" in u]
    seasons = [u for u, li, f in eps if "/collection/" in u and "season" in u]
    report(bool(playable or seasons), "show opens on episodes or seasons", "%d episodes, %d seasons; context menu: %s"
           % (len(playable), len(seasons), [label for label, cmd in getattr(show[2], "menu", [])]))
    if playable:
        check_play("play episode of " + show[1][:20], playable[0])
else:
    report(False, "show opens on episodes", "no show found")
# Lists longer than 20 get a Next page entry.
if paged:
    more = step("  next page of " + paged[1][:24], paged[2])
    report(len(more) > 0, "next page", "%s: page 2 has %d entries" % (paged[1], len(more)))
else:
    report(False, "next page", "no Discover list offered a second page")
for u, li, f in root:
    if "/collection/" in u or "/product/" in u and "discover" not in u:
        step("menu: " + li.label, u)
found = step("search 'snowboard'", "/search")
groups = [(u, li) for u, li, f in found if f and "/search/" in u]
report(len(groups) >= 3, "  search groups", ", ".join(li.label for u, li in groups))
for u, li in groups[:2]:
    step("    " + li.label, u)

# Items the API sends now and then: a live event, an upcoming one (this
# used to crash the listing), an episode with season/episode numbers.
fakes = {
    "live": {"id": "rrn:content:live-videos:x", "type": "video", "title": "Some Final", "playable": True,
             "status": {"label": "Live", "start_time": "2026-11-29T20:00:00.000+00:00"}},
    "upcoming": {"id": "rrn:content:live-videos:y", "type": "video", "title": "King of the Air", "playable": False,
                 "status": {"label": "Upcoming", "start_time": "2026-12-05T18:00:00.000+00:00"}},
    "episode": {"id": "rrn:content:episode-videos:z", "type": "video", "title": "Philippines Pro", "playable": True,
                "season_number": 1, "episode_number": 10, "show_name": "WSL Replay", "year": 2026, "maturity": "PG"},
}
for name, el in fakes.items():
    try:
        li = addon.generate_list_item(el, addon.PRODUCT)
        extra = ""
        if name == "upcoming":
            res = run(li.getPath())
            extra = " -> selecting it says %r" % ((res.get("dialog") or ("", ""))[0] or res.get("error"))
        ok = (name != "live" or "LIVE" in li.label) and (name != "upcoming" or "UPCOMING" in li.label and "dialog" in RESULT) \
            and (name != "episode" or li.info.get("episode") == 10 and li.info.get("mpaa") == "PG")
        report(ok, "item: " + name, "%r %s%s" % (li.label, {k: li.info.get(k) for k in ("season", "episode", "year", "mpaa") if li.info.get(k)}, extra))
    except Exception as exc:  # noqa: BLE001
        report(False, "item: " + name, traceback.format_exc().strip().splitlines()[-1])
# Red Bull sign-in up to the point a person signs in: a code, the link it
# goes with, and a poll that says 'not yet'. (Nothing is printed that would
# let someone else claim the code: the repository's logs are public.)
try:
    from account import Account
    acc = Account(PROFILE)
    code = acc.new_code()
    waiting = acc.poll(code["uuid"]) is None
    ok = bool(code.get("token")) and "activationCode=" in code.get("url", "") and code.get("qrcode", "").startswith("data:image/png") and waiting
    report(ok, "Red Bull sign-in (up to the person)", "code issued, QR code, link to account.redbull.com/activate, poll says not yet: %s" % waiting)
except Exception as exc:  # noqa: BLE001
    report(False, "Red Bull sign-in (up to the person)", "%r" % exc)
# The email sign-in's first step: the login page opens with an email
# field. (Sending an address from here always meets the captcha, so that
# part is tested at home.) Nothing secret is printed.
try:
    from account import EmailSignIn
    flow = EmailSignIn()
    page = flow.open_login()
    report(bool(flow.state) and 'name="username"' in page, "Red Bull email sign-in: login page", "identifier page with an email field")
except Exception as exc:  # noqa: BLE001
    report(False, "Red Bull email sign-in: login page", "%r" % exc)
# My List / Continue watching cards (the shape redbull.tv's data services
# send, from the owner's capture; public catalogue fields only).
try:
    card = {"id": "rrn:content:videos:4a6e181b-6b6a-44a8-adf8-86ebf26c040d", "title": "F1 vs MotoGP vs Rally vs Truck vs Snowmobile",
            "subheading": "Ultimate Winter Race 2026", "type": "video", "content_type": "clip", "playable": True, "year": 2026,
            "media_resources": {"rbtv_display_art_landscape": {}, "rbtv_display_art_portrait": {}}}
    li = addon.generate_list_item(dict(card, resources=list(card["media_resources"])), addon.PRODUCT)
    res = run(li.getPath())
    report("/play/" in li.getPath() and res.get("resolved"), "My List card", "%r plays: %s" % (li.label, bool(res.get("resolved"))))
except Exception as exc:  # noqa: BLE001
    report(False, "My List card", traceback.format_exc().strip().splitlines()[-1])
# The progress WebSocket's handshake, with a made-up token (nothing saved).
try:
    from account import websocket_send
    try:
        websocket_send("bookmarks.redbull.com", "/ws/bookmark/save?namespace=rbtv&uid=nobody&token=not-a-token", "{}")
        report(True, "progress WebSocket", "handshake answered 101 (token is checked later)")
    except Exception as exc:  # noqa: BLE001
        report("progress socket" in str(exc), "progress WebSocket", "server answered: %s" % exc)
except Exception as exc:  # noqa: BLE001
    report(False, "progress WebSocket", "%r" % exc)
try:
    chans = addon.redbull.get_iptv_channels()
    epg = addon.redbull.get_iptv_epg()
    n = sum(len(v) for v in epg.values())
    report(len(chans) >= 9 and all(epg.get(c["id"]) for c in chans), "IPTV channels and guide",
           "%d channels, %d programmes (Red Bull publishes no schedule since 2026-12: one block each)" % (len(chans), n))
except Exception as exc:  # noqa: BLE001
    report(False, "IPTV guide", "%r" % exc)

print("\nlog tail:")
for line in LOG[-10:]:
    print("  " + line[:220])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
