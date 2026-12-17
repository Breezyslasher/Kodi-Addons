#!/usr/bin/env python3
"""Drive the add-on's own router against the live TED API, without Kodi.

Stubs the xbmc* modules, then walks what a user would: the root menu,
Newest talks (play one, next page), Topics (one topic, its talks), Playlists
(one playlist), Speakers (a page, a speaker's talks), Search -- checking each
step returns entries, that talks carry images, and that a play resolves to
TED's HLS master, which answers #EXTM3U, lists subtitle tracks, and whose
first variant lists segments that download. Runs on GitHub's runners
(endpoint-checks.yml: on every change to the add-on and daily). Exits
non-zero on any failure.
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


root = step("root menu", "")
newest = step("Newest talks", "action=newest")
talks = [(u, li) for u, li, f in newest if not f]
print("      %d of %d with images" % (with_images(newest), len(talks)))
if talks:
    check_play("  play " + talks[0][1].label[:28], q(talks[0][0]))
    menu = [label for label, _cmd in getattr(talks[0][1], "menu", [])]
    print("      context menu: %s" % menu)
nxt = [u for u, li, f in newest if f]
if nxt:
    step("  next page", q(nxt[0]))
else:
    print("FAIL  Newest talks has no next page")
    failures.append("newest next page")

topics = step("Topics", "action=topics")
if len(topics) < 100:
    print("FAIL  only %d topics" % len(topics))
    failures.append("topics count")
sci = [(u, li) for u, li, f in topics if li.label.lower() == "science"] or [(u, li) for u, li, f in topics[:1]]
if sci:
    tt = step("  " + sci[0][1].label, q(sci[0][0]))
    tp = [(u, li) for u, li, f in tt if not f]
    if tp:
        check_play("    play " + tp[0][1].label[:26], q(tp[0][0]))

pls = step("Playlists", "action=playlists")
if pls:
    step("  " + pls[0][1].label[:30], q(pls[0][0]))

spk = step("Speakers", "action=speakers")
more = [u for u, li, f in spk if "page=" in u]
if more:
    step("  speakers page 2", q(more[0]))
# a speaker with talks: the first one TED lists (a fixed name can leave TED)
named = [(u, li) for u, li, f in spk if f and "page=" not in u]
if named:
    step("  talks by %s" % named[0][1].label[:20], q(named[0][0]))

# The Search entry asks for words, then opens the results folder.
search_entry = [u for u, li, f in root if "action=search_prompt" in u]
Dialog.input = lambda self, *a, **k: "climate change"
BUILTINS[:] = []
run(q(search_entry[0]) if search_entry else "action=search_prompt")
upd = [b for b in BUILTINS if b.startswith("Container.Update(")]
if not (search_entry and upd and "q=climate" in upd[0]):
    print("FAIL  Search entry did not open results: %r %r" % (search_entry, BUILTINS))
    failures.append("search prompt")
else:
    step("Search 'climate change' (typed)", q(upd[0][len("Container.Update("):-1]))
found = step("Search 'space'", "action=search&q=space")
print("      %d of %d search results with images" % (with_images(found), len([1 for _u, _l, f in found if not f])))
if with_images(found) == 0:
    print("FAIL  search results have no images")
    failures.append("search images")

# ted.com's home rows (Editor's Picks, the dubbed Multilingual talks)
rows = [(u, li) for u, li, f in root if "action=ribbon" in u]
print("%s  home rows                          %s" % ("OK  " if rows else "FAIL", [li.label for _u, li in rows]))
if not rows:
    failures.append("home rows")
dubbed_slug = None
for u, li in rows:
    items = step("  " + li.label[:32], q(u))
    if "multilingual" in li.label.lower() and items:
        dubbed_slug = urllib.parse.parse_qs(q(items[0][0])).get("slug", [None])[0]

# More like this, from a talk's context menu
if talks:
    slug = urllib.parse.parse_qs(q(talks[0][0]))["slug"][0]
    step("More like this", "action=related&slug=" + slug)

# A dubbed version: choose a language, then play what that chose
if dubbed_slug:
    BUILTINS[:] = []
    run("action=dubbed&slug=" + dubbed_slug)
    chosen = [b for b in BUILTINS if b.startswith("PlayMedia(")]
    if chosen:
        target = chosen[0][len("PlayMedia("):-1]
        print("      chose %s" % urllib.parse.parse_qs(q(target)).get("lang"))
        check_play("  play dubbed " + dubbed_slug[:22], q(target))
        res = RESULT.get("li")
        if res is not None and "/%s/manifest" % urllib.parse.parse_qs(q(target))["lang"][0] not in res.path:
            print("FAIL  the dubbed play did not use the dubbed stream: %s" % res.path)
            failures.append("dubbed stream")
    else:
        print("FAIL  choosing a dubbed version played nothing (%s)" % LOG[-2:])
        failures.append("dubbed choose")
else:
    print("FAIL  no dubbed talk found in the Multilingual row")
    failures.append("dubbed talk")

# Selecting a dubbed talk asks which language: the original first; a pick
# of the second entry plays a dubbed stream.
if dubbed_slug:
    Dialog.select = lambda self, heading, options, *a, **k: (LOG.append("SELECT %s" % options[:3]), 1)[1]
    res = run("action=play&slug=" + dubbed_slug)
    li = res.get("li")
    asked = [l for l in LOG if l.startswith("SELECT")][-1:]
    ok = bool(res.get("resolved")) and li is not None and re.search(r"/[a-z-]+/manifest\.m3u8", li.path or "")
    print("%s  select a dubbed talk -> asks     %s -> %s" % ("OK  " if ok else "FAIL", asked[0][:90] if asked else "no question",
                                                               (li.path if li is not None else "")[-45:]))
    if not ok:
        failures.append("dubbed ask")
    # "Play talks dubbed into Kodi's language": never asks. English Kodi ->
    # the original; French Kodi -> the French dub.
    SETTINGS["prefer_dubbed"] = "true"
    for kodi_lang, want in (("en", "original"), ("fr", "/fr/manifest")):
        xbmc.getLanguage = lambda *a, _l=kodi_lang: _l
        n = len([l for l in LOG if l.startswith("SELECT")])
        res = run("action=play&slug=" + dubbed_slug)
        li = res.get("li")
        path = li.path if li is not None else ""
        asked = len([l for l in LOG if l.startswith("SELECT")]) > n
        right = (not re.search(r"/[a-z]{2}(-[a-z]+)?/manifest", path)) if want == "original" else want in path
        ok = bool(res.get("resolved")) and not asked and right
        print("%s  prefer dubbed, Kodi '%s' -> %-9s %s" % ("OK  " if ok else "FAIL", kodi_lang, want if ok else "asked" if asked else "wrong", path[-45:]))
        if not ok:
            failures.append("prefer dubbed " + kodi_lang)
    xbmc.getLanguage = lambda *a: "en"
    SETTINGS.pop("prefer_dubbed", None)
    Dialog.select = lambda self, heading, options, *a, **k: 0

# Audio-only talks (TED "Podcast (audio only)"). TED no longer serves a
# separate MP3, so these play through their normal HLS stream like any talk.
AUDIO_ONLY = "sir_ken_robinson_sir_ken_robinson_still_wants_an_education_revolution"
try:
    import lib.api as _api
    _api.Ted().player(AUDIO_ONLY)
    audio_talk = True
except Exception:  # noqa: BLE001  the sample talk left TED: not the add-on's fault
    audio_talk = False
if audio_talk:
    check_play("audio-only talk plays (HLS)", "action=play&slug=" + AUDIO_ONLY)
else:
    print("NOTE  the sample audio-only talk is gone from TED; replace AUDIO_ONLY in tools/smoke_test.py")

import lib.api as api_mod  # noqa: E402
# Talks from the home rows and from search are completed: speaker photos,
# recorded date, dubbed flag (as the API's own lists have them).
for label, talks_of in (("home row", lambda: api_mod.Ted().ribbon_talks(0, "")),
                        ("search", lambda: api_mod.Ted().search("space")[0])):
    t = (talks_of() or [{}])[0]
    nodes = (t.get("speakers") or {}).get("nodes") if isinstance(t.get("speakers"), dict) else None
    ok = bool(nodes) and bool(t.get("recordedOn")) and "hasDubbedStreams" in t and any(n.get("photoUrl") for n in nodes)
    print("%s  %-34s %s recorded=%s photo=%s dubbed-flag=%s" % ("OK  " if ok else "FAIL", label + " talks completed", t.get("slug", "")[:30],
                                                             t.get("recordedOn"), bool(nodes and nodes[0].get("photoUrl")), t.get("hasDubbedStreams")))
    if not ok:
        failures.append(label + " completed")

# Talks carry speaker photos and the extra facts
api = default.get_api()
t = api.newest()[0][0]
print("      first talk: type=%r recorded=%r views=%r speakers=%s" % (
    (t.get("type") or {}).get("name"), t.get("recordedOn"), t.get("viewedCount"),
    [(n.get("firstname"), bool(n.get("photoUrl"))) for n in (t.get("speakers") or {}).get("nodes") or []]))

# A Kodi with script.module.certifi 2023.5.7 (Android, 2026-12): its roots
# lack graphql.ted.com's (Sectigo R46). The add-on adds it: the API must
# answer with that old certifi in place of the current one.
import subprocess  # noqa: E402
import lib.api as api_mod  # noqa: E402
old = tempfile.mkdtemp(prefix="certifi-2023-")
subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", old, "certifi==2023.5.7"], check=False)
old_pem = os.path.join(old, "certifi", "cacert.pem")
if os.path.exists(old_pem):
    import certifi  # noqa: E402
    real_where = certifi.where
    certifi.where = lambda: old_pem
    api_mod._BUNDLE[:] = []
    try:
        plain = requests.Session()
        plain.verify = old_pem
        try:
            plain.post(api_mod.GQL, json={"query": "{ videos(first: 1) { edges { node { slug } } } }"}, timeout=20)
            print("NOTE  certifi 2023.5.7 alone verified graphql.ted.com (TED's chain changed?)")
        except requests.exceptions.SSLError:
            print("      certifi 2023.5.7 alone: CERTIFICATE_VERIFY_FAILED (as on the owner's Kodi)")
        talks_old, _ = api_mod.Ted().newest()
        print("%s  API with certifi 2023.5.7         %d talks (bundle %s)" % ("OK  " if talks_old else "FAIL", len(talks_old),
                                                                            os.path.basename(str(api_mod._BUNDLE[0]))))
        if not talks_old:
            failures.append("old certifi")
    except Exception as exc:  # noqa: BLE001
        print("FAIL  API with certifi 2023.5.7         %r" % (exc,))
        failures.append("old certifi")
    finally:
        certifi.where = real_where
        api_mod._BUNDLE[:] = []
else:
    print("FAIL  could not install certifi 2023.5.7 to test with")
    failures.append("old certifi install")

print("      variant playlists: (has ENDLIST, has PLAYLIST-TYPE, type) %s" % ENDLIST)

if not any(SUBS):
    print("FAIL  no played talk had subtitle tracks (%s)" % SUBS)
    failures.append("subtitles")
else:
    print("OK    subtitle tracks in the HLS masters played: %s" % SUBS)

print("\nlog tail:")
for line in LOG[-8:]:
    print("  " + line[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
