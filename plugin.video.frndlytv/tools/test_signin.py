#!/usr/bin/env python3
"""Signing in with a code, and the stream and device lists, offline (Kodi and
the service stubbed).

Usage:
    python3 test_signin.py

The replies are the ones the service gave when real codes were claimed, with
the values made up. Exits non-zero when a check fails.
"""

import os
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
FILES, SETTINGS, SHOWN, WINDOWS, FAILED = {}, {}, [], [], []


def stub():
    for name in ("requests", "xbmc", "xbmcaddon", "xbmcgui", "xbmcplugin", "xbmcvfs"):
        sys.modules[name] = types.ModuleType(name)
    req, xbmc, gui = (sys.modules[n] for n in ("requests", "xbmc", "xbmcgui"))
    req.RequestException = type("RequestException", (Exception,), {})
    req.Session = object
    xbmc.LOGINFO = xbmc.LOGERROR = xbmc.LOGWARNING = 1
    xbmc.log = lambda *a, **k: None
    xbmc.getInfoLabel = lambda s: ""
    xbmc.executebuiltin = lambda s: None
    xbmc.Player = xbmc.Monitor = object
    gui.NOTIFICATION_INFO = gui.NOTIFICATION_WARNING = gui.NOTIFICATION_ERROR = 0
    gui.INPUT_ALPHANUM = gui.ALPHANUM_HIDE_INPUT = 0

    class Control(object):
        def __init__(self, *args, **kw):
            SHOWN.append(str(args[4]) if len(args) > 4 else "")

        def setLabel(self, text):
            SHOWN.append(text)

    class Window(object):
        def addControls(self, controls):
            pass

        def show(self):
            WINDOWS.append(self)

        def close(self):
            SHOWN.append("closed")

    class Progress(object):
        def create(self, heading, text):
            SHOWN.append(text)
            WINDOWS.append(self)
            self.back = False

        def onAction(self, action):
            self.back = True

        def update(self, percent, text=""):
            assert 0 <= percent <= 100, percent

        def iscanceled(self):
            return self.back

        def close(self):
            SHOWN.append("closed")

    gui.DialogProgress = Progress
    gui.WindowDialog, gui.ControlImage, gui.ControlLabel = Window, Control, Control

    class Addon(object):
        def getAddonInfo(self, key):
            return {"id": "plugin.video.frndlytv"}.get(key, "/tmp")

        def getSetting(self, key):
            return SETTINGS.get(key, "")

        def getLocalizedString(self, number):
            return "{url} {code}"

    sys.modules["xbmcaddon"].Addon = lambda *a: Addon()
    sys.modules["xbmcvfs"].translatePath = lambda s: "/tmp"


class Reply(object):
    def __init__(self, body, status=200, date=None):
        self.body, self.status_code, self.text = body, status, ""
        self.headers = {"Date": date} if date else {}

    def json(self):
        return self.body


class Service(object):
    """Only the calls this flow makes; anything else is a KeyError."""

    def __init__(self, claimed_after=1, alive=False, expiry=1798864200000,
                 date="Sat, 02 Jan 2027 04:00:00 GMT"):
        self.left, self.alive, self.sent, self.minted = claimed_after, alive, [], 0
        self.expiry, self.date, self.qr = expiry, date, "https://cdn.example/qr.png"

    def get(self, url, headers=None, **kw):
        path = url.split("/service/api/")[1]
        self.sent.append((path, (headers or {}).get("session-id"), None))
        if path == "v1/get/token":
            self.minted += 1
            return Reply({"response": {"sessionId": "ANON-%d" % self.minted}, "status": True})
        if path == "auth/generate/passcode":
            return Reply({"response": {"passcode": "0420", "pullInterval": 10,
                                       "expiry": self.expiry}, "status": True}, date=self.date)
        if path == "auth/generate/qrcode":
            return Reply({"response": {"qrCode": self.qr} if self.qr else {}, "status": True})
        return {"auth/user/info": Reply(
            {"response": {"userId": 7}, "status": True} if self.alive else
            {"error": {"code": -1, "message": "You are not logged in"}, "status": False})}[path]

    def post(self, url, json=None, headers=None, **kw):
        path = url.split("/service/api/")[1]
        self.sent.append((path, (headers or {}).get("session-id"), json))
        assert path == "auth/passcode/signin", path
        self.left -= 1
        if self.left >= 0:
            return Reply({"error": {"code": -105, "message": "RES_S_ERROR_QRCODE_SIGN_IN"},
                          "status": False})
        return Reply({"response": {"userId": 7, "email": "viewer@example.com",
                                   "packages": [{"id": 4}]}, "status": True})


