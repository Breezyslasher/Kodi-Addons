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
      tracks, [[".5.2", "ESPN"], [".5.0", "CNN"], [".5.4", "Channel 3"]])
check("a title that is not a mosaic has none",
      sabr_bridge.audio_tracks({"playerConfig": {}}), [])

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


def post(url, body):
    offered = [dict((n, val) for n, _w, val in sabr.fields(value))
               for number, _w, value in sabr.fields(body) if number == 16]
    xtags = [o.get(3, b"").decode() for o in offered]
    offers.append(xtags)
    counter[0] += 1
    seq = counter[0]
    out = b""
    for hid, itag, data in ((1, 149, ("audio:%s:%d" % (xtags[0], seq)).encode()),
                            (2, 146, ("video:%d" % seq).encode())):
        out += ump(20, header(hid, itag, seq))
        out += ump(21, bytes([hid]) + data)
        out += ump(22, bytes([hid]))
    return out


track_entries = []
for tid, _label in tracks:
    track_entries.append([sabr_bridge._entry(f) for f in sorted(
        (f for f in AUDIO if f["audioTrack"]["id"] == tid),
        key=sabr_bridge._preference, reverse=True)])
session = sabr_session.Session("https://example/videoplayback", "", track_entries[0],
                               [sabr_bridge._entry(VIDEO)], "TVHTML5_UNPLUGGED", 7, "1.0",
                               post, live=True)
session.set_tracks(track_entries, 0, {n: label for n, (_id, label) in enumerate(tracks)})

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
