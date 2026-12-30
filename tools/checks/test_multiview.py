"""Multiview audio: one switchable track per channel.

A four-channel mosaic carries eight audio tracks, all under itags 149 and
148, told apart only by xtags (signed-in survey, 2026-12-07). The bridge
gives each track a virtual itag, (track + 1) * 1000 + itag, offers the server
only the track being played, and files the audio that comes back under that
track. Here a fake SABR endpoint answers each request with the audio track
it was offered and a video segment, so this checks:

- the tracks and their names come out of compositeVideoConfig, default first;
- audio lands under the track the request offered, video under its own itag;
- asking for another track's audio switches what is offered, and the
  request after the switch offers that track alone;
- another track's audio is neither claimed as buffered nor counted for
  position;
- priming fetches every track once and goes back to the one playing;
- the manifest describes one labelled audio set per channel, the playing
  one marked main.
"""
import os, re, sys
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs"); sys.argv = ["x", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils, sabr, sabr_bridge, sabr_session
kodiutils.log = lambda m, *a, **k: None
kodiutils.log_error = kodiutils.log
kodiutils.get_setting_bool = lambda key, default=False: default
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r" % (got, want)))


# -- the tracks, out of the player response ---------------------------------
def fmt(itag, track_id, xtags, quality):
    return {"itag": itag, "mimeType": 'audio/mp4; codecs="mp4a.40.%s"' % (2 if itag == 149 else 5),
            "bitrate": 128000 if itag == 149 else 48000, "xtags": xtags,
            "audioQuality": quality, "lastModified": "1",
            "audioTrack": {"id": track_id, "displayName": "Primary" if track_id.startswith(".5") else "Secondary",
                           "audioIsDefault": track_id.startswith(".5")}}


AUDIO = []
for n, tid in enumerate([".5.0", ".6.1", ".5.2", ".6.3", ".5.4", ".6.5"]):
    AUDIO.append(fmt(149, tid, "X%d" % n, "AUDIO_QUALITY_MEDIUM"))
    AUDIO.append(fmt(148, tid, "Y%d" % n, "AUDIO_QUALITY_LOW"))
VIDEO = {"itag": 146, "mimeType": 'video/mp4; codecs="avc1.640028"', "bitrate": 4000000,
         "width": 1920, "height": 1080, "lastModified": "1", "xtags": ""}
RESPONSE = {"playerConfig": {"compositeVideoConfig": {
    "defaultAudioTrackId": ".5.2",
    "sourceConfigs": [{"videoId": "vidA", "audioTracks": [{"id": ".5.0", "isDefaultForSource": True}, {"id": ".6.1", "isDefaultForSource": False}]},
                      {"videoId": "vidB", "audioTracks": [{"id": ".5.2", "isDefaultForSource": True}, {"id": ".6.3", "isDefaultForSource": False}]},
                      {"videoId": "vidC", "audioTracks": [{"id": ".5.4", "isDefaultForSource": True}, {"id": ".6.5", "isDefaultForSource": False}]}]}},
    "streamingData": {"adaptiveFormats": AUDIO + [VIDEO]}}

sabr_bridge._channel_names = lambda ids: {"vidA": "CNN", "vidB": "ESPN"}
tracks = sabr_bridge.audio_tracks(RESPONSE)
check("one Primary track per channel, the default first",
      tracks, [[".5.2", "ESPN", ""], [".5.0", "CNN", ""], [".5.4", "Channel 3", ""]])
check("a title with one audio track has none",
      sabr_bridge.audio_tracks({"playerConfig": {}, "streamingData": {"adaptiveFormats": [
          {"itag": 149, "mimeType": "audio/mp4"}, {"itag": 150, "mimeType": "audio/mp4"}]}}), [])


# Every live channel sampled: Primary (default), Secondary, sometimes Tertiary.
def track(itag, tid, name, default):
    return {"itag": itag, "mimeType": "audio/mp4", "audioTrack":
            {"id": tid, "displayName": name, "audioIsDefault": default}}


LIVE = {"streamingData": {"adaptiveFormats": [
    track(149, ".6", "Secondary", False), track(149, ".5", "Primary", True),
    track(381, ".5", "Primary", True), track(149, ".8", "Tertiary", False)]}}
check("a live channel's audio tracks, YouTube's names, default first",
      sabr_bridge.audio_tracks(LIVE),
      [[".5", "Primary", ""], [".6", "Secondary", ""], [".8", "Tertiary", ""]])
