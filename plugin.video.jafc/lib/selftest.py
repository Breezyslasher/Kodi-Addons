"""The test of the connection (Settings > Test connection): does the add-on
work here, with these settings?

It uses the add-on's own API functions and changes nothing (no account, no
watch history; at most the catalogue cache the add-on keeps anyway). The
report holds counts, HTTP codes and the type names of errors only: no film
titles, no addresses. The full errors go to Kodi's log. No dialogs here."""

import platform
import time

import requests
import xbmc
import xbmcaddon

from lib import kodiutils as ku
from lib.api import KINDS, Jafc

ADDON_ID = "plugin.video.jafc"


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
    report.note("Japanese Animated Film Classics %s" % version_of(ADDON_ID))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("requests %s; plain HLS, no InputStream add-on or Widevine needed"
                % version_of("script.module.requests"))
    report.note("")
    log = ku.log if ku.get_setting_bool("debug_log") else (lambda m: None)
    api = Jafc(cache_dir=ku.profile_dir(), log=log)
    try:
        films = report.step("Films", lambda: check_films(api))
        report.step("Categories", lambda: check_categories(api))
        if films:
            film = report.step("Film details", lambda: check_details(api, films[0]))
            if film:
                report.step("Film stream", lambda: check_stream(api, film))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed
                else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_films(api):
    films, more = api.works(1, order="year_asc")
    if not films:
        raise RuntimeError("no films")
    return films, "%d on the first page%s" % (len(films), ", more pages" if more else "")


def check_categories(api):
    rows = api.categories(KINDS[0])
    if not rows:
        raise RuntimeError("no categories")
    return rows, "%d genres" % len(rows)


def check_details(api, film):
    details = api.film(film["id"])
    if not details.get("title") and not details.get("original"):
        raise RuntimeError("no title in the answer")
    return details, "details arrive%s" % (", English subtitles" if details.get("english") else "")


def check_stream(api, film):
    """The stream address the add-on hands Kodi, and one GET of it; not
    played."""
    url, english = api.stream(film["id"], english=ku.get_setting_bool("english", True))
    r = api.session.get(url, timeout=30)
    if r.status_code != 200:
        raise requests.HTTPError("playlist", response=r)
    if not r.text.startswith("#EXTM3U"):
        raise RuntimeError("the answer is not an HLS playlist")
    return True, "HLS %s, %d (%s)" % ("master" if "#EXT-X-STREAM-INF" in r.text else "playlist", r.status_code,
                                     "English subtitles" if english else "Japanese original")