def check(ok, what, detail=""):
    print("%-4s %s%s" % ("ok" if ok else "FAIL", what, "" if ok else "  <- %s" % (detail,)))
    if not ok:
        FAILED.append(what)


def main():
    stub()
    from lib import auth, hosts, kodiutils
    kodiutils.read_json = lambda n, default=None: dict(FILES[n]) if n in FILES else default
    kodiutils.write_json = lambda n, b: FILES.__setitem__(n, dict(b))
    kodiutils.delete_file = lambda n: FILES.pop(n, None)
    kodiutils.log = kodiutils.log_error = lambda *a, **k: None
    kodiutils.get_setting = lambda k, default="": SETTINGS.get(k, default)
    kodiutils.set_setting = SETTINGS.__setitem__
    auth.api_base = lambda: "https://api.example"
    hosts.tenant = hosts.product = lambda: "frndlytv"

    def use(service, stored=None):
        FILES.clear(); SETTINGS.clear()
        if stored:
            FILES["session.json"] = dict(stored)
        sys.modules["requests"].get = service.get
        sys.modules["requests"].post = service.post
        return auth.Session()

    # 1. Claiming a code signs in the session that asked for it.
    service = Service(claimed_after=1)
    s = use(service)
    code, lifetime, interval = s.request_code()
    check((code, interval) == ("0420", 10), "the code keeps its leading zero", (code, interval))
    check("session_id" not in FILES["session.json"], "nothing is stored before it is claimed")
    check(s.poll_code(code) is False and not s.signed_in, "an unclaimed code is not a sign-in")
    check(s.poll_code(code) is True and auth.Session().signed_in, "a claimed one is, and is kept")
    check(FILES["session.json"]["session_id"] == "ANON-1", "on the session that asked for it")
    check({x[1] for x in service.sent[1:]} == {"ANON-1"}, "which every call used", service.sent)
    check(service.sent[-1][2] == {"token": "0420", "login_mode": 1}, "sent as captured")

    # 2. How long a code lasts does not depend on this box's clock.
    real = time.time
    auth.time.time = lambda: 0.0
    left = use(Service()).request_code()[1]
    check(left == 1800, "a wrong clock does not change the time left", left)
    auth.time.time = real
    check(use(Service(expiry=None)).request_code()[1] == auth.CODE_LIFETIME,
          "no expiry falls back to half an hour")

    # 3. A lapsed session with no password is forgotten, but only once the
    #    service confirms it.
    signed = {"box_id": "B", "session_id": "S", "user_id": "7", "email": "v"}
    for alive, kept in ((False, False), (True, True)):
        s = use(Service(alive=alive), signed)
        try:
            s.refresh(); raised = False
        except auth.AuthError:
            raised = True
        check(raised and auth.Session().signed_in is kept,
              "a refused session that is %s is %s" % (("dead", "forgotten"), ("still good", "kept"))[alive])
        check(FILES["session.json"]["box_id"] == "B", "and the device id survives")
    s = use(Service(), signed)
    FILES["session.json"]["session_id"] = "NEWER"
    s.refresh()
    check(s.session_id == "NEWER", "a newer sign-in by another process is taken over")
    check(auth.Session().signed_in, "and not wiped")

    # 4. The screen: claimed, given up, run out.
    import default

    class Monitor(object):
        back_at = None

        def waitForAbort(self, secs=0):
            clock[0] += secs
            if self.back_at is not None and clock[0] >= self.back_at:
                WINDOWS[-1].onAction(types.SimpleNamespace(getId=lambda: 92))
            return False

    clock = [0.0]
    default.xbmc.Monitor = Monitor
    default.time = types.SimpleNamespace(monotonic=lambda: clock[0],
                                         strftime=time.strftime, localtime=time.localtime)
    kodiutils.localize = lambda n: {30057: "{url} {code}", 30059: "scan", 30060: "{time}"}.get(n, str(n))
    for screen in (default.CodeDialog, default.QrWindow):
        for what, after, back_at, want in (("claimed", 2, None, True), ("cancelled", 99, 25, False),
                                           ("run out", 99, None, None)):
            clock[0], Monitor.back_at, SHOWN[:] = 0.0, back_at, []
            service = Service(claimed_after=after)
            s = use(service)
            s.anonymous_token()
            got = default._wait_for_code(screen, s, "0420", 60, 10)
            polls = sum(1 for x in service.sent if x[0] == "auth/passcode/signin")
            check(got is want, "%s: a code that is %s answers %r" % (screen.__name__, what, want), got)
            check(polls <= 6 and SHOWN[-1] == "closed", "politely, and closes its window", polls)
        shown, drew = " ".join(SHOWN), any(x[0] == "auth/generate/qrcode" for x in service.sent)
        if screen is default.CodeDialog:
            check("0420" in shown and "watch.frndlytv.com/activate" in shown and not drew,
                  "the code and the address are on screen, and no QR is asked for")
        else:
            check("https://cdn.example/qr.png" in shown and "scan" in shown and "0:59" in shown
                  and "0420" not in shown, "the QR and the time left are on screen, and no code to type", SHOWN[:6])
    for bad in ("", "http://insecure.example/x.png"):
        service.qr = bad
        check(s.code_qr("0420") == "", "no QR from %r, and no error" % bad)

    # 5. Saved details for a different account do not outlive a code sign-in.
    drawn, notes = [], []
    default.route_root = lambda update=False: drawn.append("root")
    default._refresh = lambda: drawn.append("refresh")
    kodiutils.notify = lambda text, *a, **k: notes.append(text)
    kodiutils.ok_dialog = lambda *a, **k: notes.append("refused")
    default._wait_for_code = lambda screen, session, *a: (
        session._signed_in_as({"userId": 7, "email": "viewer@example.com"}) is not None)
    for saved, kept in (("Viewer@Example.com", True), ("other@example.com", False)):
        use(Service())
        SETTINGS.update(username=saved, password="pw")
        default._login_with_code(default.QrWindow)
        check(bool(SETTINGS["password"]) is kept, "a password saved for %s account is %s"
              % (("another", "dropped"), ("the same", "kept"))[kept])

    # 6. One Login: the prompt's order matches what each choice does, and the
    #    menu is redrawn whichever way it ends.
    did = []
    real_password = default._login_with_password
    default._login_with_password = lambda: did.append("password")
    default._login_with_code = lambda screen: did.append(screen.__name__)
    kodiutils.localize = lambda n: {30055: "Device Code", 30056: "Email / Password", 30062: "QR Code"}.get(n, str(n))
    offered = []
    for pick in ("Email / Password", "Device Code", "QR Code", None):
        default.xbmcgui.Dialog = lambda: types.SimpleNamespace(
            contextmenu=lambda rows: offered.append(rows) or (rows.index(pick) if pick else -1))
        for default.HANDLE in (1, -1):
            default.route_login()
    check(did == ["password"] * 2 + ["CodeDialog"] * 2 + ["QrWindow"] * 2, "each choice does what it says, backing out nothing", did)
    check(drawn == ["root", "refresh"] * 4, "the menu is redrawn from the menu and from settings", drawn)

    # 7. A password Friendly TV refuses is not kept.
    for refused in (True, False):
        use(Service())
        typed = iter(["viewer@example.com", "pw"])
        kodiutils.input_text = lambda *a, **k: next(typed)

        def sign_in(self, email, password):
            if refused:
                raise auth.AuthError("no")
            self.email = email
        auth.Session.sign_in = sign_in
        real_password()
        check(("password" in SETTINGS) is not refused, "a password that is %s is %s"
              % (("accepted", "kept"), ("refused", "not kept"))[refused], SETTINGS)

    # 8. Streams and devices: nothing is stopped or removed without a yes, what
    #    is asked about is what is acted on, and the list has the last word.
    from lib import api
    private = {"ip": "203.0.113.9", "postalCode": "90210"}
    streams = [{"streamPollKey": "P1", "boxId": "MINE", "deviceName": "Kodi", "createdTime": 1798862400000},
               {"streamPollKey": "P2", "boxId": "OTHER", "deviceName": "Roku", "deviceId": 9, "createdTime": 1798862400,
                "userLocation": private}]
    devices = [{"boxId": "MINE", "deviceId": 5, "isCurrentDevice": True, "loggedinTime": 3},
               {"boxId": "OLD", "deviceId": 5, "isCurrentDevice": False, "loggedinTime": 1},
               {"boxId": "NEW", "deviceId": 77, "isCurrentDevice": False, "loggedinTime": 0},
               {"boxId": "OTHER", "deviceId": 9, "isCurrentDevice": False, "loggedinTime": 2}]
    calls, rows, stubborn = [], [], [False]

    class Api(api.Api):
        def _call(self, method, where, retry=True, **kw):
            path = where.split("/service/api/")[1]
            if path == "v1/stream/active/sessions":
                return {"response": list(streams)}
            if path == "auth/linked/devices/list":
                return {"response": list(devices)}
            calls.append((method, path, kw))
            if not stubborn[0]:
                streams[:] = [x for x in streams if x["streamPollKey"] != (kw.get("files") or {}).get("poll_key", (0, 0))[1]]
                devices[:] = [x for x in devices if x["boxId"] != (kw.get("json") or {}).get("box_id")]
            return {"status": True}

    client = Api(types.SimpleNamespace(box_id="MINE", session_id="S"))
    default._client = lambda quiet=False: client
    real_add_dir, tagged = default.add_dir, []
    default.xbmcgui.ListItem = lambda label="": types.SimpleNamespace(setArt=lambda a: None)
    default.xbmcplugin.addDirectoryItem = lambda *a, **k: None
    default._plot = lambda item, text: tagged.append(text)
    real_add_dir("a", "b", plot="folder")
    real_add_dir("a", "b", plot="button", folder=False)
    check(tagged == ["folder"], "a row that only does something carries no video information", tagged)
    default.add_dir = lambda label, target, art=None, plot="", folder=True: rows.append((label, target, plot, folder))
    default.finish = lambda *a, **k: None
    default.route_sessions()
    text = str(rows)
    check("203.0.113" not in text and "90210" not in text, "no IP address or postal code reaches the screen")
    check("P2" not in text and "OTHER" not in text, "nor a poll key or device id the log would keep")
    stop = [r for r in rows if r[0].startswith("Roku")][0]
    check("stop_stream" in stop[1] and stop[3] is False, "another device's stream can be picked", stop)

    default._refresh = lambda: None
    for yes in (False, True):
        kodiutils.yesno = lambda *a, **k: yes
        default.route_stop_stream(default._mark("P2"))
    check(calls == [("POST", "v1/stream/session/end", {"files": {"poll_key": (None, "P2")}})],
          "one yes stops that stream, a no stops nothing", calls)
    default.route_stop_stream(default._mark("P2"))
    check(len(calls) == 1, "one that has already gone is left alone")

    check(not any("evice" in r[0] for r in rows), "devices are not in this list", rows)

    # The dialog comes back after each choice, so each run ends by backing out.
    offered, picks = [], []

    def select(heading, labels):
        offered.append(labels)
        return picks.pop(0) if picks else -1

    def devices_dialog(*choices):
        calls[:], offered[:], notes[:], picks[:] = [], [], [], list(choices)
        default.route_devices()

    default.xbmcgui.Dialog = lambda: types.SimpleNamespace(select=select)
    devices_dialog()
    check([r.split("  -  ")[0] for r in offered[0]]
          == ["This Kodi", "Roku", "Web browser or Kodi", "TV or other device (type 77)"],
          "a kind seen playing is named, then the known ones, then its number", offered)
    check("OTHER" not in str(offered) and not calls, "backing out does nothing", calls)
    devices_dialog(0)
    check(not calls and notes == ["refused"], "this Kodi cannot remove itself", calls)
    kodiutils.yesno = lambda *a, **k: False
    devices_dialog(2)
    check(not calls, "a no removes nothing")
    kodiutils.yesno = lambda *a, **k: True
    devices_dialog(2)
    check(calls == [("POST", "auth/delink/device", {"json": {"box_id": "OLD", "device_type": 5}})]
          and notes == ["Device removed"], "a yes removes the one that was picked", calls)
    check([len(x) for x in offered] == [4, 3], "and the list comes back without it", offered)
    stubborn[0] = True
    devices_dialog(1)
    check(notes == ["refused"], "success is not claimed while it is still listed", notes)

    print("\n%s" % ("%d FAILED" % len(FAILED) if FAILED else "all sign-in checks passed"))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
