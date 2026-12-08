"""The actions YouTube TV's own app offers that the add-on now does too.

Read off YouTube TV's living-room app (www.youtube.com/tv/upg, the ytvlr
bundles) on 2026-12-07, which maps each command to its endpoint in one
table:

- **Clear watch / search history**: Settings > Privacy posts an empty
  request to history/clear_watch_history or history/clear_search_history.
  Here: a confirmation first, then exactly that request -- nothing if the
  confirmation is declined.
- **One channel of a multiview**: the mosaic's player answer lists its
  channels (compositeVideoConfig.sourceConfigs[].videoId, each the
  channel's own live airing), so picking one plays that id; a title that is
  not a multiview says so and plays nothing.
"""
import os, sys
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
import xbmc, xbmcgui
from lib import kodiutils, sabr_bridge
kodiutils.log = lambda message, *a, **k: None
said = []
kodiutils.notify = lambda message, *a, **k: said.append(message)
kodiutils.ok_dialog = lambda message, *a, **k: said.append(message)
import default

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    if not ok:
        fails += 1
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


class Client(object):
    def __init__(self, player=None):
        self.calls, self.player_answer = [], player or {}

    def call(self, endpoint, body):
        self.calls.append((endpoint, body))
        return {"responseContext": {}}

    def player(self, video_id, cpn, client_name=None):
        self.calls.append(("player", video_id))
        return self.player_answer


answers = {"yesno": True, "select": 1}
xbmcgui.Dialog.yesno = lambda self, *a, **k: answers["yesno"]
xbmcgui.Dialog.select = lambda self, heading, labels, *a, **k: (
    answers.__setitem__("labels", labels) or answers["select"])
played = []
xbmc.executebuiltin = lambda command, *a: played.append(command)

# -- clear history -------------------------------------------------------------
client = Client()
default._client = lambda quiet=False: client
default.route_clear_history("watch")
check("clear watch history posts what YouTube TV's settings post",
      client.calls, [("history/clear_watch_history", {})])
client.calls[:] = []
default.route_clear_history("search")
check("and clear search history likewise",
      client.calls, [("history/clear_search_history", {})])
client.calls[:] = []
answers["yesno"] = False
default.route_clear_history("watch")
check("nothing is sent when the confirmation is declined", client.calls, [])
answers["yesno"] = True
default.route_clear_history("anything else")
check("an unknown history is not a request", client.calls, [])

# -- one channel of a multiview ------------------------------------------------
mosaic = {"playerConfig": {"compositeVideoConfig": {"sourceConfigs": [
    {"videoId": "fox"}, {"videoId": "cnn"}, {"videoId": "msnow"}]}}}
client = Client(mosaic)
default._client = lambda quiet=False: client
sabr_bridge._channel_names = lambda ids: {"fox": "FOX News", "cnn": "CNN"}
default.route_multiview_pick("mosaic-id", "News")
check("the channels offered are the mosaic's, named from the guide",
      answers["labels"], ["FOX News", "CNN", "Channel 3"])
check("and the one picked plays on its own",
      len(played) == 1 and "video_id=cnn" in played[0]
      and "action=play" in played[0], True)
played[:] = []
answers["select"] = -1
default.route_multiview_pick("mosaic-id", "News")
check("backing out of the list plays nothing", played, [])
client = Client({"playerConfig": {}})
default._client = lambda quiet=False: client
said[:] = []
default.route_multiview_pick("plain-id", "A film")
check("a title that is not a multiview says so and plays nothing",
      (played, said), ([], ["A film is not a multiview"]))

# -- which tiles are multiviews ----------------------------------------------
from lib import epg


def tile(name, video_id, composite):
    watch = {"videoId": video_id}
    if composite:
        watch["watchEndpointCompositeConfig"] = {
            "defaultActiveSourceVideoId": "fox"}
    return {"unpluggedTileRenderer": {
        "title": {"simpleText": name},
        "navigationEndpoint": {"watchEndpoint": watch}}}


items = epg.parse_items({"contents": [tile("News", "mosaic", True),
                                      tile("CNN", "cnn", False)]})
check("a tile whose play link carries a composite config is a multiview",
      [(i.video_id, i.multiview) for i in items],
      [("mosaic", True), ("cnn", False)])

# -- follow a show -------------------------------------------------------------
from lib import api

