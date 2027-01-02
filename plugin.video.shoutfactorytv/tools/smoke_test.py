#!/usr/bin/env python3
"""Drive the add-on's own router against the live Shout! TV, without Kodi.

Stubs the xbmc* modules and first goes through the add-on as a guest, without
an account. Then signs in with the repository owner's free account
(SHOUT_EMAIL / SHOUT_PASSWORD, GitHub Actions secrets; never printed) and walks what a user would: home rows, a film row and a film, a
genre, a show -> season -> episode, Live channels and one channel -- each play
must resolve to clear HLS whose first variant lists segments -- and the IPTV
Manager channel list and guide. Prints no credentials, tokens or signed URL
queries. Runs on GitHub's runners (endpoint-checks.yml). Exits non-zero
on any failure; without the secrets only the guest part runs.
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
PROFILE = tempfile.mkdtemp(prefix="shouttv-profile-")
ACCOUNT = {"email": os.environ.get("SHOUT_EMAIL", ""), "password": os.environ.get("SHOUT_PASSWORD", "")}
SETTINGS = {"use_isa": "true", "debug_log": "true", "email": "", "password": ""}      # a guest first
LOG, RESULT, failures = [], {}, []


def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGINFO, xbmc.LOGWARNING, xbmc.LOGERROR, xbmc.LOGDEBUG = 1, 2, 3, 0
xbmc.getInfoLabel = lambda *a: "test"
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.getLanguage = lambda *a: "en"
xbmc.PLAYLIST_VIDEO = 1
xbmc.executebuiltin = lambda cmd: LOG.append("BUILTIN %s" % cmd)
xbmc.sleep = lambda ms: None


class Player(object):
    def isPlayingVideo(self):
        return False                   # sync_progress waits, sees no playback, returns


class Monitor(object):
    def abortRequested(self):
        return False

    def waitForAbort(self, t=0):
        return False


xbmc.Player, xbmc.Monitor = Player, Monitor
QUEUE = []


class _Entry(object):
    def __init__(self, url, li):
        self.url, self.li = url, li

    def getPath(self):
        return self.url


class PlayList(object):
    def __init__(self, kind):
        pass

    def size(self):
        return len(QUEUE)

    def __getitem__(self, i):
        return QUEUE[i]

    def add(self, url, li=None, index=-1):
        QUEUE.append(_Entry(url, li))


xbmc.PlayList = PlayList
xbmc.ISO_639_1 = 0


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.video.shoutfactorytv", "name": "Shout! TV", "profile": PROFILE}.get(key, "")

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def setSetting(self, key, value):
        SETTINGS[key] = value

    def getLocalizedString(self, sid):
        # The real strings, so format slots (%s) behave as in Kodi.
        m = re.search(r'msgctxt "#%d"\nmsgid "(.*)"' % sid, PO)
        return m.group(1).replace('\\"', '"') if m else "#%d" % sid

    def openSettings(self):
        LOG.append("OPEN SETTINGS")


PO = open(os.path.join(ADDON, "resources", "language", "resource.language.en_gb", "strings.po"),
          encoding="utf-8").read()
_mod("xbmcaddon").Addon = Addon
_mod("xbmcvfs").translatePath = lambda p: p


class InfoTag(object):
    def __getattr__(self, name):
        return lambda *a: None


class ListItem(object):
    def __init__(self, label="", path="", offscreen=False):
        self.label, self.path, self.props, self.subs = label, path, {}, []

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

    def setSubtitles(self, subs):
        self.subs = subs

    def addContextMenuItems(self, items):
        self.menu = items


class Window(object):
    """The Home window's properties (Test connection's selftest_play mark)."""
    props = {}

    def __init__(self, wid=10000):
        pass

    def getProperty(self, k):
        return self.props.get(k, "")

    def setProperty(self, k, v):
        self.props[k] = v

    def clearProperty(self, k):
        self.props.pop(k, None)


g = _mod("xbmcgui")
g.ListItem, g.Window = ListItem, Window
g.NOTIFICATION_INFO, g.NOTIFICATION_ERROR = "info", "error"


class Dialog(object):
    def notification(self, *a, **k):
        LOG.append("NOTIFY %r" % (a,))

    def ok(self, *a, **k):
        LOG.append("OK %r" % (a,))

    def input(self, heading, defaultt="", type=0, option=0):
        return INPUTS.pop(0) if INPUTS else ""

    def yesno(self, *a, **k):
        return True

    def select(self, heading, items):
        LOG.append("SELECT %r" % (items,))
        return 0

    def contextmenu(self, items):
        LOG.append("CONTEXTMENU %r" % (items,))
        return 0




class WindowDialog(object):
    def addControls(self, controls):
        pass

    def show(self):
        pass

    def close(self):
        pass


class Control(object):
    def __init__(self, *a, **k):
        pass

    def setLabel(self, text):
        import time
        time.sleep(0.5)


g.WindowDialog, g.ControlImage, g.ControlLabel = WindowDialog, Control, Control
g.Dialog = Dialog
g.INPUT_ALPHANUM, g.ALPHANUM_HIDE_INPUT = 0, 2
INPUTS = []
p = _mod("xbmcplugin")
p.SORT_METHOD_LABEL = 1
p.addSortMethod = lambda *a: None
p.setContent = lambda *a: None
p.addDirectoryItem = lambda h, url, li, isFolder=False: RESULT.setdefault("items", []).append((url, li, isFolder))
p.endOfDirectory = lambda h, succeeded=True, cacheToDisc=True: RESULT.update(ok=succeeded)


def _resolved(h, ok, li):
    LOG.append("RESOLVED %s" % ok)
    RESULT.update(resolved=ok, li=li)


p.setResolvedUrl = _resolved

SECRETS = [s for s in ACCOUNT.values() if s]


def scrub(text):
    text = str(text)
    for s in SECRETS:
        text = text.replace(s, "***")
    return re.sub(r"(https?://[^\s\"?]+)\?[^\s\"]*", r"\1?***", text)


def _report_crash(kind, value, tb):
    """An error no check caught: print it, scrubbed (no credentials, no
    signed URL query), to stdout, which is what the job's summary and the
    endpoint-check issue carry -- a bare traceback would go to stderr only,
    unscrubbed, and the issue would show a run that just stops."""
    import traceback
    print("FAIL  unexpected error (the run stopped here):")
    print(scrub("".join(traceback.format_exception(kind, value, tb))))
    sys.stdout.flush()


sys.excepthook = _report_crash

sys.path.insert(0, ADDON)
sys.argv = ["plugin://plugin.video.shoutfactorytv/", "1", ""]
import default  # noqa: E402
from lib import iptv  # noqa: E402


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
    print(scrub("%s  %-36s %d entries  e.g. %s" % ("OK  " if ok else "FAIL", name, len(items),
                                                  ", ".join(li.label for _, li, _ in items[:4]))))
    if not ok:
        failures.append(name)
    return items


def check_play(name, query, segment=False):
    """segment: also fetch a piece of the video, from the middle."""
    res = run(query)
    li = res.get("li")
    ok, detail = False, "not resolved"
    if res.get("resolved") and li is not None and li.path:
        try:
            r = requests.get(li.path, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        except requests.RequestException as exc:
            print("FAIL  %-36s %s" % (name, scrub(exc)))  # the URL's signed query scrubbed
            failures.append(name)
            return
        var = [l for l in r.text.splitlines() if l and not l.startswith("#")]
        segs, keys, sections = 0, [], 0
        if var:
            vr = requests.get(urllib.parse.urljoin(r.url, var[0]), timeout=20, headers={"User-Agent": "Mozilla/5.0"})
            segs = vr.text.count("#EXTINF")
            keys = sorted(set(re.findall(r"#EXT-X-KEY:METHOD=[A-Z0-9-]+", vr.text)))
            sections = vr.text.count("#EXT-X-DISCONTINUITY") + 1
            if segment and segs:
                parts = [l for l in vr.text.splitlines() if l and not l.startswith("#")]
                sr = requests.get(urllib.parse.urljoin(vr.url, parts[len(parts) // 2]), timeout=30,
                                  headers={"User-Agent": "Mozilla/5.0"})
                if sr.status_code not in (200, 206) or len(sr.content) < 10000:
                    segs = 0
        ok = r.status_code == 200 and r.text.startswith("#EXTM3U") and segs > 0 and \
            not any("SAMPLE-AES" in k for k in keys)
        detail = "%s variants=%d segs=%d sections=%d keys=%s subs=%d isa=%s" % (
            r.status_code, r.text.count("#EXT-X-STREAM-INF"), segs, sections, keys or "none", len(li.subs),
            li.props.get("inputstream"))
        if sections > 1 and li.subs and li.props.get("inputstream") == "inputstream.adaptive":
            # Kodi times external subtitle files by a clock that jumps by a
            # section's length when InputStream Adaptive seeks across
            # sections (Apple TV #147, fixed in #199). A resume (StartOffset)
            # is such a seek: these subtitles can drift.
            print("NOTE  %-36s %d sections with external subtitles: subtitles may drift after a seek"
                  % (name, sections))
    print(scrub("%s  %-36s %s" % ("OK  " if ok else "FAIL", name, detail)))
    if not ok:
        failures.append(name)


def first(items, folder=None, label=None):
    if label and re.match(r"#\d+$", label):       # a string id: match its text
        label = Addon().getLocalizedString(int(label[1:]))
    for u, li, f in items:
        if (folder is None or f == folder) and (label is None or label.lower() in li.label.lower()):
            return u, li
    return None, None


def check(name, ok):
    print("%s  %s" % ("OK  " if ok else "FAIL", name))
    if not ok:
        failures.append(name)


from unittest import mock  # noqa: E402


def text_of(sid):
    return Addon().getLocalizedString(sid)


def logged(mark, since):
    """Where in the log, from `since` on, a line has `mark`; -1 if none has."""
    return next((n for n, line in enumerate(LOG) if n >= since and mark in line), -1)


def saved():
    return default.ku.read_json(default.STATE_FILE, {})


def check_guest_page(name):
    labels = [li.label for u, li, f in run("").get("items") or []]
    check(name, labels[:1] == ["[B]Login[/B]"] and len(labels) > 8 and "MOST POPULAR" in labels
          and not {text_of(i) for i in (32104, 32152, 32170)} & set(labels))


def asks_login(name, query):
    """Refused, and only then the login menu."""
    since = len(LOG)
    run(query)
    no, menu = logged("RESOLVED False", since), logged("CONTEXTMENU", since)
    check(name, 0 <= no < menu and logged("RESOLVED True", since) < 0 and logged(text_of(32199), since) > 0)


# -- as a guest ---------------------------------------------------------------
print("As a guest")
check_guest_page("first page: Login and the catalogue, no account pages")
guest_state = saved()
check("a guest's token is kept", guest_state.get("guest") and guest_state.get("token"))
gapi = default.get_api()
check("  it is not an account", not gapi.signed_in() and not gapi.has_account())
grid, glast = [], None
for _page in range(8):
    gitems, glast = gapi.browse("VOD", "title", glast)
    grid += gitems
    if {"GRANTED", "GRANTED_ON_SIGN_IN"} <= {i["accessLevel"] for i in grid} or not glast:
        break
for level in ("GRANTED", "GRANTED_ON_SIGN_IN"):
    found = next((i for i in grid if i["accessLevel"] == level), None)
    if not found:
        check("a title with %s" % level, False)
    elif level == "GRANTED":
        check_play("play a title", "action=play&id=%s" % found["id"], segment=True)
    else:
        asks_login("a title that needs an account offers Login", "action=play&id=%s" % found["id"])
gchans = gapi.channels()
found = next((c for c in gchans if c["access"] == "GRANTED"), None)
if found:
    check_play("play a channel", "action=play_live&id=%s" % found["id"], segment=True)
else:
    check("a channel for guests", False)
found = next((c for c in gchans if c["access"] == "GRANTED_ON_SIGN_IN"), None)
if found:                              # there need not be one
    asks_login("a channel that needs an account offers Login", "action=play_live&id=%s" % found["id"])
with mock.patch.object(default.ShoutTV, "_send", side_effect=AssertionError("sent")) as sent:
    since = len(LOG)
    for query in ("action=history", "action=lists", "action=favourites", "action=wl_add&id=1", "action=fav_set&id=1&on=1"):
        run(query)
    default.sync_progress(default.get_api(), "1", "session", "https://x.example/a.m3u8")
    check("account pages offer Login, nothing is changed or reported",
          not sent.called and sum("CONTEXTMENU" in line for line in LOG[since:]) == 5)
since = len(LOG)
run("action=plan")
check("Show my plan: nobody is logged in", logged(text_of(32200), since) > 0)
check("the token is used again", saved().get("token") == guest_state["token"])
early = default.ShoutTV(state=dict(guest_state, token_at=0))
early.home()                           # Shout! TV refuses to renew a new token: it is kept
check("  also when a renewal is asked too early", early.state["token"] == guest_state["token"])
default.ku.write_json(default.STATE_FILE, dict(guest_state, token="old", refresh="old"))
check_guest_page("a token that ended is replaced")
check("  by a new guest's", saved().get("guest") and saved()["token"] != "old")
default.ku.write_json(default.STATE_FILE, {"token": "old", "refresh": "old", "by_code": True, "account": ""})
since = len(LOG)
check_guest_page("a code login that ended goes on as a guest")
check("  and says so", logged(text_of(32112), since) > 0)
# The saved login, with other calls of the add-on reading and saving meanwhile
import threading  # noqa: E402
before = saved()
by_code = {"token": "code", "refresh": "r", "by_code": True, "account": "", "pad": "x" * 200000}
default.ku.write_json(default.STATE_FILE, by_code)
torn, writing = [], [True]


def _reader():
    while writing:
        if default.ku.read_json(default.STATE_FILE, {}).get("token") != "code":
            torn.append(1)


reader = threading.Thread(target=_reader)
reader.start()
for _ in range(300):
    default.ku.write_json(default.STATE_FILE, by_code)
writing.clear()
reader.join()
check("the saved login is never read half-written", not torn)
default.ku.write_json(default.STATE_FILE, {"token": "guest", "guest": True})
slow, login_call = default.get_api(), default.get_api()
login_call.logout()
login_call.state.update(token="code", by_code=True, account="")
default.save_state(login_call, new_login=True)
slow.state.update(token="renewed", api_key="k")
default.save_state(slow)
default.save_state(slow)
check("  a slower call does not save over a new login",
      saved() == {"token": "code", "by_code": True, "account": "", "api_key": "k"})
slow = default.get_api()
slow.state["token"] = "renewed"
default.save_state(slow)
check("  a renewed token is saved", saved()["token"] == "renewed" and saved()["by_code"])
out = default.get_api()
out.logout()
default.save_state(out, new_login=True)
default.save_state(slow)
check("  nor undo a logout", "token" not in saved() and "by_code" not in saved())
check("  no temporary file is left", not [f for f in os.listdir(PROFILE) if f.startswith(".")])
default.ku.write_json(default.STATE_FILE, before)
SETTINGS.update(email="x@example.com", password="wrong")
with mock.patch.object(default.ShoutTV, "login", side_effect=default.BadLogin("refused")):
    since = len(LOG)
    labels = [li.label for u, li, f in run("").get("items") or []]
    check("a refused password is reported, not hidden", labels == ["[B]Login[/B]"] and logged(text_of(32116), since) > 0)
SETTINGS.update(email="", password="")
from lib import selftest  # noqa: E402
failed, report = selftest.run(lambda name: True, default.get_api())
check("Test connection", not failed and "guest, no account" in report)
if failed:
    print(scrub(report))

if not all(ACCOUNT.values()):
    print("SHOUT_EMAIL / SHOUT_PASSWORD not set; the account part is skipped")
    if failures:
        print("FAILED: %s" % ", ".join(failures))
        sys.exit(1)
    print("All guest steps passed")
    sys.exit(0)

# -- with the account: the saved state is still a guest's ---------------------
print("\nWith the account")
SETTINGS.update(ACCOUNT)
home = step("home rows", "")
check("an account in the settings takes over from the guest",
      default.get_api().signed_in() and "[B]Login[/B]" not in [li.label for u, li, f in home])
for want in ("Recently Added Film", "MOST POPULAR", "Film"):
    u, li = first(home, True, want)
    if u:
        films = step("  row " + li.label, q(u))
        fu, fli = first(films, False)
        if fu:
            check_play("  play " + fli.label[:28], q(fu))
            nu, _ = first(films, True, "#32100")
            if nu:
                step("  row page 2", q(nu))
            break
else:
    print("FAIL  no film row")
    failures.append("film row")

gu, gli = first(home, True, "Genres")
if gu:
    genres = step("  " + gli.label, q(gu))
    su, sli = first(genres, True)
    if su:
        sec = step("    genre " + sli.label, q(su))
        ru, rli = first(sec, True)
        if ru:
            step("      row " + rli.label, q(ru))

tu, tli = first(home, True, "TV")
played_ep = False
if tu:
    shows = step("  row " + tli.label, q(tu))
    for su, sli in [(u, li) for u, li, f in shows if f][:4]:
        sub = step("    show " + sli.label[:26], q(su))
        eu, eli = first(sub, False)
        if not eu:
            snu, snli = first(sub, True)
            if snu:
                sub = step("      " + snli.label[:26], q(snu))
                eu, eli = first(sub, False)
        if eu:
            QUEUE[:] = []
            check_play("      play " + eli.label[:24], q(eu))
            played_ep = True
            nxt = QUEUE[0].li.label if QUEUE else None
            ok = bool(QUEUE) and "auto=1" in QUEUE[0].url
            print("%s  %-36s queued next: %s" % ("OK  " if ok else "FAIL", "      autoplay next episode", nxt))
            if not ok:
                failures.append("autoplay next")
            elif QUEUE:
                check_play("      play queued next", q(QUEUE[0].url))
            break
if not played_ep:
    print("FAIL  no episode reached")
    failures.append("episode")

hits = step("search 'night'", "action=search&q=night")
blank = [u for u, li, f in hits if not li.label.strip()]
if blank:
    print("FAIL  search: %d of %d hits have no title" % (len(blank), len(hits)))
    failures.append("search titles")
film_hits = [(u, li) for u, li, f in hits if not f and "action=play&" in u]
live_hits = [(u, li) for u, li, f in hits if not f and "action=play_live" in u]
if film_hits:
    check_play("  play film hit " + film_hits[0][1].label[:21], q(film_hits[0][0]))
else:
    print("FAIL  no playable film in the search hits")
    failures.append("search film")
if live_hits:
    check_play("  play channel hit " + live_hits[0][1].label[:18], q(live_hits[0][0]))
pu, _ = first(hits, True, "#32100")
if pu:
    step("  search page 2", q(pu))
# Browse all: every kind, sorted, paged; a collection opens
step("Browse all", "action=browse_menu")
for kind, sort in (("VOD", "title"), ("VOD", ""), ("SERIES", "title"), ("SERIES", ""), ("PLAYLIST", "title")):
    res = step("  browse %s %s" % (kind, sort or "newest"), "action=browse&kind=%s&sort=%s" % (kind, sort))
    want = {"VOD": "action=play&", "SERIES": "action=series", "PLAYLIST": "action=playlist"}[kind]
    if not all(want in u or "action=browse" in u for u, li, f in res):
        print("FAIL  browse %s returned other types" % kind)
        failures.append("browse " + kind)
    if kind == "VOD" and sort:
        nu, _ = first(res, True, "#32100")
        page2 = step("  browse page 2", q(nu)) if nu else []
        if not page2 or page2[0][0] == res[0][0]:
            print("FAIL  browse: no second page")
            failures.append("browse page 2")
    if kind == "PLAYLIST" and res:
        step("    collection " + res[0][1].label[:22], q(res[0][0]))
step("Popular (often empty)", "action=popular", want_items=False)
step("Upcoming (often empty)", "action=upcoming", want_items=False)


def until(ask, want, tries=8):
    """ask() == want, within a few seconds: favourites show a change late."""
    import time
    for _ in range(tries):
        if ask() == want:
            return True
        time.sleep(2)
    return False


# Favourites: added, listed, removed; left as they were found.
api_ = default.get_api()
fav_id = next((urllib.parse.parse_qs(q(u))["id"][0] for u, li, f in films if "action=play&" in u), None)
if fav_id:
    there = lambda: fav_id in [str(i.get("id")) for i in api_.favourites()[0]]  # noqa: E731
    before = there()
    run("action=fav_set&id=%s&on=1" % fav_id)
    check("favourite film added", until(there, True))
    step("  Favourites", "action=favourites")
    run("action=fav_set&id=%s&on=0" % fav_id)
    check("favourite film removed", until(there, False))
    if before:
        api_.set_favourite(fav_id, True)
chans = api_.channels()
if chans:
    ch = chans[-1]
    marked = lambda: bool(api_._get("/api/v4/event/%s" % ch["id"]).get("favouriteChannel"))  # noqa: E731
    before = marked()
    run("action=fav_channel&id=%s&on=1" % ch["channel"])
    check("favourite channel added", until(marked, True))
    run("action=fav_channel&id=%s&on=0" % ch["channel"])
    check("favourite channel removed", until(marked, False))
    if before:
        api_.set_favourite_channel(ch["channel"], True)


# The newer playback route, used when the older one fails.
def _down(*a):
    raise default.ApiError("test: v4 down")


older = default.ShoutTV._playback
default.ShoutTV._playback = _down
if fav_id:
    check_play("film through v5", "action=play&id=%s" % fav_id)
if chans:
    check_play("channel through v5", "action=play_live&id=%s" % chans[0]["id"])
default.ShoutTV._playback = older

# A paid title with Widevine only (made up: none was found in the catalogue).
LOCKED = {"url": "https://x.example/a.mpd", "drm": {"url": "https://lic.example/wv", "jwtToken": "a.b c"}}
default.ShoutTV._playback = lambda self, path: ({"title": "t", "accessLevel": "GRANTED"}, {"hls": [], "dash": [LOCKED]})
res = run("action=play&id=1")
key = res["li"].props.get("inputstream.adaptive.license_key", "") if res.get("resolved") else ""
check("Widevine title set up", key.startswith("https://lic.example/wv|Authorization=Bearer%20a.b%20c&X-DRM-INFO=")
      and key.endswith("|R{SSM}|"))


def _denied(*a):
    raise default.NotEntitled({"accessLevel": "DENIED", "licences": [{"name": "Monthly Subscription"}]})


default.ShoutTV._playback = _denied
run("action=play&id=1")
check("locked title names its plan", "Monthly Subscription" in LOG[-1] and not RESULT.get("resolved"))
default.ShoutTV._playback = older

# Sign in with a code, as a device with no email or password: the test account
# approves the code the way the website does. Each login starts from a guest.

class Progress(object):
    def __init__(self):
        self.left = 50                 # updates, half a second each: then give up

    def create(self, heading, text=""):
        self.approve(text)

    @staticmethod
    def approve(text):
        code = re.search(r"\b(\d{6})\b", text)
        if code and APPROVE:
            base = default.ShoutTV.login.__globals__["BASE"]
            session = api_._send("POST", "/api/v3/token/alt/pin/%s/session" % code.group(1), base=base)
            bound = api_._send("POST", "/api/v3/token/alt/pin/session/%s" % session["id"],
                               {"refreshToken": api_.state["refresh"], "journey": "SIGN_IN"}, base=base)
            print("      code approved; answer has %s" % sorted(bound))

    def update(self, *a):
        import time
        time.sleep(0.5)
        self.left -= 1

    def iscanceled(self):
        return not APPROVE or self.left < 0

    def close(self):
        pass


g.DialogProgress, APPROVE = Progress, True
tv = default.ShoutTV(state=dict(guest_state))
code = tv.request_code()
check("a code not entered yet: not signed in", tv.redeem_code(code) is False and not tv.signed_in())
kept = {k: SETTINGS[k] for k in ("email", "password")}
with mock.patch.object(default, "save_state"):
    try:
        by_pass = default.ShoutTV(state=dict(guest_state))
        # Refused here, not by Shout! TV: wrong tries could lock the test account
        with mock.patch.object(default.ShoutTV, "login", side_effect=default.BadLogin("refused")):
            INPUTS[:] = [kept["email"], "wrong"]
            check("wrong password: refused, the settings left alone",
                  default.password_login(by_pass) is False and not by_pass.signed_in()
                  and SETTINGS["password"] == kept["password"])
        INPUTS[:] = [kept["email"], kept["password"]]
        check("signed in with email and password", default.password_login(by_pass) and len(by_pass.home()) > 3
              and by_pass.signed_in() and by_pass.has_account())
        with mock.patch.object(Dialog, "contextmenu", lambda self, items: items.index("Device Code")):
            entered = default.sign_in(tv)
        check("signed in with a code", entered and tv.signed_in() and tv.has_account())
        check("  no password kept in the settings", not SETTINGS["email"] and not SETTINGS["password"])
        check("  pages open without a password", len(tv.home()) > 3)
        tv.state["token_at"] = 0
        tv.ensure_login()              # Shout! TV refuses to renew a new token: it is kept
        check("  a renewal asked too early keeps the sign-in", tv.state.get("by_code") and len(tv.home()) > 3)
    except (default.ApiError, requests.RequestException) as exc:
        check("signed in with a code: %s" % scrub(exc)[:150], False)
    try:
        # The same with the QR code: what it holds is what the website is given
        scanned, real = [], default.qr.png
        scan = mock.patch.object(default.qr, "png", lambda text, path: (scanned.append(text), real(text, path),
                                                                        Progress.approve(text)))
        by_qr = default.ShoutTV(state=dict(guest_state))
        with scan, mock.patch.object(Dialog, "contextmenu", lambda self, items: items.index("QR Code")):
            entered = default.sign_in(by_qr)
        check("signed in with the QR code", entered and len(by_qr.home()) > 3 and by_qr.signed_in())
        check("  it opens the page with the code", len(scanned) == 1 and re.match(
            r"https://watch\.shout-tv\.com/tv-login\?pin=\d{6}$", scanned[0]))
        check("  its picture is removed", not [f for f in os.listdir(PROFILE) if f.startswith("login-")])
    except (default.ApiError, requests.RequestException) as exc:
        check("signed in with the QR code: %s" % scrub(exc)[:150], False)
    SETTINGS.update(kept)
    APPROVE = False
    check("cancelled: stays signed out", default.code_login(default.ShoutTV(state={})) is False)

# Logout: a guest again. Then back to the account.
run("action=logout")
check("logged out: no token or password kept", not saved().get("token") and not SETTINGS["password"])
check_guest_page("logged out: the first page is a guest's")
SETTINGS.update(kept)

run("action=plan")
check("Show my plan", "plan" in LOG[-1] and "not responding" not in LOG[-1])

sm = step("search menu", "action=search_menu")
for kind in ("vod", "series", "live"):
    res = step("  search %s 'night'" % kind, "action=search&q=night&kind=%s" % kind, want_items=(kind != "series"))
    wrong = [li.label for u, li, f in res if (kind == "vod" and "play_live" in u) or (kind == "live" and "action=play&" in u)]
    if wrong:
        print("FAIL  search %s returned other types: %s" % (kind, wrong[:3]))
        failures.append("search filter " + kind)
hist = step("History", "action=history")
hu, hli = first(hist, False)
if hu:
    check_play("  play from history " + hli.label[:18], q(hu))
# My List: the history title's context menu adds it; the list shows it; the
# list entry's menu removes it again (the test account's list ends as it was).
if hu:
    vid = urllib.parse.parse_qs(q(hu))["id"][0]
    add = [c for c in getattr(hli, "menu", []) if "wl_add" in c[1]]
    lists_before = default.get_api().watchlists()
    if add:
        run(q(add[0][1][len("RunPlugin("):-1]))
    picked = default.get_api().watchlists()[0]["id"] if lists_before else None
    import time as _t
    for _wait in range(8):             # the list shows a change a few seconds later
        wl = step("My List after add", "action=watchlist&lid=%s" % picked if picked else "action=lists",
                  want_items=False)
        hit = [(u, li) for u, li, f in wl if "id=%s" % vid in u]
        if hit:
            break
        _t.sleep(3)
    rem = [c for c in getattr(hit[0][1], "menu", []) if "wl_remove" in c[1]] if hit else []
    if rem:
        run(q(rem[0][1][len("RunPlugin("):-1]))
    for _wait in range(8):
        _t.sleep(3)
        after = default.get_api().watchlist(picked)[1] if picked else []
        gone = all(str(i.get("id")) != vid for i in after)
        if gone:
            break
    ok = bool(add and hit and rem and gone)
    print("%s  %-36s added: %s, listed: %s, removed: %s" % ("OK  " if ok else "FAIL", "My List round trip",
                                                          bool(add), bool(hit), bool(rem) and gone))
    if not ok:
        failures.append("My List")
# Progress sync: report a new position for the history title with the
# add-on's own heartbeat call, see it in the history, then put it back.
# Opt-in (SHOUT_TEST_HEARTBEAT=1): Shout! TV's firewall starts refusing
# GitHub's runners after heartbeat traffic from them.
if hu and os.environ.get("SHOUT_TEST_HEARTBEAT") == "1":
    import time as _t
    hapi = default.get_api()
    vid = urllib.parse.parse_qs(q(hu))["id"][0]

    def _pos():
        return next((v.get("watchProgress") for v in hapi.history()[0] if str(v.get("id")) == vid), None)
    info = hapi._get("/api/v4/vod/%s" % vid, {"includePlaybackDetails": "URL"})
    old = _pos()
    new = (old or 0) + 60
    seen, err = None, None
    try:
        hapi.heartbeat(vid, info.get("sessionId"), int(_t.time() * 1000), new)
        for _wait in range(8):
            _t.sleep(3)
            seen = _pos()
            if seen == new:
                break
    except Exception as exc:  # noqa: BLE001
        err = exc
    restored = None
    if old is not None and seen not in (None, old):
        try:                           # a fresh playback session, as a new viewing would be
            _t.sleep(10)
            info2 = hapi._get("/api/v4/vod/%s" % vid, {"includePlaybackDetails": "URL"})
            hapi.heartbeat(vid, info2.get("sessionId"), int(_t.time() * 1000), old)
            _t.sleep(5)
            restored = _pos()
        except Exception as exc:  # noqa: BLE001
            restored = "not put back (%s)" % str(exc)[:60]
    blocked = err is not None and "403" in str(err)
    ok = seen == new
    print("%s  %-36s position %s -> reported %s -> history shows %s; put back: %s%s" % (
        "OK  " if ok else ("WARN" if blocked else "FAIL"), "Progress sync (heartbeat)", old, new, seen, restored,
        " (firewall refused the runner)" if blocked else (" error: %s" % str(err)[:80] if err else "")))
    if not ok and not blocked:
        failures.append("progress sync")

# Lists: New list -> Rename -> Delete, through the router, on a throwaway list.
import time as _t
# Lists an earlier run created and deleted. Shout! TV takes a while to drop
# a deleted list (usually minutes; once over 14 hours, though it accepted
# the delete), so the server side of a delete is checked a run later: one
# still listed is deleted again (a warning); one deleted over a day ago,
# so deleted again by a run since, must be gone (a failure).
stale, lingering = [], []
for _w in default.get_api().watchlists(hide_deleted=False):
    if _w["name"].startswith("Kodi smoke"):
        m = re.search(r"Kodi smoke (\d+)", _w["name"])
        age = _t.time() - int(m.group(1)) if m else 0
        if age > 25 * 3600:
            stale.append(_w["name"])
        elif age > 3600:
            lingering.append(_w["name"])
        default.get_api().delete_watchlist(_w["id"])
print("%s  %-36s %s" % ("FAIL" if stale else ("WARN" if lingering else "OK  "),
                        "earlier runs' lists deleted on the server",
                        "still listed after a day: %s" % stale if stale else
                        "still listed, deleted again: %s" % lingering if lingering else "none left over"))
if stale:
    failures.append("list deleted over a day ago still listed")
tname = "Kodi smoke %d" % int(_t.time())
INPUTS[:] = [tname]
run("action=wl_new")


def _find(name):
    for _wait in range(8):
        res = step("  lists", "action=lists")
        hit = [(u, li) for u, li, f in res if li.label == name]
        if hit:
            return hit[0]
        _t.sleep(3)
    return None


made = _find(tname)
renamed = gone = hidden = False
if made:
    menu = getattr(made[1], "menu", [])
    INPUTS[:] = [tname + " renamed"]
    run(q([c for c in menu if "wl_rename" in c[1]][0][1][len("RunPlugin("):-1]))
    hit = _find(tname + " renamed")
    renamed = bool(hit)
    if hit:
        cmd = [c for c in getattr(hit[1], "menu", []) if "wl_delete" in c[1]][0][1][len("RunPlugin("):-1]
        lid = dict(urllib.parse.parse_qsl(q(cmd))).get("lid")
        run(q(cmd))
        # My List hides it at once, though Shout! TV may list it for a while.
        hidden = not [li for u, li, f in step("  lists after delete", "action=lists") if li.label.startswith(tname)]
        # The server takes minutes to drop it: a quick look only; the next
        # run checks it is gone (above).
        for _wait in range(5):
            if all(str(w["id"]) != str(lid) for w in default.get_api().watchlists(hide_deleted=False)):
                gone = True
                break
            _t.sleep(3)
ok = bool(made) and renamed and hidden
print("%s  %-36s created: %s, renamed: %s, hidden at once: %s, server dropped it yet: %s" % (
    "OK  " if ok else "FAIL", "List create / rename / delete", bool(made), renamed, hidden,
    gone or "not yet (the next run checks)"))
if not ok:
    failures.append("lists")
api0 = default.get_api()
raw = api0.search("night")[0]
print("      hit types: %s" % sorted(set(i["type"] for i in raw)))


lu, _ = first(home, True, "#32101")
live = step("Live channels", q(lu) if lu else "action=live")
cu, cli = first(live, False)
if cu:
    check_play("  play live " + cli.label.split("[")[0][:22], q(cu))

api = default.get_api()
ch = iptv.channels(api)
g = iptv.epg(api)
n_ch, n_prog = len(ch["streams"]), sum(len(v) for v in g["epg"].values())
with_guide = sum(1 for v in g["epg"].values() if len(v) > 1)
ok = n_ch > 0 and n_prog > n_ch and all(p["start"] and p["stop"] and p["title"]
                                        for v in g["epg"].values() for p in v)
print("%s  %-36s %d channels, %d programmes (%d channels with a full guide)" % (
    "OK  " if ok else "FAIL", "IPTV Manager", n_ch, n_prog, with_guide))
if ch["streams"]:
    s0 = ch["streams"][0]
    p0 = (g["epg"].get(s0["id"]) or [{}])[0]
    print(scrub("      e.g. %s -> %s | %s %s-%s" % (s0["name"], s0["stream"], p0.get("title"), p0.get("start"), p0.get("stop"))))
if not ok:
    failures.append("IPTV Manager")

print("\nlog tail:")
for line in LOG[-8:]:
    print("  " + scrub(line)[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
