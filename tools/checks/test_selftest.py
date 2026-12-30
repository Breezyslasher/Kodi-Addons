"""Settings > Test connection (lib/selftest.py), against fakes.

- every read step reports counts, never a title, and a refusal fails;
- the play: success, licence refused, no licence asked, the picture not
  moving, the heartbeat refused, and Kodi already playing -- with the mute
  restored and the playback stopped every time;
- the play url carries selftest=1, which the add-on turns into a play that
  reports nothing (checked in playback.prepare and the service's context);
- every function the test calls exists in the add-on (a renamed one would
  make the test fail for the wrong reason).
"""
import ast
import os
import sys
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs"); sys.argv = ["x", "1", ""]
ADDON = os.path.join(SP, "..", "..", "plugin.video.youtubetv")
sys.path.insert(0, ADDON)
import xbmc, xbmcgui
from lib import api, auth, kodiutils, oauth, selftest
kodiutils.log = kodiutils.log_error = lambda m, *a, **k: None
xbmc.log = lambda *a, **k: None
fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


# -- fakes ---------------------------------------------------------------------
class Item(object):
    def __init__(self, video_id="", show_id="", browse_id=""):
        self.video_id, self.show_id, self.browse_id = video_id, show_id, browse_id
        self.title = "A PRIVATE TITLE"

    @property
    def playable(self):
        return bool(self.video_id)


class Station(object):
    def __init__(self, video_id, show_id="show"):
        self.now = Item(video_id, show_id)
        self.name = "A PRIVATE CHANNEL"


class FakeEpg(object):
    @staticmethod
    def library_filters(page):
        return page.get("filters", [])

    @staticmethod
    def any_rows(page, least=2):
        return page.get("rows", [])

    @staticmethod
    def parse_items(page):
        return page.get("items", [])

    parse_search = parse_items

    @staticmethod
    def parse_epg(page):
        return page.get("stations", [])

    @staticmethod
    def title_header(page):
        return page.get("header")

    @staticmethod
    def dvr_state(page):
        return page.get("dvr")

    @staticmethod
    def reminder_state(page):
        return page.get("reminder")

    @staticmethod
    def browse_tabs(page, least=2):
        class Tab(object):
            items = page.get("episodes", [])
        return [Tab()] if page.get("episodes") else []


selftest.epg = FakeEpg

OK_PLAYER = {"playabilityStatus": {"status": "OK"},
             "streamingData": {"serverAbrStreamingUrl": "https://x",
                               "adaptiveFormats": [{}, {}, {}],
                               "drmParams": "p"}}


class Client(object):
    refuse = False

    def __init__(self):
        if Client.refuse:
            raise auth.AuthError("refused")

    def home(self):
        class Row(object):
            items = [Item("liveA")]
        return {"rows": [Row(), Row(), Row()]}

    def epg(self, hours=2):
        return {"stations": [Station("ended"), Station("live1"), Station("")]}

    def library(self):
        return {"items": [Item(browse_id="showA"), Item(browse_id="showB"),
                          Item("")]}

    def networks(self):
        return {"items": [Item(), Item()]}

    def search(self, query):
        return {"items": [Item("a")]}

    def browse(self, browse_id):
        if browse_id == "showA":
            return {"episodes": [Item("rec1")]}
        if browse_id == "showB":
            return {"episodes": [Item("rec2")]}
        return {"header": {"x": 1}, "dvr": True, "reminder": "off"}

    def player(self, video_id, cpn):
        if video_id == "ended":
            raise api.NotPlayable("We're processing this video.")
        if video_id == "rec1":
            raise api.NotPlayable("expired")
        if video_id == "rec2":
            return {"captions": {"playerCaptionsTracklistRenderer": {
                "captionTracks": [{"languageCode": "en",
                                   "baseUrl": "https://c/x"}]}}}
        return OK_PLAYER


selftest.api.Api = Client
signing = {"works": True}
selftest.sabr_bridge.solve_n = lambda url: "signed" if signing["works"] else ""
selftest.sabr_bridge.last_failure = lambda: (
    "The media url could not be signed: player_vm() produced nothing for SECRETN")
auth.signed_in = lambda: True
oauth.credentials_source = lambda: "the build"


class Reply(object):
    status_code = 200
    content = b"WEBVTT\n\n00:00.000 --> 00:01.000\nhi\n\n00:01.000 --> 00:02.000\nyo\n"


