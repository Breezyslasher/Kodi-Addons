#!/usr/bin/env python3
"""Drive the add-on's own router against the live film archive, without Kodi.

Stubs the xbmc* modules, then walks what a user would: the root menu, All
films (every page: the whole catalogue), sound and silent films, each way
to browse (one category of each, a second page where there is one), the
experts' choices, search; and plays films -- English-subtitled, the
Japanese original, and films whose video has an unusual name -- checking
each resolves to its HLS master's best level, whose segments
download. Runs on GitHub's runners (endpoint-checks.yml: on every change to
the add-on and daily). Exits non-zero on any failure.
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
PROFILE = tempfile.mkdtemp(prefix="jafc-profile-")
SETTINGS = {"english": "true", "debug_log": "true"}
LOG, RESULT, failures, BUILTINS = [], {}, [], []


def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGINFO, xbmc.LOGERROR, xbmc.LOGDEBUG = 1, 3, 0
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.executebuiltin = lambda cmd, *a: BUILTINS.append(cmd)


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.video.jafc", "name": "Japanese Animated Film Classics", "profile": PROFILE}[key]

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def getLocalizedString(self, sid):
        m = re.search(r'msgctxt "#%d"\nmsgid "(.*)"' % sid, PO)
        return m.group(1).replace('\\"', '"') if m else "#%d" % sid


PO = open(os.path.join(ADDON, "resources", "language", "resource.language.en_gb", "strings.po"),
          encoding="utf-8").read()
_mod("xbmcaddon").Addon = Addon
_mod("xbmcvfs").translatePath = lambda p: p


class InfoTag(object):
    def __init__(self):
        self.info = {}

    def __getattr__(self, name):
        if name.startswith("set"):
            return lambda v, *a: self.info.__setitem__(name[3:].lower(), v)
        raise AttributeError(name)


class ListItem(object):
    def __init__(self, label="", path="", offscreen=False):
        self.label, self.path, self.props, self.art, self.menu, self.tag = label, path, {}, {}, [], InfoTag()

    def setArt(self, a):
        self.art = dict(a)

    def addContextMenuItems(self, items):
        self.menu = list(items)

    def getVideoInfoTag(self):
        return self.tag

    def setProperty(self, k, v):
        self.props[k] = v

    def setMimeType(self, m):
        self.props["mime"] = m

    def setContentLookup(self, b):
        pass


g = _mod("xbmcgui")
g.ListItem = ListItem
g.NOTIFICATION_INFO, g.NOTIFICATION_ERROR = "info", "error"
g.INPUT_ALPHANUM = 0


class Dialog(object):
    def notification(self, *a, **k):
        LOG.append("NOTIFY %r" % (a,))

    def input(self, *a, **k):
        return "monkey"


g.Dialog = Dialog
p = _mod("xbmcplugin")
p.SORT_METHOD_UNSORTED, p.SORT_METHOD_VIDEO_YEAR, p.SORT_METHOD_LABEL_IGNORE_THE = 0, 1, 2
p.addSortMethod = lambda *a: None
p.setContent = lambda *a: None
p.setPluginCategory = lambda h, c: RESULT.update(category=c)
p.addDirectoryItem = lambda h, url, li, isFolder=False: RESULT.setdefault("items", []).append((url, li, isFolder))
p.endOfDirectory = lambda h, succeeded=True, cacheToDisc=True: RESULT.update(ok=succeeded)
p.setResolvedUrl = lambda h, ok, li: RESULT.update(resolved=ok, li=li)

sys.path.insert(0, ADDON)
sys.argv = ["plugin://plugin.video.jafc/", "1", ""]
import default  # noqa: E402


def run(query):
    RESULT.clear()
    default.router(query)
    return RESULT


def q(url):
    return urllib.parse.urlsplit(url).query


def fail(name):
    failures.append(name)


def check(ok, name, detail=""):
    print("%s  %-40s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        fail(name)
    return ok


def step(name, query, want=1):
    res = run(query)
    items = res.get("items") or []
    check(res.get("ok", True) and len(items) >= want, name, "%d entries  e.g. %s" % (
        len(items), ", ".join(li.label for _, li, _ in items[:4])))
    return items


def films_of(items):
    return [(u, li) for u, li, f in items if not f]


def walk(name, query):
    """Every page of a list: its films, and how many pages."""
    films, pages = [], 0
    while query and pages < 20:
        items = step("%s (page %d)" % (name, pages + 1), query)
        films += films_of(items)
        pages += 1
        nxt = [u for u, li, f in items if f and "page=" in u]
        query = q(nxt[0]) if nxt else None
    return films, pages


def check_play(name, query, want_english=None, want_file=None):
    res = run(query)
    li = res.get("li")
    if not (res.get("resolved") and li is not None and li.path):
        return check(False, name, "not resolved %s" % LOG[-2:])
    # The add-on hands Kodi the master's best level (Kodi is slow to open a
    # master): check it is a level, the best one, and its segments download.
    master = re.sub(r"/hls/auto/.*", "/hls/auto/master.m3u8", li.path)
    r = requests.get(master, timeout=30, headers={"User-Agent": "Kodi/21.2"})
    levels = re.findall(r"#EXT-X-STREAM-INF:.*?\bBANDWIDTH=(\d+).*\n(\S+)", r.text)
    top = max(levels, key=lambda x: int(x[0]))[1] if levels else None
    segs, ok_seg = 0, False
    if top and urllib.parse.urljoin(r.url, top) == li.path:
        vr = requests.get(li.path, timeout=30)
        segs = vr.text.count("#EXTINF")
        seg = next((l for l in vr.text.splitlines() if l and not l.startswith("#")), None)
        if seg:
            sr = requests.get(urllib.parse.urljoin(vr.url, seg), timeout=30, stream=True)
            ok_seg = sr.status_code == 200
            sr.close()
    lang = re.search(r"/nfc/([^/]+)/", li.path).group(1)
    ok = r.status_code == 200 and r.text.startswith("#EXTM3U") and segs > 0 and ok_seg
    if want_english is not None:
        ok = ok and lang.endswith("_en" if want_english else "_jp")
    if want_file:
        ok = ok and lang == want_file
    info = li.tag.info
    ok = ok and bool(info.get("title")) and bool(info.get("year"))
    return check(ok, name, "%s best of %d levels: %s segs=%d | %s, %s, %s min, dir. %s" % (
        lang, len(levels), li.path.rsplit("/", 2)[-2], segs, info.get("title", "")[:30], info.get("year"),
        (info.get("duration") or 0) // 60, (info.get("directors") or ["?"])[0]))


def directors_clean(items):
    return all(not re.search(r"^[A-Za-z ]+:|\*|^Unknown$", d) for _u, li in items
               for d in li.tag.info.get("directors") or [])


root = step("root menu", "", want=9)

allf, pages = walk("All films", "action=works")
ids = [int(urllib.parse.parse_qs(q(u))["id"][0]) for u, _li in allf]
check(len(set(ids)) >= 60 and pages >= 2, "  the whole catalogue", "%d films on %d pages" % (len(set(ids)), pages))
years = [li.tag.info.get("year") for _u, li in allf if li.tag.info.get("year")]
# The site sorts by release date, so a 1935 film can come before a 1934 one.
inversions = sum(1 for a, b in zip(years, years[1:]) if b < a)
check(len(years) >= 60 and inversions <= 3, "  oldest first, with years", "%s .. %s, %d out of order" % (
    years[:1], years[-1:], inversions))
check(sum(1 for _u, li in allf if li.art.get("thumb")) >= 60, "  films have pictures")
check(sum(1 for _u, li in allf if li.tag.info.get("plot")) >= 50, "  films have descriptions")
check(directors_clean(allf), "  directors are plain names")
tagged = [li.label for _u, li in allf if re.search(r"<[a-z/]|  ", li.label)]
check(not tagged, "  titles are plain text", tagged[:3])
both = [li for _u, li in allf if len(li.menu) == 2]
check(len(both) >= 50 and all(len(li.menu) in (0, 2) for _u, li in allf),
      "  context menu: English / Japanese", "%d films with both versions; %s" % (len(both), [m[0] for m in both[0].menu]))
check(sum(1 for _u, li in allf if li.tag.info.get("duration")) >= 60 and
      sum(1 for _u, li in allf if li.tag.info.get("studios")) >= 40, "  lengths and studios (from the JSON)")
check(any("Intertitles:" in li.tag.info.get("plot", "") for _u, li in allf), "  English intertitles where there are")

# The site's JSON (asked for with Accept: application/json): what the
# add-on reads, and what tells it the site still answers JSON.
import lib.api as api_mod  # noqa: E402
raw = requests.get(api_mod.SITE + "/en/works", params={"num": 10}, timeout=30,
                   headers=dict(api_mod.JSON_HEADERS, **{"User-Agent": api_mod.UA}))
keys = set((raw.json().get("works") or [{}])[0]) if "json" in raw.headers.get("Content-Type", "") else set()
need = {"id", "title", "title_en", "manufacture_date", "credit_director", "playtime", "sound", "exist_subtitles",
        "lead", "description", "thumbnail"}
check(need <= keys, "  the works list answers JSON with its fields", sorted(need - keys) or raw.headers.get("Content-Type"))

talkies = films_of(step("Films with sound", "action=works&sound=talkie"))
silents, _ = walk("Silent films", "action=works&sound=silent")
check(len(talkies) + len(silents) == len(set(ids)), "  sound + silent = all", "%d + %d" % (len(talkies), len(silents)))

for kind in ("stories", "characters", "motions", "techniques"):
    cats = step("Categories: " + kind, "action=categories&kind=" + kind, want=3)
    check(all(li.art.get("thumb", "").startswith("http") for _u, li, _f in cats), "  categories have pictures")
    check(not [li.label for _u, li, _f in cats if re.search(r"<[a-z/]|\( | \)", li.label)], "  category names are plain text")
    biggest = cats[0] if kind in ("characters", "motions") else \
        max(cats, key=lambda c: int((re.search(r"\((\d+)\)$", c[1].label) or [0, 0])[1]))
    # The count is of entries: a character or motion page lists a film once
    # per scene. The add-on shows each film once, with its English title.
    films = films_of(step("  " + biggest[1].label, q(biggest[0])))
    counted = re.search(r"\((\d+)\)$", biggest[1].label)
    want = int(counted.group(1)) if counted else 99
    check(bool(counted) == (kind in ("stories", "techniques")), "    counts shown only for films", biggest[1].label)
    fids = [urllib.parse.parse_qs(q(u))["id"][0] for u, _li in films]
    check(len(fids) == len(set(fids)) and 3 <= len(fids) <= want and
          all(re.search(r"[A-Za-z]", li.label) for _u, li in films),
          "    each film once, English titles", "%d films%s" % (len(fids), " of %d" % want if counted else ""))

exp = step("Experts' choice", "action=experts", want=5)
picks = films_of(step("  " + exp[0][1].label, q(exp[0][0]), want=1))
check(any("Why it was chosen" in li.tag.info.get("plot", "") for _u, li in picks), "    with the reasons",
      picks[0][1].tag.info.get("plot", "")[:70] if picks else "")

# The Search entry asks for words, then opens the results.
entry = [u for u, li, f in root if "action=search_prompt" in u]
BUILTINS[:] = []
run(q(entry[0]) if entry else "action=search_prompt")
upd = [b for b in BUILTINS if b.startswith("Container.Update(")]
if check(bool(upd) and "q=monkey" in upd[0], "Search asks, then opens results", upd[:1]):
    step("  search 'monkey'", q(upd[0][len("Container.Update("):-1]), want=2)
step("  search 'zzqqxx' (nothing)", "action=search&q=zzqqxx", want=0)
check(any("No films found" in l for l in LOG[-3:]), "    says so")

# Playback: the first film in English and in Japanese; then films whose
# video is not "<id>_en": another id (41061), a hash name (86947), only
# the original (71605) -- asked for English, says so and plays it.
first = ids[0]
check_play("play %d (English subtitles)" % first, "action=play&id=%d" % first, want_english=True)
check_play("play %d, Japanese original" % first, "action=play&id=%d&lang=jp" % first, want_english=False)
SETTINGS["english"] = "false"
check_play("play %d, setting: original" % first, "action=play&id=%d" % first, want_english=False)
SETTINGS["english"] = "true"
check_play("play 41061 (video under another id)", "action=play&id=41061", want_file="4106102_en")
check_play("play 86947 (video with a hash name)", "action=play&id=86947")
check((RESULT["li"].tag.info.get("directors") or [""])[0] == "Yasuji Murata", "    director without the role",
      RESULT["li"].tag.info.get("directors"))
n = len(LOG)
check_play("play 71605 in English (only original)", "action=play&id=71605&lang=en", want_english=False)
check(any("no English-subtitled" in l for l in LOG[n:]), "    says there is no English version")

print("\nlog tail:")
for line in LOG[-6:]:
    print("  " + line[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
