#!/usr/bin/env python3
"""Drive the add-on's own router against the live Fawesome API, without Kodi.

Usage:
    python3 smoke_test.py

Stubs the xbmc* modules, then walks what a user would: the root menu, a
section, a row, a show's seasons and episodes, search, and play -- checking
each step returns entries and that play resolves to a stream that answers
#EXTM3U (or a video file). Needs network access to fawesome.tv, so it runs in
the endpoint checks (tools/check_endpoints.py), not the dev container.
Exits non-zero on the first broken step.
"""

import os
import re
import sys
import tempfile
import time
import types
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="fawesome-profile-")
SETTINGS = {"use_isa": "true", "subtitles": "true", "debug_log": "true"}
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
        return {"id": "plugin.video.fawesome", "name": "Fawesome", "profile": PROFILE}[key]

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
        return "love"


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
    next_at_resolve="fawesome.next" in PROPS)

sys.path.insert(0, ADDON)
import default  # noqa: E402


def run(query):
    RESULT.clear()
    RESULT["items"] = []
    sys.argv = ["plugin://plugin.video.fawesome/", "1", "?" + query]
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
        r = requests.get(stream, headers={"User-Agent": default.FawesomeApi("x").s.headers["User-Agent"]},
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
for wanted in ("Movies", "Shows"):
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

# Shows to test with, taken from the Shows section each run: fixed shows leave
# the catalogue (Love, Best of Looney Tunes did in 2026-12).
EPISODE = re.compile(r"^S\d+ E\d+")


def show_candidates(limit=20):
    """Shows from the Shows section's rows: an entry is a show when opening
    it lists episodes ("S01 E01 ...") or season folders; genre lists (lists
    of shows) are skipped. Returns (name, plugin url, items it lists)."""
    sec = [u for u, li, f in root if li.label == "Shows"]
    out, seen = [], set()
    for url, li, _ in (run(q(sec[0])).get("items") or [])[:8] if sec else []:
        for u2, l2, f2 in run(q(url)).get("items") or []:
            src = dict(urllib.parse.parse_qsl(q(u2))).get("url", "")
            if not f2 or "shows.php" not in src or src in seen:
                continue
            seen.add(src)
            items = [i for i in run(q(u2)).get("items") or [] if "page=" not in i[0]]
            if any(EPISODE.match(li3.label) for _, li3, f3 in items if not f3) or \
                    any(re.match(r"Season \d+", li3.label) for _, li3, f3 in items if f3):
                out.append((l2.label, u2, src, items))
            if len(out) >= limit:
                return out
    return out


shows = show_candidates()
api = default.get_api()
print("NOTE  %d shows to test with, e.g. %s" % (len(shows), ", ".join(s[0] for s in shows[:4])))

# A one-season show should descend straight to the episodes (no pointless
# single-season folder).
single = None
for name, url, src, _ in shows:
    try:
        _, seasons, _ = api.series(src)
    except Exception:  # noqa: BLE001
        continue
    if len(seasons) == 1:
        single = (name, url)
        break
if single:
    show = step("show %s (one season)" % single[0][:14], run(q(single[1])))
    if any(f for u, _, f in show if "page=" not in u):  # ignore the Next-page item
        print("FAIL  one-season show should list episodes, not a season folder")
        failures.append("single-season descend")
    eurl, eli = first(show, folder=False)
    if eurl:
        check_play("  play %s" % eli.label[:22], eurl)
else:
    print("NOTE  no one-season show among %d; single-season check skipped" % len(shows))

# Skip Buttons hand-off: playing an episode tells service.py its markers and
# the next episode (looked up live, as the web player does).
import json  # noqa: E402
handed = False
for name, url, src, _ in shows:
    eps = run(q(url)).get("items") or []
    if any(f for u, _, f in eps if "page=" not in u):    # season folders: open the first
        s1 = [u for u, li, f in eps if f and "page=" not in u][0]
        eps = run(q(s1)).get("items") or []
    e1 = [u for u, li, f in eps if not f and li.label.startswith("S01 E01")]
    e2 = [u for u, li, f in eps if not f and li.label.startswith("S01 E02")]
    if not (e1 and e2):
        continue
    run(q(e1[0]))
    hand = json.loads(PROPS.get("fawesome.playing") or "{}")
    hand["next"] = json.loads(PROPS.get("fawesome.next") or "{}").get("next")
    want = re.search(r"nid=(\d+)", e2[0]).group(1)
    # looked up after setResolvedUrl, so it never delays the start; markers
    # are what Fawesome publishes for the title (a dict, maybe empty)
    ok = (str(hand.get("next")) == want and isinstance(hand.get("marks"), dict)
          and not RESULT.get("next_at_resolve"))
    print("%s  hand-off %s S01E01  next=%s (want %s) marks=%s" % (
        "OK  " if ok else "FAIL", name[:16], hand.get("next"), want, hand.get("marks")))
    if not ok:
        failures.append("hand-off next/markers")
    handed = True
    break
if not handed:
    print("FAIL  no show among %d with S01 E01 and E02 for the hand-off check" % len(shows))
    failures.append("hand-off listing")

# Next episode across a season boundary: Tarzan S01's last -> S02's first.
tz = [it for it in api.search("tarzan")[0] if "shows.php" in str(it.get("url"))
      and str(it.get("title")).strip().lower() == "tarzan"]
if tz:
    _, seasons, _ = api.series(tz[0]["url"])
    s1, s2 = (seasons + [{}, {}])[:2]
    s1_eps, page = [], 0
    while True:
        items, more = api.feed(s1.get("feed") or s1.get("url"), page)
        s1_eps += [i for i in items if i.get("video_hls_url") or i.get("video_url")]
        if not more or page > 20:
            break
        page += 1
    first_s2 = [i for i in api.feed(s2.get("feed") or s2.get("url"))[0]
                if i.get("video_hls_url") or i.get("video_url")][:1] if s2 else []
    if s1_eps and first_s2:
        last = api.detail(s1_eps[-1]["node_id"])
        nxt = api.next_episode(last)
        ok = nxt == str(first_s2[0]["node_id"])   # the API gives numbers; next_episode strings
        print("%s  next across seasons (Tarzan)   S01 last %s -> %s (want S02E01 %s)" % (
            "OK  " if ok else "FAIL", last.get("node_id"), nxt, first_s2[0]["node_id"]))
        if not ok:
            failures.append("next across seasons")
    else:
        print("NOTE  Tarzan seasons not as expected; season-boundary check skipped")
else:
    print("NOTE  Tarzan not found; season-boundary check skipped")

# Live TV: the app's line-up, a channel that plays, and IPTV Manager's two
# documents over a real local socket (as IPTV Manager would read them).
import socket  # noqa: E402
import threading  # noqa: E402
from lib import iptv  # noqa: E402

genres = step("Live TV genres", run("action=live"))
allch = step("Live TV all channels", run("action=live&genre=all"))
if len(allch) < 50:
    print("FAIL  Live TV lists only %d channels" % len(allch))
    failures.append("live lineup size")
played = 0
for u, li, _ in allch[:12]:
    if played >= 3:
        break
    res = run(q(u))
    lli = res.get("li")
    ok = bool(res.get("resolved")) and lli is not None and lli.path.startswith("http")
    head = b""
    if ok:
        import requests
        r = requests.get(lli.path.split("|", 1)[0], timeout=20, headers={"User-Agent": "okhttp/4.9.2"})
        head = r.content[:7]
        ok = r.status_code == 200 and head.startswith(b"#EXTM3U") and b"#EXT-X-KEY" not in r.content
    print("%s  live play %-24s %s %s" % ("OK  " if ok else "FAIL", li.label[:24], head,
                                         lli.path[:70] if lli is not None else "not resolved"))
    if not ok:
        failures.append("live play " + li.label[:20])
    played += 1


def iptv_call(route, live):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port, got = srv.getsockname()[1], []

    def serve():
        conn, _ = srv.accept()
        buf = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
        got.append(buf)
        conn.close()

    t = threading.Thread(target=serve)
    t.start()
    handled = iptv.handle("plugin://plugin.video.fawesome" + route, str(port), live, log=lambda m: LOG.append(m))
    t.join(120)
    srv.close()
    return handled, json.loads(got[0].decode("utf-8")) if got else {}


live = default.get_live()
handled, doc = iptv_call("/iptv/channels", live)
streams = doc.get("streams") or []
ok = handled and len(streams) == len(allch) and all(x.get("stream", "").startswith("plugin://") for x in streams)
print("%s  IPTV channels                 %d streams, e.g. %s" % ("OK  " if ok else "FAIL", len(streams),
                                                             streams[0] if streams else None))
if not ok:
    failures.append("iptv channels")
# The full guide is one request per channel; check it on a slice.
import types as _types  # noqa: E402
few = _types.SimpleNamespace(lineup=lambda: live.lineup()[:6], guide=live.guide)
handled, doc = iptv_call("/iptv/epg", few)
guide = doc.get("epg") or {}
n = sum(len(v) for v in guide.values())
now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
on_now = sum(1 for v in guide.values() if any(p["start"] <= now < p["stop"] for p in v))
ok = handled and len(guide) == 6 and n > 0 and on_now >= 3
first = next((v[0] for v in guide.values() if v), None)
print("%s  IPTV EPG (6 channels)         %d programmes, %d channels on now, e.g. %s" % (
    "OK  " if ok else "FAIL", n, on_now, json.dumps(first)[:160]))
if not ok:
    failures.append("iptv epg")
if iptv.handle("plugin://plugin.video.fawesome/", "1", live):
    print("FAIL  IPTV handler claimed the root route")
    failures.append("iptv route")

found = step("search 'love'", run("action=search&q=love"))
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
pop = [u for u, li, f in root if li.label == STRINGS[32157]]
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
if STRINGS[32156] in menu:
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
orig_detail = default.FawesomeApi.detail
try:
    default.FawesomeApi.detail = lambda self, n: dict(real, video_hls_url="", video_url="comingsoon-2026-12-01")
    res = run("action=play&nid=%s" % nid)
    ok = res.get("resolved") is False and any("Coming" in line for line in LOG[-3:])
    print("%s  play a coming-soon title      resolved=%s, said %s" % ("OK  " if ok else "FAIL", res.get("resolved"), LOG[-1][:80]))
    if not ok:
        failures.append("coming soon")
    default.FawesomeApi.detail = lambda self, n: dict(real, video_hls_url="", video_url="https://example.invalid/a.mpd",
                                                video_format="mpd", drm="1")
    res = run("action=play&nid=%s" % nid)
    key = (res.get("li").props.get("inputstream.adaptive.license_key") if res.get("li") else "") or ""
    ok = res.get("resolved") and key.startswith(default.LICENSE_URL) and "CustomData=" in key and \
        len(key.split("CustomData=", 1)[1].split("&", 1)[0]) > 40
    print("%s  Widevine set-up               resolved=%s, licence %s, CustomData from drm.php: %s" % (
        "OK  " if ok else "FAIL", res.get("resolved"), key.split("|", 1)[0], "CustomData=" in key))
    if not ok:
        failures.append("widevine")
    default.FawesomeApi.detail = lambda self, n: dict(real, trailer_url="https://d8mvsutu6vcns.cloudfront.net/files/a8wn4hw/vi/09/75/10863056/s10863056.m3u8",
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
    default.FawesomeApi.detail = orig_detail

print("\nlog tail:")
for line in LOG[-12:]:
    print("  " + line[:200])
print("%d step(s) failed" % len(failures) if failures else "All steps passed")
sys.exit(1 if failures else 0)
