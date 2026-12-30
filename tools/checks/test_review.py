"""Bugs a review of the service, the bridge and the routes found (2026-12-30).

- seeking while paused was reported as watched (stats.Reporter.observe);
- a live channel kept the last title's position reporter, fed by the
  channel's clock (service.Watchtime.adopt);
- the same title picked again kept the last session's heartbeat -- its cpn,
  sequence and server data (service.Heartbeat.adopt);
- saving any setting restarted the proxy, mid-play, once it had fallen back
  to another port (LicenseProxy.requested);
- action=browse_section drew the add-on's front page after its own listing;
- a revoked sign-in was kept, hiding "Sign in" while every call failed
  (oauth.access_token).
"""
import os, sys, time
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils, license_proxy, oauth, stats
kodiutils.log = kodiutils.log_error = lambda message, *a, **k: None
import service
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


# -- a seek while paused is a seek --------------------------------------------
reporter = stats.Reporter({}, "v", "cpn", duration=7200)
for position, playing in ((600, True), (601, True), (601, False),
                          (3000, False), (3001, True)):
    reporter.observe(position, playing)
check("a seek made while paused closes the span watched before it",
      (reporter._spans, reporter._span_start), ([(600.0, 601.0)], 3000.0))


# -- a live channel closes the last title's reports -----------------------------
class FakeReporter(object):
    usable = True

    def __init__(self, **kw):
        self.flushed = []
        self.video_id = kw.get("video_id")

    def flush(self, state="playing", final=False):
        self.flushed.append((state, final))


made = []
service.stats.Reporter = lambda **kw: made.append(FakeReporter(**kw)) or made[-1]
watch = service.Watchtime()
watch.adopt({"video_id": "film", "cpn": "c1", "is_live": False}, object())
film_reporter = watch.reporter
watch.adopt({"video_id": "channel", "cpn": "c2", "is_live": True}, object())
check("a live channel after a film: the film's reports are closed",
      (film_reporter.flushed, watch.reporter), ([("paused", True)], None))
watch.adopt({"video_id": "film", "cpn": "c3", "is_live": False}, object())
watch.adopt({"video_id": "film", "cpn": "c4", "is_live": False}, object())
check("the same film picked again is a new report stream",
      (len(made), made[1].flushed), (3, [("paused", True)]))
stats.Reporter = service.stats.Reporter = stats.Reporter

# -- the same title picked again is a new heartbeat session --------------------
beat = service.Heartbeat()
beat.adopt({"video_id": "v", "cpn": "c1",
            "heartbeat": {"heartbeatToken": "t1"}})
beat.sequence, beat.server_data = 7, "old"
beat.adopt({"video_id": "v", "cpn": "c1",
            "heartbeat": {"heartbeatToken": "t1"}})
check("the same session again: carried on", beat.sequence, 7)
beat.adopt({"video_id": "v", "cpn": "c2",
            "heartbeat": {"heartbeatToken": "t2"}})
check("the same title with a new cpn: a session of its own",
      (beat.cpn, beat.sequence, beat.token, beat.server_data),
      ("c2", 0, "t2", None))

# -- the proxy remembers the port it was asked for ------------------------------
proxy = license_proxy.LicenseProxy(port=57814)
proxy.port = 41234           # what start() binds when 57814 is taken
check("a proxy on a fallback port still names the port it was asked for",
      proxy.requested, 57814)

# -- browse_section draws its own listing only -----------------------------------
import default
drawn = []
default.route_browse_section = lambda *a: drawn.append("section")
default.route_root = lambda: drawn.append("root")
sys.argv[2] = "?action=browse_section&browse_id=b&name=n"
default.params = None
try:
    default.main()
except SystemExit:
    pass
check("action=browse_section draws the section, not the front page too",
      drawn, ["section"])

# -- a revoked sign-in is let go ----------------------------------------------
stored = {"access_token": "old", "refresh_token": "r", "expires_at": 0}
oauth.load = lambda: dict(stored)
oauth.credentials = lambda: ("id", "secret")
forgotten = []
oauth.forget = lambda: forgotten.append(True)


def refused(why):
    def refresh(*a):
        raise oauth.OAuthError("refresh refused: %s" % why)
    return refresh


oauth.refresh = refused("invalid_grant")
check("a revoked refresh token signs out instead of failing forever",
      (oauth.access_token(), forgotten), ("", [True]))
forgotten[:] = []
oauth.refresh = refused("could not reach Google")
check("a refresh that could not reach Google keeps the sign-in",
      (oauth.access_token(), forgotten), ("old", []))

print("failures:", fails)
sys.exit(1 if fails else 0)
