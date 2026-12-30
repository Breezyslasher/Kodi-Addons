"""A live playback no longer keeps every segment it has fetched.

Every segment was kept for the whole playback: about 4.5 MB per five
seconds of 1080p, over 3 GB an hour of live TV. Now a live session keeps
the last KEEP_BEHIND segments behind the one ISA was last given, of every
track, and lets the rest go:

- what is let go is no longer claimed as held, so the server sends it again;
- asked for again (a long rewind), it is fetched from its own start time;
- an on-demand title lets go the same way (2026.12.31): a film used to keep
  all of itself.
"""
import os, sys
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs"); sys.argv = ["x", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils, sabr, sabr_bridge, sabr_session
kodiutils.log = lambda m, *a, **k: None
kodiutils.log_error = kodiutils.log
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


AUDIO = {"itag": 149, "mimeType": 'audio/mp4; codecs="mp4a.40.2"',
         "bitrate": 128000, "lastModified": "1", "xtags": ""}
VIDEO = {"itag": 146, "mimeType": 'video/mp4; codecs="avc1.640028"',
         "bitrate": 4000000, "width": 1920, "height": 1080,
         "lastModified": "1", "xtags": ""}


def ump(part, payload):
    def v(n):
        return bytes([n]) if n < 0x80 else bytes([0x80 | (n & 0x3F), n >> 6])
    return v(part) + v(len(payload)) + payload


def header(hid, itag, seq):
    return (sabr._v(1, hid) + sabr._v(3, itag) + sabr._v(9, seq)
            + sabr._v(11, seq * 5000))


def claimed(body):
    """Sequences the request says it holds, per itag."""
    held = {}
    for number, _w, value in sabr.fields(body):
        if number != 3:
            continue
        rng = dict((n, v) for n, _w2, v in sabr.fields(value))
        fmt = dict((n, v) for n, _w2, v in sabr.fields(rng[1]))
        held.setdefault(fmt.get(1), set()).update(
            range(rng.get(4, 0), rng.get(5, 0) + 1))
    return held


edge = [0]          # the newest segment the live stream has made
asked_from = []


def post(url, body):
    """A live endpoint: from the segment after the one the player time falls
    in (the live edge when it asks for that), skipping what is claimed, up
    to three of each track, nothing past what has been made."""
    state = next(v for n, _w, v in sabr.fields(body) if n == 1)
    position = dict((n, v) for n, _w, v in sabr.fields(state)).get(
        28, sabr.LIVE_EDGE)
    asked_from.append(position)
    holds = claimed(body)
    start = (position // 5000 + 1 if position < sabr.LIVE_EDGE else edge[0])
    out = b""
    hid = 0
    for itag in (149, 146):
        seq, sent = start, 0
        while seq <= edge[0] and sent < 3:
            if seq not in holds.get(itag, ()):
                hid += 1
                data = ("%d:%d" % (itag, seq)).encode()
                out += ump(20, header(hid, itag, seq))
                out += ump(21, bytes([hid]) + data)
                out += ump(22, bytes([hid]))
                sent += 1
            seq += 1
    return out + ump(35, sabr._b(7, b"c"))


def session(live):
    made = sabr_session.Session(
        "https://example/videoplayback", "", [sabr_bridge._entry(AUDIO)],
        [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0", post,
        live=live)
    made.KEEP_BEHIND, made.LET_GO_EVERY = 10, 2
    return made


# -- live: an hour's worth, played the way ISA plays it ----------------------
live = session(True)
edge[0] = 1000
for seq in range(1000, 1100):
    edge[0] = seq
    live.segment(146, seq)
    live.segment(149, seq)
held = live.segments
check("a long live playback keeps only the last few segments of each track",
      (min(held[146]) >= 1099 - 10 - 2, min(held[149]) >= 1099 - 10 - 2,
       len(held[146]) <= 10 + 2 + 4), (True, True, True))
check("and still has the segment being played",
      1099 in held[146] and 1099 in held[149], True)
check("the start times are kept, for asking again",
      1000 in live.held[146] and 1050 in live.held[146], True)

body = sabr.build_request(
    live.config, audio=live.audio, video=live.video, player_time_ms=0,
    buffered=live._buffered(), context=b"")
claims = claimed(body)
check("what was let go is not claimed as held",
      (min(claims[146]), min(claims[149])) >= (live._floor, live._floor),
      True)

# -- a rewind to the start, long after it was let go ---------------------
asked_from[:] = []
got = live.segment(146, 1020)
check("a rewind past what is kept fetches the segment again",
      got, b"146:1020")
check("asking from its own start time, not the live edge",
      asked_from[:1], [live._start_of(1020)])
check("and the playback goes on from there",
      (live.segment(146, 1021), live.segment(149, 1021)),
      (b"146:1021", b"149:1021"))

# -- on demand: let go as well, and a rewind fetches again --------------------
# A film kept every segment it played -- a 2h10 film at 1080p, gigabytes --
# and its session was never forgotten either (sabr_bridge.lookup evicts it
# now). It lets go the same way, and asks again from a segment's own time.
film = session(False)
edge[0] = 2000
film.position = 1000 * 5000 - 2500
for seq in range(1000, 1060):
    film.segment(146, seq)
    film.segment(149, seq)
check("an on-demand title lets go of what is behind it too",
      (min(film.segments[146]) > 1000, film._floor is not None), (True, True))
asked_from[:] = []
check("and a rewind to its start fetches it again, from its own time",
      (film.segment(146, 1002), asked_from[:1]),
      (b"146:1002", [film._start_of(1002)]))

print("failures:", fails)
sys.exit(1 if fails else 0)
