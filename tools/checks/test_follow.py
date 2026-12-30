"""The heartbeat and the position reports follow only this add-on's plays.

They used to follow whatever Kodi played, reading the last YouTube TV play's
context file: another add-on's video -- regular YouTube's, say -- was
heartbeated as the last YouTube TV title, YouTube answered that it was not
playing, and Kodi said "Stream stopped" over a video that had nothing to do
with it. service.is_ours tells the two apart by what Kodi is playing.
"""
import os, sys
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils
kodiutils.log = kodiutils.log_error = lambda message, *a, **k: None
import service
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


PORT = 57814
for path, want in (
        ("http://127.0.0.1:57814/sabr/manifest?id=s1&k=x", True),
        ("plugin://plugin.video.youtubetv/?action=play&video_id=v", True),
        ("plugin://plugin.video.youtube/play/?video_id=v", False),
        ("https://rr1---sn-x.googlevideo.com/videoplayback?id=1", False),
        ("http://127.0.0.1:8080/other.m3u8", False),
        ("http://127.0.0.1:5781/sabr/manifest", False),
        ("/home/me/film.mkv", False),
        ("", False)):
    check("%s -> %s" % (path[:48] or "(nothing)", want),
          service.is_ours(path, PORT), want)
check("no proxy port: only the plugin's own urls count",
      (service.is_ours("http://127.0.0.1:57814/sabr/manifest", 0),
       service.is_ours("plugin://plugin.video.youtubetv/?a=b", 0)),
      (False, True))


class Stopped(object):
    def getPlayingFile(self):
        raise RuntimeError("Kodi is not playing any file")


check("a player that stopped in between reads as nothing",
      service.playing_path(Stopped()), "")

print("failures:", fails)
sys.exit(1 if fails else 0)
