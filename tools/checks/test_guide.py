"""A channel whose programme on now cannot be played says so.

On a box, 2026-12-30 after 16:00: every channel's airing on the air came
back with no stream, only YouTube TV's purchase prompt
(``navigationEndpoint.unpluggedInitiateInlinePurchaseCommand``) -- 246 of
246 once the membership stopped covering them. parse_epg dropped airings
without an id, so a channel's first *future* airing stood in as what was on
now, and playing it answered "We're processing this video. Check back
later."

- the airing on the air is kept without an id; Station.now is it;
- a channel is never "on now" with an airing that has not started;
- the channel's route says it is not in the plan, and plays nothing;
- its schedule lists the programme with no play link;
- Test connection names the purchase prompts when no channel can play.
"""
import os, sys, time
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import epg, kodiutils
kodiutils.log = kodiutils.log_error = lambda message, *a, **k: None
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


NOW = int(time.time() * 1000)
HOUR = 3600000


def airing(title, start, end, playable=False, purchase=False, video_id=""):
    renderer = {"title": {"simpleText": title},
                "beginTimeMs": str(start), "endTimeMs": str(end)}
    if playable:
        renderer["navigationEndpoint"] = {"watchEndpoint": {"videoId": "live1"}}
    elif purchase:
        renderer["navigationEndpoint"] = {
            "unpluggedInitiateInlinePurchaseCommand": {"params": "x"}}
    if video_id:
        renderer["videoId"] = video_id
    return {"epgAiringRenderer": renderer}


def guide(*rows):
    return {"contents": [{"epgRowRenderer": {
        "station": {"epgStationRenderer": {"stationId": station_id,
                                          "name": {"simpleText": name}}},
        "airings": list(airings)}} for station_id, name, airings in rows]}


# Not in the plan: on now behind a purchase prompt, the next one with an id.
outside = guide(("S1", "Channel One", [
    airing("On now", NOW - HOUR, NOW + HOUR, purchase=True),
    airing("Later", NOW + HOUR, NOW + 2 * HOUR, video_id="future1")]))
station = epg.parse_epg(outside)[0]
check("the programme on now is kept without an id",
      [(a.title, a.video_id) for a in station.airings],
      [("On now", ""), ("Later", "future1")])
check("and it is what is on now -- not the one after it",
      (station.now.title, station.now.video_id), ("On now", ""))

# Only future airings listed: nothing is on now.
ahead = guide(("S2", "Channel Two", [
    airing("Later", NOW + HOUR, NOW + 2 * HOUR, video_id="future2")]))
check("a channel listing only programmes to come has nothing on now",
      epg.parse_epg(ahead)[0].now, None)

# In the plan: as before.
inside = guide(("S3", "Channel Three", [
    airing("Live", NOW - HOUR, NOW + HOUR, playable=True),
    airing("Later", NOW + HOUR, NOW + 2 * HOUR, video_id="future3")]))
check("a channel in the plan plays its programme on now, as before",
      epg.parse_epg(inside)[0].now.video_id, "live1")

# Two pages merged: an id-less airing on now is not folded into another.
first, second = epg.parse_epg(outside), epg.parse_epg(guide(("S1", "", [
    airing("Even later", NOW + 2 * HOUR, NOW + 3 * HOUR, video_id="f9")])))
epg.merge_airings(first, second)
check("merging a later page keeps the programme on now",
      [a.title for a in first[0].airings], ["On now", "Later", "Even later"])

# -- the routes ----------------------------------------------------------------
import xbmcplugin
import default
said, resolved, added = [], [], []
kodiutils.ok_dialog = lambda text, heading="": said.append(heading)
xbmcplugin.setResolvedUrl = lambda handle, ok, item: resolved.append(ok)
xbmcplugin.addDirectoryItem = lambda handle, url, item, isFolder=False: (
    added.append(url) or True)
played = []
default.route_play = lambda *a, **k: played.append(a)


class Client(object):
    def epg(self, *a, **k):
        return outside

    def browse(self, *a, **k):
        return {}

    def continuation(self, *a, **k):
        return {}


default._client = lambda quiet=False: Client()
default._learned = lambda *a, **k: None
default._meta_for = lambda *a, **k: {}
default.route_play_channel("S1")
check("its channel route says it is not in the plan, and plays nothing",
      (said, resolved, played), (["Cannot play this"], [False], []))
added[:] = []
default.route_station("S1", "Channel One")
check("its schedule lists the programme on now with no play link",
      added[:1], [""])

# -- Test connection -------------------------------------------------------------
from lib import selftest


class Everything(object):
    def epg(self, hours=2):
        return outside


try:
    selftest.check_guide(Everything())
    got = None
except (selftest.Problem, selftest.Skipped) as exc:
    got = (type(exc).__name__, str(exc))
check("Test connection names the purchase prompt when nothing can play",
      got, ("Skipped", "no YouTube TV membership: 1 of 1 channels offer a "
                       "purchase; a film is tested instead"))

print("failures:", fails)
sys.exit(1 if fails else 0)
