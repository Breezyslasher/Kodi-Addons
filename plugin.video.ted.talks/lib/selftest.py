"""The test of the connection (Settings > Test connection): does the add-on
work here, with these settings?

It uses the add-on's own API functions and changes nothing (no account, no
watch history). The report holds counts, HTTP codes and the type names of
errors only: no talk titles, no speakers, no addresses. The full errors go to
Kodi's log. No dialogs here."""

import platform
import time

import requests
import xbmc
import xbmcaddon

from lib import kodiutils as ku
from lib.api import Ted, pick_streams

ADDON_ID = "plugin.video.ted.talks"
CERTIFI_NEEDED = "2026.11.20"   # addon.xml's script.module.certifi
TALKS_TO_TRY = 5                # newest talks looked at for one TED itself streams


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
    report.note("TED Talks %s" % version_of(ADDON_ID))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("InputStream Adaptive %s (used: %s), requests %s" % (
        version_of("inputstream.adaptive"), "yes" if ku.get_setting_bool("use_isa", True) else "no",
        version_of("script.module.requests")))
    report.note("certifi %s (needs %s), YouTube %s" % (version_of("script.module.certifi"), CERTIFI_NEEDED,
                                                       version_of("plugin.video.youtube")))
    report.note("Widevine: not needed (clear HLS and MP4)")
    report.note("")
    log = ku.log if ku.get_setting_bool("debug_log") else (lambda m: None)
    lang = (xbmc.getLanguage(xbmc.ISO_639_1) or "en").lower() if ku.get_setting_bool("own_language") else "en"
    api = Ted(log=log, language=lang)
    try:
        talks = report.step("Newest talks", lambda: check_newest(api))
        report.step("Topics", lambda: check_topics(api))
        if talks:
            player = report.step("Talk details", lambda: check_details(api, talks))
            if player:
                report.step("Talk stream", lambda: check_stream(api, player))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed
                else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_newest(api):
    talks, cursor = api.newest()
    talks = [t for t in talks if t.get("slug")]
    if not talks:
        raise RuntimeError("no talks")
    return talks, "%d on the first page%s" % (len(talks), ", more pages" if cursor else "")


def check_topics(api):
    topics = api.topics()
    if not topics:
        raise RuntimeError("no topics")
    return topics, "%d topics" % len(topics)


def check_details(api, talks):
    """The player data of the first talk TED streams itself (the newest can
    be on YouTube only until TED's own copy is ready)."""
    youtube = 0
    for talk in talks[:TALKS_TO_TRY]:
        player = api.player(talk["slug"])
        hls, mp4 = pick_streams(player)
        if hls or mp4:
            return player, "player data arrives%s" % (", %d on YouTube only skipped" % youtube if youtube else "")
        youtube += 1
    raise RuntimeError("none of the newest %d talks has a TED stream" % min(len(talks), TALKS_TO_TRY))


def check_stream(api, player):
    """The address play() would hand Kodi, and one GET of it; not played."""
    hls, mp4 = pick_streams(player)
    use_hls = ku.get_setting_bool("use_isa", True) and hls
    url = hls if use_hls else (mp4 or hls)
    r = api.s.get(url, timeout=20, stream=True)
    try:
        if r.status_code != 200:
            raise requests.HTTPError("stream", response=r)
        if url == mp4:
            return True, "MP4, %d" % r.status_code
        body = r.text
    finally:
        r.close()
    if not body.startswith("#EXTM3U"):
        raise RuntimeError("the answer is not an HLS playlist")
    return True, "HLS %s, %d" % ("master" if "#EXT-X-STREAM-INF" in body else "playlist", r.status_code)
