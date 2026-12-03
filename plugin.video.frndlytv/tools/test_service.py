#!/usr/bin/env python3
"""The background service's state machine, offline (Kodi and the API stubbed).

Usage:
    python3 test_service.py

The service decides, from a file on disk and whatever Kodi says is playing,
which stream slot it is holding. Both of the things that can go wrong there
cost the viewer their subscription rather than just a listing:

  * adopting a slot that is not the video playing -- progress reported for
    the wrong title, and an unrelated file followed by a Friendly TV episode;
  * losing track of a slot that is still held -- "you are watching on too
    many devices" with no device watching.

Neither shows up in a smoke test against the live service, because both need
a *sequence* of plays. So they are driven here directly, with no network and
no Kodi. Exits non-zero on the first failure.
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
ADDON_ID = "plugin.video.frndlytv"


def _stub_kodi():
    """Enough of Kodi and requests for lib/ and service.py to import."""
    req = types.ModuleType("requests")

    class RequestException(Exception):
        pass

    req.RequestException = RequestException
    req.Session = object
    req.get = req.post = lambda *a, **k: None
    req.exceptions = types.SimpleNamespace(RequestException=RequestException)
    sys.modules["requests"] = req

    for name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcplugin", "xbmcvfs"):
        sys.modules[name] = types.ModuleType(name)

    xbmc = sys.modules["xbmc"]
    xbmc.log = lambda *a, **k: None
    xbmc.LOGINFO = xbmc.LOGERROR = xbmc.LOGWARNING = 1
    xbmc.getInfoLabel = lambda s: ""
    xbmc.getCondVisibility = lambda s: False
    xbmc.translatePath = lambda s: "/tmp"
    xbmc.executebuiltin = lambda s: BUILTINS.append(s)
    xbmc.sleep = lambda ms: None

    class Monitor(object):
        def __init__(self):
            pass

        def abortRequested(self):
            return False

        def waitForAbort(self, secs=0):
            return False

    class PlayerBase(object):
        def __init__(self):
            pass

    xbmc.Monitor = Monitor
    xbmc.Player = PlayerBase
    xbmc.PlayList = lambda i: types.SimpleNamespace(size=lambda: 0)
    xbmc.PLAYLIST_VIDEO = 1

    class Addon(object):
        def getAddonInfo(self, key):
            return {"id": ADDON_ID, "version": "0", "path": ADDON,
                    "profile": "/tmp", "fanart": ""}.get(key, "")

        def getSetting(self, key):
            return SETTINGS.get(key, "")

        def getSettingBool(self, key):
            return bool(SETTINGS.get(key, True))

        def getLocalizedString(self, i):
            return ""

        def setSetting(self, key, value):
            SETTINGS[key] = value

    sys.modules["xbmcaddon"].Addon = lambda *a: Addon()
    sys.modules["xbmcvfs"].translatePath = lambda s: "/tmp"
    gui = sys.modules["xbmcgui"]
    gui.ListItem = lambda *a, **k: None
    gui.Dialog = lambda: None
    gui.NOTIFICATION_INFO = gui.NOTIFICATION_WARNING = 0
    gui.NOTIFICATION_ERROR = 0
    gui.INPUT_ALPHANUM = gui.ALPHNUM_HIDE_INPUT = 0
    gui.DialogProgressBG = lambda *a, **k: None


BUILTINS = []
SETTINGS = {"autoplay_next": True}
FILES = {}


def _stub_storage(service):
    """kodiutils' little JSON store, in memory."""
    service.kodiutils.read_json = lambda name, default=None: FILES.get(
        name, default if default is not None else {})
    service.kodiutils.write_json = lambda name, body: FILES.__setitem__(
        name, body)
    service.kodiutils.delete_file = lambda name: FILES.pop(name, None)
    service.kodiutils.log = lambda *a, **k: LOG.append(a[0] if a else "")
    service.kodiutils.log_error = lambda *a, **k: LOG.append(a[0] if a else "")


LOG = []


