#!/usr/bin/env python3
"""Drive the add-on's own router against the live iFood.tv API, without Kodi.

Usage:
    python3 smoke_test.py

Stubs the xbmc* modules, then walks what a user would: the root menu, a
section, a row, a show's seasons and episodes, search, and play -- checking
each step returns entries and that play resolves to a stream that answers
#EXTM3U (or a video file). Needs network access to the site, so it runs in the
endpoint checks (tools/check_endpoints.py), not the dev container.
Exits non-zero on the first broken step.
"""

import os
import re
import sys
import tempfile
import types
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
ADDON_ID = "plugin.video.ifoodtv"
NAME = "iFood.tv"
SECTIONS = ('Home', 'Dish')   # root sections to walk to a playable title
SEARCH = "chicken"
PROFILE = tempfile.mkdtemp(prefix="ifoodtv-profile-")
SETTINGS = {"use_isa": "true", "subtitles": "true", "autoplay_next": "true", "debug_log": "true"}
LOG = []


# -- Kodi stubs ---------------------------------------------------------------

def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGINFO, xbmc.LOGERROR, xbmc.LOGDEBUG, xbmc.ISO_639_1 = 1, 3, 0, 0
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.getLanguage = lambda *a: "en"
xbmc.executebuiltin = lambda cmd, *a: LOG.append("BUILTIN %s" % cmd)


class Actor(object):
    def __init__(self, name, *a, **k):
        self.name = name


xbmc.Actor = Actor


# The add-on's own strings (some carry %s), as Kodi would give them.
STRINGS = {int(m.group(1)): m.group(2) for m in re.finditer(
    r'msgctxt "#(\d+)"\s*msgid "((?:[^"\\]|\\.)*)"',
    open(os.path.join(ADDON, "resources", "language", "resource.language.en_gb", "strings.po"), encoding="utf-8").read())}


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": ADDON_ID, "name": NAME, "profile": PROFILE}[key]

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def setSetting(self, key, value):
        SETTINGS[key] = value

    def getLocalizedString(self, sid):
        return STRINGS.get(sid, "#%d" % sid)


_mod("xbmcaddon").Addon = Addon
_mod("xbmcvfs").translatePath = lambda p: p


class InfoTag(object):
    def __getattr__(self, name):
        def setter(*a):
            self.__dict__.setdefault("_set", {})[name] = a[0] if a else None
        return setter


class ListItem(object):
    def __init__(self, label="", path="", offscreen=False):
        self.label, self.path, self.props, self.art = label, path, {}, {}
        self.tag, self.subs, self.mime = InfoTag(), [], ""

    def setArt(self, art):
        self.art.update(art)

    def getVideoInfoTag(self):
        return self.tag

    def setProperty(self, k, v):
        self.props[k] = v

    def setPath(self, p):
        self.path = p

    def setMimeType(self, m):
        self.mime = m

    def setContentLookup(self, v):
        pass

    def setSubtitles(self, s):
        self.subs = s

    def addStreamInfo(self, kind, info):
        self.__dict__.setdefault("streams", []).append((kind, info))

    def addContextMenuItems(self, items, replaceItems=False):
        self.__dict__.setdefault("context", []).extend(items)


class Dialog(object):
    def notification(self, *a, **k):
        LOG.append("NOTIFY %r" % (a,))

    def ok(self, *a):
        LOG.append("OK %r" % (a,))

    def input(self, *a, **k):
        return SEARCH


xbmcgui = _mod("xbmcgui")
PROPS = {}


class Window(object):
    def __init__(self, *a): pass
    def setProperty(self, k, v): PROPS[k] = v
    def getProperty(self, k): return PROPS.get(k, "")
    def clearProperty(self, k): PROPS.pop(k, None)


xbmcgui.ListItem, xbmcgui.Dialog, xbmcgui.Window = ListItem, Dialog, Window
xbmcgui.NOTIFICATION_INFO = xbmcgui.NOTIFICATION_ERROR = 0
xbmcgui.INPUT_ALPHANUM = xbmcgui.INPUT_NUMERIC = xbmcgui.ALPHANUM_HIDE_INPUT = 0

