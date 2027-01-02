#!/usr/bin/env python3
"""Drive the add-on without Kodi or an account: xbmc* are stubs and Spectrum
is a set of made-up answers in the shapes its real ones have. Exits non-zero
on any failure."""

import base64
import hashlib
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import types
from urllib.parse import parse_qsl, unquote, urlsplit

ADDON = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE = tempfile.mkdtemp(prefix="spectrum-")
PO = open(os.path.join(ADDON, "resources/language/resource.language.en_gb/strings.po"), encoding="utf-8").read()
LOG, SHOWN, BUILTINS, PROPS, SETTINGS, RESULT, failures = [], [], [], {}, {}, {}, []
SELECTS, INPUTS, BROWSE = [], [], []


def mod(name, **kw):
    m = types.ModuleType(name)
    m.__dict__.update(kw)
    sys.modules[name] = m
    return m


class Any(object):
    """Takes any call and remembers it."""
    def __init__(self, *a, **k):
        self.label, self.path, self.props, self.art, self.info = a[0] if a else "", k.get("path", ""), {}, {}, {}

    def setProperty(self, k, v):
        self.props[k] = v

    def setArt(self, a):
        self.art.update(a)

    def getVideoInfoTag(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self.info.__setitem__(name, a[0] if a else None)


class Window(object):
    def __init__(self, *a):
        pass
    setProperty = staticmethod(PROPS.__setitem__)
    getProperty = staticmethod(lambda k: PROPS.get(k, ""))


class Dialog(object):
    def notification(self, h, m, *a):
        SHOWN.append(m)

    def ok(self, h, m):
        SHOWN.append(m)

    def textviewer(self, h, t, **k):
        SHOWN.append(t)

    def select(self, h, options, *a, **k):
        return SELECTS.pop(0) if SELECTS else -1

    def input(self, h, *a, **k):
        return INPUTS.pop(0) if INPUTS else ""

    def browse(self, t, h, *a, **k):
        return BROWSE.pop(0) if BROWSE else ""


class Addon(object):
    def __init__(self, *a):
        pass

    def getAddonInfo(self, k):
        return {"id": "plugin.video.spectrum", "name": "Spectrum TV", "profile": PROFILE, "path": ADDON, "version": "test"}[k]

    def getSetting(self, k):
        return SETTINGS.get(k, "")

    def setSetting(self, k, v):
        SETTINGS[k] = v

    def getLocalizedString(self, n):
        return re.search(r'msgctxt "#%d"\nmsgid "(.*)"' % n, PO).group(1)


Progress = type("P", (), {"create": lambda *a: None, "update": lambda *a: None, "close": lambda *a: None,
                          "iscanceled": lambda s: False})
mod("xbmc", Monitor=type("Monitor", (), {"abortRequested": lambda s: False, "waitForAbort": lambda s, t=0: False}), sleep=lambda ms: None,
    LOGINFO=1, LOGERROR=3, log=lambda m, l=1: LOG.append(m), getRegion=lambda k: "%H:%M:%S",
    getInfoLabel=lambda k: "test", getIPAddress=lambda: "127.0.0.1", executebuiltin=BUILTINS.append)
mod("xbmcaddon", Addon=Addon)
mod("xbmcvfs", translatePath=lambda p: p)
mod("xbmcgui", ListItem=Any, Window=Window, Dialog=Dialog, DialogProgress=Progress, NOTIFICATION_INFO="i",
    NOTIFICATION_ERROR="e", INPUT_ALPHANUM=0, ALPHANUM_HIDE_INPUT=2)
mod("xbmcplugin", setContent=lambda *a: None, setResolvedUrl=lambda h, ok, li: RESULT.update(ok=ok, li=li),
    addDirectoryItem=lambda h, u, li, f=False: RESULT.setdefault("items", []).append((u, li, f)),
    endOfDirectory=lambda h, succeeded=True, cacheToDisc=True: RESULT.update(end=succeeded))

# -- Spectrum, made up ----------------------------------------------------------

NOW = int(time.time())
CALLS, STATE = [], {"n": 0, "stream": 200}


def stream(price=0.0, asset="asset-1", provider="OURS"):
    return {"type": "ONLINE_ONDEMAND", "network": {"product_provider": provider}, "streamProperties": {"price": price, "providerAssetID": asset,
                                                            "runtimeInSeconds": 5400, "attributes": ["HIGH_DEF"]}}


def event(title, **kw):
    return dict({"type": "event", "title": title, "uri": "/nns/V1/event/tmsid/MV1?division=ABC", "image_uri": "/i/1",
                 "tmsProgramIds": ["MV1"], "details": {"year": 2020, "genres": [{"name": "Drama"}], "entitled": True, "allRatings": ["PG"],
                 "watchListProviderAssetID": "w-1", "crew": [{"tmsPersonId": 5, "name": "Someone", "role": "Actor"}]},
                 "streamList": [stream()]}, **kw)


def recorded(title, rid, state="completed", start=None, bookmark=None, **kw):
    start = start or NOW - 7200
    return event(title, **dict({"streamList": [
        {"type": "LINEAR", "streamProperties": {"startTime": NOW * 1000}},
        {"type": "CDVR", "streamProperties": {"runtimeInSeconds": 5400, "bookmark": bookmark, "cdvrRecording": {
            "recordingId": rid, "cdvrState": state, "startTimeSec": start, "stopTimeSec": start + 5400}}}]}, **kw))


def channel(n, **kw):
    return dict({"tmsGuideId": 100 + n, "networkName": "Channel %d" % n, "streamUri": "/x/live/v5/9%d" % n,
                 "channelNumbers": [n], "online": True, "onlineEntitled": True, "availableOutOfMarket": True,
                 "logoUri": "/imageserver/guide/%d" % n}, **kw)


def answer(method, path, q, data):
    # Spectrum blacklists a session's old tokens when the account signs in
    # again: a valid-but-blacklisted access token answers 403, the refresh
    # fixes it (unless the refresh token is dead too).
    if STATE.get("dead_token") and str(data.get("Authorization", "")) == "Bearer " + STATE["dead_token"]:
        return 403, {"resultCodeName": "ACCESS_TOKEN_BLACK_LISTED"}
    if path.endswith("/oauth/v2/token") and data.get("grant_type") == "refresh_token" and STATE.get("dead_refresh"):
        return 403, {"resultCodeName": "REFRESH_TOKEN_BLACK_LISTED"}
    if path.endswith("/entitlements/v1/vod"):
        return 200, {"entitled_unlocked": [{"product_provider": "OURS"}], "entitled_locked": [], "unentitled": [{"product_provider": "NOT"}]}
    if path.endswith("/parentalcontrol/v1"):
        return STATE.get("parental", 200), {"pinSet": STATE.get("pin", False)}
    if path.endswith("/parentalcontrol/v1/ratings"):
        return 200, {"parentalControls": {"TVRatings": [{"rating": "TV-MA", "blocked": True}],
                                          "MovieRatings": [{"rating": "R", "blocked": True}, {"rating": "PG", "blocked": False}],
                                          "blockUnrated": False}}
    if path.endswith("/pin/validate"):
        return (200, {}) if data == {"parentalControlPIN": hashlib.md5(b"1234").hexdigest()} else (403, {})
    if path.endswith("/lrs/api/smarttv/favorites/channels/v1"):
        return 200, [{"tmsGuideId": "102", "channelNumber": 2}]
    if path.endswith("/bookmarks/v2") and method == "GET":
        return 200, {"result": [{"providerAssetId": "asset-1", "playMarkerSeconds": 600, "runtimeSeconds": 5400},
                               {"providerAssetId": "gone", "playMarkerSeconds": 9, "runtimeSeconds": 99, "hidden": True},
                               {"providerAssetId": "seen", "playMarkerSeconds": 98, "runtimeSeconds": 99, "complete": True}]}
    if "/watchList/v1" in path and method == "GET":
        return 200, {"result": [{"tmsSeriesId": 77, "series": True}, {"tmsProgramId": "MV1"}]}
    if path.endswith("/user/capabilities/v3"):
        return STATE.get("dvr_status", 200), {"cdvr": {"authorized": bool(STATE.get("dvr")), "hide": not STATE.get("dvr")}}
    if path.endswith("/cdvr/recorded"):
        return (200, {"media": [
            {"type": "episode_list", "title": "My Show", "uri": "/nns/V1/series/rec", "tmsSeriesId": 77, "totalCdvrRecordings": 2,
             "image_uri": "/i/2", "details": {"latest_episode": recorded("Pilot", "r1")}},
            recorded("Taped Film", "r/2", bookmark={"playMarkerSeconds": 600, "runtimeSeconds": 5400}, tmsSeriesId=None),
            recorded("On Air", "r3", "inProgress"), recorded("Missed", "r4", "failed"),
            event("Nothing recorded")]}) if q.get("cdvrEnabled") == "true" else (400, {})
    if path.endswith("/cdvr/scheduled"):
        return 200, {"media": [recorded("Later Film", "s2", "scheduled", start=NOW + 9000),
                               recorded("Next Film", "s1", "scheduled", start=NOW + 90)]}
    if path.endswith("/series/rec"):
        ep = {"season_number": 1, "episode_number": 2, "allRatings": ["TV-MA"]}
        return 200, {"type": "episode_list", "title": "My Show", "seasons": [{"name": "Season 1", "episodes": [
            recorded("Second", "r5", details=ep), event("Only On Demand"), recorded("Third", "r6", "scheduled", details=ep)]}]}
    if path.endswith("/ast/cdvr/v2/r1"):
        return 200, {}
    if method in ("POST", "DELETE") and any(x in path for x in ("/bookmarks/", "/watchList/", "/favorites/", "/logout/", "/dvr/v1/bookmark/")):
        return 200, {}
    if "/datum/linear/" in path:
        return 200, [{"tmsGuideId": "102"}, {"tmsGuideId": "999"}]
    if path.endswith("/games/schedule"):
        return 200, [{"title": "Game", "leagueName": "League", "gameStartTimeSec": NOW, "tmsGuideIds": ["999", "101"]},
                     {"title": "Elsewhere", "gameStartTimeSec": NOW, "tmsGuideIds": ["999"]}]
    if path.endswith("/spectrum-originals.json"):
        return 200, {"results": [{"type": "episode_list", "title": "Original", "uri": "/nns/V1/series/s"}]}
    if path.endswith("/ca/aa-network/auth"):
        if STATE.get("ca_down"):
            return 404, {}
        return (200, {"code": "CODE"}) if STATE.get("home") else (401, {"resultCodeName": "RE_TOKEN_OR_WG_PROXY_REQUIRED"})
    if path.endswith("/consumer/aa/ip/auth"):
        return (200, {"code": "CODE2"}) if STATE.get("home") else (401, {"resultCodeName": "AUTO_ACCESS_DENIED"})
    if path.endswith("/consumer/video/password/auth"):
        STATE["password_form"] = dict(data)
        if data.get("client_id") != "stva-androidtv":
            return 403, {"resultCodeName": "UNAUTHORIZED_CLIENT_ID"}
        good = "Basic " + base64.b64encode(b"user@example.com:secret").decode()
        if data.get("Authorization") != good:
            return 401, {"resultCodeName": "INVALID_CREDS"}
        return 200, {"authCode": "TVCODE"}
    if path.endswith("/oauth/v2/token"):
        if data.get("grant_type") == "authorization_code":
            if data.get("code") not in ("CODE", "CODE2", "TVCODE") or data.get("client_id") not in ("stva-ovp", "stva-androidtv"):
                return 400, {"error": "invalid_grant"}
            STATE["n"] += 1
            return 200, {"access_token": "A%d" % STATE["n"], "refresh_token": "R%d" % STATE["n"], "expires_in": 43200}
        if data["refresh_token"] != "R%d" % STATE["n"]:
            return 400, {"error": "invalid_grant"}
        STATE["n"] += 1
        return 200, {"access_token": "A%d" % STATE["n"], "refresh_token": "R%d" % STATE["n"], "expires_in": 43200}
    if path.endswith("/location/v1"):
        return 200, {"behindOwnModem": False, "inMarket": False, "stateAbbr": "XX", "geoDMA": "1"}
    if path.endswith("/lineup/v1"):
        return 200, {"lineupId": "7", "vodId": "V"}
    if path.endswith("/channels/v3"):
        return 200, [channel(1), channel(2), channel(3, availableOutOfMarket=False), channel(4, onlineEntitled=False),
                     channel(5, parentallyBlocked=True)]
    if path.endswith("/twctv/grid"):
        return 200, {i: [{"title": "On now", "startTimeSec": NOW - 600, "durationMinutes": 30, "shortDesc": "D",
                          "vodTmsSeriesId": "777"},
                         {"title": "Later", "startTimeSec": NOW + 1200, "durationMinutes": 30}] for i in q["tmsIds"].split(",")}
    if "/stream/" in path:
        if ("drmEncodings" if "/vod/" in path or "/cdvr/v3/" in path else "deviceCapabilities") not in data:
            return 400, {"failure": "BadRequest"}
        if "/vod/" in path or "/cdvr/" in path:
            return STATE["stream"], {"stream_url": "https://cdn/y.mpd", "aegis": "V", "token_refresh_seconds": 300}
        if STATE["stream"] == 403:
            return 403, {"failure": "x", "context": {"unentitled": False, "blockedOOH": STATE.get("ooh", False)}}
        return STATE["stream"], {"streamUrl": "https://cdn/x.mpd", "resultMessage": "no",
                                 "aegis": {"aegisToken": "S%d" % len(CALLS), "aegisTokenRefreshSeconds": 60}}
    if path.endswith("/aegis/v1/refresh"):
        return 200, {"aegis": q["aegis"] + "+", "token_refresh_seconds": 60}
    if path.endswith("/aegis/v1"):
        return 204, None
    if path.endswith("/vodportal/frontdoor"):
        return 200, {"results": [{"type": "pods_with_assets", "name": "Movies", "uri": "/nns/V1/vodportal/menu?division=ABC&path=-5"}]}
    if path.endswith("/vodportal/menu"):
        return 200, {"results": [{"type": "media_list", "name": "New", "uri": "", "media": [
            event("Film"), event("Rental", streamList=[stream(4.99)]), {"type": "episode_list", "title": "Show", "uri": "/nns/V1/series/s"}]},
            {"type": "media_list", "name": "All", "uri": "/nns/V1/vodportal/grid?path=-5::1", "media": [event("Film")]},
            {"type": "media_list", "name": "Empty", "uri": "", "media": []}]}
    if "/nns/V1/event/" in path:
        return 200, {"media": {"results": [event("Film")]}}
    if "/nns/V1/series/" in path:
        ep = event("Pilot", details={"season_number": 1, "episode_number": 1, "entitled": True})
        return 200, {"type": "episode_list", "title": "Show", "seasons": [
            {"name": "Season 2", "episodes": [ep, event("Live only", streamList=[])]}, {"name": "Season 1", "episodes": [ep]}]}
    if path.endswith("/search/component"):
        if q.get("division") != "ABC":
            return 400, {}
        return 200, {"results": [{"name": "CHANNEL", "results": [{"resultType": "network", "tmsGuideServiceId": 101}]},
                                 {"name": "TITLE", "results": [
                                     {"resultType": "product", "searchStringMatch": "Film", "uri": "/nns/V1/event/tmsid/MV1", "availableOndemand": True},
                                     {"resultType": "product", "searchStringMatch": "Cinema only", "uri": "/x", "availableOndemand": False}]}]}
    if path.endswith(".mpd"):
        return 200, "<MPD/>"
    return 404, {}


class Reply(object):
    def __init__(self, status, body):
        self.status_code, self.ok, self.body = status, status < 400, body
        self.headers = {} if STATE.get("no_ast") and isinstance(body, dict) and body.get("stream_url") else {"x-set-ast": "a/s+t="}
        self.content = json.dumps(body).encode()

    def json(self):
        if self.body is None:
            raise ValueError
        return self.body


def request(self, method, url, params=None, data=None, headers=None, **k):
    u = urlsplit(url)
    q = dict(parse_qsl(u.query), **{a: str(b) for a, b in (params or {}).items()})
    CALLS.append((method, u.path, q, dict(headers or {}), k.get("json")))
    return Reply(*answer(method, u.path, q, k.get("json") or dict(data or {}, **(headers or {}))))


sys.path.insert(0, ADDON)
sys.argv = ["plugin://plugin.video.spectrum/", "1", ""]
import requests  # noqa: E402
requests.Session.request = request
import default  # noqa: E402
from lib import api as spec_api  # noqa: E402
import service  # noqa: E402


def run(query):
    RESULT.clear()
    default.router(query)
    return RESULT.get("items") or []


def check(ok, name, detail=""):
    print("%s  %-46s %s" % ("OK  " if ok else "FAIL", name, detail))
    if not ok:
        failures.append(name)


def q(url):
    return urlsplit(url).query


items = run("")
check(len(items) == 1 and "sign_in" in items[0][0], "signed out: only Sign in")
kept = os.path.join(PROFILE, "signin.json")

# Username/password via the TV client (menu index 0), then automatic (index 1).
default.ku.delete_file("signin.json")
STATE["n"] = 0
INPUTS[:] = ["user@example.com", "secret"]
SELECTS.append(0)
run("action=sign_in")
saved = json.load(open(kept))
check(saved["access"] == "A1" and saved["client"] == "stva-androidtv"
      and STATE.get("password_form", {}).get("client_id") == "stva-androidtv",
      "username/password: signed in with the TV client")
check("secret" not in json.dumps(saved) and "secret" not in json.dumps(LOG), "  password not kept or logged")
os.remove(kept)
STATE["n"] = 0
SELECTS.append(1)
run("action=sign_in")
check(not os.path.exists(kept) and "home" in SHOWN[-1].lower(),
      "automatic away from home: asks for the home network")
STATE["home"] = True
STATE["n"] = 0
SELECTS.append(1)
run("action=sign_in")
saved = json.load(open(kept))
check(saved["access"] == "A1" and saved["client"] == "stva-ovp",
      "automatic at home: signed in with the web client")
check(any(c[1].endswith("/ca/aa-network/auth") for c in CALLS), "  via the website's in-home endpoint")
check(os.stat(kept).st_mode & 0o077 == 0, "sign-in file is this user's only")
os.remove(kept)
STATE["n"] = 0
STATE["ca_down"] = True
SELECTS.append(1)
run("action=sign_in")
check(any(c[1].endswith("/aa/ip/auth") for c in CALLS) and json.load(open(kept))["access"] == "A1",
      "automatic at home: falls back to the older in-home endpoint")
STATE["ca_down"] = False
STATE["home"] = False
check(len(run("")) == 10, "signed in: the whole menu (My Library hidden by default)")
check(not any("My Library" in li.label for _u, li, _f in run("")), "My Library hidden without the setting")
SETTINGS["show_library"] = "true"
withlib = run("")
check(len(withlib) == 11 and any("My Library" in li.label for _u, li, _f in withlib),
      "My Library shows when the setting is on")
SETTINGS["show_library"] = "false"

# -- Cloud DVR
asked = lambda: sum(c[1].endswith("/user/capabilities/v3") for c in CALLS)
check(asked() == 1 and not any("recordings" in u for u, _l, _f in run("")), "no Cloud DVR: no Recordings, asked once a day")
dvr_file = os.path.join(PROFILE, default.DVR)
os.remove(dvr_file)
STATE["dvr_status"] = 502
check(not any("recordings" in u for u, _l, _f in run("")) and json.load(open(dvr_file))["until"] < NOW + 4000,
      "  Spectrum does not say: asked again in an hour")
os.remove(dvr_file)
STATE.pop("dvr_status")
STATE["dvr"] = True
check(any("action=recordings" in u for u, _l, _f in run("")), "Cloud DVR in the plan: Recordings")
recs = run("action=recordings")
names = [li.label for _u, li, _f in recs]
check([f for _u, _l, f in recs] == [True, True, False, False, False] and names[1] == "My Show (2)" and "Taped Film" in names[2]
      and "recording now" in names[3] and "not recorded" in names[4], "  the list", names)
check(recs[2][1].info.get("setResumePoint") == 600 and "action=noop" in recs[4][0], "  resume point; a failed one does not play")
eps = run(q(recs[1][0]))
check(len(eps) == 1 and "1x02. Second" in eps[0][1].label and "My Show" not in eps[0][1].label, "  a series: only what is recorded",
      [li.label for _u, li, _f in eps])
plan = run(q(recs[0][0]))
check(["Next" in li.label or "Later" in li.label for _u, li, _f in plan] == [True, True] and "Next" in plan[0][1].label
      and all("noop" in u for u, _l, _f in plan), "  scheduled: soonest first, only to read")
run(q(recs[2][0]))
sent = next(c for c in reversed(CALLS) if "/stream/" in c[1])
check(RESULT["ok"] and sent[1].endswith("/stream/cdvr/v3/r%2F2") and sent[2]["csid"] == "stva_ovp_pc_vod"
      and sent[4] == {"drmEncodings": [{"drm": "cenc", "encoding": "dash"}]} and "AST-Authorization=a%2Fs%2Bt%3D" in
      RESULT["li"].props["inputstream.adaptive.license_key"], "  plays, as On Demand does")
held = json.loads(PROPS[default.PLAYING])
check(held["asset"] == "dvr:r/2" and held["aegis"] == "V", "  its session goes to the service")
service.get_api().save_position(held["asset"], 700, 5400)
check(CALLS[-1][1].endswith("/action/dvr/v1/bookmark/r%2F2") and CALLS[-1][4]["playMarker"] == 700, "  position saved on the recording")
STATE["no_ast"] = True
run("action=play_recording&id=r1")
check(RESULT["ok"] and CALLS[-1][1].endswith("/ast/cdvr/v2/r1") and "AST-Authorization=a%2Fs%2Bt%3D" in
      RESULT["li"].props["inputstream.adaptive.license_key"], "  licence pass asked for when the answer has none")
STATE["no_ast"] = False
STATE["pin"] = True
run(q(eps[0][0]))
check(not RESULT["ok"], "  a blocked rating needs the PIN")
INPUTS.append("1234")
run(q(eps[0][0]))
check(RESULT["ok"] and next(c for c in reversed(CALLS) if "/stream/" in c[1])[2].get("parentalControlPIN"), "  and plays with it")
STATE["pin"], STATE["dvr"] = False, False
os.remove(dvr_file)

live = run("action=live")
check([li.label.split("  ")[1] for _u, li, _f in live] == ["Channel 1", "Channel 2", "Channel 5"], "only included channels are listed")
check("On now" in live[0][1].info["setPlot"] and "Later" in live[0][1].info["setPlot"], "now and next")
check(len(run("action=schedule&tms=101&id=91&name=x")) == 2, "schedule")
check(default.get_api().restart_asset("777", NOW - 600), "Start Over: a catch-up series resolves to a VOD asset")
check(default.get_api().restart_asset("", NOW) == "", "  none without a catch-up series")
run(q(live[0][0]))
li = RESULT["li"]
key = li.props["inputstream.adaptive.license_key"].split("|")
head = dict(p.split("=", 1) for p in key[1].split("&"))
check(RESULT["ok"] and li.path.endswith(".mpd")
      and unquote(head["Authorization"]) == "Bearer " + json.load(open(kept))["access"]
      and unquote(head["AST-Authorization"]) == "a/s+t=" and key[2] == "R{SSM}", "a channel plays, licence headers")
check(CALLS[-1][1].endswith("/live/v6/91"), "  with the channel's own id")
STATE["stream"] = 403
run(q(live[0][0]))
check(RESULT["ok"] is False and "does not include" in SHOWN[-1], "not included: says so, nothing plays")
STATE["ooh"] = True
run(q(live[0][0]))
check("only at home" in SHOWN[-1], "only at home: says that")
STATE["stream"] = 429
run(q(live[0][0]))
check("Too many streams" in SHOWN[-1], "too many streams: says so")
STATE["stream"] = 200

menu = run("action=on_demand")
shelves = run(q(menu[0][0]))
check([li.label for _u, li, _f in shelves] == ["New", "All"], "On Demand shelves, empty ones left out")
titles = run(q(shelves[0][0]))
check([li.label for _u, li, _f in titles] == ["Film", "Show"], "a shelf's titles, rentals left out")
run(q(titles[0][0]))
check(RESULT["ok"] and CALLS[-1][1].endswith("/vod/v3/asset-1") and CALLS[-1][2]["csid"].endswith("vod"), "a movie plays")
check(json.loads(PROPS["spectrum.playing"])["aegis"] == "V" and json.loads(PROPS["spectrum.playing"])["refresh"] == 300, "  with its session")
two = default.get_api()._title(event("X", streamList=[stream(asset="n", provider="NOT"), stream(asset="o")]))
other = default.get_api()._title(event("X", streamList=[stream(asset="n", provider="NOT")]))
check(two["asset"] == "o" and two["entitled"] and other["entitled"] is False, "the plan's provider is taken; others are known")
seasons = run(q(titles[1][0]))
eps = run(q(seasons[0][0]))
check(len(seasons) == 2 and [li.label for _u, li, _f in eps] == ["1x01. Pilot"], "seasons and episodes")
found = run("action=search&q=fi")
check(len(found) == 2 and "Channel 1" in found[0][1].label and found[1][1].label == "Film", "search: channel and movie")
run(q(found[1][0]))
check(RESULT["ok"], "a search result plays")

OURS = "plugin://plugin.video.spectrum/?action=play_live&id="
VOD = "plugin://plugin.video.spectrum/?action=play_vod&asset=asset-1"


def last(part):
    return next((c for c in reversed(CALLS) if part in c[1]), ("", "", {}, {}, None))


s = service.Session()
one_, two_ = {"aegis": "one", "refresh": 60, "at": 1}, {"aegis": "two", "refresh": 60, "at": 2}
s.tick(one_, OURS + "1", 0)
s.tick(one_, OURS + "1", 21)
s.tick(one_, OURS + "1", 50)
check(s.aegis == "one+", "service refreshes the session")
s.tick(two_, OURS + "1", 55)                     # the first is still in the player for a moment
s.tick(two_, OURS + "1", 56)
check(last("/aegis/v1")[2]["aegis"] == "one+" and s.aegis == "two", "next stream: the old one is given back")
s.tick(two_, OURS + "2", 57)
s.tick(two_, "", 60)
n = len(CALLS)
s.tick(two_, "", 61)
check(last("/aegis/v1")[2]["aegis"] == "two" and len(CALLS) == n and not s.aegis, "stopped: given back once")
s = service.Session()
s.tick({"aegis": "tv", "at": 3}, "pvr://channels/tv/old", 0)
s.tick({"aegis": "tv", "at": 3}, "pvr://channels/tv/5", 2)
s.tick({"aegis": "tv", "at": 3}, "pvr://channels/tv/5", 300)
check(s.aegis == "tv", "a channel in Kodi's TV section stays open")
s.tick({"aegis": "tv", "at": 3}, "pvr://channels/tv/6", 301)
check(not s.aegis, "  and is given back when another one starts")
s = service.Session()
film = {"aegis": "vod", "asset": "asset-1", "at": 4}
s.tick(film, "", 0)
s.tick(film, VOD, 3, 5, 5400)
s.tick(film, VOD, 70, 72, 5400)
check(last("/bookmarks/v2/asset-1")[4]["playMarker"] == 72, "position saved while playing")
s.tick(film, VOD, 90, 90, 5400)
s.tick(film, "", 91)
check(last("/bookmarks/v2/asset-1")[4]["playMarker"] == 90 and last("/bookmarks/v2/asset-1")[4]["runtime"] == 5400,
      "  and when it stops")
SETTINGS["resume"] = "false"
n = sum("/bookmarks/" in c[1] for c in CALLS)
s.tick(dict(film, at=5), "", 100)
s.tick(dict(film, at=5), VOD, 103, 300, 5400)
s.tick(dict(film, at=5), "", 104)
check(sum("/bookmarks/" in c[1] for c in CALLS) == n, "  not when the setting is off")
SETTINGS["resume"] = "true"

# The account's own lists
check([li.label.split("  ")[1] for _u, li, _f in run("action=live&only=favourites")] == ["Channel 2"], "favourite channels")
check([li.label.split("  ")[1] for _u, li, _f in run("action=live&only=trending")] == ["Channel 2"], "trending, on the account's channels")
menu = dict((a, b) for a, b in run("action=live")[0][1].info["addContextMenuItems"])
run(q(menu["Add to favourite channels"][len("RunPlugin("):-1]))
check(last("/favorites/channels/v1/add")[4] == {"tmsGuideId": "101", "channel": 1}, "add a favourite")
games = run("action=sports")
check(len(games) == 1 and "id=91" in games[0][0], "sports: only games on the account's channels")
found = run("action=continue_watching")
check([li.label for _u, li, _f in found] == ["Film"] and "setResumePoint" in found[0][1].info, "continue watching, with its position")
menu = dict(found[0][1].info["addContextMenuItems"])
check({"Add to watchlist", "Remove from Continue Watching", "Similar titles", "Cast and crew"} <= set(menu), "a title's menu")
run(q(menu["Remove from Continue Watching"][len("RunPlugin("):-1]))
check(last("/bookmarks/v2/hidden")[4] == {"providerAssetIds": ["asset-1"]}, "  remove from Continue Watching")
run(q(menu["Add to watchlist"][len("RunPlugin("):-1]))
check(last("/watchList/")[0] == "POST" and last("/watchList/")[1].endswith("/assets/w-1"), "  add to the watchlist")
listed = run("action=watchlist")
check([li.label for _u, li, _f in listed] == ["Show", "Film"], "watchlist: series and movies")
run(q(dict(listed[1][1].info["addContextMenuItems"])["Remove from watchlist"][len("RunPlugin("):-1]))
check(last("/watchList/")[0] == "DELETE" and last("/watchList/")[1].endswith("/v2/assets/MV1"), "  remove from it")
check([li.label for _u, li, _f in run("action=on_demand&uri=/datum/vod/v1/spectrum-originals.json")] == ["Original"], "Spectrum Originals")
check("Someone" in run(q(menu["Cast and crew"][len("Container.Update("):-1]))[0][1].label, "cast and crew")

# Parental controls: a PIN on the account, R and TV-MA blocked, channel 5 blocked
check(any("PIN" in li.label for _u, li, _f in run("action=live")) is False, "no PIN on the account: nothing is locked")
STATE["pin"] = True
labels = [li.label for _u, li, _f in run("action=live")]
check(["(PIN)" in x for x in labels] == [False, False, True], "with a PIN: the blocked channel is marked", labels[-1])


def play(query, pin=""):
    INPUTS[:] = [pin]
    n = sum("/stream/" in c[1] for c in CALLS)
    run(query)
    opened = sum("/stream/" in c[1] for c in CALLS) - n
    return RESULT.get("ok"), opened


check(play("action=play_live&id=95") == (False, 0), "blocked channel: nothing without the PIN")
check(play("action=play_live&id=95", "9999") == (False, 0) and "Wrong PIN" in SHOWN[-1], "  nor with a wrong one")
check(play("action=play_live&id=95", "1234") == (True, 1)
      and last("/stream/")[2]["parentalControlPIN"] == hashlib.md5(b"1234").hexdigest(), "  the PIN opens it")
check(play("action=play_live&id=91") == (True, 1), "  other channels need none")
check(default.recents_read()[0] == "91", "recently-watched: the played channel is remembered, newest first")
check(any("Channel 1" in li.label for _u, li, _f in run("action=live&only=recent")),
      "recently-watched lists the channels just played")
real = event
event = lambda title, **kw: real(title, **dict({"details": {"entitled": True, "allRatings": ["R"]}}, **kw))  # noqa: E731
check(play("action=play_vod&uri=/nns/V1/event/tmsid/MV1&asset=asset-1") == (False, 0), "blocked rating: asks, also from a saved link")
check(play("action=play_vod&uri=/nns/V1/event/tmsid/MV1&asset=asset-1", "1234") == (True, 1), "  the PIN opens it")
event = real
check(play("action=play_vod&asset=asset-1") == (False, 0), "a link without its page is treated as blocked")
STATE["parental"] = 500
check(play("action=play_live&id=95") == (False, 0), "controls cannot be read: nothing plays")
STATE.update(pin=False, parental=200)
check(play("action=play_restart&vod=777&at=%d" % (NOW - 600)) == (True, 1), "Start Over plays the catch-up asset")

real, Addon.getLocalizedString = Addon.getLocalizedString, lambda self, n: ""
check(default.L(30001) == "Sign in to Spectrum" and default.L(30044) and default.L(39999) == "", "texts, when Kodi has none after an update")
Addon.getLocalizedString = real

# IPTV Manager and IPTV Merge


def iptv(action):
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


streams = iptv("iptv_channels")["streams"]
check([c["name"] for c in streams] == ["Channel 1", "Channel 2", "Channel 5"] and streams[0]["preset"] == 1, "IPTV: channels")
check(play(q(streams[0]["stream"])) == (True, 1), "  they play")
guide = iptv("iptv_epg")["epg"]
check(set(guide) == {c["id"] for c in streams} and all(a["stop"] <= b["start"] for v in guide.values() for a, b in zip(v, v[1:])),
      "  guide for each, no overlaps", "%d programmes" % sum(map(len, guide.values())))
SETTINGS["iptv_source"] = "1"
check(len(iptv("iptv_channels")["streams"]) == 1, "  favourites only")
SETTINGS["iptv_source"] = "0"
n = len(SHOWN)
real, default.SpectrumTV.playable_channels = default.SpectrumTV.playable_channels, lambda self: (_ for _ in ()).throw(default.AuthError("x"))
check(iptv("iptv_channels") is None and len(SHOWN) == n, "  a problem: no answer and no dialog")
default.SpectrumTV.playable_channels = real

before = STATE["n"]
one, two = default.get_api(), default.get_api()
one.signin["expires"] = two.signin["expires"] = 0
one.location()
two.location()
check(STATE["n"] == before + 1 and one.signin["access"] == two.signin["access"], "two scripts share one renewal")

# A valid-but-blacklisted access token (the account signed in again elsewhere):
# the add-on refreshes and carries on, without asking the user for anything.
live_in = default.get_api().signin
STATE["n"] = int(live_in["access"][1:])
STATE["dead_token"] = live_in["access"]
n_shown = len(SHOWN)
items = run("action=live")
check([li.label.split("  ")[1] for _u, li, _f in items] == ["Channel 1", "Channel 2", "Channel 5"]
      and json.load(open(kept))["access"] != live_in["access"] and len(SHOWN) == n_shown,
      "blacklisted access token: the add-on refreshes and carries on")
# The refresh token is blacklisted too: a dead sign-in, ask to sign in again.
reborn = default.get_api().signin
STATE["dead_token"] = reborn["access"]
STATE["dead_refresh"] = True
run("action=live")
check("sign-in has ended" in SHOWN[-1], "blacklisted refresh token: asks to sign in again")
STATE["dead_token"] = None
STATE["dead_refresh"] = False

# A save that fails halfway leaves the old sign-in whole, and nothing behind.
before, dump = open(kept).read(), json.dump


def cut_off(data, handle):
    handle.write("{")
    raise OSError("disk full")


default.ku.json.dump = cut_off
check(not default.ku.write_json("signin.json", {"x": 1}) and open(kept).read() == before
      and not [f for f in os.listdir(PROFILE) if f.startswith("signin.json.")], "a failed save keeps the sign-in")
default.ku.json.dump = dump
# Kodi closing and Spectrum silent: one attempt, not one per thing to save.
closing, tried = service.Session(), []
closing.aegis, closing.asset, closing.at, closing.length = "a", "asset-1", 900, 5400
quiet = type("Quiet", (), {"save_position": lambda self, *a: tried.append("save") or (_ for _ in ()).throw(service.NoAnswer("x")),
                           "release": lambda self, a: tried.append("release")})
real_api, service.get_api = service.get_api, quiet
SETTINGS["resume"] = "true"
closing.finish(closing=True)
service.get_api = real_api
check(tried == ["save"] and not closing.aegis, "Kodi closing, no answer: not asked twice", str(tried))
check(real_api().timeout == 5, "the service's requests are short")

# The area is looked up while the service renews the sign-in: the new token stays.
default.ku.delete_file(default.REGION)
slow = default.get_api()
real_get = slow._get


def renewed_meanwhile(url, params=None):
    got = real_get(url, params)
    if "/vodportal/frontdoor" in url:
        default.ku.write_json("signin.json", dict(slow.signin, access="NEWER", refresh="NEWER-R"))
    return got


before, slow._get = open(kept).read(), renewed_meanwhile
check(slow.region()["division"] == "ABC" and json.load(open(kept))["refresh"] == "NEWER-R",
      "looking up the area leaves a renewed sign-in alone")
open(kept, "w").write(before)
n = len(CALLS)
check(default.get_api().region()["division"] == "ABC" and len(CALLS) == n, "  and is asked once a day")
other = default.get_api()
other.signin = dict(other.signin, device="another")
other.region()
check(len(CALLS) > n, "  again after a new sign-in")

# A film that fails to start, then a channel: the film gets no position.
for channel_address in ("pvr://channels/tv/5", OURS + "1"):
    s = service.Session()
    s.tick(dict(film, at=9), OURS + "old", 0)
    n = len(CALLS)
    s.tick(dict(film, at=9), channel_address, 25, 4000, 5400)
    s.tick(dict(film, at=9), channel_address, 50, 4025, 5400)
    check(not any("/bookmarks/" in c[1] for c in CALLS[n:]) and not s.aegis, "a failed film takes no channel position")

# Kodi closes while a request waits: nothing more is asked, no window opens.
Monitor, waits = sys.modules["xbmc"].Monitor, []
closing_now = [False]
Monitor.abortRequested = lambda s: closing_now[0]


def silent(self, method, url, **k):
    waits.append(k.get("timeout"))
    closing_now[0] = True
    raise requests.ConnectionError("silent")


requests.Session.request = silent
for choice, typed in ((0, ["user@example.com", "secret"]), (1, [])):
    closing_now[0], waits[:], INPUTS[:] = False, [], typed
    SELECTS.append(choice)
    n = len(SHOWN)
    run("action=sign_in")
    check(waits == [5] and len(SHOWN) == n, "Kodi closing during sign-in: one short wait, no window", str(waits))
closing_now[0], waits[:] = False, []
n = len(SHOWN)
run("action=test_connection")
check(waits == [5] and len(SHOWN) == n, "  nor during Test connection", str(waits))
requests.Session.request = request
closing_now[0] = False

numbers = re.findall(r'msgctxt "(#\d+)"', PO)
check(len(numbers) == len(set(numbers)), "each text has its own number")

run("action=test_connection")
check("No problem found" in SHOWN[-1] and "Channel 1" not in SHOWN[-1], "test connection", SHOWN[-1].replace("\n", " | ")[:200])
# The refresh token no longer works (as if it expired): the add-on asks to
# sign in again.
bad = default.get_api().signin
bad["expires"], bad["refresh"] = 0, "stale"
default.ku.write_json("signin.json", bad)
run("action=live")
check("sign-in has ended" in SHOWN[-1], "ended sign-in: asks to sign in again")
run("action=sign_out")
check(not os.path.exists(kept), "sign out removes the sign-in")
check(not any(re.search(r"\b[AR]\d+\b", line) for line in LOG), "no token in the log")
print("\n%d failure(s)" % len(failures))
sys.exit(1 if failures else 0)