class FakeApi(object):
    """Records what the service asked the service to do."""

    polled = []
    ended = []
    next_for = {}

    def poll_session(self, key):
        FakeApi.polled.append(key)
        return "continue streaming."

    def end_session(self, key):
        FakeApi.ended.append(key)
        return ""

    def next_videos(self, path, count=5):
        return FakeApi.next_for.get(path, [])

    def image(self, ref, **kw):
        return ref or ""

    @staticmethod
    def reset():
        FakeApi.polled, FakeApi.ended = [], []
        FakeApi.next_for = {}


class FakePlayer(object):
    def __init__(self, playing=None, ended=False, at=10.0, total=100.0):
        self.playing = playing          # the path Kodi has open, or None
        self.ended = ended
        self.at = at                    # seconds, as Kodi reports them
        self.total = total

    def isPlayingVideo(self):
        return self.playing is not None

    def getPlayingFile(self):
        if self.playing is None:
            raise RuntimeError("nothing is playing")
        return self.playing

    def getTime(self):
        return self.at

    def getTotalTime(self):
        return self.total


def context(key, path, written_at, poll_ms=180000, is_live=False):
    return {"path": path, "poll_key": key, "written_at": written_at,
            "poll_interval_ms": poll_ms, "is_live": is_live,
            "from_start": False,
            "analytics": {"meta_id": "", "custom_data": "",
                          "content_type": "vod", "stream_url": "",
                          "total_ms": 100000}}


FAILED = []


def check(ok, what, detail=""):
    print("%-4s %s%s" % ("ok" if ok else "FAIL", what,
                         "" if ok else "  <- " + detail))
    if not ok:
        FAILED.append(what)


