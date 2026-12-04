"""Runs the local playlist/licence proxy for as long as Kodi runs, and
reports plays of Apple Music songs and music videos back to Apple."""

from urllib.parse import parse_qs, urlparse

import xbmc

from lib import kodiutils, proxy as proxy_mod
from lib.api import Api, media_user_token
from lib.proxy import Proxy

NATURAL_END, SKIPPED, PAUSED = 7, 2, 3


class Reporter(xbmc.Player):
    """Sends a PLAY_START when one of this addon's streams starts and a
    PLAY_END when it finishes, is skipped or is stopped, so the play counts
    towards Apple's Recently Played, recommendations and Replay."""

    def __init__(self):
        super().__init__()
        self.api = Api()
        self.cur = None

    def _enabled(self):
        return media_user_token() and kodiutils.get_setting_bool("report_plays", True)

    def _ours(self):
        try:
            f = self.getPlayingFile()
        except Exception:
            return None
        if not f.startswith(proxy_mod.base()):
            return None
        u = urlparse(f)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/master.m3u8" and q.get("adam"):
            return {"id": q["adam"], "lib": q.get("lib") == "1", "video": False}
        if u.path == "/mv/master.m3u8" and q.get("adam"):
            return {"id": q["adam"], "lib": False, "video": True}
        return None

    def _send(self, start, cur, reason=None):
        try:
            ev = self.api.play_event(start, cur["id"], cur["lib"], cur["video"], cur["duration"],
                                     0, cur["pos"], reason)
            self.api.report_play(ev)
        except Exception as exc:
            kodiutils.log_error("Play activity failed: %s" % exc)

    def end(self, reason=None):
        cur, self.cur = self.cur, None
        if not cur:
            return
        if reason is None:
            reason = NATURAL_END if cur["pos"] >= cur["duration"] - 3 else SKIPPED
        self._send(False, cur, reason)

    def onAVStarted(self):
        if self.cur:
            self.end()
        if not self._enabled():
            return
        item = self._ours()
        if not item:
            return
        try:
            item["duration"] = self.getTotalTime() or 0
        except Exception:
            item["duration"] = 0
        item["pos"] = 0
        self.cur = item
        self._send(True, item)

    def onPlayBackEnded(self):
        self.end(NATURAL_END)

    def onPlayBackStopped(self):
        self.end(None if not self.cur else (NATURAL_END if self.cur["pos"] >= self.cur["duration"] - 3 else PAUSED))

    def tick(self):
        if self.cur:
            try:
                if self.isPlaying():
                    self.cur["pos"] = self.getTime()
                    if not self.cur["duration"]:
                        self.cur["duration"] = self.getTotalTime() or 0
            except Exception:
                pass


if __name__ == "__main__":
    proxy = Proxy()
    try:
        proxy.start()
    except Exception as exc:
        kodiutils.log_error("Failed to start the proxy: %s" % exc)
        proxy = None
    reporter = Reporter()
    monitor = xbmc.Monitor()
    while not monitor.waitForAbort(1):
        reporter.tick()
    if proxy:
        proxy.stop()
        kodiutils.log("Proxy stopped")
