"""The test of the connection: does the addon work here, with this account?

Settings -> Test connection runs it. It drives the addon's own StarzAuth and
StarzApi, the calls the menus and playback make, and changes nothing: no My
List, no reminders, no progress reports, no new sign-in. The report holds
counts, HTTP codes and the names of exception types only - no titles,
account or profile names and no addresses - so it can be pasted into a bug
report. The full errors go to the Kodi log. No dialogs in here.

Playing needs a signed-in Starz subscription. Without one the login step
fails ("not signed in") and only the background service, the location, the
public catalogue and the TV schedule are tested. Signed in, it also reads the
account's access, devices, Continue Watching, My List, watch history and
recommendations, and checks that the chosen profile still exists. The stream
test (only when chosen) opens a play session and closes it again at once.
"""

import platform
import time

import requests
import xbmc
import xbmcaddon

from lib.api import AUTH_API, PARENTAL_PIN_NEEDED, TIMEOUT
from lib.auth import StarzAuthError
from lib.channels import CHANNELS
from lib.license_relay import relay_url

ADDON_ID = "plugin.video.starz"
DEVICE_LIMIT = 6        # devices Starz allows on one account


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
        report.step("Background service", check_service)
        report.step("Location", lambda: check_location(api))
        report.step("Login", lambda: check_login(auth))
        # The account checks run whenever there is a session, even if Login
        # failed for another reason (e.g. the chosen profile was deleted).
        signed_in = auth.signed_in
        movies = report.step("Catalogue", lambda: check_catalogue(api))
        if movies:
            report.step("Title details", lambda: check_details(api, movies[0]))
        if signed_in:
            report.step("Account access", lambda: check_access(auth))
            report.step("Devices", lambda: check_devices(api))
            report.step("Continue Watching", lambda: check_continue(api))
            report.step("My List", lambda: check_my_list(auth))
            report.step("Watch history", lambda: check_history(auth))
            report.step("Recommended For You", lambda: check_recommended(api, auth))
            if movies and with_stream:
                report.step("Stream address", lambda: check_stream(api, movies[0]))
            elif movies:
                # Starz's only way to the manifest opens a play session
                # (Play/start), which counts as a stream: asked first.
                report.note("--  Stream address: not tested (not chosen)")
        else:
            report.note("--  Account access, devices, Continue Watching, My List, "
                        "watch history, Recommended For You, stream address: need a sign-in")
        report.step("TV schedule", lambda: check_schedule(api))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_service():
    """The background service runs the licence relay that playback hands to
    InputStream Adaptive; it starts with Kodi, so a fresh install needs a
    restart before anything plays"""
    if not relay_url():
        raise Problem("the background service is not running, restart Kodi")
    return True, "running (licence relay up)"


def check_location(api):
    """User/geolocation, with the app token as the add-on sends it: Starz
    refuses to play behind a VPN or outside its countries. The country itself
    stays out of the report"""
    resp = api.http.get(AUTH_API + "User/geolocation", headers=api.auth.app_headers(),
                        timeout=TIMEOUT)
    resp.raise_for_status()
    geo = resp.json() or {}
    if geo.get("isKnownProxy"):
        raise Problem("Starz sees a VPN or proxy and will not play")
    if geo.get("isAllowedAccess") is False or geo.get("isAllowedCountry") is False:
        raise Problem("Starz does not stream to this location")
    return True, "allowed, no VPN or proxy seen"


def check_login(auth):
    """The saved session, still accepted, and the profile it uses still there.
    Reading the profiles is the first thing the menus do"""
    if not auth.signed_in:
        raise Problem("not signed in, playback needs a Starz account")
    profiles = auth.profiles()
    if not profiles:
        raise Problem("no profiles on the account")
    if not auth.profile_id:
        return True, "signed in, %d profiles, none chosen yet" % len(profiles)
    if auth.profile_id not in [p.get("id") for p in profiles]:
        # A deleted profile gets no parental limits and no recommendations
        raise Problem("the chosen profile no longer exists, use Switch profile")
    return True, "signed in, %d profiles, the chosen one exists" % len(profiles)


