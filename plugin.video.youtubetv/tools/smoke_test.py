#!/usr/bin/env python3
"""Does YouTube TV still answer the way plugin.video.youtubetv expects?

Drives the add-on's own lib/ code against the live service, with Kodi
stubbed (tools/checks/stubs). Two halves:

**Public -- needs nothing, always runs.** The part Google changes most
often and the part that broke playback every time it did:

- a page still names a player js, and that player can be fetched;
- the player declares a signatureTimestamp;
- the ``n`` transform can be found in today's player and solved by the
  built-in interpreter, without bailing. If this fails, every media url the
  add-on builds is answered with an empty-bodied 403;
- the interpreter still gives the answer a real box logged against player
  e937390a. That one tells "Google changed the player" apart from "the
  interpreter regressed". Skipped once Google stops serving that player.

**Signed in -- needs the YOUTUBETV_OAUTH secret.** A JSON object,
``{"client_id": ..., "client_secret": ..., "refresh_token": ...}``: the
Google API project the add-on signs in with and a refresh token from a
signed-in box. The add-on assembles it for you: Settings > Account >
"Export sign-in for the GitHub check" (shown at the Advanced settings level).
Skipped when unset. Then:

- the refresh token still trades for an access token;
- the guide parses into stations with airings;
- Home and the Library parse into named rows;
- search answers;
- ``player`` for whatever is on the first channel now: playable, with a SABR
  url and Widevine licence parameters. No media is fetched and no heartbeat
  is sent, so no stream slot is held.

``player`` is reported but does not fail the run when it is refused for a
reason: GitHub's runners are datacenter addresses outside any home area, and
YouTube TV may decline to play there for that alone. A response with no
``playabilityStatus`` at all does fail it -- that is the shape changing.

Prints no tokens, client secrets or signed urls. Exits non-zero on any
failure.

    python3 plugin.video.youtubetv/tools/smoke_test.py
"""

import json
import os
import re
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
ROOT = os.path.dirname(ADDON)

sys.path.insert(0, os.path.join(ROOT, "tools", "checks", "stubs"))
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, ADDON)

import requests  # noqa: E402

from lib import api, auth, epg, kodiutils, nsig, oauth  # noqa: E402

PROFILE = tempfile.mkdtemp(prefix="youtubetv-profile-")
kodiutils.profile_dir = lambda: PROFILE
LOG = []
kodiutils.log = lambda message, *a, **k: LOG.append(str(message))
kodiutils.log_error = kodiutils.log

# Captured on a real box (Kodi 21, Linux) against player e937390a: the value
# the player minted and the transform the interpreter gave, which the server
# accepted -- the stream played.
KNOWN_PLAYER = "e937390a"
KNOWN_IN, KNOWN_OUT = "VdQTX0FzKMA-LXBQnhu", "ZzOyllrl4pFTUg"
KNOWN_URL = ("https://tv.youtube.com/s/player/%s/player_ias_tce.vflset/"
             "en_US/base.js" % KNOWN_PLAYER)
# Any value of the shape the server mints works for "does it solve".
PROBE = "UQpyO2dm0XQSunbyNa"
_B64URL = re.compile(r"^[A-Za-z0-9_-]+$")

failures = []


# -- reporting ------------------------------------------------------------------

def report(state, name, detail):
    print("%-4s  %-30s %s" % (state, name[:30], detail), flush=True)
    if state == "FAIL":
        failures.append(name)


def step(name, call):
    """Run one check. A check returns its detail line, or a (state, detail)
    pair to report something other than OK, or raises."""
    try:
        result = call()
    except Exception as exc:  # noqa: BLE001
        report("FAIL", name, "%s: %s" % (type(exc).__name__, str(exc)[:240]))
        if os.environ.get("SMOKE_DEBUG"):
            traceback.print_exc()
        return False
    state, detail = result if isinstance(result, tuple) else ("OK", result)
    report(state, name, detail)
    return state != "FAIL"


def mask(value):
    """Keep a secret out of the run's log. To stderr: stdout is tee'd into
    the step summary and, on a scheduled failure, a public issue."""
    if value and os.environ.get("GITHUB_ACTIONS"):
        print("::add-mask::%s" % value, file=sys.stderr, flush=True)


