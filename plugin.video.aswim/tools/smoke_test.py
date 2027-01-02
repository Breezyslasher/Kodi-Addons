#!/usr/bin/env python3
"""Drive the add-on's own router against the live adultswim.com, without Kodi.

Stubs the xbmc* modules, then walks what a user would: the root menu, Shows,
a show's free episodes, play one, Live streams, play one -- checking each step
returns entries and that each play resolves to a playlist that answers
#EXTM3U and whose first variant lists segments. Needs network access to
adultswim.com, so it runs on GitHub's runners (endpoint-checks.yml: on every
change to the add-on and daily), not the dev container. Exits non-zero on any failure.
"""

import json
import os
import socket
import sys
import tempfile
import threading
import types
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="aswim-profile-")
SETTINGS = {"use_isa": "true", "debug_log": "true"}
LOG, RESULT, failures = [], {}, []


def _load_strings():
    """The real msgids from strings.po, so localize() behaves like Kodi's
    (format strings such as "Season %s" work)."""
    path = os.path.join(ADDON, "resources", "language", "resource.language.en_gb", "strings.po")
    out, sid = {}, None
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith('msgctxt "#'):
                    try:
                        sid = int(line.split("#", 1)[1].rstrip('"'))
                    except ValueError:
                        sid = None
                elif line.startswith('msgid "') and sid is not None:
                    out[sid] = line[len('msgid "'):-1]
                    sid = None
    except OSError:
        pass
    return out


_STRINGS = _load_strings()


def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGINFO, xbmc.LOGERROR, xbmc.LOGDEBUG = 1, 3, 0
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.getLanguage = lambda *a: "en"
xbmc.ISO_639_1 = 0
xbmc.Actor = lambda *a, **k: None


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.video.aswim", "name": "Adult Swim", "profile": PROFILE}[key]

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def setSetting(self, key, value):
        SETTINGS[key] = value

    def getLocalizedString(self, sid):
        return _STRINGS.get(sid, "#%d" % sid)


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

    def setSubtitles(self, subs):
        self.subs = subs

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


class Window(object):
    """The Home window's properties (the play route reads Test connection's
    selftest_play there: unset here, so a normal play)."""
    props = {}

    def __init__(self, *a):
        pass

    def getProperty(self, key):
        return self.props.get(key, "")


g.Window = Window
p = _mod("xbmcplugin")
p.SORT_METHOD_LABEL = 1
p.addSortMethod = lambda *a: None
p.setContent = lambda *a: None
p.addDirectoryItem = lambda h, url, li, isFolder=False: RESULT.setdefault("items", []).append((url, li, isFolder))
p.endOfDirectory = lambda h, succeeded=True, cacheToDisc=True: RESULT.update(ok=succeeded)
p.setResolvedUrl = lambda h, ok, li: RESULT.update(resolved=ok, li=li)

sys.path.insert(0, ADDON)
sys.argv = ["plugin://plugin.video.aswim/", "1", ""]
import default  # noqa: E402
from lib.api import ApiError  # noqa: E402


def run(query):
    RESULT.clear()
    default.router(query)
    return RESULT


def q(url):
    return urllib.parse.urlsplit(url).query


