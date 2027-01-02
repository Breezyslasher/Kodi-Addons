#!/usr/bin/env python3
"""Does Friendly TV still answer the way plugin.video.frndlytv expects?

Drives the add-on's own lib/ code (auth, api, parse) against the live service
with Kodi stubbed, as a guest. It needs no account and is given none: a guest
session, a sign-in code and its QR, the poll that waits for one, the request
that removes a device (for a device nobody has), Home's rows, the live channel
line-up, the guide, search and a details page.

What does need an account -- signing in, its packages, devices and streams,
and playing a channel -- is checked by the add-on itself, with the viewer's
own sign-in: Settings -> Account -> Test connection (lib/selftest.py).

Prints no codes, session ids or URLs. Exits non-zero on any failure.

    python3 plugin.video.frndlytv/tools/smoke_test.py
"""

import os
import re
import sys
import tempfile
import time
import types
import uuid

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)

PROFILE = tempfile.mkdtemp(prefix="frndly-profile-")
SETTINGS = {}
failures = []


# -- Kodi, stubbed --------------------------------------------------------------

def _mod(name):
    module = types.ModuleType(name)
    sys.modules[name] = module
    return module


xbmc = _mod("xbmc")
xbmc.LOGDEBUG, xbmc.LOGINFO, xbmc.LOGWARNING, xbmc.LOGERROR = 0, 1, 2, 3
xbmc.log = lambda message, level=1: None
xbmc.getInfoLabel = lambda label: ""
xbmc.getCondVisibility = lambda condition: False
xbmc.executebuiltin = lambda command, wait=False: None


class Addon(object):
    def __init__(self, addon_id=None):
        pass

    def getAddonInfo(self, key):
        return {"id": "plugin.video.frndlytv", "name": "Friendly TV", "profile": PROFILE,
                "path": ADDON, "version": "0"}.get(key, "")

    def getSetting(self, key):
        return SETTINGS.get(key, "")

    def setSetting(self, key, value):
        SETTINGS[key] = value

    def getLocalizedString(self, string_id):
        return ""


_mod("xbmcaddon").Addon = Addon


class Dialog(object):
    def __getattr__(self, name):
        return lambda *a, **k: None


xbmcgui = _mod("xbmcgui")
xbmcgui.Dialog = Dialog
xbmcgui.NOTIFICATION_INFO, xbmcgui.NOTIFICATION_WARNING, xbmcgui.NOTIFICATION_ERROR = "info", "warning", "error"
xbmcgui.INPUT_ALPHANUM, xbmcgui.ALPHANUM_HIDE_INPUT = 0, 2
xbmcgui.ListItem = type("ListItem", (object,), {"__init__": lambda self, *a, **k: None,
                                                 "__getattr__": lambda self, name: (lambda *a, **k: None)})
_mod("xbmcvfs").translatePath = lambda path: path
_mod("xbmcplugin")

sys.path.insert(0, ADDON)
from lib import api as api_mod  # noqa: E402
from lib import auth, kodiutils, parse  # noqa: E402


# -- reporting ------------------------------------------------------------------

# A requests error quotes the url it failed on, and some carry an id. This
# output goes to the job summary and into a public issue, so no exception
# text reaches either with a url left in it.
_URL = re.compile(r"https?://\S+")


def scrub(text, limit=200):
    return _URL.sub("<url>", str(text))[:limit]


def report(ok, name, detail):
    print("%s  %-34s %s" % ("OK  " if ok else "FAIL", name[:34], detail), flush=True)
    if not ok:
        failures.append(name)


def step(name, call):
    """Run one check; a check returns its detail line, or raises."""
    try:
        detail = call()
        report(True, name, detail)
        return True
    except Exception as exc:  # noqa: BLE001
        report(False, name, "%s: %s" % (type(exc).__name__, scrub(exc)))
        return False


def titles(items, key="title", n=3):
    return ", ".join(str(i.get(key) or "?") for i in items[:n])