# A film with dubs: the language is in the track id.
FILM = {"streamingData": {"adaptiveFormats": [
    track(149, "es-419.3", "Spanish (Latin America)", False),
    track(149, "pt-BR.3", "Portuguese (BR)", False),
    track(149, "en.4", "English original", True)]}}
check("a film's dubs, with their languages",
      sabr_bridge.audio_tracks(FILM),
      [["en.4", "English original", "en"], ["es-419.3", "Spanish (Latin America)", "es-419"],
       ["pt-BR.3", "Portuguese (BR)", "pt-BR"]])
kodiutils.get_setting_bool = lambda key, default=False: False if key == "audio_tracks" else default
check("the setting turns them off for ordinary titles", sabr_bridge.audio_tracks(LIVE), [])
check("but not for a multiview", len(sabr_bridge.audio_tracks(RESPONSE)), 3)
kodiutils.get_setting_bool = lambda key, default=False: default

# -- a fake endpoint: whatever audio it is offered, it sends ---------------
offers = []
counter = [100]


def ump(part, payload):
    def v(n):
        return bytes([n]) if n < 0x80 else bytes([0x80 | (n & 0x3F), n >> 6])
    return v(part) + v(len(payload)) + payload


def header(hid, itag, seq):
    return (sabr._v(1, hid) + sabr._v(3, itag) + sabr._v(9, seq)
            + sabr._v(11, seq * 5000))


positions = []
# The newest video sequence this fake server has sent in the session.
video_sent = [0]
# Whether this fake keeps a mosaic's floor (below). A single channel's
# server does not: Secondary audio on E! came from four behind its video.
floor_on = [True]
# The newest segment the live stream has made, when a check sets it; the
# fake sends nothing past it. Unset, it makes one per exchange.
made = [None]


def claimed(body):
    """What the request says it holds: format key -> set of sequences."""
    held = {}
    for number, _w, value in sabr.fields(body):
        if number != 3:
            continue
        rng = dict((n, v) for n, _w2, v in sabr.fields(value))
        fmt = dict((n, v) for n, _w2, v in sabr.fields(rng[1]))
        key = ("video" if fmt.get(1) == 146
               else "audio:" + (fmt.get(3) or b"").decode())
        held.setdefault(key, set()).update(range(rng.get(4, 0), rng.get(5, 0) + 1))
    return held


def post(url, body):
    offered = [dict((n, val) for n, _w, val in sabr.fields(value))
               for number, _w, value in sabr.fields(body) if number == 16]
    xtags = [o.get(3, b"").decode() for o in offered]
    offers.append(xtags)
    state = next(value for number, _w, value in sabr.fields(body) if number == 1)
    position = dict((n, v) for n, _w, v in sabr.fields(state)).get(28, sabr.LIVE_EDGE)
    positions.append(position)
    # Like the real endpoint: a player time is read as "playing the segment
    # this falls in", so what comes back starts at the segment *after* it --
    # on a box, asked from the start of 2170 it sent 2171, 2172, 2173 and
    # never 2170 -- and skips what the request claims to hold.
    holds = claimed(body)
    start = (position // 5000 + 1 if position < sabr.LIVE_EDGE
             else counter[0] + 1)
    # And never more than two segments behind the newest video it has sent,
    # whatever the request says -- every switch on a box fits it: wanted
    # 2463 with video sent to 2466, it sent 2464, though the request claimed
    # video only to 2464; asked again from earlier, nothing older.
    # Nothing a request carries moves it: asked without the playback cookie,
    # a box got nothing for the track nine times in nine.
    floor = video_sent[0] - 2 if floor_on[0] else 0
    audio_start = max(start, floor)
    seqs = []
    for key, seq in (("audio:" + xtags[0], audio_start), ("video", start)):
        while seq in holds.get(key, ()):
            seq += 1
        seqs.append(seq)
    if made[0] is not None:
        seqs = [seq if seq <= made[0] else None for seq in seqs]
    counter[0] = max([counter[0]] + [seq for seq in seqs if seq is not None])
    video_sent[0] = max(video_sent[0], seqs[1] or 0)
    out = b""
    for (hid, itag, data), seq in zip(
            ((1, 149, "audio:%s:%s" % (xtags[0], seqs[0])),
             (2, 146, "video:%s" % seqs[1])), seqs):
        if seq is None:
            continue
        data = data.encode()
        out += ump(20, header(hid, itag, seq))
        out += ump(21, bytes([hid]) + data)
        out += ump(22, bytes([hid]))
    return out + ump(35, sabr._b(7, b"vs:%d;" % video_sent[0]))


track_entries = []
for tid, _label, _lang in tracks:
    track_entries.append([sabr_bridge._entry(f) for f in sorted(
        (f for f in AUDIO if f["audioTrack"]["id"] == tid),
        key=sabr_bridge._preference, reverse=True)])
session = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                               [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                               post, live=True)
session.set_tracks(track_entries, 0, {n: label for n, (_id, label, _l) in enumerate(tracks)})
session.composite = True

check("track 0 asked for its own audio",
      session.segment(1149, 101), b"audio:X2:101")
check("the first request offered track 0 alone (149, then 148)", offers[0], ["X2", "Y2"])
check("video is held under its own itag", session.segments.get(146, {}).get(101), b"video:101")
check("asking for track 1 switches, and gets track 1",
      session.segment(2149, 102), b"audio:X0:102")
check("the request after the switch offered track 1 alone", offers[-1], ["X0", "Y0"])
check("track 0's old audio is still there for its own requests",
      session.segment(1149, 101), b"audio:X2:101")
check("track 0 is no longer claimed as buffered",
      (session._active(1149), session._active(2149), session._active(146)),
      (False, True, True))

# -- the box's case: a switch to the segment ISA is playing ----------------
# FOX plays; ISA reads video three segments past the audio; the switch to a
# new track resumes on the segment being played, which is more than two
# behind the newest video sent, so a mosaic's server will not send it for
# the new track. The session knows that without asking: what ISA was given
# for that segment stands in, straight away.
import time as _time
session.select_track(0)
playing = counter[0] + 1
for n in range(playing, playing + 3):
    session.segment(1149, n)           # FOX's audio, as ISA plays it
    session.segment(146, n)
for n in range(playing + 3, playing + 6):
    session.segment(146, n)            # ISA's video thread runs ahead
behind = playing + 2                   # where ISA resumes the new track
asked = len(positions)
started = _time.time()
try:
    got = session.segment(3149, behind)
except sabr_session.SabrError as exc:
    got = "error: %s" % exc
check("a mosaic switch below the server's floor is what was playing, at once",
      (got, round(_time.time() - started) < 1),
      (("audio:X2:%d" % behind).encode(), True))
check("without asking the server for what it will not send",
      len(positions), asked)
started = _time.time()
check("and the new track is heard from the next segment, from the server",
      (session.segment(3149, behind + 1), round(_time.time() - started) < 2),
      (("audio:X4:%d" % (behind + 1)).encode(), True))
check("asked from inside the segment before it",
      behind * 5000 <= positions[-1] < (behind + 1) * 5000, True)

# -- a single channel's second audio is always asked for ---------------------
# E! on a box: Secondary audio came from 1220724, four behind its video.
# Standing in there would play Primary where the server would have sent
# Secondary, so outside a mosaic the floor is not assumed.
session.composite, floor_on[0] = False, False
for n in range(behind + 2, behind + 5):
    session.segment(146, n)
asked = len(positions)
check("(the segment asked for is more than two behind the video)",
      behind + 1 < max(session.segments[146]) - 2, True)
got = session.segment(2149, behind + 1)
check("outside a mosaic a switch below the video is asked for, and comes",
      (got, len(positions) > asked), (("audio:X0:%d" % (behind + 1)).encode(), True))
session.composite, floor_on[0] = True, True

# -- a server whose floor no request moves: the stand-in ---------------------
# FOX News on a box: its audio held 2255 and 2256 from the start, ISA came
# back to it wanting 2258, the server sent 2259 and 2260, and the claim
# "2255..2260" then told it 2258 was already here.
base = counter[0] + 1
for n in range(base, base + 2):
    session.segment(3149, n)           # MS NOW plays
    session.segment(146, n)
for n in range(base + 2, base + 5):
    session.segment(146, n)
wanted = base + 1
started = _time.time()
try:
    got = session.segment(2149, wanted)
except sabr_session.SabrError as exc:
    got = "error: %s" % exc
check("switching back to a track with a gap is served from the one just playing",
      (got, round(_time.time() - started) < 2), (("audio:X4:%d" % wanted).encode(), True))
started = _time.time()
nxt = session.segment(2149, wanted + 1)
check("and the next segment is served at once, from the server or a stand-in",
      (nxt in (("audio:X0:%d" % (wanted + 1)).encode(),
               ("audio:X4:%d" % (wanted + 1)).encode()),
       round(_time.time() - started) < 2), (True, True))

# -- an abandoned ask does not switch the audio back -------------------------
# The bridge now answers ISA "not yet" and keeps pumping in the background,
# so the ask ISA made for the old track before a switch is still running
# after it. It must give up, not select the old track again.
orphan = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                              [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                              None, live=True)
orphan.set_tracks(track_entries, 0, {0: "FOX", 1: "CNN", 2: "MS NOW"})
calls = []


