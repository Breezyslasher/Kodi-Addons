"""The test of the connection (Settings > Test connection): does the add-on
work here, with these settings?

It uses the add-on's own API functions and changes nothing: the saved state
(the TV-provider sign-in) is read, never saved, and only a FREE episode is
asked for, so no provider token is requested. The report holds counts, HTTP
codes and the type names of errors only: no show or episode names, no
provider, no addresses. The full errors go to Kodi's log. No dialogs here."""

import copy
import platform
import time

import requests
import xbmc
import xbmcaddon

from lib import kodiutils as ku
from lib.api import AdultSwim, VideoGone
from lib.tve import Tve

ADDON_ID = "plugin.video.aswim"
STATE_FILE = "state.json"
SHOWS_TO_TRY = 15       # shows looked at for one with a free episode


class Canceled(Exception):
    pass


def reason(exc):
    """What the report says about a failure: our own short reasons, an HTTP
    code, or the type of the error."""
    if type(exc) is RuntimeError:
        return "%s" % exc
    code = getattr(getattr(exc, "response", None), "status_code", None)
    return "%s %s" % (type(exc).__name__, code) if code else type(exc).__name__


class Report(object):
    def __init__(self, on_step):
        self.lines, self.failed, self.on_step = [], 0, on_step

    def note(self, text):
        self.lines.append(text)

    def step(self, name, function):
        """function returns (result, short text). Returns the result, or
        None when it failed."""
        if not self.on_step(name):
            raise Canceled
        start = time.monotonic()
        try:
            result, text = function()
        except Canceled:
            raise
        except Exception as exc:  # noqa: BLE001  every failure is a line of the report
            # The full error goes to the log only: it can hold private data.
            xbmc.log("[%s] test, %s: %s %s" % (ADDON_ID, name, type(exc).__name__, exc), xbmc.LOGWARNING)
            self.failed += 1
            self.lines.append("[COLOR red]FAIL[/COLOR]  %s: %s" % (name, reason(exc)))
            return None
        spent = time.monotonic() - start
        self.lines.append("[COLOR limegreen]OK[/COLOR]  %s: %s (%.1f s)" % (name, text, spent))
        return result


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo("version")
    except RuntimeError:
        return "not installed"


def run(on_step):
    """Returns (number of failures, text). on_step(name) shows the
    progress; it returns False to stop."""
    report = Report(on_step)
    report.note("Adult Swim %s" % version_of(ADDON_ID))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("InputStream Adaptive %s (used: %s), requests %s" % (
        version_of("inputstream.adaptive"), "yes" if ku.get_setting_bool("use_isa", True) else "no",
        version_of("script.module.requests")))
    report.note("Widevine: not needed (AES-128 HLS)")
    report.note("")
    log = ku.log if ku.get_setting_bool("debug_log") else (lambda m: None)
    # A copy of the saved state: this test never saves it.
    api = AdultSwim(state=copy.deepcopy(ku.read_json(STATE_FILE, {}) or {}), log=log)
    try:
        report.step("TV provider sign-in", lambda: check_signin(api))
        shows = report.step("Shows", lambda: check_shows(api))
        if shows:
            episodes = report.step("Free episodes", lambda: check_episodes(api, shows))
            if episodes:
                episode = report.step("Episode details", lambda: check_details(api, episodes))
                if episode:
                    report.step("Episode stream", lambda: check_stream(api, episode))
        streams = report.step("Live streams", lambda: check_live(api))
        if streams:
            report.step("Live stream address", lambda: check_live_stream(api, streams[0]))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed
                else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_signin(api):
    # Reads the saved sign-in only: no call to Adobe, no new token.
    tve = Tve(api.state, api.page_scripts, log=api.log)
    return tve.signed_in(), "signed in" if tve.signed_in() else "not signed in, free episodes only"


def check_shows(api):
    shows = api.shows()
    if not shows:
        raise RuntimeError("no shows")
    return shows, "%d shows" % len(shows)


def check_episodes(api, shows):
    """The free episodes of the first show that has some (free only, even
    when signed in: a locked one would ask for a provider token)."""
    for looked, show in enumerate(shows[:SHOWS_TO_TRY], 1):
        episodes = api.episodes(show["url"], free_only=True)
        if episodes:
            return episodes, "%d in one show (%d shows looked at)" % (len(episodes), looked)
    raise RuntimeError("no free episode in the first %d shows" % min(len(shows), SHOWS_TO_TRY))


def check_details(api, episodes):
    """The NGTV media of a free episode (one still listed but removed is
    skipped)."""
    gone = 0
    for episode in episodes[:3]:
        try:
            media = api.media(api.media_id(episode["id"]))
        except VideoGone:
            gone += 1
            continue
        variants = ((media.get("media") or {}).get("desktop") or {})
        if not variants:
            raise RuntimeError("no stream variants")
        return episode, "%d stream variants%s" % (len(variants), ", %d gone skipped" % gone if gone else "")
    raise RuntimeError("the episodes looked at are gone")


def check_stream(api, episode):
    # token_params=None: a free episode only, never a provider token.
    url, _media, headers = api.stream(episode["id"], None)
    return manifest(api.s, url, headers)


def check_live(api):
    streams = api.live_streams()
    if not streams:
        raise RuntimeError("no live streams")
    return streams, "%d streams" % len(streams)


def check_live_stream(api, stream):
    return manifest(api.s, api.live_url(stream["stream"]))


def manifest(session, url, headers=None):
    """One GET of a playlist, as the player would make it; not played."""
    r = session.get(url, headers=headers, timeout=20)
    if r.status_code != 200:
        raise requests.HTTPError("playlist", response=r)
    if not r.text.startswith("#EXTM3U"):
        raise RuntimeError("the answer is not an HLS playlist")
    return True, "HLS %s, %d" % ("master" if "#EXT-X-STREAM-INF" in r.text else "playlist", r.status_code)
