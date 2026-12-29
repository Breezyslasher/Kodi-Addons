#!/usr/bin/env python3
"""Drive the add-on's own router against the live adultswim.com, without Kodi.

Stubs the xbmc* modules, then walks what a user would: the root menu, Shows,
a show's free episodes, play one, Live streams, play one -- checking each step
returns entries and that each play resolves to a playlist that answers
#EXTM3U and whose first variant lists segments. Needs network access to
adultswim.com, so it runs on GitHub's runners (endpoint-checks.yml: on every
change to the add-on and daily), not the dev container. Exits non-zero on any failure.
"""

import os
import sys
import tempfile
import types
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="aswim-profile-")
SETTINGS = {"use_isa": "true", "debug_log": "true"}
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
        return {"id": "plugin.video.aswim", "name": "Adult Swim", "profile": PROFILE}[key]

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def setSetting(self, key, value):
        SETTINGS[key] = value

    def getLocalizedString(self, sid):
        return "#%d" % sid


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
    refused, gone = False, 0
    # A locked episode refused without a sign-in. Adult Swim sometimes still
    # lists an episode whose video is gone (2026-12-29: 404): skip those.
    for s0 in api.shows()[:20]:
        locked = [v for v in api.episodes(s0["url"], free_only=False) if v.get("auth") is not False]
        for v in locked[:3]:
            try:
                api.stream(v["id"])
            except AuthRequired:
                refused = True
            except VideoGone:
                gone += 1
                continue
            break
        if refused or (locked and not gone):
            break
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

live = step("Live streams", "action=live")
if live:
    check_play("  play live " + live[0][1].label[:21], q(live[0][0]))

print("\nlog tail:")
for line in LOG[-8:]:
    print("  " + line[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
