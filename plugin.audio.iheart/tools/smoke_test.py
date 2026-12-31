#!/usr/bin/env python3
"""Drive the add-on's own router against iHeartRadio's live API, without Kodi.

Stubs the xbmc* modules, then walks what a user would: the root menu, live
radio near you, by city and by genre, recommended stations, a station play
(the HLS master answers #EXTM3U and its playlist's segments download; the
direct AAC stream answers audio), now playing, podcasts (a category, a
show's episodes and their next page, an episode play), search, and follows:
follow a station and a podcast, see them in My Stations and My Podcasts,
unfollow. Follows run on an anonymous session, or on the account in
IHEART_EMAIL / IHEART_PASSWORD when set (then sign-in is tested too, and
everything is put back as it was). A wrong password must say so.

Runs on GitHub's runners (endpoint-checks.yml: on every change to the
add-on and daily). Exits non-zero on any failure.
"""

import os
import re
import sys
import tempfile
import time
import types
import urllib.parse

import json

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
PROFILE = tempfile.mkdtemp(prefix="iheart-profile-")
EMAIL, PASSWORD = os.environ.get("IHEART_EMAIL", ""), os.environ.get("IHEART_PASSWORD", "")
SETTINGS = {"debug_log": "true", "use_hls": "false", "now_playing": "true"}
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
        return {"id": "plugin.audio.iheart", "name": "iHeartRadio", "profile": PROFILE,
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

    def select(self, heading, options, *a, **k):
        # SELECTS: what to pick, in turn: an index, or the first option that
        # starts with a text; none left is Back (-1).
        LOG.append("SELECT %s: %d options" % (heading, len(options)))
        want = SELECTS.pop(0) if SELECTS else -1
        if isinstance(want, str):
            return next((i for i, o in enumerate(options) if o.startswith(want)), -1)
        return want


g = _mod("xbmcgui")
g.ListItem, g.Window, g.Dialog = ListItem, Window, Dialog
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
sys.argv = ["plugin://plugin.audio.iheart/", "1", ""]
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


def check_station_play(name, query):
    res = run(query)
    li = res.get("li")
    if not (res.get("resolved") and li is not None and li.path):
        return check(False, name, "not resolved")
    url = li.path
    # stream=True: the direct AAC stream never ends.
    r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"}, stream=True)
    if ".m3u8" in url:
        variant = next((l for l in r.text.splitlines() if l and not l.startswith("#")), "")
        variant = urllib.parse.urljoin(r.url, variant)
        v = requests.get(variant, timeout=20)
        segs = [urllib.parse.urljoin(v.url, l) for l in v.text.splitlines() if l and not l.startswith("#")]
        seg = requests.get(segs[-1], timeout=20) if segs else None
        ok = r.text.startswith("#EXTM3U") and seg is not None and seg.status_code == 200 and len(seg.content) > 1000
        return check(ok, name, "HLS %s, %d segments, last %s bytes" % (url.split("?")[0][-40:], len(segs),
                                                                       len(seg.content) if seg is not None else 0))
    ct = r.headers.get("Content-Type", "")
    got = len(next(r.iter_content(4096), b""))
    r.close()
    return check(r.status_code == 200 and "audio" in ct and got > 0, name, "%s %s, %d bytes" % (url[-40:], ct, got))


# -- browsing -----------------------------------------------------------------

root = step("root menu", "")
labels = [li.label for _u, li, _f in root]
check(("Sign in to iHeartRadio" in labels) != bool(EMAIL), "root shows Sign in only when signed out", labels[-1])

near = step("Live radio near you", "action=near")
if len(near) == 1 and "action=choose_city" in near[0][0]:
    # iHeart could not place the runner's address (it happens on some of
    # GitHub's machines): the add-on offers choosing a city, which is right.
    print("WARN  Live radio near you: iHeart could not place this address; it offers %r" % near[0][1].label)
else:
    check(with_art(near) > 0, "  stations have logos", "%d of %d" % (with_art(near), len(near)))
    check(bool(near) and "action=choose_city" in near[0][0], "  first offers choosing my city (found by address)",
          near[0][1].label if near else "")
u, li = first(near, folder=False, contains="action=play")
if u:
    check_station_play("  play %s" % li.label, q(u))
    check(PROPS.get("iheart.station") == dict(urllib.parse.parse_qsl(q(u)))["id"], "  now-playing service told",
          PROPS.get("iheart.name", ""))
    check(PROPS.get("lyricsview.handler") == "plugin.audio.iheart", "  Lyrics View hands lyrics to this add-on")
# The HLS setting, on an iHeart station that has an HLS stream (Z100): the
# stations near the runner may be partner stations with only AAC.
SETTINGS["use_hls"] = "true"
check_station_play("  play the HLS stream (setting), Z100", "action=play&id=1469")
check(PROPS.get("iheart.hls") == "1", "  service told it is HLS")
SETTINGS["use_hls"] = "false"
nxt, _ = first(near, folder=True, contains="offset=")
if nxt:
    step("  next page", q(nxt))

states = step("Live radio by city", "action=states")
u, _ = first(states, contains="New%20York") if first(states, contains="New%20York")[0] else first(states)
cities = step("  a state's cities", q(u))
u, _ = first(cities)
step("  a city's stations", q(u))
city_menu = [c for c in (first(cities)[1].menu if cities else []) if "set_city" in c[1]]
if city_menu:
    run(q(city_menu[0][1][len("RunPlugin("):-1]))
    check(bool(SETTINGS.get("home_market")), "  Set as my city", SETTINGS.get("home_city", ""))
    step("  Live radio near you = my city", "action=near")
    SETTINGS["home_market"] = SETTINGS["home_city"] = ""
SELECTS[:] = ["Pennsylvania (", "Pittsburgh"]
run("action=choose_city")
check("Pittsburgh" in SETTINGS.get("home_city", ""), "  my city: a state, then its city", SETTINGS.get("home_city", ""))
SETTINGS["home_market"] = SETTINGS["home_city"] = ""
SELECTS[:] = ["Pennsylvania (", -1, -1]      # Back from the cities: the states again, then Back
run("action=choose_city")
check(not SETTINGS.get("home_city") and not SELECTS, "  Back from the cities returns to the states")
SELECTS[:] = [0]                # "Enter my ZIP code..."
INPUTS[:] = ["15222"]
run("action=choose_city")
check("Pittsburgh" in SETTINGS.get("home_city", ""), "  my city by ZIP code", SETTINGS.get("home_city", ""))
mine = step("  Live radio near you = that city", "action=near")
check(not any("choose_city" in u for u, _l, _f in mine), "  no 'not in ...?' once my city is set")
SELECTS[:] = [0]
INPUTS[:] = ["00000"]           # unknown: a notice, then the states again (Back)
run("action=choose_city")
check("Pittsburgh" in SETTINGS.get("home_city", "") and any("00000" in l for l in LOG[-3:]),
      "  unknown ZIP code: says so, keeps my city")
SETTINGS["home_market"] = SETTINGS["home_city"] = ""

genres = step("Live radio by genre", "action=genres")
u, _ = first(genres)
genre_st = step("  a genre's stations", q(u))
featured_st = step("Recommended stations", "action=featured")

# Now playing on a music station. Any one station can be in a break (ads,
# news) for minutes, with no song on air: try several, and again shortly.
import lib.api as api_mod  # noqa: E402
music = [1469, 4802, 6191] + [int(m.group(1)) for u, _l, _f in genre_st + featured_st
                              for m in [re.search(r"action=play&id=(\d+)", u)] if m]
music = list(dict.fromkeys(music))[:15]
meta = None
for attempt in range(2):
    for sid in music:
        meta = api_mod.IHeart({}).now_playing(sid)
        if meta:
            break
    if meta:
        break
    time.sleep(30)
check(bool(meta), "now playing on a music station", "%s - %s" % ((meta or {}).get("artist"), (meta or {}).get("title")))

cats = step("Podcasts", "action=podcast_categories")
u, _ = first(cats, contains="Popular") if first(cats, contains="Popular")[0] else first(cats)
u_cat = u
shows = step("  a category's podcasts", q(u))
u, _ = first(shows)
eps = step("  a podcast's episodes", q(u))
nxt, _ = first(eps, folder=True, contains="page=")
if nxt:
    step("  episodes next page", q(nxt))
pod_url = u
eps_ids = [u for u, _l, _f in eps if "action=episode&" in u]
check(eps and "order=oldest" in eps[0][0] and eps[0][2] and eps[0][1].label.startswith("Newest first"),
      "  first: the episode order, newest first (a folder: never queued)", eps[0][1].label if eps else "")
if eps and "order=oldest" in eps[0][0]:
    old_first = step("  switch to oldest first", q(eps[0][0]))
    oldest_ids = [u for u, _l, _f in old_first if "action=episode&" in u]
    check(RESULT.get("replace") and old_first[0][1].label.startswith("Oldest first") and oldest_ids
          and oldest_ids[0] != eps_ids[0], "  replaces the list, starting with the first episode",
          old_first[1][1].label if len(old_first) > 1 else "")
    check(step("  kept for this podcast", q(pod_url))[0][1].label.startswith("Oldest first") and not RESULT.get("replace"),
          "  opened again: still oldest first")
    step("  switch back", q(old_first[0][0]))
    check(step("  newest first again", q(pod_url))[0][1].label.startswith("Newest first"), "  switched back")
u, li = first(eps, folder=False, contains="action=episode&")
if u:
    res = run(q(u))
    path = res.get("li").path if res.get("li") is not None else ""
    r = requests.get(path, timeout=30, stream=True, headers={"User-Agent": "Mozilla/5.0"}) if path else None
    check(bool(r is not None and r.status_code == 200 and "audio" in r.headers.get("Content-Type", "")),
          "  play an episode", "%s %s" % (path[:60], r.headers.get("Content-Type", "") if r is not None else ""))
    pl = res.get("li")
    check(pl is not None and pl.tag.data.get("setArtist") and pl.art.get("thumb") and pl.art.get("fanart"),
          "  the playing episode has its podcast, artwork and fanart", pl.tag.data.get("setArtist") if pl else "")

# Search: the prompt opens the results.
INPUTS[:] = ["history"]
BUILTINS[:] = []
run("action=search_prompt")
upd = [b for b in BUILTINS if b.startswith("Container.Update(")]
if check(bool(upd), "Search asks, then opens results", upd[0] if upd else ""):
    found = step("  search 'history'", q(upd[0][len("Container.Update("):-1]))
    check(any(f for _u, _l, f in found) and any(not f for _u, _l, f in found), "  stations and podcasts found")

# iHeart's CDN shares the nearest-city answer between listeners unless each
# request has an address of its own.
urls = []
_api = default.get_api()
_get = _api.s.request
_api.s.request = lambda *a, **k: (urls.append(str(k.get("params"))), _get(*a, **k))[1]
_api.markets(nearby=True)
time.sleep(0.01)
_api.markets(nearby=True)
check(len(set(urls)) == 2, "nearest city is asked anew each time")

# -- IPTV Manager -------------------------------------------------------------

def iptv_call(route, source):
    """Do what IPTV Manager does: listen on a port, call the route with it,
    read the JSON the add-on writes back."""
    import json
    import socket
    import threading
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got = {}

    def accept():
        conn, _ = srv.accept()
        data = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
        got["data"] = json.loads(data.decode("utf-8"))
        conn.close()

    t = threading.Thread(target=accept)
    t.start()
    SETTINGS["iptv_source"] = source
    real = default.BASE_URL
    default.BASE_URL = "plugin://plugin.audio.iheart" + route
    try:
        run("port=%d" % srv.getsockname()[1])
    finally:
        default.BASE_URL = real
    t.join(60)
    srv.close()
    return got.get("data") or {}


# A city with iHeart's own music stations, whatever city the runner is
# placed in (Roanoke Rapids has six partner stations, with no songs listed).
SELECTS[:] = [0]
INPUTS[:] = ["15222"]
run("action=choose_city")
ch = iptv_call("/iptv/channels", "2")  # my city
streams = ch.get("streams") or []
check(len(streams) > 10 and all(s.get("radio") is True for s in streams), "IPTV Manager: city radio channels",
      "%d channels, e.g. %s" % (len(streams), ", ".join(s["name"] for s in streams[:3])))
check(all(s["stream"].startswith("plugin://plugin.audio.iheart/?action=play&id=") for s in streams)
      and sum(1 for s in streams if s.get("logo")) > len(streams) // 2, "  streams play through the add-on, logos")
if streams:
    check_station_play("  play channel %s" % streams[0]["name"], q(streams[0]["stream"]))
import time as _time  # noqa: E402
t0 = _time.time()
guide = iptv_call("/iptv/epg", "2").get("epg") or {}
check(set(guide) == set(s["id"] for s in streams), "  guide for every channel",
      "%d channels in %.0fs" % (len(guide), _time.time() - t0))
names = {s["id"]: s["name"] for s in streams}
songs = {cid: [p for p in v if p["title"] != names.get(cid)] for cid, v in guide.items()}
music = [cid for cid, v in songs.items() if v]
broken = [cid for cid, v in guide.items()
          if any(a["stop"] != b["start"] for a, b in zip(v, v[1:])) or any(p["start"] >= p["stop"] for p in v)]
now = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())
on_air = [cid for cid in music if any(p["start"] <= now < p["stop"] and p["title"] != names[cid] for p in guide[cid])]
# Talk, sports and partner stations (K-LOVE, public radio...) publish no
# songs; iHeart's own music stations do.
check(len(music) >= 3, "  guide: real song lineups",
      "%d of %d stations, %d songs; e.g. %s" % (len(music), len(guide), sum(len(v) for v in songs.values()),
                                               " | ".join(p["title"] for p in (songs[music[0]] if music else [])[-3:])))
check(not broken, "  guide: no gaps or overlaps", ", ".join(broken[:3]))
check(len(on_air) > 0, "  guide: the song on air now", "%d stations" % len(on_air))
check(sum(1 for v in songs.values() for p in v if p.get("image")) > 0, "  guide: album art")
run("action=follow&id=1469&name=test")
both = iptv_call("/iptv/channels", "0").get("streams") or []
groups = sorted(set(g for s in both for g in s.get("group") or []))
check(any(s["id"] == "iheart.1469" for s in both) and len(groups) >= 2, "  My Stations and my city together",
      "%d channels, groups %s" % (len(both), groups))
run("action=unfollow&id=1469&name=test")
SETTINGS["home_market"] = SETTINGS["home_city"] = ""


# -- account ------------------------------------------------------------------

INPUTS[:] = ["nobody@example.com", "not-the-password-1"]
DIALOGS[:] = []
saved = (SETTINGS.get("email", ""), SETTINGS.get("password", ""))
run("action=sign_in")
check(bool(DIALOGS) and "Sign-in failed" in str(DIALOGS[-1]) and SETTINGS.get("email", "") == saved[0],
      "wrong password says so", str(DIALOGS[-1:])[:90])

if EMAIL:
    INPUTS[:] = [EMAIL, PASSWORD]
    run("action=sign_in")
    check(SETTINGS.get("email") == EMAIL and default.get_api().signed_in, "sign in with the test account")


# -- lyrics -------------------------------------------------------------------

from lib import live  # noqa: E402


def icy_titles(url, want=2, limit=400000):
    """The first stream titles of a Shoutcast stream (ICY metadata)."""
    r = requests.get(url, headers={"Icy-MetaData": "1", "User-Agent": "Mozilla/5.0"}, stream=True, timeout=20)
    metaint, raw, out = int(r.headers.get("icy-metaint", "0") or 0), r.raw, []
    read = 0
    while metaint and len(out) < want and read < limit:
        raw.read(metaint)
        n = raw.read(1)[0] * 16
        read += metaint + 1 + n
        if n:
            m = re.search(rb"StreamTitle='(.*?)';", raw.read(n), re.S)
            if m:
                out.append(m.group(1).decode("utf-8", "replace"))
    r.close()
    return out


from lib.api import stream_url  # noqa: E402
z100 = default.get_api().station(1469)
titles = icy_titles(stream_url(z100), want=3)
songs = [live.parse_icy(t) for t in titles]
check(titles and all(songs), "stream titles of the AAC stream parse", " | ".join(
    "%s - %s (%s %s)" % (x["artist"], x["title"], x["spot"], x["tpid"]) for x in songs if x)[:150])
check(all((x["tpid"] > 0) == live.is_song(x) for x in songs if x), "  track ids only on songs")
marker = live.parse_icy(' - text="Spot Block End" amgTrackId="9876543" length="00:00:00"')
check(marker and marker["spot"] == "T" and not live.is_song(marker), "  an ad-break marker is a break")
check(live.parse_icy('title="Kiss Me More",artist="DOJA CAT / SZA",url="song_spot="F" TPID="137802465" '
                     'amgArtworkURL="null" length="00:03:28""')["tpid"] == 137802465, "  songs in place of ads")
no_art = "https://i.iheart.com/v3/url/aHR0cDovL2NvbnRlbnQuaWhlYXJ0LmNvbQ?ops=fit(100,100)"  # "http://content.iheart.com"
check(live.parse_icy('Bing Crosby - text="White Christmas" song_spot="M" TPID="123" amgArtworkURL="%s"' % no_art)["art"]
      == "https://i.iheart.com/v3/catalog/track/123?ops=fit(600,600)" and api_mod.image(no_art) == "",
      "  art that leads nowhere falls back to the track's")
check(live.parse_icy('Olivia Dean - text="Man I Need" song_spot="M" TPID="344888326" '
                     'amgArtworkURL="https://i.iheart.com/v3/x?ops=fit(200,200)" length="00:03:01"') ==
      {"key": "344888326|M|Olivia Dean|Man I Need", "tpid": 344888326, "title": "Man I Need",
       "artist": "Olivia Dean", "spot": "M", "art": "https://i.iheart.com/v3/x?ops=fit(600,600)", "length": 181},
      "  fields of a known title")

api = default.get_api()
body = api.lyrics(344888326)
parsed = live.parse_lyrics(body)
check(len(parsed) > 10 and all(t is not None for t, _ in parsed), "timestamped lyrics of a known song",
      "%d lines" % len(parsed))
timed = live.lyric_lines(parsed, 100.0)
check(timed and timed[0]["start"] >= 100 and all(a["start"] <= b["start"] and a["end"] == b["start"]
                                                for a, b in zip(timed, timed[1:])), "  timed from the song's start")
check(all(l["start"] is None for l in live.lyric_lines(parsed, None)), "  unsynced for the song at tune-in")
check(api.lyrics(30000000) == "", "  none for a song without lyrics")

SHOWN = []
lv = _mod("lyricsview")
lv.show = lambda lines, **kw: SHOWN.append((lines, kw))
PROPS.update({"iheart.station": "1469", "iheart.name": "Z100", "iheart.hls": ""})
known = live.parse_icy('Olivia Dean - text="Man I Need" song_spot="M" TPID="344888326"')
PROPS[live.SONG] = json.dumps(dict(known, t0=50.0))
SETTINGS["lyrics_delay"] = "1.5"
default.lyrics_script([])
lines, kw = SHOWN[-1] if SHOWN else ([], {})
check(lines and lines[0]["start"] >= 51.5 and kw.get("title") == "Man I Need" and "Z100" in kw.get("subtitle", ""),
      "Lyrics button: the song's lyrics, timed, with a delay", "%d lines, first at %s" % (
          len(lines), lines[0]["start"] if lines else None))
check(kw.get("watch") and kw["watch"]() == known["key"], "  switches when the song does")
brk = live.parse_icy('NY\'s #1 Hit Music Station - text="Z100" song_spot="T" TPID="0"')
PROPS[live.SONG] = json.dumps(dict(brk, t0=300.0))
new = kw["loader"]() if kw.get("loader") else None
check(new and new[0] == [] and new[1] == "Z100", "  a break shows the station, no lyrics")
n = len(SHOWN)
default.lyrics_script(["auto"])
check(len(SHOWN) == n, "  opened automatically in a break: stays closed")
PROPS["iheart.hls"] = "1"
default.lyrics_script([])
check(len(SHOWN) == n and "AAC" in LOG[-1], "  HLS: says lyrics need the AAC stream")
default.lyrics_script(["lyricsbutton"])
check(any("LyricScript_Path,script.module.lyricsview" in b for b in BUILTINS), "setting: player's Lyrics button")
SETTINGS["lyrics_delay"] = "0"
for k in ("iheart.station", "iheart.hls", live.SONG):
    PROPS.pop(k, None)


# -- the now-playing service, on a simulated player ---------------------------

class _Stop(Exception):
    pass


FEED = []       # (MusicPlayer.Title, MusicPlayer.Artist, player clock) per tick
INFO, TAGS = {}, []


class FakeMonitor(object):
    def waitForAbort(self, t):
        if not FEED:
            return True
        title, artist, clock = FEED.pop(0)
        INFO["clock"] = clock
        if title is not None:   # None: the player keeps the title the service gave it
            INFO.update({"MusicPlayer.Title": title, "MusicPlayer.Artist": artist})
        return False

    def abortRequested(self):
        return False


class FakePlayer(object):
    def __init__(self, *a):
        pass

    def isPlayingAudio(self):
        return True

    def getTime(self):
        return INFO["clock"]

    def getPlayingFile(self):
        return "https://stream.revma.ihrhls.com/zc1469"

    def getPlayingItem(self):
        return ListItem("94.5 3WS", path="pvr://channels/radio/All radio channels/pvr.iptvsimple_1.pvr")

    def updateInfoTag(self, li):
        if not li.path:   # Kodi ignores an update for another path
            return
        TAGS.append((li.tag.data.get("setTitle"), li.tag.data.get("setArtist"), li.art.get("thumb"),
                     li.art.get("fanart")))
        INFO["MusicPlayer.Title"], INFO["MusicPlayer.Artist"] = li.tag.data.get("setTitle"), li.tag.data.get("setArtist")


xbmc.Monitor, xbmc.Player = FakeMonitor, FakePlayer
xbmc.getInfoLabel = lambda k: INFO.get(k, "")
import service  # noqa: E402

ad = 'Hess Corporation1 - text="Hess Corporation1" song_spot="T" TPID="0" amgArtworkURL="null" length="00:00:15"'
f_song = 'title="Kiss Me More",artist="DOJA CAT / SZA",url="song_spot="F" TPID="137802465" amgArtworkURL="null""'
m_song = 'Olivia Dean - text="Man I Need" song_spot="M" TPID="344888326" amgArtworkURL="null" length="00:03:01"'
PROPS.update({"iheart.station": "1469", "iheart.name": "Z100", "iheart.desc": "NY's #1", "iheart.logo": "logo"})
seen = []


def tick(title, clock, artist=""):
    FEED.append((title, artist, clock))


tick(ad, 1.0)
tick(None, 1.5)          # the service's own clean title stays
tick(f_song, 15.0)
tick(None, 15.5)
tick(m_song, 223.0)
tick(None, 223.5)
service.IHeart = lambda *a, **k: default.get_api()
_set = Window.setProperty


def _note(self, k, v):
    if k == live.SONG:
        seen.append(json.loads(v))
    _set(self, k, v)


Window.setProperty = _note
service.run()
Window.setProperty = _set
check([(x["spot"], x["tpid"], x["t0"]) for x in seen] == [("T", 0, None), ("F", 137802465, 15.0),
                                                          ("M", 344888326, 223.0)],
      "service: each song noted with the player's clock at its start", str([(x["title"], x["t0"]) for x in seen]))
check(TAGS and TAGS[0][0] == "Z100" and ("Kiss Me More", "Doja Cat feat. SZA") in [t[:2] for t in TAGS]
      and ("Man I Need", "Olivia Dean") in [t[:2] for t in TAGS], "  player shows the clean song (catalogue artist), the station in breaks",
      str([t[:2] for t in TAGS])[:150])
fan = {t[0]: t[3] for t in TAGS}
check("catalog/artist/" in (fan.get("Man I Need") or "") and fan.get("Z100", "").endswith("fanart.jpg"),
      "  artist photo as the background, the add-on's fanart in breaks", (fan.get("Man I Need") or "none")[:80])
r = requests.get(fan.get("Man I Need") or "https://invalid", timeout=20) if fan.get("Man I Need") else None
check(r is not None and r.status_code == 200 and r.headers.get("Content-Type", "").startswith("image/")
      and len(r.content) > 20000, "  the artist photo loads", "%s bytes" % (len(r.content) if r is not None else 0))
INFO.clear(); TAGS[:] = []; seen[:] = []
plain = live.plain_song("Man I Need", "Olivia Dean", [{"trackId": 344888326, "title": "Man I Need"}])
check(plain["tpid"] == 344888326 and live.is_song(plain), "  a Kodi that shows clean titles: track id from history")
for k in ("iheart.station", "iheart.name", "iheart.desc", "iheart.logo", live.SONG):
    PROPS.pop(k, None)


def menu_verbs(query, obj_query):
    """The context-menu actions of the item matching obj_query in a list."""
    items = run(query).get("items") or []
    found = [li for u, li, _f in items if re.search(r"[?&]%s(&|$)" % re.escape(obj_query), u)]
    return [m[1].split("action=")[1].split("&")[0] for li in found[:1] for m in li.menu]


def follows(kind, list_action, obj_query, label, other=None):
    """Follow, see it listed, unfollow, see it gone; leave as found."""
    before = [u for u, _l, _f in step("%s (before)" % label, list_action, want_items=False)]
    already = any(obj_query in u for u in before)
    run("action=%s&%s&name=test" % ("follow" if kind == "station" else "follow_podcast", obj_query))
    mine = step(label, list_action)
    check(any(obj_query in u for u, _l, _f in mine), "  followed one is listed")
    u, li = first(mine, contains=obj_query)
    check(li is not None and any("unfollow" in m[1] for m in li.menu), "  its context menu offers Unfollow")
    unf = "unfollow" if kind == "station" else "unfollow_podcast"
    if other:
        check(unf in menu_verbs(other, obj_query), "  other lists offer Unfollow for it", str(menu_verbs(other, obj_query)))
    if not already:
        n = len(BUILTINS)
        run("action=%s&%s&name=test" % (unf, obj_query))
        check(any("Container.Refresh" in b for b in BUILTINS[n:]), "  the list refreshes")
        after = run(list_action).get("items") or []
        check(not any(obj_query in u for u, _l, _f in after), "  unfollowed one is gone")
        if other:
            check(unf not in menu_verbs(other, obj_query) and menu_verbs(other, obj_query),
                  "  other lists offer Follow again", str(menu_verbs(other, obj_query)))


follows("station", "action=my_stations", "id=1469", "My Stations", other="action=search&q=Z100")
pod = re.search(r"id=(\d+)", first(shows)[0] or "")
if pod:
    follows("podcast", "action=my_podcasts", "id=%s" % pod.group(1), "My Podcasts", other=q(u_cat))

if EMAIL:
    run("action=logout")
    check(not SETTINGS.get("email") and not default.get_api().signed_in, "sign out")

print("\nlog tail:")
for line in LOG[-8:]:
    line = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "<id>", line)
    print("  " + (line.replace(EMAIL, "<email>") if EMAIL else line)[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