start = {"bellFollowParams": "START-PARAMS", "id": "show-id"}
stop = {"bellFollowParams": "STOP-PARAMS", "id": "show-id"}
show_page = {"header": {"unpluggedContentDetailsHeaderRenderer": {
    "bellFollowButton": {"unpluggedBellFollowButtonRenderer": {
        "startBellFollowEndpoint": {"unpluggedBellFollowEndpoint": start},
        "stopBellFollowEndpoint": {"unpluggedBellFollowEndpoint": stop}}}}}}


class FollowClient(api.Api):
    def __init__(self, page):
        self.page, self.calls = page, []

    def browse(self, browse_id, params=None):
        return self.page

    def call(self, endpoint, body, client_name=None):
        self.calls.append((endpoint, body))
        return {"responseContext": {}}


client = FollowClient(show_page)
default._client = lambda quiet=False: client
default.route_follow("show-id", "The Show", True)
check("follow sends the page's own start command to bell_follow",
      client.calls, [("bell_follow", start)])
client.calls[:] = []
default.route_follow("show-id", "The Show", False)
check("and stop following sends its stop command",
      client.calls, [("bell_follow", stop)])
client = FollowClient({"header": {}})
default._client = lambda quiet=False: client
said[:] = []
default.route_follow("film-id", "A Film", True)
check("a page with no Follow button sends nothing and says so",
      (client.calls, said), ([], ["YouTube TV doesn't offer a reminder for A Film"]))

# -- only what applies: the page's own state ----------------------------------
# YouTube TV's "Follow" is a reminder, and a show page's header says which
# way it is set (bellFollowState) and whether the show is in the library
# (dvrButtonRenderer.dvrOn) -- recon 2026-12-08.
def page(dvr_on, bell):
    button = {"startBellFollowEndpoint": {"unpluggedBellFollowEndpoint": start},
              "stopBellFollowEndpoint": {"unpluggedBellFollowEndpoint": stop}}
    if bell:
        button["bellFollowState"] = bell
    return {"header": {"unpluggedContentDetailsHeaderRenderer": {
        "subscribeButton": {"dvrButtonRenderer": {"dvrOn": dvr_on}},
        "bellFollowButton": {"unpluggedBellFollowButtonRenderer": button}}}}


OFF = "UNPLUGGED_BELL_FOLLOW_BUTTON_STATE_DISABLED"
ON = "UNPLUGGED_BELL_FOLLOW_BUTTON_STATE_ENABLED"
check("a reminder's state is read off the page",
      [epg.reminder_state(page(False, OFF)), epg.reminder_state(page(False, ON)),
       epg.reminder_state(page(False, "SOMETHING_NEW")),
       epg.reminder_state({"header": {}})],
      ["off", "on", "unknown", None])
sports = {"header": {"x": {"bellFollowButton": {
    "unpluggedBellFollowButtonRenderer": {"bellFollowState": OFF,
                                          "sportsBellFollowEndpoint": {}}}}}}
check("a sports event's team picker is not offered as a reminder",
      epg.reminder_state(sports), None)

labels = lambda entries: [label.split(": ", 1)[1] for label, _cmd in entries]
check("a page's reminder entry is the one that applies",
      [labels(default._reminder_one("id", "X", state))
       for state in ("off", "on", "unknown", None)],
      [["remind me when X airs"], ["turn off the reminder for X"],
       ["remind me when X airs", "turn off the reminder for X"], []])
check("a tile has one entry, which asks the page when chosen",
      [(label, "action=show_options" in cmd)
       for label, cmd in default._show_menu("id", "X")],
      [("YouTube TV: library and reminder...", True)])
check("and none without a show", default._show_menu("", "X"), [])

ran = []
default.route_dvr = lambda b, n, on: ran.append(("dvr", on))
default.route_follow = lambda b, n, on, page=None: ran.append(("reminder", on))
for dvr_on, bell, pick, want_labels, want_ran in (
        (False, OFF, 1, ["Add to library", "Remind me when it airs"],
         ("reminder", True)),
        (True, ON, 0, ["Remove from library", "Turn off the reminder"],
         ("dvr", False)),
        (True, OFF, 1, ["Remove from library", "Remind me when it airs"],
         ("reminder", True))):
    client = FollowClient(page(dvr_on, bell))
    default._client = lambda quiet=False: client
    answers["select"], ran[:] = pick, []
    default.route_show_options("id", "The Show")
    check("in library %s, reminder %s: offered only what applies"
          % (dvr_on, bell[-8:].strip("_")),
          (answers["labels"], ran), (want_labels, [want_ran]))
answers["select"], ran[:] = -1, []
default.route_show_options("id", "The Show")
check("backing out does nothing", ran, [])

print("failures:", fails)
sys.exit(1 if fails else 0)
