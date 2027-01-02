"""Stand-ins for Kodi's modules, and the steps the tests are made of."""

import os
import re
import sys
import tempfile
import types
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="ted-profile-")
SETTINGS = {"use_isa": "true", "debug_log": "true"}
LOG, RESULT, failures, SUBS, ENDLIST = [], {}, [], [], []


def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGINFO, xbmc.LOGERROR, xbmc.LOGDEBUG = 1, 3, 0
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.getLanguage = lambda *a: "en"
xbmc.ISO_639_1 = 0
xbmc.getCondVisibility = lambda cond: cond == "System.HasAddon(plugin.video.youtube)"
BUILTINS = []
xbmc.executebuiltin = lambda cmd, *a: BUILTINS.append(cmd)
xbmc.ENGLISH_NAME = 2
xbmc.convertLanguage = lambda code, fmt: {"fr": "French", "de": "German", "es": "Spanish", "ja": "Japanese"}.get(code, code)
xbmc.Actor = lambda name="", role="", order=-1, thumbnail="": (name, role, order, thumbnail)


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.video.ted.talks", "name": "TED Talks", "profile": PROFILE}[key]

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

    def setLabel(self, label):
        self.label = label

    def setArt(self, a):
        self.art = dict(a)

    def addContextMenuItems(self, items):
        self.menu = list(items)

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

    def input(self, *a, **k):
        return ""

    def select(self, heading, options, *a, **k):
        LOG.append("SELECT %s: %s" % (heading, options))
        return 0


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
g.INPUT_ALPHANUM, g.ALPHANUM_HIDE_INPUT = 0, 2
p = _mod("xbmcplugin")
p.SORT_METHOD_LABEL = 1
p.addSortMethod = lambda *a: None
p.setContent = lambda *a: None
p.addDirectoryItem = lambda h, url, li, isFolder=False: RESULT.setdefault("items", []).append((url, li, isFolder))
p.endOfDirectory = lambda h, succeeded=True, cacheToDisc=True: RESULT.update(ok=succeeded)
p.setResolvedUrl = lambda h, ok, li: RESULT.update(resolved=ok, li=li)

sys.path.insert(0, ADDON)
sys.argv = ["plugin://plugin.video.ted.talks/", "1", ""]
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
    if res.get("resolved") and li is not None and li.path.startswith("plugin://plugin.video.youtube/"):
        # On YouTube only so far: handed to the YouTube add-on.
        ok, detail = True, "YouTube add-on " + li.path.rsplit("=", 1)[-1]
    elif res.get("resolved") and li is not None and li.path:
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
            ENDLIST.append(("#EXT-X-ENDLIST" in vr.text, "#EXT-X-PLAYLIST-TYPE" in vr.text,
                            re.findall(r"#EXT-X-PLAYLIST-TYPE:\w+", vr.text)[:1]))
            if segs:
                seg = next(l for l in vr.text.splitlines() if l and not l.startswith("#"))
                sr = requests.get(urllib.parse.urljoin(vr.url, seg), timeout=20, headers=shdr, stream=True)
                segs = segs if sr.status_code == 200 else 0
        # Subtitle tracks are counted, not required: a talk out for a day or
        # two can have none yet. At least one played talk must have some.
        subs = r.text.count("TYPE=SUBTITLES")
        SUBS.append(subs)
        ok = r.status_code == 200 and r.text.startswith("#EXTM3U") and segs > 0
        detail = "%s %s segs=%d subtitle tracks=%d isa=%s %s" % (
            r.status_code, "master, variants=%d" % r.text.count("#EXT-X-STREAM-INF") if "#EXT-X-STREAM-INF" in r.text
            else "one variant", segs, subs, li.props.get("inputstream"), li.path.split("?")[0][-60:])
    print("%s  %-34s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        failures.append(name)



def with_images(items):
    """How many talks in a list carry a thumbnail."""
    return sum(1 for _u, li, f in items if not f and (getattr(li, "art", {}) or {}).get("thumb"))


def verdict(ok, name, detail=""):
    print("%s  %-34s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        failures.append(name)