def check_access(auth):
    """User/access: "None" for an account that may watch (sign-in HAR)"""
    acc = auth.request("GET", AUTH_API + "User/access").json() or {}
    if acc.get("message"):
        raise Problem("Starz limits this account, see the log")
    if acc.get("result") not in (None, "None", "", "Allowed", "Ok", "OK"):
        raise Problem("Starz limits this account (%s)" % acc.get("result"))
    return True, "allowed"


def check_devices(api):
    """User/devices: Starz allows DEVICE_LIMIT; at the limit, playback asks
    to log one out"""
    count = len(api.devices())
    if count >= DEVICE_LIMIT:
        return True, "%d of %d, at the limit (playback offers to log one out)" % (count, DEVICE_LIMIT)
    return True, "%d of %d" % (count, DEVICE_LIMIT)


def check_catalogue(api):
    """The rows and the whole catalogue, which Starz serves without a sign-in.
    Returns playable movie ids: Coming Soon titles are listed but Starz
    refuses to play them"""
    rows = api.page_rows("HOME")
    movies = api._catalogue("movie")
    series = api._catalogue("series")
    if not movies and not series:
        raise Problem("the catalogue is empty")
    ids = [str(c.get("contentId")) for c in movies
           if c.get("contentId") and not c.get("comingSoon")]
    return ids, "%d home rows, %d movies, %d series" % (len(rows), len(movies), len(series))


def check_details(api, content_id):
    detail = api.title_detail(content_id)
    if not detail.get("contentId"):
        raise Problem("no details in the answer")
    return detail, "details arrive, %d actors" % len(detail.get("actors") or [])


def check_continue(api):
    """Only read: an empty list is normal for a new account"""
    return True, "%d titles" % len(api.continue_watching())


def check_my_list(auth):
    """User/Queue, read directly: an empty list is normal"""
    entries = auth.request("GET", AUTH_API + "User/Queue").json() or []
    return True, "%d titles" % len(entries)


def check_history(auth):
    """User/history, read directly: StarzApi.history() hides its errors so a
    listing never breaks, which would hide them here too"""
    entries = auth.request("GET", AUTH_API + "User/history").json() or []
    return True, "%d entries (the watched marks)" % len(entries)


def check_recommended(api, auth):
    """The recommender, for the chosen profile"""
    if not auth.profile_id:
        raise Problem("no profile chosen, use Switch profile")
    return True, "%d titles" % len(api._recommended_contents())


def check_stream(api, content_id):
    """The addon's own resolver: the entitlement check, then the manifest address.

    It reads the manifest once for its key id; the licence server is not asked
    and nothing is played. Play/start opens a play session, so it is closed
    again at once with Play/stop at 0, as the website stops a live stream,
    rather than left to hold one of the account's streams until it times out."""
    try:
        playback = api.playback(content_id, subtitle_langs=("en",))
    except StarzAuthError as exc:
        if exc.code == PARENTAL_PIN_NEEDED:
            # Working as it should: this profile's limits ask for the PIN
            return True, "the test title is above this profile's parental limit (Starz asks for the PIN), not read further"
        raise
    closed = "session closed"
    try:
        if playback.get("session_id"):
            api.report_play("stop", playback.get("report_id") or content_id,
                            playback["session_id"], 0)
    except Exception as exc:
        xbmc.log("[%s] test, Play/stop: %s %s" % (ADDON_ID, type(exc).__name__, exc), xbmc.LOGWARNING)
        closed = "session not closed (%s), it ends by itself" % _reason(exc)
    if not playback.get("manifest_url") or not playback.get("license_url"):
        raise Problem("no manifest or licence address")
    return True, "DASH manifest read (one GET), Widevine key id in it, licence not asked, %s" % closed


def check_schedule(api):
    code = CHANNELS[0][0]
    programmes = api.schedule(code, 0)
    if not programmes:
        raise Problem("no programmes today")
    return True, "%d programmes today on the first channel" % len(programmes)