# -- checks ---------------------------------------------------------------------

session = auth.Session()
api = api_mod.Api(session)
found = {}


def code():
    """A code to sign in with, and the session everything for a guest uses."""
    found["code"], lasts, every = session.request_code()
    assert found["code"].isalnum(), "not a code"
    return "%d characters, lasts %d min, asked about every %d s" % (
        len(found["code"]), lasts // 60, every)


def code_picture():
    url = session.code_qr(found["code"])
    assert url, "no QR image"
    image = requests.get(url, timeout=30)
    assert image.ok and image.content[:4] == b"\x89PNG", "not a PNG, HTTP %s" % image.status_code
    return "PNG, %d bytes" % len(image.content)


def code_wait():
    """Nobody has claimed it, and the service has to say so in the one way
    the add-on takes as "not yet". Any other answer is logged by poll_code."""
    said, log = [], kodiutils.log
    kodiutils.log = said.append
    try:
        claimed = session.poll_code(found["code"])
    finally:
        kodiutils.log = log
    assert not claimed, "signed in with a code nobody claimed"
    assert not said, scrub(said[0])
    return "not claimed yet, as expected"


def remove_device():
    """The request is still understood. It is for a device that does not
    exist, from a session that is not signed in, so it can remove nothing."""
    try:
        api.delink_device({"boxId": str(uuid.uuid4()), "deviceId": 5})
    except api_mod.ApiError as exc:
        assert "authorized" in str(exc), scrub(exc)
        return "refused for a guest, as expected"
    raise AssertionError("accepted from a guest")


def home():
    rows = api.home_rows()
    assert rows, "no rows on Home"
    names = [r.get("title") or r.get("name") or "?" for r in rows] if isinstance(rows[0], dict) else rows
    return "%d rows e.g. %s" % (len(rows), ", ".join(map(str, names[:4])))


def live():
    raw = api.live_channels()
    cards = [parse.card(c, api) for c in raw]
    playable = [c for c in cards if c and c.get("path")]
    assert playable, "no channel with a path, of %d" % len(raw)
    return "%d channels e.g. %s" % (len(playable), titles(playable))


def guide():
    channels = api.guide_channels()
    assert channels, "no guide channels"
    ids = [c.get("id") for c in channels if c.get("id")][:12]
    now = int(time.time() * 1000)
    body = api.guide(ids, now, now + 3 * 3600 * 1000)
    programmes = 0
    for row in (body if isinstance(body, list) else (body or {}).get("data") or []):
        programmes += len((row or {}).get("programs") or [])
    assert programmes or body, "no schedule for %d channels" % len(ids)
    return "%d channels; %d programmes in the next 3 h for the first %d" % (len(channels), programmes, len(ids))


def search():
    results = api.search("news")
    items = results if isinstance(results, list) else (results or {}).get("cards") or (results or {}).get("data") or []
    assert items, "no results for 'news'"
    cards = [parse.card(c, api) if isinstance(c, dict) and "target" in c else c for c in items]
    found["result"] = next((c for c in cards if isinstance(c, dict) and c.get("path")), None)
    return "%d results e.g. %s" % (len(items), titles([c for c in cards if isinstance(c, dict)]))


def details():
    result = found.get("result")
    assert result, "no search result with a path"
    got = api.details([result["path"]])
    assert got, "no details for %s" % result.get("title")
    return "details for %s" % result.get("title")


print("Friendly TV smoke test (the add-on's own lib/ code, Kodi stubbed)")
if step("guest session and a code", code):
    step("the code's QR", code_picture)
    step("waiting for the code", code_wait)
    step("removing a device", remove_device)
    step("Home rows", home)
    step("live channels", live)
    step("guide", guide)
    step("search", search)
    step("details page", details)
print("\n%s" % ("all ok" if not failures else "FAILED: " + ", ".join(failures)))
sys.exit(1 if failures else 0)
