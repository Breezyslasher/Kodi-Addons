#!/usr/bin/env python3
"""Drive the add-on's own router against TuneIn's live API, without Kodi.

Stubs the xbmc* modules, then walks what a listener would: the root menu,
local radio, a music genre, a station play (the stream answers audio), now
playing, podcasts (a show and an episode play), search, and favourites kept
on this Kodi (add, list, remove). Sign-in with a code is started (TuneIn
must hand out a code and link). With TUNEIN_USERNAME / TUNEIN_PASSWORD set,
sign-in with username and password is tested too, with the account's
favourites: list, add a station, see it, remove it again (put back as it
was), sign out.

Runs on GitHub's runners (endpoint-checks.yml: on every change to the
add-on and daily). Exits non-zero on any failure.
"""

import os
import re
import sys
import tempfile
import types
import urllib.parse

import json

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="tunein-profile-")
USER, PASSWORD = os.environ.get("TUNEIN_USERNAME", ""), os.environ.get("TUNEIN_PASSWORD", "")
SETTINGS = {"debug_log": "true", "now_playing": "true"}
LOG, RESULT, failures, BUILTINS, DIALOGS, PROPS = [], {}, [], [], [], {}
INPUTS = []
SELECTS = []


def _mod(name):
    m = types.ModuleType(name)
    sys.modules[name] = m
    return m


xbmc = _mod("xbmc")
xbmc.LOGINFO, xbmc.LOGERROR, xbmc.LOGDEBUG = 1, 3, 0
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.executebuiltin = lambda cmd, *a: BUILTINS.append(cmd)
xbmc.getLanguage = lambda *a: "en"
xbmc.ISO_639_1 = 0


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.audio.tunein", "name": "TuneIn Radio", "profile": PROFILE,
                "fanart": os.path.join(ADDON, "fanart.jpg")}[key]

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def setSetting(self, key, value):
        SETTINGS[key] = value

    def getLocalizedString(self, sid):
        m = re.search(r'msgctxt "#%d"\nmsgid "(.*)"' % sid, PO)
        return m.group(1).replace('\\"', '"') if m else "#%d" % sid


PO = open(os.path.join(ADDON, "resources", "language", "resource.language.en_gb", "strings.po"),
          encoding="utf-8").read()
_mod("xbmcaddon").Addon = Addon
_mod("xbmcvfs").translatePath = lambda p: p


class InfoTag(object):
    def __init__(self):
        self.data = {}

    def __getattr__(self, name):
        def setter(*a):
            self.data[name] = a[0] if a else None
        return setter


class ListItem(object):
    def __init__(self, label="", path="", offscreen=False):
        self.label, self.path, self.props, self.art, self.menu = label, path, {}, {}, []
        self.tag = InfoTag()

    def setArt(self, a):
        self.art.update(a)

    def addContextMenuItems(self, items):
        self.menu = list(items)

    def getMusicInfoTag(self):
        return self.tag

    def setProperty(self, k, v):
        self.props[k] = v

    def setMimeType(self, m):
        self.props["mime"] = m

    def setContentLookup(self, b):
        pass


class Window(object):
    def __init__(self, *a):
        pass

    def setProperty(self, k, v):
        PROPS[k] = v

    def getProperty(self, k):
        return PROPS.get(k, "")

    def clearProperty(self, k):
        PROPS.pop(k, None)


class Dialog(object):
    def notification(self, *a, **k):
        LOG.append("NOTIFY %r" % (a,))

    def ok(self, *a, **k):
        DIALOGS.append(a)

    def input(self, *a, **k):
        return INPUTS.pop(0) if INPUTS else ""

    def yesno(self, *a, **k):
        return False

    def select(self, heading, options, *a, **k):
        # SELECTS: what to pick, in turn: an index, or the first option that
        # starts with a text; none left is Back (-1).
        LOG.append("SELECT %s: %d options" % (heading, len(options)))
        want = SELECTS.pop(0) if SELECTS else -1
        if isinstance(want, str):
            return next((i for i, o in enumerate(options) if o.startswith(want)), -1)
        return want


