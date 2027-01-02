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

# A speaker with more talks than a search for the name finds first: by number
import lib.api as tedapi  # noqa: E402


def verdict(ok, name, detail=""):
    print("%s  %-34s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        failures.append(name)


verdict(named and "id=" in named[0][0], "speakers carry their number")
robinson = tedapi.Ted().speaker_talks("Nobody Called This", "69")
verdict(len(robinson) > 1, "a speaker's talks by number", "%d" % len(robinson))

# Topic playlists, series, podcasts, transcript
if sci:
    lists = [(u, li) for u, li, f in run(q(sci[0][0])).get("items") or [] if "topic_playlists" in u]
    verdict(lists, "a topic has its playlists", lists[0][1].label if lists else "")
    if lists:
        found = step("  topic playlists", q(lists[0][0]))
        verdict(with_images([(u, li, False) for u, li, _f in found]) > 20 and any("after=" in u for u, _l, _f in found),
                "  with pictures and a next page")
shows = step("Series", "action=series")
verdict(len(shows) > 10, "TED's series", "%d" % len(shows))
many = [u for u, li, f in shows if "action=series" in u]
verdict(many, "  one has more seasons")
if many:
    seasons = step("  its seasons", q(many[0]))
    if seasons:
        step("    a season", q(seasons[0][0]))
casts = step("Podcasts", "action=podcasts")
verdict(len(casts) > 20, "TED's podcasts", "%d" % len(casts))
if casts:
    eps = step("  " + casts[0][1].label[:24], q(casts[0][0]))
    sounds = [(u, li) for u, li, f in eps if not f]
    verdict(len(sounds) == tedapi.EPISODES and len(eps) == len(sounds) + 1, "  a page and a next page")
    again = [u for u, li, f in run(q(eps[-1][0])).get("items") or [] if not f] if eps else []
    verdict(again and not set(again) & {u for u, _li in sounds}, "  page 2 has other episodes")
    if sounds:
        # As Kodi asks for it: Acast refuses Python's own name (403)
        r = requests.get(sounds[0][0], stream=True, timeout=20, headers={"User-Agent": "Kodi/22.0 (X11; Linux x86_64) Version/22.0"})
        verdict(r.ok and r.headers.get("content-type", "").startswith("audio/"), "  an episode plays", r.headers.get("content-type"))
for u, li, f in casts:                         # one that has ended, and is short: read to its end
    if "zigzag" in u or "jar-jar" in u:
        verdict(run(q(u)).get("items"), "  " + li.label[:30])
        break
READ = []
Dialog.textviewer = lambda self, heading, text, **k: READ.append((heading, text))
TALK = "sir_ken_robinson_do_schools_kill_creativity"
run("action=transcript&slug=" + TALK)
verdict(READ and "Key takeaways" in READ[-1][1] and "How are you?" in READ[-1][1] and "0:02" in READ[-1][1], "transcript and takeaways",
        "%d characters" % len(READ[-1][1]) if READ else "")
spoken = xbmc.getLanguage
xbmc.getLanguage = lambda *a: "de"
run("action=transcript&slug=" + TALK)
verdict("Guten Morgen" in READ[-1][1], "  in Kodi's language")
xbmc.getLanguage = lambda *a: "xx"
run("action=transcript&slug=" + TALK)
verdict("How are you?" in READ[-1][1], "  else in the talk's own")
xbmc.getLanguage = spoken
verdict(tedapi.clean({"a": ["x\ud83d", 1]}) == {"a": ["x?", 1]}, "half an emoji is taken out")
blank = default.ku.localize
default.ku.localize = lambda n: ""
verdict(len(run("action=newest").get("items") or []) > 20 and not [l for l in LOG[-5:] if "failed" in l], "lists open while Kodi has no texts yet")
default.ku.localize = blank
verdict(tedapi.seconds("1:02:03") == 3723 and tedapi.seconds("90") == 90 and tedapi.seconds("x") == 0, "episode lengths")
verdict(tedapi.plain("<p>One &amp; two</p><p>Three<br>four</p><hr><p>Hosted on Acast.</p>") == "One & two\nThree\nfour", "episode texts")

# Popular and surprise
top = step("Most popular", "action=popular")
verdict(len(top) == 25 and "ken_robinson" in top[0][0], "  the most viewed first, and a next page")
two = [[u for u, _l, _f in run("action=surprise").get("items") or []] for _ in range(2)]
verdict(len(two[0]) > 5 and two[0] != two[1], "Surprise me differs each time")

# The account, with a stand-in for TED's sign-in and account API (no real
# account in tests); the talks themselves come from TED.
import json  # noqa: E402
from lib import account  # noqa: E402

ACCOUNT = {"in": True, "saved": ["66"], "liked": [("1", "Talk"), ("9", "Playlist")], "seen": ["66"], "sent": [], "trouble": False}
LOGIN = os.path.join(PROFILE, "login.json")
real_post, real_get = requests.Session.post, requests.Session.get


class Answer(object):
    ok = True

    def __init__(self, body, code=200):
        self.status_code, self.body = code, body

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("%d" % self.status_code)


def account_answer(text):
    page = {"pageInfo": {"hasNextPage": False}}
    if ACCOUNT["trouble"]:
        return {"data": {"viewer": None}, "errors": [{"message": "Subgraph errors redacted"}]}
    if not ACCOUNT["in"]:
        return {"data": {"viewer": None}}
    if text.startswith("mutation"):
        ACCOUNT["sent"].append(text)
        return {"data": {"x": {"errors": ["no"] if "refuse" in text else None}}}
    if "entry:" in text:
        number = re.search(r'itemId: "(\d+)"', text).group(1)
        there = number in (ACCOUNT["saved"] if "yourListItem" in text else [n for n, _t in ACCOUNT["liked"]])
        return {"data": {"viewer": {"id": "u"}, "entry": {"id": "entry-" + number} if there else None}}
    if "userPlaylist(" in text:
        return {"data": {"userPlaylist": {"talks": [{"id": "66", "slug": "s", "title": "Mine"}]}}}
    return {"data": {"viewer": dict({"id": "u", "name": {"full": "N"}}, **{
        "savedTalks": dict(page, nodes=[{"itemId": n} for n in ACCOUNT["saved"]]),
        "favorites": dict(page, nodes=[{"favoriteableEntity": {"text": json.dumps({"headline": "Point", "body": "Why"}), "talkstarTalkId": 66}}]
                          if "TalkTakeaway" in text else [{"favoriteable": {"id": n, "type": t}} for n, t in ACCOUNT["liked"]]),
        "watchedVideos": dict(page, edges=[{"node": {"id": "66", "slug": TALK, "title": "T"}}]),
        "watchedVideosByTopic": dict(page, edges=[{"node": {"id": "66", "slug": TALK, "title": "T"}}]),
        "watchedTopics": {"topics": [{"topic": {"name": "art", "slug": "art"}, "count": 1}, {"topic": {"name": "science", "slug": "science"}, "count": 3}]},
        "userPlaylists": [{"id": "5", "title": "Mine", "talkCount": 1, "coverTalks": []}], "savedUserPlaylists": [],
        "savedPlaylists": [{"slug": "ted_intersections", "title": "TED's", "videos": {"totalCount": 5}}]})}}


def fake_post(self, url, **kw):
    if url == account.AUTH + "/session.json":
        if kw["data"]["user[password]"] != "right" or kw["data"]["authenticity_token"] != "tok":
            return Answer({"error": "The password is incorrect."}, 401)
        self.cookies.set("_ted", "COOKIE", domain=".ted.com", path="/", secure=True)
        self.cookies.set("other", "x", domain="example.org", path="/")
        ACCOUNT["in"] = True
        return Answer({"id": 1})
    if url == account.ACCOUNT_GQL:
        if not any(c.name == "_ted" for c in self.cookies):
            return Answer({"data": {"viewer": None}})
        return Answer(account_answer(kw["json"]["query"]))
    return real_post(self, url, **kw)


def fake_get(self, url, **kw):
    if url.startswith(account.AUTH):
        ACCOUNT["sent"].append(url)
        return Answer({"authenticity_token": "tok"})
    return real_get(self, url, **kw)


requests.Session.post, requests.Session.get = fake_post, fake_get
typed = []
Dialog.input = lambda self, *a, **k: typed.pop(0) if typed else ""
Dialog.ok = lambda self, heading, text: LOG.append("OK %s" % text)
first = [(u, f) for u, li, f in run("").get("items") or [] if li.label == "My TED"]
verdict(first and "sign_in" in first[0][0] and not first[0][1], "signed out: My TED asks to sign in")
verdict(not any("mark" in c for _l, c in run("action=popular")["items"][0][1].menu), "  and talks have no account menu")
typed[:] = ["a@example.com", "wrong"]
run("action=sign_in")
verdict("password is incorrect" in str(LOG[-3:]) and not os.path.exists(LOGIN), "a wrong password: TED's words, nothing kept")
typed[:] = ["a@example.com", "right"]
BUILTINS[:] = []
run("action=sign_in")
kept = open(LOGIN).read() if os.path.exists(LOGIN) else ""
verdict("COOKIE" in kept and "right" not in kept and "a@example.com" not in kept and "example.org" not in kept and BUILTINS == ["Container.Refresh"],
        "signed in: only TED's cookie is kept")
verdict("right" not in str(LOG).replace("copyright", "") and "COOKIE" not in str(LOG), "  and nothing of it is in the log")
verdict(any("action=my" in u and f for u, _li, f in run("")["items"]), "  My TED is a folder now")
verdict(len(step("My TED", "action=my")) == 6, "  with six lists")
saved_talks = step("  Saved talks", "action=saved")
verdict(saved_talks and "66" in str(saved_talks[0][1].menu) and "on=0" in str(saved_talks[0][1].menu), "  can be taken out there")
verdict(len(step("  Likes", "action=liked")) == 1, "  likes: the talks only")
step("  Watch history", "action=history")
step("  Recommended for you", "action=recommended")
verdict(not any(TALK in u for u, _l, _f in RESULT["items"]), "  without the watched ones")
step("  My playlists", "action=my_playlists")
step("    one of mine", "action=my_playlist&id=5")
hub = step("  Learning Hub", "action=learning")
verdict([li.label for _u, li, _f in hub][1:] == ["Science (3)", "Art (1)"], "  its topics, the most watched first")
step("    a topic", q(hub[1][0]))
verdict(step("    Saved takeaways", "action=takeaways")[0][1].label == "Point", "  a takeaway by its headline")
for query, want in (("what=saved&id=2&on=1", "saveVideoToYourList"), ("what=saved&id=66&on=0", 'removeYourListItem(id: "entry-66")'),
                    ("what=liked&id=2&on=1", "likeItem"), ("what=liked&id=1&on=0", 'unlikeItem(id: "entry-1")'), ("what=saved&id=66&on=1", None)):
    ACCOUNT["sent"][:] = []
    run("action=mark&" + query)
    verdict(want in ACCOUNT["sent"][0] if want else not ACCOUNT["sent"], "  mark %s" % query, str(ACCOUNT["sent"])[:60])
for setting, test, want in ((None, "", 1), ("false", "", 0), (None, "1", 0)):
    ACCOUNT["sent"][:] = []
    SETTINGS["history"] = setting or "true"
    Window.props = {default.selftest.PLAY_PROPERTY: test}
    ok = run("action=play&slug=" + TALK).get("resolved")
    verdict(ok and len(ACCOUNT["sent"]) == want, "a play -> %d in the history" % want, "setting %s, test play %r" % (setting, test))
Window.props = {}
ACCOUNT["trouble"] = True
run("action=saved")
verdict(os.path.exists(LOGIN), "trouble at TED does not sign out")
verdict(run("action=play&slug=" + TALK).get("resolved"), "  nor stop a talk")
ACCOUNT.update(trouble=False)
ACCOUNT["in"] = False
run("action=saved")
verdict(not os.path.exists(LOGIN) and RESULT.get("ok") is False, "a sign-in TED ended: asks again")
typed[:] = ["a@example.com", "right"]
run("action=sign_in")
ACCOUNT["sent"][:] = []
run("action=sign_out")
verdict(not os.path.exists(LOGIN) and ACCOUNT["sent"] == [account.AUTH + "/session/logout"], "signing out ends it at TED too")
requests.Session.post, requests.Session.get = real_post, real_get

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

# The add-on relies on Kodi's script.module.certifi, required at 2026.11.20
# (the first with graphql.ted.com's root, Sectigo R46; 2023.5.7 lacks it):
# the API must verify with exactly that certificate list.
import subprocess  # noqa: E402
KODI_CERTIFI = re.search(r'script.module.certifi" version="([^"]+)"',
                         open(os.path.join(ADDON, "addon.xml"), encoding="utf-8").read()).group(1)
pinned = tempfile.mkdtemp(prefix="certifi-kodi-")
subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", pinned, "certifi==" + KODI_CERTIFI],
               check=False)
pinned_pem = os.path.join(pinned, "certifi", "cacert.pem")
if os.path.exists(pinned_pem):
    try:
        s = requests.Session()
        s.verify = pinned_pem
        talks_pinned, _ = api_mod.Ted(session=s).newest()
        print("%s  API with certifi %-17s %d talks" % ("OK  " if talks_pinned else "FAIL", KODI_CERTIFI, len(talks_pinned)))
        if not talks_pinned:
            failures.append("certifi " + KODI_CERTIFI)
    except Exception as exc:  # noqa: BLE001
        print("FAIL  API with certifi %-17s %r" % (KODI_CERTIFI, exc))
        failures.append("certifi " + KODI_CERTIFI)
else:
    print("FAIL  could not install certifi %s to test with" % KODI_CERTIFI)
    failures.append("certifi install")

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
