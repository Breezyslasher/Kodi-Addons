"""The test of the connection (Settings > Test connection).

Checks, with the add-on's own functions and the sign-in already saved, that
Apple TV answers here: the sign-in and subscription, the web tokens, the
brand tabs, the Apple TV+ shelves, a title's details, search, live sports,
and a stream address -- a trailer's, which plays without an account, and a
title's own when signed in -- each fetched once without playing it.
Nothing is changed: no watchlist or watched edits, no playback reports, no
licence requests, and the playback files the player reads are not written.

The report holds counts, HTTP codes and error type names only -- no titles,
names, e-mails, tokens or addresses -- so it can go into a bug report. The
full errors go to Kodi's log.
"""

import platform
import time

import xbmc
import xbmcaddon

from .api import AppleTVApi, MLS_CHANNEL, TRAILER_SHELF_PREFIX, WEB_HOME
from .auth import AppleAuth

ADDON_ID = "plugin.video.appletv"
SEARCH_TERM = "the"   # any common word: the search has to find something
TITLE_TYPES = ("Movie", "Show")


class Canceled(Exception):
    pass


class Problem(Exception):
    """A failure whose short text is the test's own, clean wording: it is
    shown in the report as it is."""


class Report:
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
        except Exception as exc:  # pylint: disable=broad-except
            # The full error goes to the log only: it can hold private data
            xbmc.log("[%s] test, %s: %s %s" % (ADDON_ID, name, type(exc).__name__, exc), xbmc.LOGWARNING)
            self.failed += 1
            shown = str(exc) if isinstance(exc, Problem) else type(exc).__name__
            self.lines.append("[COLOR red]FAIL[/COLOR]  %s: %s" % (name, shown))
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
    """Returns (number of failures, text). on_step(name) shows the progress, it returns False to stop"""
    report = Report(on_step)
    report.note("Apple TV %s" % version_of(ADDON_ID))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("InputStream Adaptive %s, InputStream Helper %s" % (
        version_of("inputstream.adaptive"), version_of("script.module.inputstreamhelper")))
    report.note("Widevine: needed")
    report.note("")
    try:
        auth = AppleAuth()
        api = AppleTVApi(auth)
        signed_in = auth.is_authenticated()
        report.step("Sign-in", lambda: check_sign_in(signed_in))
        boot = report.step("Web tokens", lambda: check_tokens(api))
        if boot:
            if signed_in:
                signed_in = report.step("Apple TV+ subscription", lambda: check_subscription(api))
            report.step("Brand tabs", lambda: check_channels(api))
            titles = report.step("Apple TV+ shelves", lambda: check_shelves(api))
            report.step("Search", lambda: check_search(api))
            report.step("Live sports (MLS)", lambda: check_sports(api))
            if titles:
                title = report.step("Details of a title", lambda: check_details(api, titles))
                if title:
                    report.step("Trailer stream address", lambda: check_trailer(api, title))
                    if signed_in:
                        report.step("Stream address", lambda: check_stream(api, titles))
                    else:
                        report.note("--  Stream address: needs a sign-in with Apple TV+, not tested")
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed
                else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_sign_in(signed_in):
    if signed_in:
        return True, "signed in"
    return True, "not signed in, anonymous (browsing and trailers only)"


def check_tokens(api):
    boot = api._bootstrap()  # pylint: disable=protected-access
    if not boot.get("developer_token"):
        raise Problem("no developer token from tv.apple.com")
    if not boot.get("utsk"):
        raise Problem("no session token (utsk) from tv.apple.com")
    return boot, "found"


def check_subscription(api):
    """The saved account is still accepted, and has Apple TV+ (the end date
    and who pays are not shown)."""
    if not api._media_user_token():  # pylint: disable=protected-access
        raise Problem("signed in, but no media-user-token: sign in again")
    status = api.subscription_status()
    if not status:
        raise Problem("Apple does not answer for the account: sign in again")
    if not (status.get("tv") or {}).get("expireDate"):
        raise Problem("no Apple TV+ subscription on the account")
    return True, "active"


def check_channels(api):
    """Apple's own list of brand tabs (the add-on falls back to a built-in
    list when this fails, so the menu would hide the problem)."""
    found = api._fetch_channels()  # pylint: disable=protected-access
    if not found:
        raise Problem("Apple lists no brand tabs")
    return True, "%d tabs" % len(found)


def check_shelves(api):
    shelves = api.get_originals_shelves()
    if not shelves:
        raise Problem("no shelves")
    items = [i for s in shelves for i in s.get("items") or []]
    titles = [i for i in items if i.get("type") in TITLE_TYPES and i.get("id")]
    if not titles:
        raise Problem("no movies or shows on the shelves")
    return titles, "%d shelves, %d items" % (len(shelves), len(items))


def check_search(api):
    found = api.search(SEARCH_TERM)
    if not found:
        raise Problem("nothing found")
    return True, "%d results" % len(found)


def check_sports(api):
    shelves = api.get_channel_shelves(MLS_CHANNEL)
    if not shelves:
        raise Problem("no shelves")
    items = sum(len(s.get("items") or []) for s in shelves)
    games = sum(1 for s in shelves for i in s.get("items") or [] if i.get("type") == "SportingEvent")
    return True, "%d shelves, %d items, %d games" % (len(shelves), items, games)


def check_details(api, titles):
    """The first title whose page Apple answers with a description."""
    for title in titles[:3]:
        if (api.get_title_info(title["id"], title["type"]) or {}).get("plot"):
            return title, "details arrive"
    raise Problem("no description on %d titles" % min(3, len(titles)))


def _manifest(api, address, mut=None):
    """One GET of a master playlist, with the headers the player sends."""
    headers = {"authorization": "Bearer " + (api._bootstrap().get("developer_token") or ""),  # pylint: disable=protected-access
               "Origin": WEB_HOME}
    if mut:
        headers["media-user-token"] = mut
    resp = api.session.get(address, headers=headers, timeout=30)
    if resp.status_code != 200:
        raise Problem("manifest, HTTP %s" % resp.status_code)
    if not resp.text.lstrip().startswith("#EXTM3U"):
        raise Problem("the manifest is not HLS")
    return True, "HLS manifest, 200"


def check_trailer(api, title):
    """The address a trailer plays from (get_extra_playback's lookup, without
    the playback files it writes)."""
    # pylint: disable=protected-access
    data, mut = api._detail_json(title["id"], title["type"])
    if data is None:
        raise Problem("no title page")
    for item in api._extra_shelf_items(data, TRAILER_SHELF_PREFIX):
        assets = api._playable_assets(item) if isinstance(item, dict) else None
        if assets:
            return _manifest(api, api._prepared_from_assets(assets, mut)["manifest"], mut)
    raise Problem("no trailer with a stream")


def check_stream(api, titles):
    """A title's own stream address (get_playback's lookup, without the
    playback files it writes): the first movie the account may watch."""
    # pylint: disable=protected-access
    for title in [t for t in titles if t["type"] == "Movie"][:3]:
        assets = api._prepare_playback(title["id"], "Movie")
        if assets and assets.get("manifest"):
            return _manifest(api, assets["manifest"], assets.get("user_token"))
    raise Problem("no movie with a stream for this account")

