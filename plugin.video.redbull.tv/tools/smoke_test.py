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
        return self.inputs.pop(0) if self.inputs else "snowboard"

    inputs, way, answer = [], -1, False

    def contextmenu(self, items):
        RESULT["ways"] = items
        return Dialog.way

    def yesno(self, *a, **k):
        RESULT["asked"] = RESULT.get("asked", 0) + 1
        return Dialog.answer


class DialogProgress(object):
    def create(self, heading, message=""):
        RESULT["code box"] = (heading, message)

    def update(self, percent, message=""):
        RESULT["percent"] = percent

    def iscanceled(self):
        return False

    def close(self):
        RESULT["closed"] = True


class WindowDialog(object):
    def addControls(self, controls):
        RESULT["controls"] = controls
        RESULT["picture there"] = any(str(c).endswith(".png") and "login-" in str(c) and os.path.exists(c) for c in controls)

    def show(self):
        pass

    def close(self):
        RESULT["closed"] = True


class Label(object):
    def __init__(self, *a, **k):
        self.text = a[4]

    def setLabel(self, text):
        RESULT["clock"] = text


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
g.DialogProgress, g.WindowDialog, g.ControlLabel = DialogProgress, WindowDialog, Label
g.ControlImage = lambda left, top, width, height, name, **k: name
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


def run(path, handle="1"):
    RESULT.clear()
    url = path if path.startswith("plugin://") else "plugin://plugin.video.redbull.tv" + path
    parts = urllib.parse.urlsplit(url)
    argv = ["plugin://%s%s" % (parts.netloc, parts.path), handle, ("?" + parts.query) if parts.query else ""]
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
disc = step("Discover", "/page/PN-discover")
report(len(disc) >= 12, "Discover has the home page's rows", ", ".join(li.label for _, li, _ in disc))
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
    if "/collection/" in u or "/page/" in u and "PN-discover" not in u:
        step("menu: " + li.label, u)
found = step("search 'snowboard'", "/search")
groups = [(u, li) for u, li, f in found if f and "/search/" in u]
report(len(groups) >= 3, "  search groups", ", ".join(li.label for u, li in groups))
for u, li in groups[:2]:
    step("    " + li.label, u)

# Pages the v3 API no longer has: an athlete, a partner channel; an event has
# its seasons here and its buttons there.
athlete = [u for u, li, f in step("search: Athletes", [u for u, li in groups if "Athletes" in li.label][0]
                                  if any("Athletes" in li.label for _, li in groups) else "/search/verstappen")
           if "person-profiles" in u]
if athlete:
    step("  an athlete's videos", athlete[0])
else:
    report(False, "athletes in search", "none found")
for what, uid in (("Premier Padel", "rrn:content:tv-partner-channels:7bbfd0ef-86fd-40fd-be46-f245c351b77a"),
                  ("an event series", "rrn:content:event-series:ec7ccd54-b3be-522b-853d-429b926ae3ca")):
    report(len(step("page: " + what, "/page/" + uid)) >= 2, "  " + what + " has its rows", "")
# An event's buttons, from either address.
past = [u for u, li, f in step("past events", "/collection/rrn:content:collections:70163e33-da10-4b87-9ad5-d8ac88c708f1") if "event-profiles" in u]
replay = next((u for u in past[:6] if any("/play/" in iu for iu, ili, iff in step("  an event", u, want_items=False))), None)
report(bool(replay), "an event has its replay button", "")
real_address = addon.redbull.REDBULL_DYNAMIC
for what, address in (("new", real_address), ("old", real_address.replace("dynamic", "nothing"))):
    addon.redbull.REDBULL_DYNAMIC = address
    links = addon.redbull.get_links((replay or "").split("/page/")[-1])
    report(any(link.get("action") == "play" for link in links), "  buttons, %s address" % what, ", ".join(link.get("label") for link in links))
addon.redbull.REDBULL_DYNAMIC = real_address
real = addon.redbull.catalogue
addon.redbull.catalogue = lambda *a, **k: {}
step("Discover without the catalogue", "/page/PN-discover")
addon.redbull.catalogue = real

