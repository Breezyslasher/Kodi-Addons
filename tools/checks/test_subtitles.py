"""Caption tracks to WebVTT files, the way a player response carries them.

Shaped after the signed-in survey of 2026-12-07 (tools/api_survey.py): the
same English captions twice, as CC1 and DTVCC1, and on some titles a second
language on CC3/DTVCC3. One file per language, the first track YouTube
lists for it; a track that will not fetch or is not WebVTT is skipped and
the rest still attach; nothing at all when the setting is off or the title
has no captions.
"""
import os, sys, tempfile
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs"); sys.argv = ["x", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from urllib.parse import parse_qs, urlparse
from lib import kodiutils, subtitles

PROFILE = tempfile.mkdtemp()
kodiutils.profile_dir = lambda: PROFILE
kodiutils.log = lambda m, *a, **k: None
SETTINGS = {"subtitles": True}
kodiutils.get_setting_bool = lambda key, default=False: SETTINGS.get(key, default)
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-58s %s" % (label, "ok" if ok else "FAIL: got %r, want %r" % (got, want)))


def track(lang, name, url):
    return {"baseUrl": url, "languageCode": lang, "trackName": name,
            "isTranslatable": True, "name": {"simpleText": "x"}, "vssId": "." + lang}


RESPONSE = {"videoDetails": {"videoId": "abc_DEF-123"},
            "captions": {"playerCaptionsTracklistRenderer": {"captionTracks": [
                track("en", "CC1", "https://www.youtube.com/api/timedtext?v=1&caps=asr&lang=en&name=CC1"),
                track("en", "DTVCC1", "https://www.youtube.com/api/timedtext?v=1&lang=en&name=DTVCC1"),
                track("es", "CC3", "/api/timedtext?v=1&lang=es&name=CC3"),
                track("es", "DTVCC3", "/api/timedtext?v=1&lang=es&name=DTVCC3"),
                track("rm", "CC3", "https://www.youtube.com/api/timedtext?v=1&lang=rm&name=CC3")],
                "audioTracks": [{"captionTrackIndices": [0, 1], "defaultCaptionTrackIndex": 0,
                                 "captionsInitialState": "CAPTIONS_INITIAL_STATE_OFF_RECOMMENDED"}]}}}

VTT = b"WEBVTT\nKind: captions\nLanguage: en\n\n00:00:01.000 --> 00:00:02.000\nHello\n\n00:00:03.000 --> 00:00:04.000\nAgain\n"


class Reply(object):
    def __init__(self, status, content): self.status_code, self.content = status, content


class Session(object):
    def __init__(self): self.asked = []
    def get(self, url, **kw):
        self.asked.append(url)
        query = parse_qs(urlparse(url).query)
        lang = query["lang"][0]
        if lang == "rm":
            return Reply(403, b"")
        return Reply(200, VTT.replace(b"Language: en", b"Language: " + lang.encode()))


session = Session()
paths = subtitles.fetch(RESPONSE, session)
check("one file per language that fetched", [os.path.basename(p) for p in paths],
      ["abc_DEF-123.en.vtt", "abc_DEF-123.es.vtt"])
check("the first track listed for each language",
      [parse_qs(urlparse(u).query)["name"][0] for u in session.asked], ["CC1", "CC3", "CC3"])
check("asked as WebVTT, the url's own query kept",
      all(parse_qs(urlparse(u).query).get("fmt") == ["vtt"] for u in session.asked)
      and parse_qs(urlparse(session.asked[0]).query).get("caps") == ["asr"], True)
check("a relative baseUrl goes to tv.youtube.com",
      session.asked[1].startswith("https://tv.youtube.com/api/timedtext?"), True)
check("the file is what came back", open(paths[0], "rb").read(), VTT)
check("a track that would not fetch is left out, the rest attach", len(paths), 2)

class NotVtt(Session):
    def get(self, url, **kw):
        return Reply(200, b"<?xml version='1.0'?><transcript/>")
check("a body that is not WebVTT is not attached", subtitles.fetch(RESPONSE, NotVtt()), [])
check("and the last title's files are cleared", os.listdir(os.path.join(PROFILE, "subtitles")), [])

check("no captions key, no subtitles", subtitles.fetch({"videoDetails": {}}, Session()), [])
SETTINGS["subtitles"] = False
asked = Session()
check("setting off: nothing fetched", (subtitles.fetch(RESPONSE, asked), asked.asked), ([], []))

print("failures:", fails)
sys.exit(1 if fails else 0)