def main():
    _stub_kodi()
    sys.path.insert(0, ADDON)
    import service as svc
    _stub_storage(svc)
    svc.api.Api = lambda *a, **k: FakeApi()
    svc.progress.enabled = lambda: False
    import time
    now = time.time()

    plugin_url = "plugin://%s/?action=play&path=video%%2Fplay%%2Fa" % ADDON_ID

    # 1. A context left behind by a play that never started must not be
    #    adopted by the next video of any kind.
    FILES.clear(); FakeApi.reset(); BUILTINS[:] = []
    FILES["playing.json"] = context("KEY-OLD", "video/play/old", now - 3600)
    # The service would have something to autoplay if it did adopt this, so
    # the check below fails loudly rather than passing for want of an answer.
    FakeApi.next_for["video/play/old"] = [{
        "display": {"title": "The Old Show"},
        "target": {"pageType": "player", "path": "video/play/next",
                   "pageAttributes": {"episodeTitle": "Next Up"}}}]
    s = svc.Service()
    local = FakePlayer(playing="/home/viewer/Movies/holiday.mkv", ended=True)
    s._tick(local)
    check(s._playing_key == "", "a stale context is not adopted by a local file",
          "adopted %r" % s._playing_key)
    s._tick(local)
    check(FakeApi.polled == [], "and nothing is polled for it",
          "polled %r" % FakeApi.polled)
    # it ends; nothing of ours was playing, so nothing should autoplay
    local.playing = None
    s._tick(local)
    check(not any("PlayMedia" in b for b in BUILTINS),
          "and no Friendly TV episode autoplays after it",
          "builtins %r" % BUILTINS)

    # 2. The ordinary case still works end to end.
    FILES.clear(); FakeApi.reset(); BUILTINS[:] = []
    FILES["playing.json"] = context("KEY-A", "video/play/a", now)
    s = svc.Service()
    p = FakePlayer(playing=plugin_url)
    s._tick(p)
    check(s._playing_key == "KEY-A", "a fresh context is adopted",
          "got %r" % s._playing_key)
    s._next_poll = 0.0
    s._tick(p)
    check(FakeApi.polled == ["KEY-A"], "the slot is kept alive",
          "polled %r" % FakeApi.polled)
    p.playing, p.ended = None, True
    s._tick(p)
    check(FakeApi.ended == ["KEY-A"], "and given back when playback stops",
          "ended %r" % FakeApi.ended)
    check("playing.json" not in FILES, "the context file is cleared")

    # 3. Zapping A -> B without a stop between them must not leak B.
    FILES.clear(); FakeApi.reset(); BUILTINS[:] = []
    FILES["playing.json"] = context("KEY-A", "video/play/a", now)
    s = svc.Service()
    p = FakePlayer(playing=plugin_url)
    s._tick(p)
    # B starts while the player never stopped: resolve() overwrites the file.
    FILES["playing.json"] = context("KEY-B", "video/play/b", time.time())
    s._tick(p)
    check(FakeApi.ended == ["KEY-A"], "zapping gives the first slot back",
          "ended %r" % FakeApi.ended)
    check(s._playing_key == "KEY-B", "and follows the second",
          "holding %r" % s._playing_key)
    check((FILES.get("playing.json") or {}).get("poll_key") == "KEY-B",
          "without deleting the second play's own context")
    p.playing, p.ended = None, False
    s._tick(p)
    check(FakeApi.ended == ["KEY-A", "KEY-B"],
          "so the second slot is given back too",
          "ended %r" % FakeApi.ended)

    # 4. A slot taken by a play that died is recovered, not left held.
    FILES.clear(); FakeApi.reset()
    FILES["playing.json"] = context("KEY-DEAD", "video/play/dead", now - 3600)
    s = svc.Service()
    s._tick(FakePlayer(playing=None))
    check(FakeApi.ended == ["KEY-DEAD"],
          "a slot left by a failed play is released", "ended %r" % FakeApi.ended)
    check("playing.json" not in FILES, "and its context cleared")

    # 5. A context that is merely new is not reaped out from under a play
    #    that is still starting up.
    FILES.clear(); FakeApi.reset()
    FILES["playing.json"] = context("KEY-NEW", "video/play/new", time.time())
    s = svc.Service()
    s._tick(FakePlayer(playing=None))
    check(FakeApi.ended == [], "a context written just now is left alone",
          "ended %r" % FakeApi.ended)
    check("playing.json" in FILES, "and kept")

    # 6. A stream that died partway through is not an episode finishing.
    #    Kodi reports both as onPlayBackEnded, so position is what tells them
    #    apart.
    EPISODE = 27 * 60.0
    for at, label, expect in ((EPISODE - 4, "reached its end", True),
                              (EPISODE / 4, "died a quarter in", False)):
        FILES.clear(); FakeApi.reset(); BUILTINS[:] = []
        FILES["playing.json"] = context("KEY-E", "video/play/e", time.time())
        FakeApi.next_for["video/play/e"] = [{
            "display": {"title": "A Show"},
            "target": {"pageType": "player", "path": "video/play/e2",
                       "pageAttributes": {"episodeTitle": "Two"}}}]
        s = svc.Service()
        p = FakePlayer(playing=plugin_url, at=at, total=EPISODE)
        s._tick(p)                      # adopt
        s._tick(p)                      # note the position
        p.playing, p.ended = None, True
        s._tick(p)                      # ends
        played = any("PlayMedia" in b for b in BUILTINS)
        check(played is expect,
              "a play that %s %s autoplay"
              % (label, "gets" if expect else "does not get"),
              "builtins %r" % BUILTINS)

    # 7. Kodi's own playlist decides what follows, not this addon.
    FILES.clear(); FakeApi.reset(); BUILTINS[:] = []
    FILES["playing.json"] = context("KEY-P", "video/play/p", time.time())
    FakeApi.next_for["video/play/p"] = [{
        "display": {"title": "A Show"},
        "target": {"pageType": "player", "path": "video/play/p2",
                   "pageAttributes": {"episodeTitle": "Two"}}}]
    svc.xbmc.PlayList = lambda i: types.SimpleNamespace(size=lambda: 3)
    s = svc.Service()
    p = FakePlayer(playing=plugin_url, at=EPISODE - 2, total=EPISODE)
    s._tick(p); s._tick(p)
    p.playing, p.ended = None, True
    s._tick(p)
    check(not any("PlayMedia" in b for b in BUILTINS),
          "a queued Kodi playlist suppresses autoplay",
          "builtins %r" % BUILTINS)
    svc.xbmc.PlayList = lambda i: types.SimpleNamespace(size=lambda: 0)

    print()
    if FAILED:
        print("%d FAILED: %s" % (len(FAILED), "; ".join(FAILED)))
        return 1
    print("all service state checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
