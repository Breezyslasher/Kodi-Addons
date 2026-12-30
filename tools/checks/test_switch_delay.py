"""An audio switch that waited nine seconds for segments that did not exist.

2026-12-07, a multiview on 2026.12.7.89: the switch to BBC News was picked
at 12:35:49.1; the old audio's worker was let go at 53.4 and the new audio
first asked for at 58.5. Both waits were a segment request the bridge was
holding at the live edge -- ISA asks about five seconds before YouTube has
made the segment -- and ISA stops a download only between attempts
(inputstream.adaptive 21, AdaptiveStream::worker), so the switch waited for
one hold to stop the audio and another to stop the video for the seek.

license_proxy.segment_answer now holds an ask only briefly and answers
"not yet" (503), keeping the pump going in the background for the retry to
collect, and after a few short answers waits for as long as it takes, so
ISA's six-attempt limit is never spent on this.
"""
import os, sys, threading, time
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs"); sys.argv = ["x", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils, license_proxy, sabr_session
kodiutils.log = lambda message, *a, **k: None

license_proxy.SHORT_WAIT_S = 0.2
license_proxy._ISA_MAJOR[:] = [21]   # the checks below are ISA 21's
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    if not ok:
        fails += 1
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


class Slow(object):
    """A session whose segment arrives after `delay` seconds."""

    def __init__(self, delay, body=b"media", error=None):
        self.delay, self.body, self.error, self.calls = delay, body, error, 0

    def segment(self, itag, number):
        self.calls += 1
        time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.body


# -- a segment at the live edge: told "not yet" quickly, then collected ----
s = Slow(0.5)
answers, took = [], []
for _ in range(6):
    started = time.time()
    status, body, short = license_proxy.segment_answer("k1", s, 385, 7)
    took.append(time.time() - started)
    answers.append(status)
    if body is not None:
        break
check("an ask for a segment not made yet is answered 'not yet' at once",
      (answers[0], took[0] < 0.35), (503, True))
check("and a retry collects it from the same pump", answers[-1], 200)
check("which ran once, not once per ask", s.calls, 1)

# -- the stop a switch waits for is never longer than the short hold --------
s = Slow(3.0)
started = time.time()
status, body, short = license_proxy.segment_answer("k2", s, 1149, 9)
check("a switch waits at most the short hold, not the five second edge",
      (status, body, time.time() - started < 0.35), (503, None, True))

# -- after SHORT_ANSWERS short answers the next ask waits it out -------------
s = Slow(1.2)
seen = []
for _ in range(license_proxy.SHORT_ANSWERS + 1):
    status, body, short = license_proxy.segment_answer("k3", s, 385, 11)
    seen.append(status)
check("four 'not yet', then an ask that waits for the segment",
      seen, [503] * license_proxy.SHORT_ANSWERS + [200])
check("so ISA's six attempts are never spent on the live edge",
      len(seen) <= 5, True)

# -- inputstream.adaptive 22: three attempts, so one short answer -----------
# AdaptiveStream::worker on 22 (Piers, master): maxAttempts = IsLive ? 6 : 3,
# and the bridge's manifest is not marked live. Four short answers stopped
# every live channel on Kodi 22 at the first segment not yet made.
for major, want in ((22, 1), (23, 1), (0, 1), (21, 4)):
    license_proxy._ISA_MAJOR[:] = [major]
    s = Slow(1.2)
    seen = []
    for attempt in range(3 if major != 21 else 6):
        status, body, short = license_proxy.segment_answer(
            "k6-%d" % major, s, 385, 20 + major)
        seen.append(status)
        if body is not None:
            break
    check("ISA %s: %d 'not yet', then a held ask, within its attempts"
          % (major or "unknown", want),
          seen, [503] * want + [200])
license_proxy._ISA_MAJOR[:] = [21]


class FakeAddon(object):
    def __init__(self, addon_id):
        self.addon_id = addon_id

    def getAddonInfo(self, key):
        return {"version": "22.3.24"}[key]


import xbmcaddon
real_addon, xbmcaddon.Addon = xbmcaddon.Addon, FakeAddon
license_proxy._ISA_MAJOR[:] = []
check("the version is read from inputstream.adaptive itself",
      (license_proxy.isa_major(), license_proxy.short_answers()), (22, 1))
xbmcaddon.Addon = real_addon
license_proxy._ISA_MAJOR[:] = [21]

# -- a segment already here is answered straight away ------------------------
s = Slow(0.0)
status, body, short = license_proxy.segment_answer("k4", s, 385, 12)
check("a segment that is here is answered on the first ask",
      (status, body, short), (200, b"media", 0))

# -- the pump's errors still reach the handler -------------------------------
s = Slow(0.0, error=sabr_session.SabrError("behind"))
try:
    license_proxy.segment_answer("k5", s, 385, 13)
    raised = None
except sabr_session.SabrError as exc:
    raised = str(exc)
check("a SabrError from the pump is raised to the handler", raised, "behind")

print("failures:", fails)
sys.exit(1 if fails else 0)