def iptv(action):
    """Stand in for IPTV Manager: listen, let the router connect back, read
    the one JSON document it writes."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(10)
    got = []

    def accept():
        c, _ = srv.accept()
        got.append(b"".join(iter(lambda: c.recv(65536), b"")))
        c.close()
    t = threading.Thread(target=accept)
    t.start()
    run("action=%s&port=%d" % (action, srv.getsockname()[1]))
    t.join(10)
    srv.close()
    return json.loads(got[0]) if got and got[0] else None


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
            vr = requests.get(urllib.parse.urljoin(r.url, var[0]), timeout=20, headers=shdr)
            segs = vr.text.count("#EXTINF")
            if segs:
                seg = next(l for l in vr.text.splitlines() if l and not l.startswith("#"))
                sr = requests.get(urllib.parse.urljoin(vr.url, seg), timeout=20, headers=shdr, stream=True)
                segs = segs if sr.status_code == 200 else 0
        ok = r.status_code == 200 and r.text.startswith("#EXTM3U") and segs > 0
        detail = "%s variants=%d segs=%d isa=%s %s" % (r.status_code, r.text.count("#EXT-X-STREAM-INF"), segs,
                                                       li.props.get("inputstream"), li.path.split("?")[0][-60:])
    print("%s  %-34s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        failures.append(name)


step("root menu", "")
shows = step("Shows", "action=shows")
played = False
for want in ("12 oz Mouse", "Smiling Friends", "Aqua Teen Hunger Force"):
    hit = [(u, li) for u, li, f in shows if li.label == want]
    if not hit:
        print("NOTE  show %s not listed" % want)
        continue
    eps = step("  " + want, q(hit[0][0]))
    if eps and eps[0][2]:                       # season folders: open the first season
        eps = step("    season", q(eps[0][0]))
    if eps:
        check_play("  play " + eps[0][1].label[:26], q(eps[0][0]))
        played = True
if not played:
    print("FAIL  no free episode reached")
    failures.append("play episode")
# TV-provider sign-in, as far as it goes without a person: the provider
# list (with YouTube TV), a registration code, its sign-in link reaching
# Adobe's provider hand-off, 'not yet' polling, and a locked episode refused
# without a sign-in.
try:
    from lib.api import AuthRequired
    from lib.tve import MVPD_CONFIG as MVPD, Tve
    api = default.get_api()
    tve = Tve(api.state, api.page_scripts)
    provs = tve.providers()
    cfg = (requests.get(MVPD, timeout=30).json() or {}).get("mvpd") or []
    shown = sum(1 for m in cfg if m.get("visible") is not False and (m.get("web") or {}).get("enabled") is not False)
    print("      providers: %d in Turner's config, %d offered on the web, %d listed" % (len(cfg), shown, len(provs)))
    yt = next((p for p in provs if p[0] == "YouTubeTV"), None)
    code = tve.regcode()
    link = requests.get(tve.activation_url(code["code"], (yt or provs[0])[0]), allow_redirects=False, timeout=20)
    polled = tve.poll(code["code"])
    tve.delete_code(code["code"])
    from lib.api import VideoGone
    refused, gone, tried = False, 0, 0
    # A locked episode must be refused without a sign-in. Keep looking until
    # one is refused: skip episodes whose video is gone (Adult Swim still
    # lists some; 2026-12-29: 404), and skip any that simply play -- a free or
    # live entry that slipped into a show's list is not the thing under test.
    for s0 in api.shows()[:20]:
        if refused or tried >= 15:
            break
        for v in api.episodes(s0["url"], free_only=False):
            if v.get("auth") is False or tried >= 15:
                continue
            tried += 1
            try:
                api.stream(v["id"])
            except AuthRequired:
                refused = True
                break
            except VideoGone:
                gone += 1
            except ApiError:
                continue          # e.g. a live stream that slipped into the list
    if gone:
        print("NOTE  %d listed episode(s) gone (404), skipped" % gone)
    ok = bool(provs and yt and code.get("code") and link.status_code in (301, 302) and not polled and refused)
    print("%s  %-28s %d providers (YouTube TV: %s), code issued, link -> %s, polled: %s, locked refused: %s" % (
        "OK  " if ok else "FAIL", "TV provider sign-in", len(provs), bool(yt), link.status_code, polled, refused))
    if not ok:
        failures.append("TV provider sign-in")
except Exception as exc:  # noqa: BLE001
    print("FAIL  TV provider sign-in: %r" % exc)
    failures.append("TV provider sign-in")

for name, query in (("Recently added", "action=recent"), ("Leaving soon", "action=leaving")):
    got = step(name, query)
    if got:
        check_play("  play " + got[0][1].label[:26], q(got[0][0]))
clip_shows = step("Clips", "action=clips")
if clip_shows:
    got = step("  " + clip_shows[0][1].label, q(clip_shows[0][0]))
    if got:
        check_play("    play clip " + got[0][1].label[:20], q(got[0][0]))
unlisted = [x for x in shows if "url=%2F" not in x[0] and "url=http" not in x[0]]
last = [x for x in unlisted if x[1].label == "Last Stream on the Left"]
if last:                               # its videos have the "me" media ids
    got = step("  " + last[0][1].label, q(last[0][0]))
    if got and "action=show" in got[0][0]:
        got = step("    season", q(got[0][0]))
    if got:
        check_play("    play " + got[0][1].label[:24], q(got[0][0]))
ok = bool(last) and len({x[1].label for x in shows}) == len(shows)
print("%s  %-34s %d shows without a page, no show twice" % ("OK  " if ok else "FAIL", "unlisted shows", len(unlisted)))
if not ok:
    failures.append("unlisted shows")

live = step("Live streams", "action=live")
marathon = [x for x in live if "play_live" in x[0]]   # simulcasts need a sign-in; play a free marathon
if marathon:
    check_play("  play live " + marathon[0][1].label[:21], q(marathon[0][0]))

# NGTV down: free videos play from Adult Swim's older copy, a locked one never
from unittest import mock  # noqa: E402

cat = default.catalogue(default.get_api())
free = [v for v in cat["videos"] if v["type"] == "CLIP"][:3] + default.AdultSwim.newest(cat, limit=5)
locked = [v for v in cat["videos"] if v["auth"]][:3]
with mock.patch.object(default.AdultSwim, "media", side_effect=ApiError("test: NGTV down")):
    plays = sum(bool(run("action=play&id=" + v["id"]).get("resolved")) for v in free)
    refused = all(not run("action=play&id=" + v["id"]).get("resolved") for v in locked)
ok = plays >= 2 and refused
print("%s  %-34s %d of %d free videos, locked ones refused: %s" % (
    "OK  " if ok else "FAIL", "NGTV down", plays, len(free), refused))
if not ok:
    failures.append("backup")

with_captions = sum(bool(default.get_api().captions(urllib.parse.parse_qs(q(u))["id"][0]))
                    for u, li, f in step("Newest, for captions", "action=recent")[:12])
print("%s  %-34s %d of the 12 newest" % ("OK  " if with_captions else "NOTE", "captions", with_captions))

step("Search 'rick'", "action=search&q=rick")
step("On TV schedule", "action=schedule")

streams = (iptv("iptv_channels") or {}).get("streams") or []
ok = len(streams) >= 1 and streams[0].get("preset") == 1 and streams[0].get("stream", "").startswith("plugin://")
print("%s  %-34s %d channels  e.g. %s" % ("OK  " if ok else "FAIL", "IPTV channels", len(streams),
                                          ", ".join(c["name"] for c in streams[:3])))
if not ok:
    failures.append("IPTV channels")
guide = (iptv("iptv_epg") or {}).get("epg") or {}
# Marathon channels always get a guide (contiguous blocks); simulcast guides
# come from the live broadcast rundown, so only require they are covered.
marathon_ids = {c["id"] for c in streams if "simulcast" not in c["id"]}
no_overlap = all(a["stop"] <= b["start"] for cid in marathon_ids
                 for a, b in zip(guide.get(cid, []), guide.get(cid, [])[1:]))
ok = bool(guide) and marathon_ids <= set(guide) and no_overlap
print("%s  %-34s %d programmes across %d/%d channels" % ("OK  " if ok else "FAIL", "IPTV guide",
                                                         sum(map(len, guide.values())), len(guide), len(streams)))
if not ok:
    failures.append("IPTV guide")

print("\nlog tail:")
for line in LOG[-8:]:
    print("  " + line[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