RESULT = {}
xbmcplugin = _mod("xbmcplugin")
xbmcplugin.addDirectoryItem = lambda h, url, li, folder=False: RESULT["items"].append((url, li, folder))
xbmcplugin.setContent = lambda h, c: RESULT.__setitem__("content", c)
xbmcplugin.endOfDirectory = lambda h, succeeded=True, cacheToDisc=True: RESULT.__setitem__("ok", succeeded)
xbmcplugin.setResolvedUrl = lambda h, ok, li: RESULT.update(resolved=ok, li=li,
    next_at_resolve="ifoodtv.next" in PROPS)

sys.path.insert(0, ADDON)
import default  # noqa: E402
from lib.api import is_episode, kind  # noqa: E402


def run(query):
    RESULT.clear()
    RESULT["items"] = []
    sys.argv = ["plugin://%s/" % ADDON_ID, "1", "?" + query]
    default.HANDLE, default.BASE = 1, sys.argv[0]
    default.main()
    return RESULT


def q(url):
    return url.split("?", 1)[1]


failures = []


def step(name, res, need_items=True):
    items = res.get("items") or []
    folders = sum(1 for i in items if i[2])
    ok = res.get("ok", True) and (items or not need_items)
    print("%s  %-28s %3d entries (%d folders) content=%s  e.g. %s" % (
        "OK  " if ok else "FAIL", name, len(items), folders, res.get("content"),
        ", ".join(i[1].label for i in items[:4])))
    if not ok:
        failures.append(name)
    return items


def first(items, folder):
    """The first folder (folder=True) or title to play (False). Titles
    marked COMING are skipped: they are not out yet, and the add-on says so
    rather than play them (checked on its own below)."""
    for url, li, is_folder in items:
        if is_folder == folder and "page=" not in url and not (not folder and "COMING" in li.label):
            return url, li
    return None, None


def check_play(name, url):
    res = run(q(url))
    li = res.get("li")
    ok = bool(res.get("resolved")) and li is not None and li.path.startswith("http")
    detail = ""
    if ok:
        import requests
        stream = li.path.split("|", 1)[0]
        r = requests.get(stream, headers={"User-Agent": default.FtApi("x").s.headers["User-Agent"]},
                         timeout=20, stream=True)
        head = next(r.iter_content(256), b"")
        ok = r.status_code == 200 and (head.startswith(b"#EXTM3U") or b"ftyp" in head[:16])
        # Subtitles are local <lang>.vtt files (so Kodi labels them), preferred
        # language first; each a real WEBVTT. Audio track labelled too.
        sub_langs = [os.path.splitext(os.path.basename(p))[0] for p in li.subs]
        for p in li.subs:
            # UTF-8 as served: an accent read as Latin-1 and saved again turns
            # into 'Ã' followed by another character.
            try:
                text = open(p, "rb").read().decode("utf-8") if os.path.isfile(p) else ""
            except UnicodeDecodeError:
                text = ""
            if not text.lstrip("\ufeff").lstrip().startswith("WEBVTT") or re.search("Ã[\x80-\xbf©¨ª«¡³º±§]", text):
                ok = False
        if "en" in sub_langs and sub_langs[0] != "en":
            ok = False
        audio = [i.get("language") for k, i in getattr(li, "streams", []) if k == "audio"]
        detail = "%s %s isa=%s subs=%s audio=%s %s" % (
            r.status_code, head[:7], li.props.get("inputstream"),
            sub_langs or "none", audio or "none", stream[:70])
    print("%s  %-28s %s" % ("OK  " if ok else "FAIL", name, detail or "not resolved"))
    if not ok:
        failures.append(name)


root = step("root menu", run(""))
names = [li.label for _, li, _ in root]
# Every section in the menu holds iFood.tv rows only: 'My Videos' (a
# promotion of Fawesome, whose titles do not play here) is left out.
import urllib.parse as _up  # noqa: E402
from lib.api import SITE_ID  # noqa: E402
foreign = [(sec["name"], r["name"]) for sec in api_check.sections() for r in api_check.rows(url=sec["url"])
           if dict(_up.parse_qsl(_up.urlsplit(r["url"]).query)).get("siteId", SITE_ID) != SITE_ID] \
    if (api_check := default.get_api()) else []
print("%s  %-28s %s" % ("FAIL" if foreign or "My Videos" in names else "OK  ", "only iFood.tv rows",
                        foreign[:3] or ("My Videos listed" if "My Videos" in names else "")))
if foreign or "My Videos" in names:
    failures.append("only iFood.tv rows")