# A card's badge becomes the v3 status the labels are made from.
for what, card, want in (
        ("upcoming", {"id": "rrn:content:event-profiles:x", "badges": [{"type": "upcoming"}], "start_time": "2027-01-23T13:00:00.000Z"}, "UPCOMING Sat 23 Jan"),
        ("upcoming video", {"id": "rrn:content:live-videos:x", "type": "video", "playable": False, "badges": [{"type": "upcoming"}],
                            "start_time": "2027-01-23T13:00:00.000Z"}, "UPCOMING Sat 23 Jan"),
        ("never dated", {"id": "rrn:content:live-videos:x", "type": "video", "playable": False, "badges": [{"type": "time_tba"}],
                         "start_time": "2022-11-15T00:00:00.000Z"}, None),
        ("live", {"id": "rrn:content:live-videos:x", "type": "video", "playable": True, "badges": [{"type": "on_now"}]}, "LIVE"),
        ("replay", {"id": "rrn:content:live-videos:x", "type": "video", "playable": True, "badges": [{"type": "replay_available"}]}, None),
        ("24/7 channel", {"id": "rrn:content:video-channels:x", "playable": True, "badges": [{"type": "on_now"}]}, None)):
    li = addon.generate_list_item(addon.redbull.card_item(dict(card, title="T")), addon.PRODUCT)
    plays = "/play/" in li.getPath()
    report((want in li.label if want else li.label == "T") and plays == (what not in ("upcoming", "upcoming video", "never dated")),
           "card: " + what, "%r plays: %s" % (li.label, plays))

# Answers that go wrong, from a server here: cut off, not JSON, not a list of
# things, half an emoji. Each must end as the IOError the callers handle, and
# a search's words must not reach the log.
import http.server  # noqa: E402
import threading  # noqa: E402