import requests
requests.get = lambda url, **k: Reply()


# A Kodi whose play, licence and heartbeat a scenario scripts.
class Window(object):
    props = {}

    def __init__(self, wid=10000):
        pass

    def getProperty(self, name):
        return Window.props.get(name, "")

    def setProperty(self, name, value):
        Window.props[name] = value

    def clearProperty(self, name):
        Window.props.pop(name, None)


xbmcgui.Window = Window
kodi = {}


def reset_kodi(**scenario):
    kodi.clear()
    kodi.update(playing=False, busy=False, muted=False, position=10.0,
                played=[], stopped=0, mute_toggles=0, licence=(True, "9 format(s)"),
                heartbeat=(True, "OK"), moves=True)
    kodi.update(scenario)
    Window.props.clear()


class Player(object):
    def isPlaying(self):
        return kodi["playing"] or kodi["busy"]

    def isPlayingVideo(self):
        return self.isPlaying()

    def play(self, url, item=None):
        kodi["played"].append((url, item.getVideoInfoTag().set if item else None))
        import json, time
        if kodi.get("refused"):
            Window.props[selftest.TEST_PLAY] = json.dumps(
                {"ok": False, "detail": kodi["refused"], "t": time.time() + 0.01})
            return
        kodi["playing"] = True
        if kodi["licence"] is not None:
            Window.props[selftest.TEST_LICENCE] = json.dumps(
                {"ok": kodi["licence"][0], "detail": kodi["licence"][1],
                 "t": time.time() + 0.01})
        if kodi["heartbeat"] is not None:
            Window.props[selftest.TEST_HEARTBEAT] = json.dumps(
                {"ok": kodi["heartbeat"][0], "detail": kodi["heartbeat"][1],
                 "t": time.time() + 0.01})

    def getTime(self):
        if kodi["moves"]:
            kodi["position"] += 1.0
        return kodi["position"]

    def stop(self):
        kodi["playing"] = False
        kodi["stopped"] += 1


def builtin(command):
    if command == "Mute":
        kodi["mute_toggles"] += 1
        kodi["muted"] = not kodi["muted"]


xbmc.Player = Player
xbmc.executebuiltin = builtin
xbmc.getCondVisibility = lambda cond: kodi.get("muted") if cond == "Player.Muted" else False
xbmc.getInfoLabel = lambda label: "22.0"


class FastMonitor(object):
    def waitForAbort(self, t=0):
        return False


xbmc.Monitor = FastMonitor
selftest.LICENCE_WAIT = selftest.START_WAIT = selftest.HEARTBEAT_WAIT = 0.3


def run(with_playback=True):
    failed, text = selftest.run(lambda name: True, with_playback)
    return failed, text


# -- the reads -----------------------------------------------------------------
reset_kodi()
failed, text = run(with_playback=False)
lines = [l for l in text.splitlines() if "  " in l]
check("every read passes against a working service", failed, 0)
check("each read reports counts",
      [l.split("]", 1)[-1].rsplit(" (", 1)[0].strip() for l in text.splitlines()
       if l.startswith("[COLOR limegreen]")],
      ["OK[/COLOR]  Sign-in: signed in, Google API project from the build",
       "OK[/COLOR]  Sign-in accepted (Home): Home has 3 row(s)",
       "OK[/COLOR]  Live guide: 3 channel(s), 2 playable now",
       "OK[/COLOR]  Library: 3 item(s) on the first page",
       "OK[/COLOR]  Browse tab: 2 item(s)",
       "OK[/COLOR]  Search: 1 result(s)",
       "OK[/COLOR]  A show's page: library state read, reminder off",
       "OK[/COLOR]  Stream address (live channel): SABR, 3 format(s), DRM yes, signed",
       "OK[/COLOR]  Subtitles: 1 language(s), one fetched, 2 cues"])
check("the play is not tried unless chosen",
      ("not tested (not chosen)" in text, kodi["played"]), (True, []))
check("no title or channel name reaches the report",
      "PRIVATE" in text, False)
check("it ends saying so", text.splitlines()[-1], "No problem found")

Client.refuse = True
failed, text = run(with_playback=False)
check("a refused sign-in fails, and nothing after it runs",
      (failed, [l for l in text.splitlines() if "FAIL" in l],
       "Live guide" in text),
      (1, ["[COLOR red]FAIL[/COLOR]  Sign-in accepted (Home): refused "
           "(sign in again)"], False))
