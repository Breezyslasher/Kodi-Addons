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

print("failures:", fails)
sys.exit(1 if fails else 0)