class Broken(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        kind = self.path.split("?")[0].strip("/")
        if kind == "nothttp":
            self.wfile.write(b"garbage\r\n\r\n")
            return
        body = {"cut": b'{"collections": [', "text": b"<html>", "list": b"[1]", "bytes": b'{"a": "\xff"}',
                "emoji": b'{"title": "Ride \\ud83d on, \\ud83d\\ude00"}'}[kind]
        self.send_response(200)
        self.send_header("Content-Length", str(len(body) + (500 if kind == "cut" else 0)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Broken)
threading.Thread(target=server.serve_forever, daemon=True).start()
here = "http://127.0.0.1:%d/" % server.server_port
# This machine's proxy must not be asked for it
kept_env = os.environ.get("no_proxy")
os.environ["no_proxy"] = "127.0.0.1"
import urllib.request  # noqa: E402
kept_opener, urllib.request._opener = urllib.request._opener, None
logged, real_log = [], addon.xbmc.log
addon.xbmc.log = lambda msg, *a, **k: logged.append(str(msg))
for kind in ("cut", "nothttp", "text", "list", "bytes"):
    try:
        outcome = "returned %r" % addon.redbull.get_json(here + kind + "?q=secretword")
    except IOError as exc:
        outcome = "IOError: %s" % exc
    except Exception as exc:  # noqa: BLE001
        outcome = "%s, which nothing handles" % type(exc).__name__
    report(outcome.startswith("IOError") and "secretword" not in outcome, "broken answer: " + kind, outcome.replace(here, "/"))
title = addon.redbull.get_json(here + "emoji")["title"]
try:
    title.encode("utf-8")
    whole = "\U0001f600" in title
except UnicodeEncodeError:
    whole = False
report(whole, "half an emoji in a title", ascii(title))
# The same through the add-on's own pages: a message, not a Python error
real_hosts = {name: getattr(addon.redbull, name) for name in ("REDBULL_API", "REDBULL_CATALOGUE", "REDBULL_DYNAMIC", "REDBULL_SEARCH")}
kept = addon.redbull._token
for name in real_hosts:
    setattr(addon.redbull, name, here + "cut?" + {"REDBULL_API": "", "REDBULL_SEARCH": "{query}"}.get(name, "{uid}"))
for what, path in (("Discover", "/page/PN-discover"), ("a list", "/collection/x"), ("search", "/search/secretword"), ("an event", "/page/rrn:content:event-profiles:x"),
                   ("playing", "/play/rrn:content:videos:x")):
    addon.redbull._token = None
    res = run(path)
    report("error" not in res, "cut off: " + what, res.get("error") or "says %s" % (res.get("dialog") or res.get("ok") or "",))
addon.redbull._token = kept
addon.redbull._no_session_at = 0
for name, value in real_hosts.items():
    setattr(addon.redbull, name, value)
addon.xbmc.log = real_log
ours = [line for line in logged if "[routing] " not in line]      # the routing module's own debug lines hold every address
report(ours and not any("secretword" in line for line in ours), "search words stay out of the log",
       "%d lines %s" % (len(ours), [line[:90] for line in ours if "secretword" in line]))
server.shutdown()
urllib.request._opener = kept_opener
if kept_env is None:
    del os.environ["no_proxy"]
else:
    os.environ["no_proxy"] = kept_env
# Cancel in Test connection gives up before the next request
addon.redbull.canceled = lambda: True
try:
    addon.redbull.get_json("https://tv-api.redbull.com/")
    stopped = False
except IOError:
    stopped = True
addon.redbull.canceled = None
report(stopped, "Cancel stops the next request", "")
# Progress goes to the account that started the video, or nowhere


def login_file(sub):
    import base64 as b64
    part = b64.urlsafe_b64encode(_json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    with open(acc_file, "w") as out:
        _json.dump({"id_token": "x.%s.y" % part}, out)


import account as _acc  # noqa: E402
saved, real_save = [], _acc.Account.save_progress
_acc.Account.save_progress = lambda self, uid, position, duration: saved.append(self.user_id())
login_file("first")
watching = _acc.Account(PROFILE)
addon._save_progress(watching, "x", 1, 2)
login_file("second")
addon._save_progress(watching, "x", 1, 2)
os.remove(acc_file)
addon._save_progress(watching, "x", 1, 2)
_acc.Account.save_progress = real_save
report(saved == ["first"], "progress after another login", "saved for %s" % saved)

# Test connection: its steps pass, Cancel ends it, and mute is set, not switched.
import selftest  # noqa: E402
failed_steps, text = selftest.run(lambda name: True, addon.redbull, PROFILE)
report(failed_steps == 0, "Test connection", "%d lines" % len(text.splitlines()))
addon.redbull.canceled = lambda: True
failed_steps, text = selftest.run(lambda name: True, addon.redbull, PROFILE)
addon.redbull.canceled = None
report(failed_steps == 0 and "Canceled" in text, "Test connection, canceled", "")
sent = []
xbmc.executeJSONRPC = lambda text: sent.append(_json.loads(text)) or "{}"
selftest._mute(True)
selftest._mute(False)
report([(m["method"], m["params"]["mute"]) for m in sent] == [("Application.SetMute", True), ("Application.SetMute", False)], "Test connection's mute", "")

# Each current address by itself: above, the fallback would hide one that stopped.
def address(name, look):
    try:
        found = look()
        report(bool(found), "address: " + name, "%d" % len(found))
    except Exception as exc:  # noqa: BLE001
        report(False, "address: " + name, "%s %s" % (type(exc).__name__, str(exc)[:80]))


event = (replay or "").split("/page/")[-1]
for page_id in ("PN-discover", "shows", "films", "calendar", "events"):
    address("page " + page_id, lambda: addon.redbull.catalogue("products", page_id).get("collections"))
address("a list", lambda: addon.redbull.catalogue("collections", "playlists::eb41f1f6-b718-41f2-b8dc-b449a9fb99c6", "?limit=20&offset=20").get("cards"))
address("the 24/7 channels", addon.redbull._catalogue_channels)
address("an event's buttons", lambda: addon.redbull.get_json(addon.redbull.REDBULL_DYNAMIC.format(country=addon.redbull.country, uid=event)).get("links"))
for kind in addon.redbull.SEARCH_KINDS:
    address("search " + kind, lambda: addon.redbull._search_page("snowboard", kind)["items"])

# Each part on its old address, when the catalogue and its search are down.
real_json, hits = addon.redbull.get_json, []


def no_catalogue(url, *args, **kwargs):
    if "tv-api.redbull.com" in url:
        hits.append(url)
        raise IOError("down")
    return real_json(url, *args, **kwargs)


addon.redbull.get_json = no_catalogue
for what, path in (("Shows", "/page/shows"), ("Calendar", "/page/calendar"), ("Channels", "/collection/playlists::d554f1ca-5a8a-4d5c-a562-419185d57979"),
                   ("a list, page 2", "/collection/playlists::eb41f1f6-b718-41f2-b8dc-b449a9fb99c6?page=2"),
                   ("search", "/search/snowboard"), ("a search group", "/search/snowboard/0"), ("Live TV", "/live")):
    del hits[:]
    got = step("old address: " + what, path)
    report(len(got) >= 3 and hits, "  tried the new one first", "%d entries" % len(got))
addon.redbull.get_json = real_json
# And without the old API's session, browsing goes on.
del hits[:]


def no_v3(url, *args, **kwargs):
    if "api.redbull.tv" in url:
        hits.append(url)
        raise IOError("down")
    return real_json(url, *args, **kwargs)


kept = addon.redbull._token
addon.redbull._token, addon.redbull.get_json = None, no_v3
for what, path in (("Shows", "/page/shows"), ("search", "/search/snowboard")):
    report(len(step("no session: " + what, path)) >= 3, "  still opens", "session asked %d times" % len(hits))
addon.redbull._token, addon.redbull.get_json, addon.redbull._no_session_at = kept, real_json, 0

# Login, each way, up to where a person comes in; Red Bull's answers are made up.
import account as _account  # noqa: E402
asked, polls = [], []
PNG = "data:image/png;base64,iVBORw0KGgo="


def new_code():
    asked.append(1)
    return {"token": "ABC123", "uuid": "u", "qrcode": PNG, "interval": 0, "expires": addon.time.time() + 900,
            "url": "https://account.redbull.com/activate?activationCode=ABC123"}


real_account = (_account.Account.new_code, _account.Account.poll, addon.CODE_EVERY)
_account.Account.new_code = staticmethod(new_code)
_account.Account.poll = staticmethod(lambda uuid: polls.append(uuid) or ({"id_token": "made.up.token"} if len(polls) > 1 else None))
addon.CODE_EVERY = 0
for way, name in ((1, "Device Code"), (2, "QR Code")):
    del polls[:]
    Dialog.way = way
    res = dict(run("/account/sign-in", "-1"))
    stored = _account.Account(PROFILE).signed_in()
    left = [f for f in os.listdir(PROFILE) if f.startswith("login-")]
    shown = res.get("code box") if way == 1 else (res.get("clock"), res.get("picture there"))
    report(stored and res.get("closed") and not left and "ok" not in res and "error" not in res
           and ("ABC123" in str(shown) and "activate[" in str(shown) if way == 1 else res.get("picture there") and res.get("clock")),
           "login: " + name, "%s %s; stored: %s" % (res.get("ways"), shown, stored))
    _account.Account(PROFILE).sign_out()
Dialog.way, Dialog.answer = -1, False
res = run("/account/sign-in", "-1")
report("error" not in res and not _account.Account(PROFILE).signed_in(), "login: given up", "nothing stored")
# A code that runs out: a new one is offered.
poll, mono, clock = _account.Account.poll, addon.time.monotonic, [0]
_account.Account.poll = staticmethod(lambda uuid: None)
addon.time.monotonic = lambda: clock.__setitem__(0, clock[0] + 400) or clock[0]
Dialog.way = 1
res = dict(run("/account/sign-in", "-1"))
addon.time.monotonic = mono
report(res.get("asked") == 1 and res.get("closed") and "error" not in res, "login: code ran out", "asked for a new one")
_account.Account.new_code, _account.Account.poll = staticmethod(real_account[0]), staticmethod(real_account[1])
addon.CODE_EVERY = real_account[2]
# The new way (login.redbull.com's device codes), with made-up answers as in
# RFC 8628: waiting, asked too often, then entered; and turned down.
real_open, real_token = _account.build_opener, _account.token_request
says = []


class Opener(object):
    def open(self, request, timeout=0):
        import io
        says.append(request.full_url)
        return io.BytesIO(b'{"device_code": "D", "user_code": "WXYZ-1234", "verification_uri": "https://login.redbull.com/activate",'
                          b'"verification_uri_complete": "https://login.redbull.com/activate?user_code=WXYZ-1234", "expires_in": 900, "interval": 5}')


def token_says(replies):
    def ask(data, timeout=25):
        reply = replies.pop(0)
        if isinstance(reply, str):
            raise _account.SignInError('token: 403 {"error":"%s"}' % reply)
        return reply
    return ask


_account.build_opener = lambda *a: Opener()
import qr as _qr  # noqa: E402
drawn, real_png = [], _qr.png
_qr.png = lambda text, path, **k: drawn.append(text) or real_png(text, path, **k)
real_max, mono, clock = addon.CODE_EVERY, addon.time.monotonic, [0]
addon.time.monotonic = lambda: clock.__setitem__(0, clock[0] + 3) or clock[0]
_account.Account.new_code, _account.Account.poll = real_account[0], staticmethod(real_account[1])
for way, name in ((1, "Device Code"), (2, "QR Code")):
    _account.token_request = token_says(["authorization_pending", "slow_down", {"id_token": "made.up.token", "access_token": "a", "refresh_token": "r"}])
    Dialog.way = way
    res = dict(run("/account/sign-in", "-1"))
    shown = str(res.get("code box") if way == 1 else drawn)
    report(_account.Account(PROFILE).signed_in() and "error" not in res and "ok" not in res and "WXYZ-1234" in shown, "login, new way: " + name, shown[:110])
    _account.Account(PROFILE).sign_out()
_account.token_request = token_says(["access_denied"])
Dialog.way, Dialog.answer = 2, False
res = dict(run("/account/sign-in", "-1"))
report(res.get("asked") == 1 and "error" not in res and not _account.Account(PROFILE).signed_in(), "login, new way: turned down", "offers a new code")
addon.time.monotonic, _qr.png = mono, real_png
# A login is renewed with the client it was made with, an older one with the website's.
import base64 as _b64  # noqa: E402
asked_with = []
_account.token_request = lambda data, timeout=25: asked_with.append(data["client_id"]) or dict(access_token="a")
for payload in ({"aud": _account.DEVICE_CLIENT_ID}, {"aud": [_account.CLIENT_ID]}, {}):
    acc = _account.Account(PROFILE)
    acc.state = dict(refresh_token="r", id_token="x.%s.y" % _b64.urlsafe_b64encode(_json.dumps(payload).encode()).decode().rstrip("="))
    acc._renew()
    acc.sign_out()
report(asked_with == [_account.DEVICE_CLIENT_ID, _account.CLIENT_ID, _account.CLIENT_ID], "login: renewed with its own client", "")
_account.build_opener, _account.token_request = real_open, real_token
# What counts as entered: the tokens, whatever the 'claimed' field says.
real_http = _account._http_json
got = []
for reply in ({"uuid": "u", "claimed": ""}, {"uuid": "u", "access_token": "a", "id_token": "i", "refresh_token": "r"}):
    _account._http_json = lambda url, timeout=20, reply=reply: reply
    got.append(bool(_account.Account.poll({"uuid": "u"})))
_account._http_json = real_http
report(got == [False, True], "login: code entered", "waiting, then tokens: %s" % got)
# The email way: a wrong code is asked again; a captcha offers the device code.
tries = []


class Flow(object):
    def start(self, email):
        if email == "cap@example.com":
            raise _account.SignInError("captcha")

    def finish(self, code):
        tries.append(code)
        if code != "222222":
            raise _account.SignInError("the code was not accepted")
        return {"id_token": "made.up.token"}


real_flow, _account.EmailSignIn = _account.EmailSignIn, Flow
Dialog.way, Dialog.inputs = 0, ["me@example.com", "111111", "222222"]
res = dict(run("/account/sign-in", "-1"))
report(tries == ["111111", "222222"] and _account.Account(PROFILE).signed_in() and "error" not in res, "login: Email Code", "second code taken")
_account.Account(PROFILE).sign_out()
Dialog.inputs = ["cap@example.com"]
res = dict(run("/account/sign-in", "-1"))
report(res.get("asked") == 1 and "error" not in res, "login: captcha", "device code offered")
_account.EmailSignIn, Dialog.way, Dialog.inputs = real_flow, -1, []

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
    waiting = acc.poll(code) is None
    new = bool(code.get("device_code"))      # not the older way, whose page loops
    # Not with requests: its log would show the address, which holds the code
    opens = new and "/device/confirmation" in _account.EmailSignIn()._open(code["link"])[1]
    report(bool(new and code.get("token") and waiting and opens), "Red Bull sign-in (up to the person)",
           "code issued by %s, its page opens: %s, poll says not yet: %s" % ("login.redbull.com" if new else "the older way", opens, waiting))
    _account.Account._device_code, kept_way = staticmethod(lambda: (_ for _ in ()).throw(_account.SignInError("refused"))), _account.Account._device_code
    old = acc.new_code()
    _account.Account._device_code = staticmethod(kept_way)
    report(old.get("qrcode", "").startswith("data:image/png") and acc.poll(old) is None, "  the older way is still there", "")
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
           "%d channels, %d programmes (World of Red Bull: %d; a channel without a schedule gets one block)" % (len(chans), n, len(epg.get("redbulltv") or [])))
except Exception as exc:  # noqa: BLE001
    report(False, "IPTV guide", "%r" % exc)

print("\nlog tail:")
for line in LOG[-10:]:
    print("  " + line[:220])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
