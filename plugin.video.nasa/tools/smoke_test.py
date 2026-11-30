#!/usr/bin/env python3
"""Drive the add-on's own router against the live plus.nasa.gov, without Kodi.

Stubs the xbmc* modules, then walks what a user would: the root menu, Live
(play the NASA+ channel), Latest videos (play one, next page), Series (one
series, play an episode), Topics, Search, the YouTube folder, and the IPTV
Manager channels and guide -- checking each step returns entries and that
each play resolves to a playlist that answers #EXTM3U and whose first
variant lists segments that download. Needs network access to NASA+, so it
runs on GitHub's runners (nasa-check.yml and the daily endpoint checks), not
the dev container. Exits non-zero on any failure.
"""

import os
import re
import sys
import tempfile
import types
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="nasa-profile-")
SETTINGS = {"use_isa": "false", "debug_log": "true"}
LOG, RESULT, failures = [], {}, []


def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGINFO, xbmc.LOGERROR, xbmc.LOGDEBUG = 1, 3, 0
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.getLanguage = lambda *a: "en"
xbmc.ISO_639_1 = 0


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.video.nasa", "name": "NASA+", "profile": PROFILE}[key]

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def setSetting(self, key, value):
        SETTINGS[key] = value

    def getLocalizedString(self, sid):
        # The real strings, so format slots (%s, %d) behave as in Kodi.
        m = re.search(r'msgctxt "#%d"\nmsgid "(.*)"' % sid, PO)
        return m.group(1).replace('\\"', '"') if m else "#%d" % sid


PO = open(os.path.join(ADDON, "resources", "language", "resource.language.en_gb", "strings.po"),
          encoding="utf-8").read()
_mod("xbmcaddon").Addon = Addon
_mod("xbmcvfs").translatePath = lambda p: p


class InfoTag(object):
    def __getattr__(self, name):
        return lambda *a: None


class ListItem(object):
    def __init__(self, label="", path="", offscreen=False):
        self.label, self.path, self.props = label, path, {}

    def setArt(self, a):
        pass

    def getVideoInfoTag(self):
        return InfoTag()

    def setProperty(self, k, v):
        self.props[k] = v

    def setMimeType(self, m):
        pass

    def setContentLookup(self, b):
        pass


g = _mod("xbmcgui")
g.ListItem = ListItem
g.NOTIFICATION_INFO, g.NOTIFICATION_ERROR = "info", "error"
g.WindowDialog = object                  # the sign-in QR window (not shown here)


class Dialog(object):
    def notification(self, *a, **k):
        LOG.append("NOTIFY %r" % (a,))


g.Dialog = Dialog
p = _mod("xbmcplugin")
p.SORT_METHOD_LABEL = 1
p.addSortMethod = lambda *a: None
p.setContent = lambda *a: None
p.addDirectoryItem = lambda h, url, li, isFolder=False: RESULT.setdefault("items", []).append((url, li, isFolder))
p.endOfDirectory = lambda h, succeeded=True, cacheToDisc=True: RESULT.update(ok=succeeded)
p.setResolvedUrl = lambda h, ok, li: RESULT.update(resolved=ok, li=li)

sys.path.insert(0, ADDON)
sys.argv = ["plugin://plugin.video.nasa/", "1", ""]
import default  # noqa: E402


def run(query):
    RESULT.clear()
    default.router(query)
    return RESULT


def q(url):
    return urllib.parse.urlsplit(url).query


def step(name, query, want_items=True):
    res = run(query)
    items = res.get("items") or []
    ok = res.get("ok", True) and (items or not want_items)
    print("%s  %-34s %d entries  e.g. %s" % ("OK  " if ok else "FAIL", name, len(items),
                                            ", ".join(li.label for _, li, _ in items[:4])))
    if not ok:
        failures.append(name)
    return items


