"""The test of the connection (Settings > Test connection): does the add-on
work here, with these settings?

It uses the add-on's own API functions and changes nothing. It is kept light
(one page of videos, one video, the live channels: no long lists). The report
holds counts, HTTP codes and the type names of errors only: no titles, no
addresses. The full errors go to Kodi's log. No dialogs here."""

import platform
import time

import requests
import xbmc
import xbmcaddon

from lib import kodiutils as ku
from lib.api import CHANNEL_TITLE, NasaPlus

ADDON_ID = "plugin.video.nasa"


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
    report.note("NASA+ %s" % version_of(ADDON_ID))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("InputStream Adaptive %s (used: %s), requests %s" % (
        version_of("inputstream.adaptive"), "yes" if ku.get_setting_bool("use_isa", False) else "no",
        version_of("script.module.requests")))
    report.note("Widevine: not needed (clear HLS)")
    report.note("")
    log = ku.log if ku.get_setting_bool("debug_log") else (lambda m: None)
    api = NasaPlus(log=log)
    try:
        videos = report.step("Videos", lambda: check_videos(api))
        if videos:
            video = report.step("Video details", lambda: check_details(api, videos[0]))
            if video:
                report.step("Video stream", lambda: check_stream(api, video["meta"]["video-url"]))
        channels = report.step("Live channels", lambda: check_live(api))
        if channels:
            report.step("Live stream", lambda: check_stream(api, channels[0]["url"]))
        report.step("Scheduled events", lambda: check_events(api))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed
                else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_videos(api):
    items, more = api.videos(1)                 # one page only
    if not items:
        raise RuntimeError("no videos")
    return items, "%d on the first page%s" % (len(items), ", more pages" if more else "")


def check_details(api, video):
    v = api.video(video["id"])
    if not (v.get("meta") or {}).get("video-url"):
        raise RuntimeError("no video address in the details")
    return v, "details arrive"


def check_stream(api, url):
    """The address the add-on hands Kodi (one variant, Maximum quality
    setting) and one GET of it; not played."""
    heights = (0, 1080, 720, 480)
    url = api.stream_url(url, heights[min(3, max(0, ku.get_setting_int("max_quality", 0)))])
    r = api.s.get(url, timeout=20)
    if r.status_code != 200:
        raise requests.HTTPError("playlist", response=r)
    if not r.text.startswith("#EXTM3U"):
        raise RuntimeError("the answer is not an HLS playlist")
    return True, "HLS %s, %d" % ("master" if "#EXT-X-STREAM-INF" in r.text else "playlist", r.status_code)


def check_live(api):
    channels = api.live()
    if not channels:
        raise RuntimeError("no live channels")
    if channels[0]["title"] != CHANNEL_TITLE:
        raise RuntimeError("the 24/7 channel is not listed")
    return channels, "the 24/7 channel and %d events on now" % (len(channels) - 1)


def check_events(api):
    # None scheduled is a normal answer: count only
    return True, "%d coming up" % len(api.events())
