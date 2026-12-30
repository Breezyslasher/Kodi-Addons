"""A live channel that froze ten seconds in, though its segment had arrived.

2026-12-07, WTAE 4 on 2026.12.7.79: segment 1328430 of both tracks landed at
23:33:47.035. The video fragment's diagnostic line ("aux: ...") never came,
both of ISA's requests for 1328430 timed out at 20 s, and the retry a second
later was answered at once -- from the cache, where the segment had been
waiting the whole time. Two faults, both covered here:

- mp4.aux_report found "trun" by searching the bytes of the *whole*
  fragment. Four bytes spelling it in the media became a "box" with a random
  sample count, and the report looped that many times -- inside the
  session's lock, so every request behind it waited.
- A request that queued behind another thread's exchange did not look at the
  cache again once it got the lock: it went straight into an exchange of its
  own, at the live edge a wait of seconds, for a segment already there.
"""
import os, struct, sys, threading, time
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs"); sys.argv = ["x", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils, mp4, sabr_session
kodiutils.log = lambda message, *a, **k: None

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    if not ok:
        fails += 1
    print("  %-60s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


def box(kind, body):
    return struct.pack(">I", len(body) + 8) + kind + body


# -- aux_report and a "trun" in the media ------------------------------------
SAMPLES = [100, 120, 140]
trun = box(b"trun", b"\x00\x00\x02\x01" + struct.pack(">I", len(SAMPLES))
           + struct.pack(">I", 0) + b"".join(struct.pack(">I", s) for s in SAMPLES))
saiz = box(b"saiz", b"\x00\x00\x00\x00" + bytes([8]) + struct.pack(">I", len(SAMPLES)))
saio = box(b"saio", b"\x00\x00\x00\x00" + struct.pack(">I", 1) + struct.pack(">I", 0))
moof = box(b"moof", box(b"mfhd", b"\x00" * 8) + box(b"traf", trun + saiz + saio))
# Media that happens to spell a trun box claiming four billion samples, with
# the per-sample size flag set -- the shape that ran the loop for ever.
decoy = struct.pack(">I", 0x40) + b"trun" + b"\x00\x00\x02\x00" + b"\xff\xff\xff\xff"
mdat = box(b"mdat", b"\x01" * 64 + decoy + b"\x02" * 64)
fragment = moof + mdat

result, done = [], threading.Event()


def report():
    result.append(mp4.aux_report(fragment))
    done.set()


threading.Thread(target=report, daemon=True).start()
check("aux_report returns with a 'trun' in the media", done.wait(5), True)
check("and counts only the moof's samples",
      bool(result) and "trun samples=3 " in result[0], True)

# -- a request queued behind an exchange that brings its segment ------------
session = sabr_session.Session("https://example/videoplayback", "", [(149, 0, "")],
                               [(385, 0, "")], "TVHTML5_UNPLUGGED", 7, "1.0",
                               lambda url, body: b"", live=True)
exchanges = []


def slow_exchange():
    """The live edge: a few seconds, then segment 7 of both tracks."""
    exchanges.append(time.time())
    time.sleep(0.6)
    session.segments.setdefault(385, {})[7] = b"video"
    session.segments.setdefault(149, {})[7] = b"audio"
    return [(385, 7), (149, 7)]


session._fetch = slow_exchange
answers = {}


def ask(itag):
    answers[itag] = session._segment(itag, 7)


first = threading.Thread(target=ask, args=(385,))
first.start()
time.sleep(0.1)                     # the second request queues on the lock
second = threading.Thread(target=ask, args=(149,))
second.start()
first.join(5)
second.join(5)
check("both requests are answered", answers, {385: b"video", 149: b"audio"})
check("by the one exchange that brought them", len(exchanges), 1)

print("failures:", fails)
sys.exit(1 if fails else 0)
