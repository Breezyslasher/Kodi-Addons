"""A bought film licensed for SD only plays at its second try, by itself.

On a box, 2026-12-30: Rogue One's licence granted DRM_TRACK_TYPE_SD and
_AUDIO only, where John Wick 3 and every subscription title grant HD too.
The first play asked for 1080p -- nothing says otherwise before the licence
-- so ISA had no key for the video it was given ("Failed to initialize a DRM
session for the stream", "Codec id 27 require extradata") and the play ended
three seconds in. The second play, capped at 480p by the recorded licence,
played. The licence now marks the title, and the service plays it again.

- the licence marks a first play of an on-demand title asked above SD and
  granted SD only -- and nothing else (live, HD granted, the licence already
  known, the quality setting at SD);
- the mark lasts a minute;
- the service plays it again once, with the selftest flag kept for a test
  play, and never a second time;
- set_context records whether the licence was known and the height asked.
"""
import os, sys, time
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils, license_proxy
kodiutils.log = kodiutils.log_error = lambda message, *a, **k: None
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


SD_ONLY = [{"trackType": "DRM_TRACK_TYPE_SD"},
           {"trackType": "DRM_TRACK_TYPE_AUDIO"}]
WITH_HD = SD_ONLY + [{"trackType": "DRM_TRACK_TYPE_HD"}]


def first_play(**changes):
    ctx = {"video_id": "film", "is_live": False, "first_licence": True,
           "asked_height": 0, "label": "A Film", "selftest": False}
    ctx.update(changes)
    return ctx


def marked(ctx, granted):
    license_proxy.clear_sd_retry()
    license_proxy._note_sd_only(ctx, granted)
    return license_proxy.sd_retry()


got = marked(first_play(), SD_ONLY)
check("a film's first play, SD only granted, more asked: marked",
      (got or {}).get("video_id"), "film")
for name, ctx, granted in (
        ("HD granted", first_play(), WITH_HD),
        ("live", first_play(is_live=True), SD_ONLY),
        ("the licence already known (capped already)",
         first_play(first_licence=False), SD_ONLY),
        ("the quality setting at 480p", first_play(asked_height=480), SD_ONLY),
        ("no track types at all", first_play(), [{"keyId": "x"}])):
    check("not marked when %s" % name, marked(ctx, granted), None)
check("asked for 720p and granted SD: marked",
      bool(marked(first_play(asked_height=720), SD_ONLY)), True)
marked(first_play(), SD_ONLY)
check("the mark lasts a minute",
      (bool(license_proxy.sd_retry(now=time.time() + 30)),
       license_proxy.sd_retry(now=time.time() + 90)), (True, None))

# -- the service plays it again, once ----------------------------------------
import xbmc
played = []


class Player(object):
    def play(self, url, item=None):
        played.append((url, item.getVideoInfoTag().set if item else None))

    def isPlaying(self):
        return False


xbmc.Player = Player
import service
retried = set()
check("the service plays the title again",
      service.play_sd_again(marked(first_play(), SD_ONLY), retried), True)
check("by its own play url, typed as video",
      played[-1], ("plugin://plugin.video.youtubetv/?action=play&video_id=film"
                   "&label=A+Film", {"setMediaType": "video"}))
check("and the mark is cleared", license_proxy.sd_retry(), None)
check("a second failure of the same title is not played a third time",
      (service.play_sd_again(marked(first_play(), SD_ONLY), retried),
       len(played)), (False, 1))
service.play_sd_again(marked(first_play(video_id="test", selftest=True),
                             SD_ONLY), retried)
check("a test play is played again as a test play",
      played[-1][0].endswith("&selftest=1"), True)

# -- set_context records what the mark needs ----------------------------------
written = {}
kodiutils.write_json = lambda name, value: written.update(value)
known = {"film": {"DRM_TRACK_TYPE_SD": "k"}}
license_proxy.key_ids_for = lambda video_id: known.get(video_id) or {}
license_proxy.set_context("new", "cpn", "", False, label="New", asked_height=0)
check("a title with no licence recorded goes out as a first licence",
      (written["first_licence"], written["asked_height"], written["label"]),
      (True, 0, "New"))
license_proxy.set_context("film", "cpn", "", False, asked_height=720)
check("one with its licence recorded does not",
      (written["first_licence"], written["asked_height"]), (False, 720))

print("failures:", fails)
sys.exit(1 if fails else 0)