class DialogProgress(object):
    def create(self, *a):
        LOG.append("PROGRESS %r" % (a,))

    def update(self, *a):
        pass

    def iscanceled(self):
        return True

    def close(self):
        pass


class Monitor(object):
    def waitForAbort(self, t=0):
        return False


xbmc.Monitor = Monitor
g = _mod("xbmcgui")
g.ListItem, g.Window, g.Dialog, g.DialogProgress = ListItem, Window, Dialog, DialogProgress
g.NOTIFICATION_INFO, g.NOTIFICATION_ERROR = "info", "error"
g.INPUT_ALPHANUM, g.ALPHANUM_HIDE_INPUT, g.INPUT_NUMERIC = 0, 2, 1
p = _mod("xbmcplugin")
p.setContent = lambda *a: None
p.setPluginCategory = lambda *a: None
p.addDirectoryItem = lambda h, url, li, isFolder=False: RESULT.setdefault("items", []).append((url, li, isFolder))
p.endOfDirectory = lambda h, succeeded=True, cacheToDisc=True, updateListing=False: RESULT.update(
    ok=succeeded, replace=updateListing)
p.setResolvedUrl = lambda h, ok, li: RESULT.update(resolved=ok, li=li)

sys.path.insert(0, ADDON)
sys.argv = ["plugin://plugin.audio.tunein/", "1", ""]
import default  # noqa: E402


def run(query):
    RESULT.clear()
    default.router(query)
    return RESULT


def q(url):
    return urllib.parse.urlsplit(url).query