def switch_meanwhile(url, body):
    calls.append(1)
    orphan.track = 1                   # another ask switched to CNN
    return b""


orphan.post = switch_meanwhile
check("an ask for the old track that outlives a switch gives up",
      (orphan.segment(1149, 900), orphan.track, len(calls)), (b"", 1, 1))

# -- a switch is not held up by an exchange waiting at the live edge -------
# 2026-12-07 on a box: each switch was served the instant a background ask
# for the next video segment ("385 for 7967 ... after 2 not yet") came back
# -- 0.8, 1.5 and 3.5 seconds late -- because choosing the track waited for
# the exchange lock, though the stand-in it served needed no exchange.
import threading as _threading
gate = _threading.Event()


def at_the_edge(url, body):
    gate.wait(5)                       # the next segment, not made yet
    return b""


busy = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                            [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                            at_the_edge, live=True)
busy.set_tracks(track_entries, 0, {0: "FOX", 1: "CNN", 2: "MS NOW"})
busy.composite = True
busy.held[146] = {n: n * 5000 for n in range(700, 706)}
busy.segments[146] = {n: b"video" for n in range(700, 706)}
busy._heard[(149, 702)] = ("FOX", b"fox 702")
pump = _threading.Thread(target=busy.fetch)
pump.start()
_time.sleep(0.2)
started = _time.time()
got = busy.segment(2149, 702)
took = _time.time() - started
gate.set()
pump.join()
check("a switch's stand-in is served while an exchange waits at the edge",
      (got, took < 0.5, busy.track), (b"fox 702", True, 1))

# -- the switch plays the channel picked, from the first segment ----------
# .94 on a box: after picking CNN, FOX went on for up to five seconds -- the
# stand-in -- because the server would not send CNN's audio for the segment
# being played once the video was three ahead. Kept up as they are made,
# every channel's segments are already here when the switch comes.
kept = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                            [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                            post, live=True)
kept.set_tracks(track_entries, 0, {0: "FOX", 1: "CNN", 2: "MS NOW"})
kept.composite, kept.background = True, False
kept.prime_tracks()
made[0] = counter[0]
for step in range(8):                  # forty seconds of a live mosaic
    made[0] += 1                       # YouTube makes the next segment,
    kept.segment(146, made[0])         # ISA's video takes it at once,
    if step >= 3:
        kept.segment(1149, made[0] - 3)    # and FOX plays three behind it
resume = made[0] - 3                   # where a switch resumes the audio
asked = len(positions)
check("(the segment resumed on is below the mosaic's floor)",
      resume < video_sent[0] - 2, True)
check("a switch plays the picked channel's own audio for it, not the old one",
      (kept.segment(3149, resume), kept.track),
      (("audio:X4:%d" % resume).encode(), 2))
check("without an exchange to get it", len(positions), asked)
check("and every other channel was kept up too",
      resume in (kept.segments.get(2149) or {}), True)
made[0] = None

# -- a live channel's Secondary audio is kept up as well --------------------
# .97 on a box (WTAE): the server held the first ask after offering Secondary
# 3.8 s, at the switch too -- 5 s of silence. Kept up, the switch is served
# from here.
floor_on[0] = False
single = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                              [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                              post, live=True)
single.set_tracks(track_entries[:2], 0, {0: "Primary", 1: "Secondary"})
single.background = False
single.prime_tracks()
made[0] = counter[0]
for step in range(6):
    made[0] += 1
    single.segment(146, made[0])
    if step >= 3:
        single.segment(1149, made[0] - 3)
resume = made[0] - 3
asked = len(positions)
check("a live channel's Secondary is here when switched to, its own",
      (single.segment(2149, resume), single.track, len(positions) - asked),
      (("audio:X0:%d" % resume).encode(), 1, 0))
made[0] = None

film = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                            [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                            post, live=False)
film.set_tracks(track_entries[:2], 0, {0: "English", 1: "Spanish"})
film.background = False
film.keep_tracks = True
film.held = {146: {10: 50000}}
film.segments = {146: {10: b""}}
check("an on-demand title's other dubs are not fetched alongside",
      film._behind(), [])
floor_on[0] = True

# -- a request waiting at the live edge holds nobody else up ---------------
# .95 on a box: four switches in five each waited for the next video
# segment to be made, because the exchange waiting for it held the lock for
# those seconds -- and the channels kept up in the background got a turn
# once in twenty seconds.
edge_gate = _threading.Event()
arrived = []


