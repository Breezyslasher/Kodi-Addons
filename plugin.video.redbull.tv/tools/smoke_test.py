#!/usr/bin/env python3
"""Drive the add-on's own router against the live Red Bull TV API, without
Kodi, the way Kodi 21 would call it (xbmc.translatePath is gone since Kodi 20).

Walks the main menu, the live stream, Discover and its collections, plays a
clip, an episode and a film, runs a search, and builds the IPTV Manager guide
-- recording what each step returns, and for each play whether the resolved
URL is an HLS playlist whose first variant lists segments that download.
Needs script.module.routing's routing.py on the path (the workflow fetches
it) and python-dateutil. Exits non-zero on any failure.
"""

import os
import re
import sys
import tempfile
import traceback
import types
import urllib.parse

import requests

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

    def setProperty(self, key, value):
        self.props[key] = value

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


class Dialog(object):
    def ok(self, heading="", message="", **k):
        LOG.append("DIALOG OK %r %r" % (heading, message))
        RESULT["dialog"] = (heading, message)

    def notification(self, *a, **k):
        LOG.append("NOTIFY %r" % (a,))

    def input(self, *a, **k):
        return "snowboard"


g = _mod("xbmcgui")
g.ListItem, g.Dialog = ListItem, Dialog
g.NOTIFICATION_INFO, g.NOTIFICATION_ERROR, g.INPUT_ALPHANUM = "info", "error", 0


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
for u, li, f in root:
    print("      menu: %-30s -> %s" % (li.label, u.replace("plugin://plugin.video.redbull.tv", "")))
check_play("live: World of Red Bull", "/iptv/play")
disc = step("Discover", "/product/discover")
clip = episode = film = None
for u, li, f in disc[:10]:
    items = step("  " + li.label, u)
    for iu, ili, iff in items:
        if "/play/" in iu:
            if "episode-videos" in iu and not episode:
                episode = (iu, ili.label)
            elif "videos" in iu and not clip:
                clip = (iu, ili.label)
        elif "films" in iu and not film:
            film = (iu, ili.label)
for what, it in (("clip", clip), ("episode", episode)):
    if it:
        check_play("play %s: %s" % (what, it[1][:24]), it[0])
if film:
    sub = step("  film page: " + film[1][:24], film[0], want_items=True)
    playable = [u for u, li, f in sub if "/play/" in u]
    if playable:
        check_play("play film: " + film[1][:24], playable[0])
    else:
        report(False, "play film: " + film[1][:24], "the film page lists nothing playable")
for u, li, f in root:
    if "/collection/" in u or "/product/" in u and "discover" not in u:
        step("menu: " + li.label, u)
step("search 'snowboard'", "/search")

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
try:
    epg = addon.redbull.get_iptv_epg()
    n = sum(len(v) for v in epg.values())
    report(n > 0, "IPTV guide", "%d programmes for %s" % (n, list(epg)))
except Exception as exc:  # noqa: BLE001
    report(False, "IPTV guide", "%r" % exc)

print("\nlog tail:")
for line in LOG[-10:]:
    print("  " + line[:220])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