def check(ok, name, detail=""):
    print("%s  %-36s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        failures.append(name)
    return ok


def step(name, query, want_items=True):
    res = run(query)
    items = res.get("items") or []
    ok = res.get("ok", True) and (items or not want_items)
    check(ok, name, "%d entries  e.g. %s" % (len(items), ", ".join(li.label for _, li, _ in items[:4])))
    return items


def first(items, folder=None, contains=""):
    for u, li, f in items:
        if (folder is None or f == folder) and contains in u:
            return u, li
    return None, None


def with_art(items):
    return sum(1 for _u, li, f in items if not f and li.art.get("thumb"))




def param(url, key):
    return urllib.parse.parse_qs(q(url)).get(key, [""])[0]


def check_play(name, query, quiet=False):
    """Resolve and fetch the stream; quiet: report nothing, just say
    whether it played (to try another station when one is down)."""
    res = run(query)
    if quiet:
        li = res.get("li")
        try:
            r = requests.get(li.path, stream=True, timeout=20, headers={"User-Agent": "Kodi plugin.audio.tunein"})
            ok = r.status_code == 200 and bool(next(r.iter_content(4096), b""))
            r.close()
            return ok
        except (requests.RequestException, AttributeError):
            return False
    li = res.get("li")
    if not check(bool(res.get("resolved") and li and li.path), name, li.path[:90] if li else ""):
        return
    try:
        r = requests.get(li.path, stream=True, timeout=20, headers={"User-Agent": "Kodi plugin.audio.tunein"})
        data = next(r.iter_content(4096), b"")
        ctype = r.headers.get("content-type", "")
        r.close()
    except requests.RequestException as exc:
        check(False, name + " stream", repr(exc))
        return
    check(r.status_code == 200 and len(data) > 0, name + " stream", "%s %s %d bytes" % (r.status_code, ctype, len(data)))


def main():
    root = step("root", "")
    labels = [li.label for _u, li, _f in root]
    check(any("Local" in x for x in labels) and any("Podcast" in x for x in labels), "root sections", ", ".join(labels))

    url, _ = first(root, True, "c%3Dlocal")
    if check(bool(url), "local radio link"):
        step("local radio", q(url))
    url, _ = first(root, True, "c%3Dmusic")
    music = step("music", q(url))
    genre, li = first(music, True, "action=browse")
    stations = step("genre %s" % (li.label if li else "?"), q(genre))
    if not first(stations, False, "action=play")[0]:
        sub, _ = first(stations, True, "action=browse")
        stations = step("genre section", q(sub)) if sub else stations
    playable = [(u, li) for u, li, f in stations if not f and "action=play" in u]
    check(bool(playable), "a station to play")
    # Small stations are sometimes down: test with the first one that plays.
    play, li = next(((u, li) for u, li in playable[:6] if check_play("", q(u), quiet=True)),
                    playable[0] if playable else (None, None))
    check(with_art(stations) > 0, "station art", "%d with art" % with_art(stations))
    if play:
        check_play("play %s" % li.label, q(play))
        gid = param(play, "id")
        check(json.loads(PROPS.get("tunein.playing", "{}")).get("id") == gid, "now-playing hand-off")
        info = default.get_api().now_playing(gid)
        check(bool(info.get("station")), "now playing", "%r" % info)

    url, _ = first(root, True, "c%3Dpodcast")
    pods = step("podcasts", q(url))
    cat, _ = first(pods, True, "action=browse")
    shows = step("podcast category", q(cat))
    show, li = first(shows, True, "action=browse")
    for _ in range(3):              # categories nest; go down to a show's episodes
        if not show:
            break
        eps = step("into %s" % li.label, q(show))
        ep, eli = first(eps, False, "action=play")
        if ep:
            check_play("episode %s" % eli.label[:40], q(ep))
            break
        show, li = first(eps, True, "action=browse")
    else:
        check(False, "a podcast episode")

    found = step("search bbc", "action=search&q=bbc")
    check(bool(first(found, False, "action=play")[0]), "search finds stations")

    # favourites on this Kodi
    target = next(((u, li) for u, li, f in found if not f and param(u, "id").startswith("s")), (None, None))
    tu, tli = target
    if tu:
        add = [m for m in tli.menu if "fav_add" in m[1]]
        check(bool(add), "add-to-favourites menu")
        if add:
            run(q(add[0][1][len("RunPlugin("):-1]))
            favs = step("favourites (this Kodi)", "action=favourites")
            check(any(param(u, "id") == param(tu, "id") for u, _l, _f in favs), "favourite listed")
            run("action=fav_remove&id=%s" % param(tu, "id"))
            check(not default.favourites(), "favourite removed")

    # sign in with a code: TuneIn hands out a code (the dialog is cancelled)
    SELECTS.append(0)
    run("action=sign_in")
    check(any("PROGRESS" in x and "tunein.com" in x for x in LOG), "link code shown",
          next((x[:120] for x in LOG if x.startswith("PROGRESS")), ""))
    check(not default.signed_in(), "cancel leaves signed out")

    if USER and PASSWORD and tu:
        SELECTS.append(1)
        INPUTS.extend([USER, PASSWORD])
        run("action=sign_in")
        if check(default.signed_in(), "sign in (username and password)", SETTINGS.get("account", "")):
            gid = param(tu, "id")
            before = step("account favourites", "action=favourites", want_items=False)
            had = any(param(u, "id") == gid for u, _l, _f in before)
            if not had:
                run("action=fav_add&data=%s" % urllib.parse.quote(json.dumps({"guide_id": gid, "text": tli.label})))
                after = step("account favourites after add", "action=favourites")
                check(any(param(u, "id") == gid for u, _l, _f in after), "account favourite added")
                run("action=fav_remove&id=%s" % gid)
                again = step("account favourites after remove", "action=favourites", want_items=False)
                check(not any(param(u, "id") == gid for u, _l, _f in again), "account favourite removed")
            run("action=logout")
            check(not default.signed_in(), "sign out")
    else:
        print("SKIP  account checks (TUNEIN_USERNAME / TUNEIN_PASSWORD not set)")

    errors = [x for x in LOG if "failed" in x]
    check(not errors, "no errors logged", "; ".join(errors[:3]))
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
