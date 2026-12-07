"""Autoplay of the next episode.

YouTube TV's own autoplay pick is not the next episode often enough to
follow: asked of eight episodes across two shows (2026-12-07,
tools/api_autoplay.py), it named one of the same show's episodes three times
in six. A season listing knows the order -- every episode carries its season
and episode number -- so each episode's play link carries the ones after it,
and the service plays the first when Kodi says the episode ended (not when
it was stopped), after a ten-second countdown that can be cancelled.

Covers the order (numbers, not listing order; an airing and its recording
counted once; nothing without numbers), the play link carrying it, the
context handing it to the service, and the service following it -- or not,
for live, for an empty queue, with the setting off, and on Cancel.
"""
import os, sys
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
import xbmc, xbmcgui, xbmcplugin
from lib import epg, kodiutils
kodiutils.log = lambda message, *a, **k: None
import default
import service

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    if not ok:
        fails += 1
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


def ep(video_id, season, episode):
    return epg.Item(video_id=video_id, title=video_id, season=season,
                    episode=episode)


# -- the order ---------------------------------------------------------------
listing = [ep("s2e1", 2, 1), ep("s1e2", 1, 2), ep("s1e1", 1, 1),
           ep("s1e2rec", 1, 2), ep("extra", 0, 0), ep("s1e3", 1, 3)]
queues = default._episode_queues(listing)
check("episodes are queued by season and episode, not listing order",
      queues.get("s1e1"), ["s1e2", "s1e3", "s2e1"])
check("the last episode has nothing after it", queues.get("s2e1"), [])
check("an airing and its recording count once", "s1e2rec" in queues, False)
check("something without numbers is never queued", "extra" in queues, False)
check("a listing with fewer than two numbered episodes queues nothing",
      default._episode_queues([ep("one", 1, 1), ep("x", 0, 0)]), {})

# -- the play link carries it ------------------------------------------------
xbmcplugin.items.clear() if hasattr(xbmcplugin, "items") else None
links = []
real_add = xbmcplugin.addDirectoryItem
xbmcplugin.addDirectoryItem = lambda handle, url, li, isFolder=False: links.append(url)
default._add_items([ep("a", 1, 1), ep("b", 1, 2), ep("c", 1, 3)])
xbmcplugin.addDirectoryItem = real_add
check("the first episode's link carries the two after it",
      "queue=b%2Cc" in links[0], True)
check("the last episode's link carries no queue", "queue=" in links[2], False)

# -- the context hands it to the service -------------------------------------
from lib import license_proxy
written = {}
kodiutils.write_json = lambda name, value: written.update(value)
license_proxy.set_context("a", "cpn", "", False, queue=["b", "c"])
check("the context carries the queue", written.get("queue"), ["b", "c"])

# -- the service follows it --------------------------------------------------
service.AUTOPLAY_COUNTDOWN_S = 1


class Countdown(object):
    cancel = False

    def create(self, *a): pass
    def update(self, *a): pass
    def close(self): pass
    def iscanceled(self): return Countdown.cancel


xbmcgui.DialogProgress = Countdown
settings = {"autoplay_next": True}
kodiutils.get_setting_bool = lambda key, default=False: settings.get(key, default)
monitor = xbmc.Monitor()


def run(context):
    xbmc.Player.played[:] = []
    service.autoplay(context, monitor)
    return [p for p, _li in xbmc.Player.played]


played = run({"video_id": "a", "queue": ["b", "c"], "is_live": False})
check("an episode that ended is followed by the next one",
      len(played) == 1 and "video_id=b" in played[0] and "queue=c" in played[0],
      True)
check("nothing follows live", run({"video_id": "a", "queue": ["b"], "is_live": True}), [])
check("nothing follows an empty queue", run({"video_id": "a", "queue": []}), [])
settings["autoplay_next"] = False
check("nothing follows with the setting off", run({"video_id": "a", "queue": ["b"]}), [])
settings["autoplay_next"] = True
Countdown.cancel = True
check("Cancel on the countdown stops it", run({"video_id": "a", "queue": ["b"]}), [])
Countdown.cancel = False

