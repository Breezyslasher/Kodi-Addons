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
import os, sys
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
# Segments the server sends past the one a player time falls in; 1 models the
# box switching back to FOX News, asked from inside 2257 and sent 2259.
overshoot = [0]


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
    start = (position // 5000 + 1 + overshoot[0] if position < sabr.LIVE_EDGE
             else counter[0] + 1)
    # And never more than two segments behind the newest video claimed, as
    # every switch on a box showed: wanted 2415, video claimed to 2418,
    # sent 2416, and asked again from earlier, nothing older.
    audio_start = max(start, max(holds.get("video") or [0]) - 2)
    seqs = []
    for key, seq in (("audio:" + xtags[0], audio_start), ("video", start)):
        while seq in holds.get(key, ()):
            seq += 1
        seqs.append(seq)
    counter[0] = max([counter[0]] + seqs)
    out = b""
    for (hid, itag, data), seq in zip(
            ((1, 149, "audio:%s:%d" % (xtags[0], seqs[0])),
             (2, 146, "video:%d" % seqs[1])), seqs):
        data = data.encode()
        out += ump(20, header(hid, itag, seq))
        out += ump(21, bytes([hid]) + data)
        out += ump(22, bytes([hid]))
    return out


track_entries = []
for tid, _label, _lang in tracks:
    track_entries.append([sabr_bridge._entry(f) for f in sorted(
        (f for f in AUDIO if f["audioTrack"]["id"] == tid),
        key=sabr_bridge._preference, reverse=True)])
session = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                               [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                               post, live=True)
session.set_tracks(track_entries, 0, {n: label for n, (_id, label, _l) in enumerate(tracks)})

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

# -- the box's case: video fetched ahead, then a switch to an older segment --
session.select_track(0)
for n in range(counter[0] + 1, counter[0] + 4):
    session.segment(146, n)            # ISA's video thread runs ahead
# Where ISA resumes the new track: older than where the session has got
# to, as on the box (resumed at 118065, session past it).
behind = min(session.position // 5000 - 2, max(session.segments[146]) - 3)
import time as _time
started = _time.time()
try:
    got = session.segment(3149, behind)
except sabr_session.SabrError as exc:
    got = "error: %s" % exc
check("a switched track is fetched from the segment ISA asks for",
      (got, round(_time.time() - started) < 2),
      (("audio:X4:%d" % behind).encode(), True))
check("by asking the server from inside the segment before it",
      (behind - 1) * 5000 <= positions[-1] < behind * 5000, True)
started = _time.time()
check("and the switched track carries on from there",
      (session.segment(3149, behind + 1), round(_time.time() - started) < 2),
      (("audio:X4:%d" % (behind + 1)).encode(), True))

# -- switching back to a track that holds older segments, and an overshoot --
# FOX News on a box: its audio held 2255 and 2256 from the start, ISA came
# back to it wanting 2258, the server sent 2259 and 2260, and the claim
# "2255..2260" then told it 2258 was already here.
session.select_track(1)
fox = sorted(session.segments.get(2149) or {})
for n in range(counter[0] + 1, counter[0] + 5):
    session.segment(146, n)            # video runs on while another track plays
session.select_track(2)
session.segment(3149, counter[0] + 1)
wanted = counter[0] - 2
overshoot[0] = 1
started = _time.time()
try:
    got = session.segment(2149, wanted)
except sabr_session.SabrError as exc:
    got = "error: %s" % exc
overshoot[0] = 0
check("a track with a gap gets the segment in the gap, though the server overshoots",
      (got, round(_time.time() - started) < 3), (("audio:X0:%d" % wanted).encode(), True))
gappy = {fox[-1]: 0, fox[-1] + 3: 15000, fox[-1] + 4: 20000}
check("a held gap is claimed as two ranges, not one",
      sabr_session._runs(gappy), [(fox[-1], fox[-1]), (fox[-1] + 3, fox[-1] + 4)])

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