for wanted in SECTIONS:
    sec = [u for u, li, f in root if li.label == wanted]
    if not sec:
        print("FAIL  section %s missing from root (%s)" % (wanted, names))
        failures.append("section " + wanted)
        continue
    rows = step("section " + wanted, run(q(sec[0])))
    # Open rows until one yields a playable title (some rows are lists of lists).
    played = False
    for url, li, _ in rows[:6]:
        items = step("  row %s" % li.label[:22], run(q(url)))
        vurl, vli = first(items, folder=False)
        if not vurl:
            furl, fli = first(items, folder=True)
            if furl:
                sub = step("    open %s" % fli.label[:20], run(q(furl)))
                vurl, vli = first(sub, folder=False)
                if not vurl:
                    s2, sli = first(sub, folder=True)
                    if s2:
                        eps = step("      open %s" % sli.label[:18], run(q(s2)))
                        vurl, vli = first(eps, folder=False)
        if vurl:
            check_play("  play %s" % vli.label[:22], vurl)
            played = True
            break
    if not played:
        print("FAIL  no playable title reached in %s" % wanted)
        failures.append("play " + wanted)

# Skip Buttons hand-off: playing a title tells service.py its markers and,
# for an episode, the next one. Every play hands off; the first episode of a show in "Movies & Shows" gets its second episode.
import json  # noqa: E402
if PROPS.get("ifoodtv.playing"):
    hand = json.loads(PROPS["ifoodtv.playing"])
    ok = bool(hand.get("url") and hand.get("nid"))
    print("%s  hand-off last played title           nid=%s next=%s marks=%s" % (
        "OK  " if ok else "FAIL", hand.get("nid"), hand.get("next"), hand.get("marks")))
    if not ok:
        failures.append("hand-off recipe")
else:
    print("FAIL  no hand-off after play")
    failures.append("hand-off missing")

api = default.get_api()
show_secs = [s["name"] for s in api.sections() if re.search(r"show", s["name"], re.I)]
pair, queue, seen = None, [], set()
for name in show_secs:
    for row in api.rows(parent=name)[:6]:
        if "shows.php" in row["url"]:
            queue.append(row["url"])
        else:
            queue += [i["url"] for i in api.feed(row["url"])[0]
                      if kind(i) == "folder" and "shows.php" in str(i.get("url"))]
while queue and not pair and len(seen) < 15:
    u = queue.pop(0)
    if u in seen:
        continue
    seen.add(u)
    _, seasons, items = api.series(u)
    if not seasons:
        queue += [i["url"] for i in items if kind(i) == "folder" and "shows.php" in str(i.get("url"))]
        continue
    vids = [v for v in api.feed(seasons[0].get("feed") or seasons[0].get("url"))[0]
            if kind(v) == "video" and is_episode(v)]
    if len(vids) >= 2:
        pair = vids[:2]
if pair:
    PROPS.clear()
    run("action=play&nid=%s" % pair[0]["node_id"])
    hand = json.loads(PROPS.get("ifoodtv.playing") or "{}")
    hand["next"] = json.loads(PROPS.get("ifoodtv.next") or "{}").get("next")
    # looked up after setResolvedUrl, so it never delays the start
    ok = str(hand.get("next")) == str(pair[1]["node_id"]) and not RESULT.get("next_at_resolve")
    print("%s  hand-off episode %-13s next=%s (want %s) marks=%s" % (
        "OK  " if ok else "FAIL", str(pair[0].get("series_name"))[:13], hand.get("next"),
        pair[1]["node_id"], hand.get("marks")))
    if not ok:
        failures.append("hand-off next episode")
else:
    print("NOTE  no show with two episodes found in %s; next-episode check skipped" % show_secs)

found = step("search %r" % SEARCH, run("action=search&q=" + urllib.parse.quote(SEARCH)))
page2 = [u for u, li, f in found if "page=" in u]
if page2:
    step("search page 2", run(q(page2[0])))

# My List: add a title, confirm it lists, remove it, confirm it's gone.
nid = None
for u, _, _ in found:
    m = re.search(r"nid=(\d+)", u)
    if m:
        nid = m.group(1)
        break