# -- public ---------------------------------------------------------------------

STATE = {}


def check_page():
    boot = api.refresh_bootstrap(requests.Session())
    if not boot.get("js_url"):
        named = [line for line in LOG if line.startswith("bootstrap:")]
        raise AssertionError("no page names a player js (%s)"
                             % "; ".join(named[-4:]))
    STATE["boot"] = boot
    return "player named by the page: %s" % boot["js_url"].split("/")[3]


def check_player():
    player_id, js = api.player_js(requests.Session())
    STATE["player"] = (player_id, js)
    fetched = [line for line in LOG if line.startswith("player js:")]
    variant = fetched[-1].split("/")[6] if fetched else "?"
    return "%s, %s, %d KB" % (player_id, variant, len(js) // 1024)


def check_sts():
    player_id, js = STATE["player"]
    found = api._STS_IN_PLAYER.search(js)
    if not found:
        raise AssertionError("player %s declares no signatureTimestamp"
                             % player_id)
    return "%s declares %s" % (player_id, found.group(1))


def check_n():
    player_id, js = STATE["player"]
    started = time.time()
    try:
        result = nsig.solve(js, PROBE, player_id)
    except nsig.NsigError as exc:
        why = [line for line in LOG if line.startswith("nsig:")]
        raise AssertionError("%s -- %s" % (exc, " | ".join(why[-2:])[:300]))
    if result == PROBE or not _B64URL.match(result):
        raise AssertionError("an implausible answer: %r" % result)
    return "%s -> %s in %.1fs" % (PROBE, result, time.time() - started)


def check_signature():
    """The url signature can be found and run. Not proof it is right --
    nothing public can say that -- but a player change that hides the site
    fails here the morning it ships."""
    from lib import cipher
    player_id, js = STATE["player"]
    signer = cipher.transform(js, player_id)
    probe = "AOq0QJ8wRgIhAKmvW2bJZ9Vv7yJ5o3VdR0Kz1iG0bQ5nC1qJ7mW8xY2zAiEA"
    signed = signer(probe) if callable(signer) else cipher.apply(signer, probe)
    if not signed or signed == probe or abs(len(signed) - len(probe)) > 4:
        raise AssertionError("an implausible signature: %r" % signed)
    how = "run under js2py" if callable(signer) else "read as a plan"
    return "%d chars -> %d chars, %s" % (len(probe), len(signed), how)


def check_known_n():
    reply = requests.get(KNOWN_URL, timeout=30,
                         headers={"User-Agent": api.UA})
    if reply.status_code != 200:
        return ("SKIP", "player %s is no longer served (HTTP %d)"
                % (KNOWN_PLAYER, reply.status_code))
    result = nsig.solve(reply.text, KNOWN_IN, KNOWN_PLAYER)
    if result != KNOWN_OUT:
        raise AssertionError("%s -> %s, a box got %s"
                             % (KNOWN_IN, result, KNOWN_OUT))
    return "%s -> %s, as a box got" % (KNOWN_IN, result)


# -- signed in ------------------------------------------------------------------

def sign_in(blob):
    try:
        creds = json.loads(blob)
    except ValueError:
        raise AssertionError("YOUTUBETV_OAUTH is not JSON")
    for key in ("client_id", "client_secret", "refresh_token"):
        if not creds.get(key):
            raise AssertionError("YOUTUBETV_OAUTH has no %s" % key)
    mask(creds["client_secret"])
    mask(creds["refresh_token"])
    token = oauth.refresh(creds["client_id"], creds["client_secret"],
                          creds["refresh_token"])
    mask(token.get("access_token"))
    kodiutils.get_setting = (
        lambda key, default="": {"oauth_client_id": creds["client_id"],
                                 "oauth_client_secret": creds["client_secret"]}
        .get(key, default))
    oauth.save(token, client_name=api.OAUTH_CLIENT_NAME)
    STATE["client"] = api.Api()
    return "access token for %d s, as %s" % (int(token.get("expires_in") or 0),
                                            auth.client_name())


def check_guide():
    stations = epg.parse_epg(STATE["client"].epg(hours=2))
    if not stations:
        raise AssertionError("the guide parsed to no stations")
    now = time.time() * 1000
    on_now = []
    for station in stations:
        for airing in station.airings:
            if airing.video_id and (airing.on_air or (
                    (airing.start_ms or 0) <= now < (airing.end_ms or 0))):
                on_now.append((station, airing))
                break
    STATE["on_now"] = on_now
    with_art = sum(1 for s in stations for a in s.airings if a.art)
    airings = sum(len(s.airings) for s in stations)
    if not on_now:
        raise AssertionError("%d stations, none with a playable airing now"
                             % len(stations))
    return ("%d stations, %d airings (%d with art), %d on now"
            % (len(stations), airings, with_art, len(on_now)))


def _rows(fetch, what):
    page = fetch()
    sections = epg.page_shelves(page) or epg.any_rows(page)
    if not sections:
        raise AssertionError("%s parsed to no rows: %s"
                             % (what, epg.describe(page)[:200]))
    return "%d row(s): %s" % (len(sections), ", ".join(
        "%s (%d)" % (s.title, len(s.items)) for s in sections[:4]))


def check_home():
    return _rows(STATE["client"].home, "Home")


def check_library():
    """Read the way default._library_sections reads it: curated rows or the
    filter grid, and when the TV client sends neither -- which it does on a
    real account -- named rows found by shape. The first version of this
    check asked for curated rows alone and failed a Library the add-on
    lists perfectly well."""
    page = STATE["client"].library()
    rows, filters = epg.parse_library(page)
    how = "rows and filters"
    if not rows and not filters:
        rows, how = epg.any_rows(page), "by shape (no known container)"
    if not rows and not filters:
        raise AssertionError("the Library parsed to nothing: %s"
                             % epg.describe(page)[:200])
    return "%d row(s), %d filter(s), %s: %s" % (
        len(rows), len(filters or []), how,
        ", ".join("%s (%d)" % (r.title, len(r.items)) for r in rows[:4]))


def check_search():
    items = epg.parse_search(STATE["client"].search("news"))
    if not items:
        raise AssertionError("search for 'news' parsed to nothing")
    return "%d result(s): %s" % (len(items), ", ".join(
        i.title for i in items[:3]))


def check_player_call():
    station, airing = STATE["on_now"][0]
    try:
        response = STATE["client"].player(airing.video_id, api.new_cpn())
    except api.NotPlayable as exc:
        return ("NOTE", "%s: refused (%s) -- expected from a datacenter "
                "address, not counted" % (station.name, str(exc)[:120]))
    streaming = response.get("streamingData") or {}
    missing = [what for what, ok in (
        ("serverAbrStreamingUrl", streaming.get("serverAbrStreamingUrl")),
        ("drmParams", streaming.get("drmParams")),
        ("adaptiveFormats", streaming.get("adaptiveFormats")),
    ) if not ok]
    if missing:
        raise AssertionError("%s: playable but missing %s"
                             % (station.name, ", ".join(missing)))
    return "%s: OK, %d formats, SABR and Widevine present" % (
        station.name, len(streaming["adaptiveFormats"]))


def main():
    print("-- public: the player and n --")
    if step("a page names a player", check_page) and \
            step("player js", check_player):
        step("signatureTimestamp", check_sts)
        step("n on today's player", check_n)
        step("signature on today's player", check_signature)
    step("n on player %s" % KNOWN_PLAYER, check_known_n)

    blob = os.environ.get("YOUTUBETV_OAUTH", "")
    print("-- signed in --")
    if not blob:
        print("SKIP  YOUTUBETV_OAUTH not set; the signed-in checks need it")
    elif step("token refresh", lambda: sign_in(blob)):
        if step("guide", check_guide):
            step("player (live)", check_player_call)
        step("home", check_home)
        step("library", check_library)
        step("search", check_search)

    print("\n%s" % ("all passed" if not failures
                    else "FAILED: %s" % ", ".join(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