Client.refuse = False

signing["works"] = False
failed, text = run(with_playback=False)
check("an address the solver cannot sign fails without playing, and no n",
      (failed, [l for l in text.splitlines() if "FAIL" in l]),
      (1, ["[COLOR red]FAIL[/COLOR]  Stream address (live channel): the "
           "address could not be signed: The media url could not be signed"]))
signing["works"] = True

auth.signed_in = lambda: False
failed, text = run(with_playback=False)
check("not signed in: one failure, the rest said not tested",
      (failed, "Everything else needs a sign-in" in text), (1, True))
auth.signed_in = lambda: True

check("an error shows its type and HTTP code only",
      selftest.shown(api.ApiError("player: HTTP 403 for secret-video-id")),
      "ApiError (HTTP 403)")


# -- no membership: the guide is not a failure, and a film is tested -----------
class NoMembership(Client):
    def epg(self, hours=2):
        return {"stations": [Station("") for _ in range(10)]}

    def library(self):
        class Filter(object):
            title, items, token = "Purchased", [], "purchased-token"
        return {"items": [Item(browse_id="showA")], "filters": [Filter()]}

    def continuation(self, token):
        return {"items": [Item(browse_id="filmA")]} if token == \
            "purchased-token" else {}

    def browse(self, browse_id):
        if browse_id == "filmA":
            return {"episodes": [Item("bought1")]}
        return Client.browse(self, browse_id)


for station in NoMembership().epg()["stations"]:
    station.now = None
real_prompts = selftest._purchase_prompts
selftest._purchase_prompts = lambda response: 6
selftest.api.Api = NoMembership
reset_kodi()
failed, text = run(with_playback=True)
lines = [l for l in text.splitlines() if "  " in l and not l.startswith(" ")]
check("no membership: the guide is said, not failed",
      [l for l in lines if "Live guide" in l],
      ["--  Live guide: no YouTube TV membership: 6 of 10 channels offer a "
       "purchase; a film is tested instead"])
check("a film from the Library is found, its stream tested and played",
      ([l.split(": ", 1)[0].split("]  ")[-1] for l in lines
        if "film" in l.lower() and "OK" in l],
       kodi["played"][0][0] if kodi["played"] else None),
      (["A film in the Library", "Stream address (film)"],
       "plugin://plugin.video.youtubetv/?action=play&video_id=bought1"
       "&label=Test+connection&selftest=1"))
check("and nothing failed", (failed, [l for l in text.splitlines() if "FAIL" in l]), (0, []))
selftest._purchase_prompts = real_prompts
selftest.api.Api = Client


# -- the play ------------------------------------------------------------------
def play_line(text):
    return [l for l in text.splitlines() if "Playback" in l][0]


def kodi_left_tidy():
    return (kodi["playing"], kodi["muted"])


reset_kodi()
failed, text = run()
check("a play: licence, picture and heartbeat all reported",
      play_line(text).split(" (")[0],
      "[COLOR limegreen]OK[/COLOR]  Playback, licence and heartbeat: "
      "licence OK")
check("its url is the live channel's, marked as a test, typed as video",
      (kodi["played"][0][0], kodi["played"][0][1]),
      ("plugin://plugin.video.youtubetv/?action=play&video_id=live1"
       "&label=Test+connection&selftest=1", {"setMediaType": "video"}))
check("muted while it played, unmuted and stopped after",
      (kodi["mute_toggles"], kodi_left_tidy()), (2, (False, False)))

for name, scenario, want in (
        ("licence refused", dict(licence=(False, "LICENSE_STATUS_UNPLAYABLE")),
         "licence refused: LICENSE_STATUS_UNPLAYABLE"),
        ("no licence asked", dict(licence=None),
         "no licence asked within 0 s (did the play start?)"),
        ("the picture stuck", dict(moves=False),
         "licence OK (9 format(s)), but the picture did not move on"),
        ("the heartbeat refused", dict(heartbeat=(False, "HTTP 401")),
         "licence OK, played 2 s, but the heartbeat was refused: HTTP 401"),
        ("the play refused", dict(refused="The media url could not be signed"),
         "the play did not start: The media url could not be signed"),
        ("no heartbeat", dict(heartbeat=None),
         "licence OK, played 2 s, but no heartbeat within 0 s")):
    reset_kodi(**scenario)
    failed, text = run()
    check("%s: reported as such" % name,
          (failed, play_line(text)),
          (1, "[COLOR red]FAIL[/COLOR]  Playback, licence and heartbeat: "
              + want))
    check("%s: unmuted and stopped after" % name, kodi_left_tidy(),
          (False, False))