def edge_post(url, body):
    arrived.append(1)                  # counted on arrival, before the edge
    offered = [dict((n, v) for n, _w, v in sabr.fields(value)).get(3, b"").decode()
               for number, _w, value in sabr.fields(body) if number == 16]
    if offered and offered[0] == "X2":    # FOX, the channel playing: the edge
        edge_gate.wait(5)
    return post(url, body)


floor_on[0] = False
live = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                            [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                            edge_post, live=True)
live.set_tracks(track_entries, 0, {0: "FOX", 1: "CNN", 2: "MS NOW"})
edge_gate.set()
here = counter[0] + 1
live.segment(146, here)
live.segment(1149, here)
edge_gate.clear()
results = {}
waiting = _threading.Thread(target=lambda: results.setdefault(
    "video", live.segment(146, here + 1)))
waiting.start()                        # out at the edge, for the next segment
_time.sleep(0.2)
sent = len(arrived)
second = _threading.Thread(target=lambda: results.setdefault(
    "audio", live.segment(1149, here + 1)))
second.start()                         # the same segment's audio, plainly
_time.sleep(0.2)
check("a second plain ask waits for the one out rather than sending its own",
      len(arrived), sent)
started = _time.time()
got = live.segment(3149, here)
took = _time.time() - started
check("a switch's ask is answered while that request waits at the edge",
      (got, took < 0.5), (("audio:X4:%d" % here).encode(), True))
edge_gate.set()
waiting.join(5)
second.join(5)
check("and the request at the edge still brings its segment",
      results.get("video"), ("video:%d" % (here + 1)).encode())
floor_on[0] = True

# What ISA was given beats whichever track happens to hold the sequence: on
# a box one switch played FOX, then MS NOW, then BBC for its stand-ins.
probe = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                             [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                             post, live=True)
probe.set_tracks(track_entries, 0, {0: "FOX", 1: "CNN", 2: "MS NOW"})
probe.segments[1149] = {500: b"fox"}
probe._last_served_track = 0
probe._heard[(149, 500)] = ("MS NOW", b"what was heard")
check("a stand-in is what ISA was last given for that sequence",
      probe._stand_in(2149, 500), b"what was heard")
held_now = sorted(session.held.get(2149) or {})
body = b"".join(sabr._b(3, claim) for claim in session._buffered())
check("a held gap is claimed as two ranges, not one",
      sorted(claimed(body).get("audio:X0") or ()), held_now)

session.select_track(0)
session.prime_tracks()
check("priming fetched every track once",
      sorted({session.track_of(i) for i in session.segments if session.track_of(i) is not None}),
      [0, 1, 2])
check("and went back to the one playing", session.track, 0)

# -- the manifest: one labelled audio set per channel ----------------------
key = sabr_bridge.register(session, {
    "audio": AUDIO[2], "video": VIDEO, "drm_params": "", "candidates": AUDIO + [VIDEO],
    "max_height": 1080, "video_id": "mosaic", "refused": [], "tracks_primed": True,
    "compared": True})
mpd = sabr_bridge.manifest(key, {"url": "http://127.0.0.1:1", "secret": "s"})
check("one audio set per channel", mpd.count('contentType="audio"'), 3)
check("labelled by channel", [mpd.count("<Label>%s</Label>" % n) for n in ("ESPN", "CNN", "Channel 3")], [1, 1, 1])
check("the playing one is main, the others alternate",
      (mpd.count('value="main"'), mpd.count('value="alternate"')), (1, 2))
check("each set asks for its own track", all(
    "itag=%d&amp;" % v in mpd for v in (1149, 2149, 3149)), True)
check("and video is described once", mpd.count('contentType="video"'), 1)

# -- an ordinary title is described exactly as before ----------------------
offers.clear()
plain = sabr_session.Session("https://example/videoplayback", "", track_entries[0][:1],
                             [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                             post, live=True)
check("a single-track title files audio under the real itag",
      plain.segment(149, counter[0] + 1)[:6], b"audio:")
key = sabr_bridge.register(plain, {
    "audio": AUDIO[2], "video": VIDEO, "drm_params": "", "candidates": [AUDIO[2], VIDEO],
    "max_height": 1080, "video_id": "plain", "refused": [], "compared": True})
mpd = sabr_bridge.manifest(key, {"url": "http://127.0.0.1:1", "secret": "s"})
check("and its manifest has one audio set, unlabelled, on itag 149",
      (mpd.count('contentType="audio"'), "<Label>" in mpd, "<Role" in mpd,
       "itag=149&amp;" in mpd), (1, False, False, True))

print("failures:", fails)
sys.exit(1 if fails else 0)