if nid:
    run("action=queue_add&nid=%s" % nid)
    ml = step("My List (after add)", run("action=mylist"))
    if not any("nid=%s" % nid in u for u, _, _ in ml):
        print("FAIL  added title did not appear in My List")
        failures.append("mylist add")
    run("action=queue_remove&nid=%s" % nid)
    ml2 = run("action=mylist").get("items") or []
    if any("nid=%s" % nid in u for u, _, _ in ml2):
        print("FAIL  removed title still in My List")
        failures.append("mylist remove")
    else:
        print("OK    My List remove                cleared nid=%s" % nid)
else:
    print("FAIL  no node id from search to test My List")
    failures.append("mylist nid")

# Popular (root), More like this (context menu), and the website's overlays.
pop = [u for u, li, f in root if li.label == STRINGS[32137]]
if pop:
    step("Popular", run(q(pop[0])))
else:
    print("FAIL  Popular missing from root")
    failures.append("popular")
menu = []
for u, li, f in found:
    if not f:
        menu = [label for label, _ in getattr(li, "context", [])]
        break
if STRINGS[32136] in menu:
    print("OK    context menu                  %s" % menu)
else:
    print("FAIL  context menu has no More like this: %s" % menu)
    failures.append("context menu")
if nid:
    step("More like this (nid %s)" % nid, run("action=similar&nid=%s" % nid))

# Coming soon / leaving soon / trailer / Widevine, on titles shaped like the
# live ones (iFood.tv and Fawesome carry them; this site may not today).
soon = default.video_item({"title": "Soon", "node_id": "1", "video_url": "comingsoon-2026-12-01"})
leaving = default.video_item({"title": "Going", "node_id": "2", "video_hls_url": "https://x/a.m3u8", "leaving_soon": True})
ok = "COMING" in soon.label and "LEAVING SOON" in leaving.label
print("%s  overlays                      %r / %r" % ("OK  " if ok else "FAIL", soon.label, leaving.label))
if not ok:
    failures.append("overlays")
real = default.get_api().detail(nid) if nid else {}
orig_detail = default.FtApi.detail
try:
    default.FtApi.detail = lambda self, n: dict(real, video_hls_url="", video_url="comingsoon-2026-12-01")
    res = run("action=play&nid=%s" % nid)
    ok = res.get("resolved") is False and any("Coming" in line for line in LOG[-3:])
    print("%s  play a coming-soon title      resolved=%s, said %s" % ("OK  " if ok else "FAIL", res.get("resolved"), LOG[-1][:80]))
    if not ok:
        failures.append("coming soon")
    default.FtApi.detail = lambda self, n: dict(real, video_hls_url="", video_url="https://example.invalid/a.mpd",
                                                video_format="mpd", drm="1")
    res = run("action=play&nid=%s" % nid)
    key = (res.get("li").props.get("inputstream.adaptive.license_key") if res.get("li") else "") or ""
    ok = res.get("resolved") and key.startswith(default.LICENSE_URL) and "CustomData=" in key and \
        len(key.split("CustomData=", 1)[1].split("&", 1)[0]) > 40
    print("%s  Widevine set-up               resolved=%s, licence %s, CustomData from drm.php: %s" % (
        "OK  " if ok else "FAIL", res.get("resolved"), key.split("|", 1)[0], "CustomData=" in key))
    if not ok:
        failures.append("widevine")
    default.FtApi.detail = lambda self, n: dict(real, trailer_url="https://d8mvsutu6vcns.cloudfront.net/files/a8wn4hw/vi/09/75/10863056/s10863056.m3u8",
        trailer_format="hls")
    res = run("action=trailer&nid=%s" % nid)
    ok = res.get("resolved") and res["li"].path.endswith(".m3u8")
    print("%s  trailer                       resolved=%s %s" % ("OK  " if ok else "FAIL", res.get("resolved"),
                                                                  res["li"].path[-40:] if res.get("li") else ""))
    if ok:
        # The stream is a fixed sample trailer: if it is gone that is a stale
        # sample, not a broken add-on (the trailer step above tested that).
        before = len(failures)
        check_play("  trailer stream answers", "plugin://x/?action=trailer&nid=%s" % nid)
        if len(failures) > before:
            del failures[before:]
            print("NOTE  the sample trailer no longer answers; replace it in tools/smoke_test.py")
    if not ok:
        failures.append("trailer")
finally:
    default.FtApi.detail = orig_detail

print("\nlog tail:")
for line in LOG[-12:]:
    print("  " + line[:200])
print("%d step(s) failed" % len(failures) if failures else "All steps passed")
sys.exit(1 if failures else 0)