reset_kodi(busy=True)
failed, text = run()
check("Kodi already playing: skipped, nothing interrupted",
      (failed, play_line(text), kodi["played"], kodi["stopped"]),
      (0, "--  Playback, licence and heartbeat: Kodi is playing something, "
          "not interrupted", [], 0))

reset_kodi(muted=True)
run()
check("already muted: left muted", (kodi["mute_toggles"], kodi["muted"]),
      (0, True))


# -- a test play reports nothing -------------------------------------------------
from lib import license_proxy, playback
captured = {}
license_proxy.set_context = lambda **k: captured.update(k)
playback.build_item = lambda response, label=None, art=None, subtitles=True: (
    captured.update(subtitles=subtitles) or xbmcgui.ListItem())
playback._resume = lambda *a: captured.update(resumed=True)
playback.survey_clients_once = lambda *a: None
kodiutils.get_setting_bool = lambda key, default=False: True


class PlayClient(object):
    def player(self, video_id, cpn):
        return {"playabilityStatus": {"status": "OK"},
                "videoDetails": {"isLive": False, "lengthSeconds": "60"},
                "streamingData": {"drmParams": "d"},
                "playbackTracking": {"videostatsWatchtimeUrl": {"baseUrl": "w"}}}


playback.upnext_data = lambda *a: {"next": 1}
playback.prepare(PlayClient(), "vod", queue=["next"], selftest=True)
check("a test play: no position reports, queue, Up Next, subtitles or resume",
      (captured["tracking"], captured["queue"], captured["upnext"],
       captured["subtitles"], "resumed" in captured, captured["selftest"]),
      ({}, [], None, False, False, True))
captured.clear()
playback.prepare(PlayClient(), "vod", queue=["next"])
check("an ordinary play keeps all of them",
      (bool(captured["tracking"]), captured["queue"], bool(captured["upnext"]),
       captured["subtitles"], "resumed" in captured, captured["selftest"]),
      (True, ["next"], True, True, True, False))


# -- the play route: a test play it cannot start says why, with no dialog ----------
import default
dialogs = []
kodiutils.ok_dialog = lambda text, heading="": dialogs.append(heading)
default._client = lambda quiet=False: object()


def refused_play(error, selftest_play):
    Window.props.clear()
    dialogs[:] = []

    def prepare(*a, **k):
        if error is None:
            return {}, None
        raise error
    default.playback.prepare = prepare
    default._why_not = lambda: ("The media url could not be signed: "
                                "player_vm() produced nothing for SECRETN")
    default.route_play("vid", "x", "", selftest_play)
    import json
    said = json.loads(Window.props.get(selftest.TEST_PLAY) or "null")
    return dialogs[:], said and (said["ok"], said["detail"])


check("a test play that cannot be signed: no dialog, the reason, no n",
      refused_play(None, True),
      ([], (False, "The media url could not be signed")))
check("a test play the account cannot play: said so",
      refused_play(api.NotPlayable("Not in your area"), True),
      ([], (False, "not playable on this account")))
check("a test play refused by the API: its type and code",
      refused_play(api.ApiError("player: HTTP 403 x"), True),
      ([], (False, "ApiError (HTTP 403)")))
check("an ordinary play still shows its dialog, and tells the test nothing",
      refused_play(api.NotPlayable("Not in your area"), False),
      (["Cannot play this"], None))


# -- every function the test calls exists ---------------------------------------
import importlib
tree = ast.parse(open(os.path.join(ADDON, "lib", "selftest.py")).read())
missing = []
for node in ast.walk(tree):
    if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id in ("api", "auth", "epg", "oauth",
                                  "sabr_bridge", "subtitles")):
        module = importlib.import_module("lib." + node.value.id)
        if not hasattr(module, node.attr):
            missing.append("%s.%s" % (node.value.id, node.attr))
for name in ("home", "epg", "library", "networks", "search", "browse",
             "player"):
    if not hasattr(api.Api, name):
        missing.append("Api." + name)
check("every module function and Api method the test calls exists",
      missing, [])

print("failures:", fails)
sys.exit(1 if fails else 0)
