"""Login with a code from Google.

Run against a fake Google and a fake YouTube TV, both answering at
requests.post as the real ones do, on a clock that only the wait moves.
"""
import os, re, sys, tempfile
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
ADDON = os.path.join(SP, "..", "..", "plugin.video.youtubetv")
sys.path.insert(0, ADDON)
import requests, xbmc, xbmcgui, xbmcplugin
from lib import api, epg, kodiutils, login, oauth
import default

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-66s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


PROFILE = tempfile.mkdtemp()
LOG, SHOWN, NOTES, BUILTINS = [], [], [], []
kodiutils.profile_dir = lambda: PROFILE
kodiutils.log = kodiutils.log_error = lambda m, *a, **k: LOG.append(str(m))
kodiutils.ok_dialog = lambda m, h=None: SHOWN.append((h, m))
kodiutils.notify = lambda m, *a, **k: NOTES.append(m)
xbmc.executebuiltin = BUILTINS.append

# The real strings, so that one that is missing or misspells a field shows.
po = open(ADDON + "/resources/language/resource.language.en_gb/strings.po",
          encoding="utf-8").read()
STRINGS = {int(n): t for n, t in
           re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"', po)}
kodiutils.localize = lambda n: STRINGS[n]


class Clock(object):
    now = 1000.0


login.time = type("T", (), {"monotonic": staticmethod(lambda: Clock.now),
                            "time": staticmethod(lambda: Clock.now)})
WINDOWS, ASKED = [], []
MORE, BACK_AT = [], [None]


class Dialog(object):
    def yesno(self, heading, text):
        ASKED.append(text)
        return MORE.pop(0) if MORE else False


class Progress(object):
    def create(self, heading, text):
        WINDOWS.append(self)
        self.heading, self.text, self.closed, self.back = heading, text, 0, False

    def update(self, percent, text=""):
        assert 0 <= percent <= 100, percent

    def iscanceled(self):
        return self.back

    def close(self):
        self.closed += 1


class Monitor(object):
    def waitForAbort(self, seconds):
        Clock.now += seconds
        if BACK_AT[0] is not None and Clock.now - 1000.0 >= BACK_AT[0]:
            WINDOWS[-1].back = True
        return False


xbmcgui.Dialog, xbmcgui.DialogProgress, xbmc.Monitor = Dialog, Progress, Monitor


class Reply(object):
    def __init__(self, body, status=200):
        self.body, self.status_code, self.text = body, status, str(body)

    def json(self):
        if self.body is None:
            raise ValueError("not json")
        return self.body


class Google(object):
    """Hands out codes and answers each ask with the next of ``answers``."""

    def __init__(self, *answers, **start):
        self.answers, self.start = list(answers), start
        self.codes, self.asked = 0, []

    def post(self, url, data=None, headers=None, timeout=None, **kw):
        if url == oauth.DEVICE_CODE_URL:
            self.codes += 1
            body = {"device_code": "DEVICE-%d" % self.codes,
                    "user_code": "ABC-DEF-GH%d" % self.codes,
                    "verification_url": "https://www.google.com/device",
                    "interval": 5, "expires_in": 1800}
            body.update(self.start)
            return Reply(body)
        assert url == oauth.TOKEN_URL, url
        self.asked.append((Clock.now - 1000.0, data["code"]))
        answer = (self.answers.pop(0) if self.answers
                  else "authorization_pending")
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return Reply(None, answer)
        if isinstance(answer, str):
            return Reply({"error": answer}, 428)
        return Reply(answer)


TOKEN = {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600}
LINEUP = [True]


class Api(object):
    def epg(self, hours=0, client_name=""):
        if not LINEUP[0] or client_name != "TVHTML5_UNPLUGGED":
            raise api.ApiError("HTTP 400")
        return {}


api.Api = Api
epg.parse_epg = lambda response: [1, 2, 3]


def run(google, back_at=None, more=(), stored=None, lineup=True):
    Clock.now = 1000.0
    for seen in (LOG, SHOWN, NOTES, BUILTINS, WINDOWS, ASKED):
        del seen[:]
    MORE[:], BACK_AT[0], LINEUP[0] = list(more), back_at, lineup
    kodiutils.write_json(oauth.TOKEN_FILE, stored or {})
    requests.post = google.post
    return login.run()


oauth.credentials = lambda: ("id", "secret")

# -- a login --------------------------------------------------------------------
google = Google("authorization_pending", TOKEN)
check("a claimed code logs in", run(google), True)
check("with nothing to choose first", ASKED, [])
check("the token is kept with the client that answered",
      (oauth.load()["access_token"], oauth.load()["client_name"]),
      ("AT", "TVHTML5_UNPLUGGED"))
check("and it says so", NOTES, ["Signed in. 3 channels in your lineup."])
check("asked at Google's own pace, for the code shown",
      google.asked, [(5.0, "DEVICE-1"), (10.0, "DEVICE-1")])
check("no code or token is logged",
      [m for m in LOG if "ABC" in m or "AT" in m], [])

check("the address and the code to type", WINDOWS[0].text,
      "On a phone or computer, go to [B]google.com/device[/B][CR]"
      "and enter the code  [B]ABC-DEF-GH1[/B]")
check("closed after", WINDOWS[0].closed, 1)

run(Google(TOKEN, verification_url=""))
check("the address, even when Google does not name it",
      "google.com/device[/B]" in WINDOWS[0].text, True)

# -- every way it ends without a login --------------------------------------------
google = Google()
check("Back gives up at once",
      (run(google, back_at=2), WINDOWS[0].closed, google.asked, SHOWN),
      (False, 1, [], []))
google = Google(*["authorization_pending"] * 2, expires_in=12)
check("a code that runs out offers a new one; no thanks",
      (run(google), ASKED, WINDOWS[0].closed, SHOWN),
      (False, ["That code has run out. Get a new one?"], 1, []))
google = Google("expired_token", TOKEN)
check("yes please: a new code, shown anew",
      (run(google, more=[True]), google.asked[-1][1],
       ["ABC-DEF-GH2" in w.text for w in WINDOWS]),
      (True, "DEVICE-2", [False, True]))
check("declined on the phone: said, and not asked again",
      (run(Google("access_denied")), SHOWN, WINDOWS[0].closed),
      (False, [("Could not sign in",
                "The login was declined on the other device.")], 1))
check("any other refusal too",
      (run(Google("invalid_client")), SHOWN[0][0]),
      (False, "Could not sign in"))

# -- bad network ------------------------------------------------------------------
google = Google(requests.ConnectionError("gone"), 502, TOKEN)
check("a dropped connection or a 502 is not the end of it",
      (run(google), len(google.asked)), (True, 3))
google = Google("slow_down", "authorization_pending", TOKEN)
run(google)
check("told to slow down, it does and stays so",
      [at for at, _ in google.asked], [5.0, 15.0, 25.0])

# -- a token YouTube TV does not take ----------------------------------------------
check("is not kept", (run(Google(TOKEN), lineup=False), oauth.load(),
                      SHOWN[0][0]),
      (False, {}, "YouTube TV does not accept this"))
working = {"access_token": "OLD", "refresh_token": "OLDR", "expires_at": 9,
           "client_name": "TVHTML5_UNPLUGGED"}
run(Google(TOKEN), stored=working, lineup=False)
check("nor does it cost the login that was there", oauth.load(), working)

oauth.credentials = lambda: ("", "")
google = Google()
check("no Google project: says so, and asks for no code",
      (run(google), google.codes, SHOWN[0][0]),
      (False, 0, "Nothing to sign in with"))

# -- the menu ----------------------------------------------------------------------
api.remembered_categories = lambda: []


def menu(stored):
    kodiutils.write_json(oauth.TOKEN_FILE, stored)
    del xbmcplugin.ITEMS[:]
    default.route_root()
    return [(i[1], i[0].split("?")[1], i[2]) for i in xbmcplugin.ITEMS
            if "log" in i[0] or "signout" in i[0]], len(xbmcplugin.ITEMS)


# Not folders: a folder puts Kodi's busy dialog over the code, and leaves the
# menu at an address that logs out again when it is refreshed.
check("logged out, the menu is Login alone", menu({}),
      ([("Login", "action=login", False)], 1))
check("logged in, Logout is last and there is no Login", menu(TOKEN)[0],
      [("Logout", "action=signout", False)])

calls = []
login.run = lambda: calls.append("login")
default.HANDLE = -1
del BUILTINS[:]
for action in ("login", "signin"):
    sys.argv[2] = "?action=" + action
    default.main()
check("Login from the menu or the settings reloads what is on screen",
      (calls, BUILTINS), (["login"] * 2, ["Container.Refresh"] * 2))
ended = []
xbmcplugin.endOfDirectory = lambda h, **k: ended.append((h, k))
default.HANDLE = 1
default.main()
check("an old favourite, opened as a folder, gets its listing",
      ended, [(1, {"updateListing": True})])
default.HANDLE = -1
sys.argv[2] = "?action=signout"
for answer, left in ((False, "AT"), (True, None)):
    MORE[:] = [answer]
    default.main()
    check("Logout, answered %s" % answer, oauth.load().get("access_token"),
          left)
    kodiutils.write_json(oauth.TOKEN_FILE, TOKEN if not answer else {})
del ASKED[:]
default.main()
check("Logout with nobody logged in asks nothing",
      (ASKED, NOTES[-1]), ([], "Not signed in"))
settings = open(ADDON + "/resources/settings.xml", encoding="utf-8").read()
check("every string the settings name exists",
      [n for n in re.findall(r'(?:label|help)="(\d+)"', settings)
       if int(n) not in STRINGS], [])

print("failures:", fails)
sys.exit(1 if fails else 0)
