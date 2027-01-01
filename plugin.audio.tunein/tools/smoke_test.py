#!/usr/bin/env python3
"""Drive the add-on's own router against TuneIn's live API, without Kodi.

Stubs the xbmc* modules, then walks what a listener would: the root menu,
local radio, a music genre, a station play (the stream answers audio), now
playing, podcasts (a show and an episode play), search, and favourites kept
on this Kodi (add, list, remove). Sign-in with a code is started (TuneIn
must hand out a code and link). The lyrics of a song on air are found and
handed to Lyrics View. With TUNEIN_USERNAME / TUNEIN_PASSWORD set,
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
xbmc.LOGINFO, xbmc.LOGERROR, xbmc.LOGDEBUG, xbmc.LOGWARNING = 1, 3, 0, 2
xbmc.getInfoLabel = lambda label: "21.2" if label == "System.BuildVersion" else ""
xbmc.log = lambda msg, level=1: LOG.append(msg)
xbmc.executebuiltin = lambda cmd, *a: BUILTINS.append(cmd)
xbmc.getLanguage = lambda *a: "en"
xbmc.ISO_639_1 = 0


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.audio.tunein", "name": "TuneIn Radio", "profile": PROFILE, "version": "test",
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


def check_lyrics():
    """The song on air from a stream's line, its start, its lyrics from
    LRCLIB, and what the Lyrics button opens."""
    from lib import lyrics
    xbmc.Player = type("Player", (object,), {})
    import service

    lines = {("The Supremes - Baby Love", "", "60's Hits"): ("The Supremes", "Baby Love"),
             ("Baby Love", "The Supremes", "60's Hits"): ("The Supremes", "Baby Love"),
             ("Baby Love by The Supremes", "", "60's Hits"): ("The Supremes", "Baby Love"),
             ("JAM FM", "", "JAM FM"): None, ("Always the best music", "JAM FM", "JAM FM"): None,
             ("JAM FM - Only hits", "", "JAM FM"): None, ("", "", "X"): None}
    bad = [(k, lyrics.parse_line(*k)) for k, v in lines.items() if lyrics.parse_line(*k) != v]
    check(not bad, "lyrics: song lines read", bad or "%d kinds" % len(lines))

    line = service.Line()
    line.see("The Weeknd - Blinding Lights", "", "Hits", lambda: 5.0)
    first_song = lyrics.on_air(line.song, line.t0, {}, line.text)
    line.see("Olivia Dean - Man I Need", "", "Hits", lambda: 100.0)
    line.see("Olivia Dean - Man I Need", "", "Hits", lambda: 130.0)       # written again: the same song
    old = {"title": "Blinding Lights", "artist": "The Weeknd", "image": "x"}
    song = lyrics.on_air(line.song, line.t0, old, line.text)              # TuneIn lags behind the stream
    check(first_song["t0"] is None and song["t0"] == 100.0 and song["title"] == "Man I Need" and not song["image"],
          "lyrics: start noted from the 2nd song on", "%r" % song)
    only = lyrics.on_air(None, None, old)
    check(only["title"] == "Blinding Lights" and only["t0"] is None and lyrics.on_air(None, None, {"title": "x"}) == {},
          "lyrics: a song only TuneIn names")

    lrc = lyrics.find("Man I Need", "Olivia Dean")
    check(lrc.count("[") > 20, "lyrics: LRCLIB, timed", "%d lines" % lrc.count("\n"))
    check(bool(lyrics.find("Blinding Lights (Radio Edit)", "The Weeknd feat. Nobody")), "lyrics: found without (extras)")
    check(lyrics.find("Zzqx Not A Song", "Nobody Qqz") == "", "lyrics: none for an unknown song")

    # The Lyrics button, with Lyrics View's own reader when it is here
    shown = []
    module = os.path.join(os.path.dirname(ADDON), "script.module.lyricsview", "lib")
    if not os.path.isdir(module):
        print("SKIP  Lyrics button (Lyrics View is not next to this add-on)")
        return
    g.WindowXMLDialog = object
    sys.path.insert(0, module)
    import lyricsview
    lyricsview.show = lambda lines, **kw: shown.append((lines, kw))
    kept = dict(PROPS)
    PROPS["tunein.playing"] = json.dumps({"id": "s1", "name": "Hits", "image": "logo"})
    PROPS[lyrics.SONG] = json.dumps(song)
    SETTINGS["lyrics_delay"] = "1.5"
    default.script([])
    got, kw = shown[-1] if shown else ([], {})
    first_at = next((l["start"] for l in lyricsview.parse_lrc(lrc) if l["text"]), 0)
    check(bool(got) and abs(next(l["start"] for l in got if l["text"]) - (101.5 + first_at)) < 0.01
          and kw["title"] == "Man I Need", "Lyrics button: timed from the song's start, with the delay",
          "%d lines, %s" % (len(got), kw.get("subtitle")))
    PROPS[lyrics.SONG] = json.dumps(first_song)
    again = kw["loader"]()
    check(bool(again[0]) and again[0][0]["start"] is None and again[1] == "Blinding Lights",
          "  next song loads; not timed without a start")
    PROPS.pop(lyrics.SONG)
    check(kw["loader"]()[0] == [] and kw["loader"]()[1] == "Hits", "  no song: the station")
    n = len(shown)
    default.script(["auto"])
    check(len(shown) == n, "  opened by itself without lyrics: stays closed")
    PROPS.pop("tunein.playing")
    default.script([])
    check(len(shown) == n and "NOTIFY" in LOG[-1], "  nothing playing: says so")
    default.script(["lyricsbutton"])
    check("LyricScript_Path,script.module.lyricsview" in BUILTINS[-1], "setting: player's Lyrics button")
    PROPS.clear()
    PROPS.update(kept)
    SETTINGS["lyrics_delay"] = "0"


def iptv_call(route, source):
    """Do what IPTV Manager does: listen on a port, call the route with it,
    read the JSON the add-on writes back."""
    import socket
    import threading
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(40)
    got = {}

    def accept():
        conn, _ = srv.accept()
        data = b""
        for chunk in iter(lambda: conn.recv(65536), b""):
            data += chunk
        conn.close()
        got.update(json.loads(data.decode("utf-8")) if data else {})

    t = threading.Thread(target=accept)
    t.start()
    SETTINGS["iptv_source"], real = source, default.BASE
    default.BASE = "plugin://plugin.audio.tunein" + route
    try:
        run("port=%d" % srv.getsockname()[1])
    finally:
        default.BASE = real
    t.join(45)
    srv.close()
    return got


def check_iptv(found):
    """IPTV Manager's channels and guide: local radio, favourites kept on
    this Kodi, a station with a schedule, and a sign-in that has ended."""
    from datetime import datetime, timezone
    local = iptv_call("/iptv/channels", "2").get("streams") or []
    check(len(local) > 3 and all(c["radio"] is True and "action=play" in c["stream"] for c in local),
          "IPTV Manager: local radio channels", "%d, e.g. %s" % (len(local), ", ".join(c["name"] for c in local[:3])))
    check(iptv_call("/iptv/channels", "0").get("streams") == [], "  no favourites: no channels")
    news = next((b for b in default.get_api().search("fox news radio")[1] if b.get("guide_id") == "s20431"), None) \
        or {"type": "audio", "guide_id": "s20431", "text": "FOX News Radio"}
    own = {"type": "link", "item": "url", "text": "My stream", "URL": "https://example.com/live.mp3"}
    show = {"type": "link", "item": "show", "guide_id": "p5", "text": "A show", "URL": "http://opml.radiotime.com/x"}
    default.ku.write_json(default.FAVOURITES, [news, own, show])
    mine = iptv_call("/iptv/channels", "0").get("streams") or []
    check(len(mine) == 2 and "action=play_url" in mine[1]["stream"], "  favourites: stations and own streams, no shows",
          [c["name"] for c in mine])
    both = iptv_call("/iptv/channels", "1").get("streams") or []
    check(len(both) >= len(local) + 1 and len(set(c["id"] for c in both)) == len(both), "  both together, none twice",
          "%d channels" % len(both))
    if mine:
        check_play("  play channel %s" % mine[0]["name"], q(mine[0]["stream"]))
    epg = iptv_call("/iptv/epg", "1").get("epg") or {}
    check(set(epg) == set(c["id"] for c in both), "  guide for every channel", "%d channels" % len(epg))
    broken = [c for c, v in epg.items() if not v or any(a["stop"] != b["start"] for a, b in zip(v, v[1:]))
              or any(p["start"] >= p["stop"] for p in v)]
    check(not broken, "  guide: no gaps or overlaps", broken[:3])
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    shows = [p for p in epg.get("tunein.s20431") or [] if p["title"] != mine[0]["name"]]
    check(len(shows) > 5 and shows[-1]["start"] > now, "  guide: a station's schedule, days ahead",
          "%d shows, e.g. %s" % (len(shows), shows[0]["title"] if shows else ""))
    default.ku.delete_file(default.FAVOURITES)

    # The sign-in has ended: no dialog from the background, still signed in
    # (asked when they open their favourites); local radio still lists.
    default.ku.write_json(default.AUTH, {"access": "x", "method": "code"})
    real, n = default.TuneIn.presets, len(DIALOGS)

    def ended(self, username=""):
        raise default.AuthError("ended")
    default.TuneIn.presets = ended
    left = iptv_call("/iptv/channels", "1").get("streams") or []
    default.TuneIn.presets = real
    check(len(left) == len(local) and len(DIALOGS) == n and default.signed_in(),
          "  sign-in ended: local radio, no dialog", "%d channels" % len(left))
    default.forget_sign_in()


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
        check(PROPS.get("lyricsview.handler") == "plugin.audio.tunein", "Lyrics View hands lyrics to this add-on")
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
            check("lyricsview.handler" not in PROPS, "an episode leaves lyrics alone")
            break
        show, li = first(eps, True, "action=browse")
    else:
        check(False, "a podcast episode")

    # Search typed in: the results open at an address with the words in it,
    # so going back to them does not ask for the words again.
    INPUTS.append("bbc")
    del BUILTINS[:]
    run("action=search_prompt")
    check(any("Container.Update(" in b and "q=bbc" in b for b in BUILTINS) and "items" not in RESULT,
          "search opens its results by address", BUILTINS[-1:] and BUILTINS[-1][:80])
    check(any("action=search_prompt" in u and not f for u, li, f in root), "Search is an action, not a folder")
    # The listener's own stream address among the favourites: playable, and
    # a link that is neither a stream nor a TuneIn page is left out.
    RESULT.clear()
    default.add_outline({"type": "link", "item": "url", "text": "My stream", "URL": "https://example.com/live.mp3"})
    default.add_outline({"type": "link", "item": "url", "text": "Broken", "URL": "ty"})
    items = RESULT.get("items") or []
    check(len(items) == 1 and "action=play_url" in items[0][0] and not items[0][2],
          "own stream address: playable, broken one left out", [i[0][:60] for i in items])
    # HLS behind a redirect (the BBC's): the playlist's own address is played
    bbc = default.get_api().stream_url("s20277")
    check(bbc[1] == "hls" and "mediaselector" not in bbc[0] and bbc[0].split("?")[0].endswith(".m3u8"),
          "BBC 1Xtra: HLS after its redirect", bbc[0].split("?")[0][-60:])
    found = step("search bbc", "action=search&q=bbc")
    check(bool(first(found, False, "action=play")[0]), "search finds stations")

    check_lyrics()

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

    check_iptv(found)

    # sign in with a code: TuneIn hands out a code (the dialog is cancelled)
    SELECTS.append(0)
    run("action=sign_in")
    check(any("PROGRESS" in x and "tunein.com" in x for x in LOG), "link code shown",
          next((x[:120] for x in LOG if x.startswith("PROGRESS")), ""))
    check(not default.signed_in(), "cancel leaves signed out")

    # Signed in with a code: Settings shows the account's name, asked of
    # TuneIn when the sign-in has none, and filled in later when missing.
    api = default.get_api()
    api.account_name = lambda: "listener"
    default.show_account(api)
    named = SETTINGS.get("account")
    api.account_name = lambda: ""
    default.show_account(api)
    check(named == "listener" and SETTINGS.get("account") == "TuneIn account", "code sign-in: account name shown")
    SETTINGS["account"] = ""
    xml = open(os.path.join(ADDON, "resources", "settings.xml"), encoding="utf-8").read()
    check(all(re.search(r'id="%s"[^>]*option="close"' % i, xml) for i in ("sign_in", "logout")),
          "signing in or out closes Settings first")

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

    # Settings > Test connection: every step passes here, the report holds
    # no station names or addresses, a broken step shows FAIL and skips what
    # depends on it, and Cancel stops it.
    from lib import selftest
    from lib.api import ApiError
    Monitor.abortRequested = lambda self: False

    # Favourites that fail to copy to the account after signing in are kept.
    ku, api = default.ku, default.get_api()
    kept = [{"guide_id": "s1", "text": "One"}, {"guide_id": "s2", "text": "Two"}]
    ku.write_json(default.FAVOURITES, kept)

    def copy(gid, on):
        if gid == "s2":
            raise ApiError("no answer")
    fake = type("Api", (), {"set_favourite": staticmethod(copy), "presets": lambda self: []})()
    yesno = g.Dialog.yesno if hasattr(g.Dialog, "yesno") else None
    g.Dialog.yesno = lambda self, *a, **k: True
    default.signed_in_done(fake)
    if yesno:
        g.Dialog.yesno = yesno
    check([f["guide_id"] for f in default.favourites()] == ["s2"], "a favourite that did not copy is kept")

    # A save that is cut off leaves the old file whole.
    dump = json.dump

    def cut_off(data, handle):
        handle.write("[")
        raise OSError("disk full")
    ku.json.dump = cut_off
    saved = ku.write_json(default.FAVOURITES, [])
    ku.json.dump = dump
    check(not saved and len(default.favourites()) == 1
          and not [f for f in os.listdir(PROFILE) if f.startswith(default.FAVOURITES + ".")],
          "a failed save keeps the favourites")
    ku.delete_file(default.FAVOURITES)
    LOG[:] = [x for x in LOG if "disk full" not in x]

    # The listener's own address (it can hold a login) is in no plugin URL.
    own = "http://user:secret@example.com:8000/live"
    key = ku.url_key(own)
    check(ku.url_of(key) == own and "secret" not in key, "own stream address kept by key")
    shown = []
    g.Dialog.textviewer = lambda self, heading, text, usemono=False: shown.append(text)
    DialogProgress.iscanceled = lambda self: False
    run("action=test_connection")
    report = shown[-1] if shown else ""
    names = [li.label for _u, li, _f in found[:5]]
    check("No problem found" in report and "FAIL" not in report, "test connection",
          report.replace("\n", " | ")[:300])
    check(not any(n and n in report for n in names) and "http" not in report, "test report has no names or addresses")
    api = default.get_api()
    real = api.search
    api.search = lambda q: ("", [])
    failed, text = selftest.run(lambda step: True, api, False)
    api.search = real
    check(failed == 1 and "FAIL[/COLOR]  Search" in text and "Stream of a station" not in text,
          "test connection: a broken step fails, dependents skipped")
    failed, text = selftest.run(lambda step: step != "Search", api, False)
    check("Canceled" in text and "Favourites" not in text, "test connection: cancel stops it")
    DialogProgress.iscanceled = lambda self: True

    errors = [x for x in LOG if "failed" in x]
    check(not errors, "no errors logged", "; ".join(errors[:3]))
    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
