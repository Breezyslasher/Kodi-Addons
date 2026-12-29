"""The test of the connection: does the addon work here, with this account?

Settings -> Test connection runs it. It drives the addon's own StarzAuth and
StarzApi, the calls the menus and playback make, and changes nothing: no My
List, no reminders, no progress reports, no new sign-in. The report holds
counts, HTTP codes and the names of exception types only - no titles,
account or profile names and no addresses - so it can be pasted into a bug
report. The full errors go to the Kodi log. No dialogs in here.

Playing needs a signed-in Starz subscription. Without one the login step
fails ("not signed in") and only the public catalogue and the TV schedule are
tested.
"""

import platform
import time

import requests
import xbmc
import xbmcaddon

from lib.channels import CHANNELS

ADDON_ID = "plugin.video.starz"


class Canceled(Exception):
    pass


class Problem(Exception):
    """A failure found by the test itself. Its text is short and holds no private data"""


def _reason(exc):
    """What the report may say about a failure: the type, a status and Starz's error code"""
    if isinstance(exc, Problem):
        return str(exc)
    parts = [type(exc).__name__]
    status = getattr(exc, "status", None)
    response = getattr(exc, "response", None)
    if status is None and isinstance(response, requests.Response):
        status = response.status_code
    if isinstance(status, int):
        parts.append("HTTP %d" % status)
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        parts.append("code %d" % code)
    return ", ".join(parts)


class Report(object):
    """The lines of the result"""

    def __init__(self, on_step):
        self.lines, self.failed, self.on_step = [], 0, on_step

    def note(self, text):
        self.lines.append(text)

    def step(self, name, function):
        """function returns (result, short text). Returns the result, or None when it failed"""
        if not self.on_step(name):
            raise Canceled
        start = time.monotonic()
        try:
            result, text = function()
        except Canceled:
            raise
        except Exception as exc:
            # The full error goes to the log only: it can hold private data
            xbmc.log("[%s] test, %s: %s %s" % (ADDON_ID, name, type(exc).__name__, exc), xbmc.LOGWARNING)
            self.failed += 1
            self.lines.append("[COLOR red]FAIL[/COLOR]  %s: %s" % (name, _reason(exc)))
            return None
        spent = time.monotonic() - start
        self.lines.append("[COLOR limegreen]OK[/COLOR]  %s: %s (%.1f s)" % (name, text, spent))
        return result


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo("version")
    except RuntimeError:
        return "not installed"


def run(on_step, auth, api, with_stream=False):
    """Returns (number of failures, text). on_step(name) shows the progress, it returns False to stop

    auth and api are the addon's own StarzAuth and StarzApi."""
    report = Report(on_step)
    report.note("%s %s" % (ADDON_ID, version_of(ADDON_ID)))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("InputStream Adaptive %s, InputStream Helper %s" % (
        version_of("inputstream.adaptive"), version_of("script.module.inputstreamhelper")))
    report.note("Widevine: needed, every title is encrypted")
    report.note("")
    try:
        signed_in = report.step("Login", lambda: check_login(auth))
        movies = report.step("Catalogue", lambda: check_catalogue(api))
        if movies:
            report.step("Title details", lambda: check_details(api, movies[0]))
        if signed_in:
            report.step("Continue Watching", lambda: check_continue(api))
            if movies and with_stream:
                report.step("Stream address", lambda: check_stream(api, movies[0]))
            elif movies:
                # Starz's only way to the manifest opens a play session
                # (Play/start), which counts as a stream: asked first.
                report.note("--  Stream address: not tested (not chosen)")
        else:
            report.note("--  Continue Watching, stream address: need a sign-in")
        report.step("TV schedule", lambda: check_schedule(api))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_login(auth):
    """The saved session, still accepted. Reading the profiles is the first thing the menus do"""
    if not auth.signed_in:
        raise Problem("not signed in, playback needs a Starz account")
    profiles = auth.profiles()
    if not profiles:
        raise Problem("no profiles on the account")
    return True, "signed in, %d profiles" % len(profiles)


def check_catalogue(api):
    """The rows and the whole catalogue, which Starz serves without a sign-in"""
    rows = api.page_rows("HOME")
    movies = api._catalogue("movie")
    series = api._catalogue("series")
    if not movies and not series:
        raise Problem("the catalogue is empty")
    ids = [str(c.get("contentId")) for c in movies if c.get("contentId")]
    return ids, "%d home rows, %d movies, %d series" % (len(rows), len(movies), len(series))


def check_details(api, content_id):
    detail = api.title_detail(content_id)
    if not detail.get("contentId"):
        raise Problem("no details in the answer")
    return detail, "details arrive, %d actors" % len(detail.get("actors") or [])


def check_continue(api):
    """Only read: an empty list is normal for a new account"""
    return True, "%d titles" % len(api.continue_watching())


def check_stream(api, content_id):
    """The addon's own resolver: the entitlement check, then the manifest address.

    It reads the manifest once for its key id; the licence server is not asked
    and nothing is played or reported."""
    playback = api.playback(content_id, subtitle_langs=("en",))
    if not playback.get("manifest_url") or not playback.get("license_url"):
        raise Problem("no manifest or licence address")
    return True, "DASH manifest read (one GET), Widevine key id in it, licence not asked"


def check_schedule(api):
    code = CHANNELS[0][0]
    programmes = api.schedule(code, 0)
    if not programmes:
        raise Problem("no programmes today")
    return True, "%d programmes today on the first channel" % len(programmes)
