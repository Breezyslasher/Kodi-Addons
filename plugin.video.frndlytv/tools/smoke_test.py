#!/usr/bin/env python3
"""Does Friendly TV still answer the way plugin.video.frndlytv expects?

Drives the add-on's own lib/ code (auth, api, parse, playback) against the
live service with Kodi stubbed: the two-step sign-in, Home's rows, the live
channel line-up, the guide, search, a details page, and one live stream --
the manifest must answer, and the stream slot is given straight back
(Friendly TV caps concurrent streams per account; the slot is released in a
finally block even when a check fails).

Signs in with the repository owner's account from the environment
(FRNDLY_EMAIL / FRNDLY_PASSWORD, Actions secrets given to this check only).
Prints no credentials, session ids, poll keys or signed URLs. Skips (exit 0)
when the secrets are not set. Runs on GitHub's runners (endpoint-checks.yml);
the cloud dev container cannot reach Friendly TV. Exits non-zero on any
failure.

    python3 plugin.video.frndlytv/tools/smoke_test.py
"""

import os
import re
import sys
import tempfile
import time
import traceback
import types
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
EMAIL = os.environ.get("FRNDLY_EMAIL", "")
PASSWORD = os.environ.get("FRNDLY_PASSWORD", "")
if not (EMAIL and PASSWORD):
    print("FRNDLY_EMAIL / FRNDLY_PASSWORD not set; skipping")
    sys.exit(0)

PROFILE = tempfile.mkdtemp(prefix="frndly-profile-")
SETTINGS = {"username": EMAIL, "password": PASSWORD}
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
from lib import auth, parse, playback  # noqa: E402


# -- reporting ------------------------------------------------------------------

# A requests error quotes the url it failed on, and a Friendly TV manifest
# url carries a signed token. This output goes to the job summary and into a
# public issue, so no exception text reaches either with a url left in it.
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


def sign_in():
    session.anonymous_token()
    session.sign_in(EMAIL, PASSWORD)
    assert session.signed_in, "no session after sign-in"
    return "anonymous token, then signed in"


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
    found["channel"] = playable[0]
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


def stream():
    channel = found.get("channel")
    assert channel, "no live channel to play"
    response = api.stream(channel["path"])
    poll_key = (response.get("sessionInfo") or {}).get("streamPollKey") or ""
    try:
        picked = playback._pick(response.get("streams"))  # pylint: disable=protected-access
        if not picked:
            said = str((response.get("streamStatus") or {}).get("message") or "")
            # Every stream on the account in use (the owner watching): not
            # the add-on's fault, and nothing to check this time.
            if "stream" in said.lower() and ("limit" in said.lower() or "concurren" in said.lower()):
                return "account busy (%s); skipped" % said[:80]
            raise AssertionError("no playable stream: %s" % said[:120])
        url = picked.get("url") or ""
        manifest = requests.get(url, headers={"User-Agent": auth.USER_AGENT, "Origin": auth.ORIGIN,
                                              "Referer": auth.ORIGIN + "/"}, timeout=30)
        head = manifest.text.lstrip()[:200]
        assert manifest.ok and ("<MPD" in head or head.startswith("<?xml") or head.startswith("#EXTM3U")), \
            "manifest HTTP %s" % manifest.status_code
        return "%s: %s manifest from %s, %s licence" % (
            channel.get("title"), picked.get("streamType") or "?", urllib.parse.urlsplit(url).netloc,
            "with" if picked.get("licenseUrl") or picked.get("keyDelivery") or "widevine" in str(picked).lower() else "no")
    finally:
        if poll_key:
            try:
                api.end_session(poll_key)
                print("      stream slot given back", flush=True)
            except Exception as exc:  # noqa: BLE001
                report(False, "give the stream slot back",
                       "%s: %s" % (type(exc).__name__, scrub(exc, 120)))


print("Friendly TV smoke test (the add-on's own lib/ code, Kodi stubbed)")
if step("sign in", sign_in):
    step("Home rows", home)
    step("live channels", live)
    step("guide", guide)
    step("search", search)
    step("details page", details)
    step("play a live channel", stream)
print("\n%s" % ("all ok" if not failures else "FAILED: " + ", ".join(failures)))
sys.exit(1 if failures else 0)