# -- Up Next, when it is installed --------------------------------------------
# service.upnext shows its own pop-up and plays play_url itself; it is handed
# the next episode the way plugin.video.starz hands it one.
remembered = {}
kodiutils.write_json = lambda name, value: remembered.update({name: value})
kodiutils.read_json = lambda name, default=None: remembered.get(name, default)
season = [ep("a", 1, 1), ep("b", 1, 2), ep("c", 1, 3)]
default._remember_episodes(season, "The Show", default._episode_queues(season))
check("a season listing remembers its episodes for Up Next",
      sorted(remembered.get("episodes.json") or {}), ["a", "b", "c"])
from lib import playback
data = playback.upnext_data("a", ["b", "c"])
check("Up Next is told the current and the next episode",
      (data["current_episode"]["title"], data["next_episode"]["title"],
       data["next_episode"]["showtitle"], data["next_episode"]["episode"]),
      ("a", "b", "The Show", 2))
check("and a play_url that plays the next and carries the rest",
      "video_id=b" in data["play_url"] and "queue=c" in data["play_url"], True)
check("episode ids are numbers, as Up Next requires",
      isinstance(data["next_episode"]["episodeid"], int), True)
check("nothing for an episode the listing did not remember",
      playback.upnext_data("zz", ["b"]), None)

sent = []
xbmc.executeJSONRPC = lambda body: sent.append(body)
service.signal_upnext({"upnext": data})
import json as _json
call = _json.loads(sent[0]) if sent else {}
check("the signal is a NotifyAll from plugin.video.youtubetv.SIGNAL",
      ((call.get("params") or {}).get("sender"), (call.get("params") or {}).get("message")),
      ("plugin.video.youtubetv.SIGNAL", "upnext_data"))
service.upnext_installed = lambda: True
check("with Up Next installed the add-on's own countdown stands down",
      run({"video_id": "a", "queue": ["b"], "upnext": data}), [])
check("but still counts down when Up Next was given nothing",
      len(run({"video_id": "a", "queue": ["b"], "upnext": None})), 1)
service.upnext_installed = lambda: False

# -- Skip Buttons (script.module.skipbuttons) ---------------------------------
# Its Next episode button and countdown, at a credits time the service gives
# it: YouTube TV marks no credits, so CREDITS_LEAD_S before the end.
class FakeSkip(object):
    def __init__(self, player, play_next=None, labels=None, autoplay=None):
        self.play_next, self.armed = play_next, None

    def reset(self, marks=None, has_next=False, credits=True):
        self.armed = (marks, has_next, credits) if marks else None

    def tick(self, pos, now):
        pass


service.SkipController = FakeSkip
watcher = service.EndWatcher()
episode = {"video_id": "a", "queue": ["b", "c"], "duration": 1300, "is_live": False}
check("an episode with a queue arms Skip Buttons",
      service.arm_skip_buttons(watcher, episode), True)
check("with Next episode at the credits lead before the end",
      watcher.skip.armed, ({"credits": 1300 - service.CREDITS_LEAD_S}, True, True))
xbmc.Player.played[:] = []
watcher.skip.play_next()
check("and its countdown plays the next episode with the rest queued",
      [p for p, _li in xbmc.Player.played][:1] and
      ("video_id=b" in xbmc.Player.played[0][0] and "queue=c" in xbmc.Player.played[0][0]),
      True)
service.upnext_installed = lambda: True
service.arm_skip_buttons(watcher, dict(episode, upnext={"x": 1}))
check("with Up Next given the episode, the button is left to Up Next",
      watcher.skip.armed[2], False)
service.upnext_installed = lambda: False
check("live does not arm it",
      service.arm_skip_buttons(watcher, dict(episode, is_live=True)), False)
check("nor an episode with nothing after it",
      service.arm_skip_buttons(watcher, dict(episode, queue=[])), False)
service.SkipController = None
check("without Skip Buttons installed, the countdown box is the fallback",
      service.arm_skip_buttons(service.EndWatcher(), episode), False)

# -- Stop is not the end -----------------------------------------------------
watcher = service.EndWatcher()
watcher.onPlayBackEnded()
check("Kodi's 'ended' arms autoplay", watcher.ended, True)
watcher.onPlayBackStopped()
check("Stop disarms it", watcher.ended, False)

print("failures:", fails)
sys.exit(1 if fails else 0)