def check_play(name, query):
    res = run(query)
    li = res.get("li")
    ok, detail = False, "not resolved"
    if res.get("resolved") and li is not None and li.path:
        # Request exactly what Kodi would: only the headers the add-on handed
        # InputStream Adaptive, and no cookies of our own.
        hdr = dict(urllib.parse.parse_qsl(li.props.get("inputstream.adaptive.manifest_headers", "")))
        hdr.setdefault("User-Agent", "Mozilla/5.0")
        r = requests.get(li.path, timeout=20, headers=hdr)
        var = [l for l in r.text.splitlines() if l and not l.startswith("#")]
        segs = 0
        if var:
            shdr = dict(urllib.parse.parse_qsl(li.props.get("inputstream.adaptive.stream_headers", ""))) or hdr
            # A master: follow its first variant. A media playlist (the add-on
            # hands Kodi's own player one variant): it is the variant.
            vr = requests.get(urllib.parse.urljoin(r.url, var[0]), timeout=20, headers=shdr) \
                if "#EXT-X-STREAM-INF" in r.text else r
            segs = vr.text.count("#EXTINF")
            if segs:
                seg = next(l for l in vr.text.splitlines() if l and not l.startswith("#"))
                sr = requests.get(urllib.parse.urljoin(vr.url, seg), timeout=20, headers=shdr, stream=True)
                segs = segs if sr.status_code == 200 else 0
        ok = r.status_code == 200 and r.text.startswith("#EXTM3U") and segs > 0
        detail = "%s %s segs=%d isa=%s %s" % (r.status_code, "master, variants=%d" % r.text.count("#EXT-X-STREAM-INF")
                                              if "#EXT-X-STREAM-INF" in r.text else "one variant", segs,
                                                       li.props.get("inputstream"), li.path.split("?")[0][-60:])
    print("%s  %-34s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        failures.append(name)


from lib import iptv  # noqa: E402
from lib.api import image  # noqa: E402

root = step("root menu", "")
live = step("Live", "action=live")
plus = [(u, li) for u, li, f in live if li.label == "NASA+"]
if plus:
    check_play("  play NASA+", q(plus[0][0]))
else:
    print("FAIL  NASA+ channel not listed")
    failures.append("NASA+ channel")
for u, li, f in live[1:3]:
    print("      also live/upcoming: %s" % li.label)

latest = step("Latest videos", "action=videos")
playables = [(u, li) for u, li, f in latest if not f]
if playables:
    check_play("  play " + playables[0][1].label[:28], q(playables[0][0]))
nxt = [u for u, li, f in latest if f]
if nxt:
    step("  next page", q(nxt[0]))

series = step("Series", "action=terms&tax=series")
for u, li, f in series[:3]:
    eps = step("  " + li.label.split("  ")[0][:30], q(u))
    if eps:
        check_play("    play " + eps[0][1].label[:26], q(eps[0][0]))
        break
topics = step("Topics", "action=terms&tax=topic")
if topics:
    step("  " + topics[0][1].label.split("  ")[0][:30], q(topics[0][0]))
step("Search 'moon'", "action=search&q=moon")
step("NASA on YouTube", "action=youtube")

api = default.get_api()
v0 = api.videos(1)[0][0]
print("      featured_image field: %r -> poster %s" % (type(v0.get("featured_image")).__name__, image(v0)[:90]))
ch = iptv.channels(api)
g = iptv.epg(api)
n_prog = sum(len(v) for v in g["epg"].values())
ok = len(ch["streams"]) == 2 and all(p["start"] < p["stop"] and p["title"] for v in g["epg"].values() for p in v)
print("%s  %-34s %d channels, %d guide entries (events)" % ("OK  " if ok else "FAIL", "IPTV Manager", len(ch["streams"]), n_prog))
if not ok:
    failures.append("IPTV Manager")
res = run("action=play_live&ch=plus")
print("%s  %-34s %s" % ("OK  " if res.get("resolved") else "FAIL", "IPTV NASA+ channel", (res.get("li").path[:70] if res.get("li") else "")))
if not res.get("resolved"):
    failures.append("IPTV NASA+")
res = run("action=play_live&ch=events")
print("      IPTV events channel: %s" % ("an event is on: " + res["li"].getLabel() if res.get("resolved") and hasattr(res.get("li"), "getLabel") else ("resolved" if res.get("resolved") else "nothing on now (fine)")))

print("\nlog tail:")
for line in LOG[-8:]:
    print("  " + line[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
