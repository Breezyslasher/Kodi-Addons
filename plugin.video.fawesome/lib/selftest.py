"""Test connection: does everything the add-on needs work here?

Uses the add-on's own API classes, changes nothing (no My List change, no
saved state) and plays nothing. The report holds counts, HTTP codes and error
types only -- no titles, channel names, tokens or addresses -- so it can be
added to a bug report. The full errors go to Kodi's log. No dialogs here.
"""

import platform
import time
import urllib.parse
import types

import requests
import xbmc
import xbmcaddon

from lib import iptv
from lib import kodiutils as ku
from lib.api import SITE_ID, coming_soon, kind, stream_for

SECTIONS_TO_TRY = 4   # sections looked at to find rows of this service's own
ROWS_TO_TRY = 6       # rows looked at to find one title that is out now
GUIDE_CHANNELS = 3    # channels whose guide is fetched for the IPTV step


class Canceled(Exception):
    pass


class Problem(Exception):
    """A failure with a short reason of our own, safe to show in the report."""


class Report(object):

    def __init__(self, on_step):
        self.lines, self.failed, self.on_step = [], 0, on_step

    def note(self, text):
        self.lines.append(text)

    def step(self, name, function):
        """function returns (result, short text). Returns the result, or None when it failed."""
        if not self.on_step(name):
            raise Canceled
        start = time.monotonic()
        try:
            result, text = function()
        except Canceled:
            raise
        except Exception as exc:  # noqa: BLE001  a test reports, it does not crash
            # The full error can hold addresses: it goes to the log only.
            ku.log("test, %s: %s %s" % (name, type(exc).__name__, exc), xbmc.LOGWARNING)
            self.failed += 1
            self.lines.append("[COLOR red]FAIL[/COLOR]  %s: %s" % (name, _reason(exc)))
            return None
        spent = time.monotonic() - start
        self.lines.append("[COLOR limegreen]OK[/COLOR]  %s: %s (%.1f s)" % (name, text, spent))
        return result


def _reason(exc):
    if isinstance(exc, Problem):
        return str(exc)
    response = getattr(exc, "response", None)
    if isinstance(exc, requests.HTTPError) and response is not None:
        return "HTTP %s" % response.status_code
    return type(exc).__name__


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo("version")
    except RuntimeError:
        return "not installed"


def run(on_step, get_api, get_live):
    """Returns (number of failures, text). on_step(name) shows the progress and
    returns False to stop. get_api / get_live are the router's own factories."""
    report = Report(on_step)
    report.note("%s %s" % (ku.ADDON_ID, version_of(ku.ADDON_ID)))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(),
                                    platform.machine()))
    report.note("InputStream Adaptive %s, Skip Buttons %s" % (
        version_of("inputstream.adaptive"), version_of("script.module.skipbuttons")))
    report.note("IPTV Manager %s, PVR IPTV Simple %s" % (
        version_of("service.iptv.manager"), version_of("pvr.iptvsimple")))
    report.note("Widevine: only for the rare title without a clear HLS stream")
    report.note("")
    try:
        report.step("Account", lambda: (True, "not signed in, anonymous (Fawesome has no accounts)"))
        api = report.step("Site build", lambda: check_build(get_api()))
        if api and report.step("Security token", lambda: check_token(api)):
            sections = report.step("Home sections", lambda: check_sections(api))
            if sections:
                title = report.step("One row", lambda: check_row(api, sections))
                if title:
                    item = report.step("Title details", lambda: check_details(api, title))
                    if item:
                        report.step("Stream manifest", lambda: check_stream(api, item))
        live = get_live()
        live.cache = None  # a fresh line-up, and the add-on's cache stays as it is
        channels = report.step("Live TV channels", lambda: check_lineup(live))
        if channels:
            report.step("Live stream manifest", lambda: check_live_stream(live, channels[0]))
            report.step("IPTV Manager guide", lambda: check_guide(live, channels))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed
                else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_build(api):
    # A copy of the saved state without the build, so the site is asked now;
    # the copy is never saved.
    api.state = dict(api.state)
    api.state.pop("build", None)
    api.state.pop("build_at", None)
    said, log = [], api.log
    api.log = lambda message: (said.append(message), log(message))
    try:
        build = api.build()
    finally:
        api.log = log
    if any("build lookup failed" in m for m in said):
        return api, "build %s (the site did not answer, the saved or built-in one)" % build
    return api, "build %s" % build


def check_token(api):
    api.token(refresh=True)
    return True, "received"


def check_sections(api):
    sections = [s for s in api.sections() if s["name"].strip().lower() != "live"]
    if not sections:
        raise Problem("no sections")
    return sections, "%d sections" % len(sections)


def _own_row(row):
    """A row of this service's own catalogue: some rows are another Future
    Today service's (their feed names that service's siteId)."""
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(row["url"]).query))
    return query.get("siteId", SITE_ID) == SITE_ID


def check_row(api, sections):
    """The rows of the first section that has this service's own rows, then
    the first row that has a title out now."""
    other = 0
    for section in sections[:SECTIONS_TO_TRY]:
        rows = api.rows(parent=section["name"])
        own = [r for r in rows if _own_row(r)]
        other += len(rows) - len(own)
        if own:
            break
    if not rows:
        raise Problem("the section has no rows")
    feeds = [r for r in own if "recipes.php" in r["url"]] or own or rows
    seen = 0
    for row in feeds[:ROWS_TO_TRY]:
        items, _more = api.feed(row["url"])
        seen += len(items)
        for it in items:
            if kind(it) == "video" and it.get("node_id") and not coming_soon(it):
                return it, "%d rows in the section used%s, %d entries looked at" % (
                    len(rows), ", %d rows of another service skipped" % other if other else "", seen)
    if not seen:
        raise Problem("the rows are empty")
    raise Problem("no title that is out now in %d rows" % min(len(feeds), ROWS_TO_TRY))


def check_details(api, title):
    item = api.detail(title["node_id"])
    if not (item.get("title") or item.get("name")):
        raise Problem("no title in the details")
    return item, "details arrive"


def _manifest(session, url, how):
    """One GET of a stream address: (HTTP code, what it is)."""
    r = session.get(url, timeout=20, stream=True)
    try:
        r.raise_for_status()
        if how == "mp4":
            return r.status_code, "MP4 file (%s)" % (r.headers.get("Content-Type") or "no type")
        head = next(r.iter_content(4096), b"")
    finally:
        r.close()
    if how == "hls":
        if not head.lstrip().startswith(b"#EXTM3U"):
            raise Problem("the HLS address answers no playlist")
        return r.status_code, "HLS manifest"
    if b"<MPD" not in head:
        raise Problem("the DASH address answers no manifest")
    return r.status_code, "DASH manifest (Widevine)"


def check_stream(api, item):
    url, how = stream_for(item)
    if not url:
        raise Problem("no stream (%s)" % how)
    code, what = _manifest(api.s, url, how)
    return True, "%s, %s" % (what, code)


def check_lineup(live):
    channels = live.lineup(fresh=True)
    genres = len(set(ch.get("genre") for ch in channels if ch.get("genre")))
    return channels, "%d channels, %d genres" % (len(channels), genres)


def check_live_stream(live, channel):
    code, what = _manifest(live.s, live.stream(channel), "hls")
    return True, "%s, %s" % (what, code)


def check_guide(live, channels):
    """What IPTV Manager gets: all channels, and the guide of the first few."""
    streams = iptv.channels(types.SimpleNamespace(lineup=lambda: channels))["streams"]
    few = types.SimpleNamespace(lineup=lambda: channels[:GUIDE_CHANNELS], guide=live.guide)
    guide = iptv.epg(few, log=lambda m: ku.log("test, guide: %s" % m, xbmc.LOGWARNING))["epg"]
    programmes = sum(len(p) for p in guide.values())
    if not programmes:
        raise Problem("no programmes in the guide")
    return True, "%d channels, %d programmes in %d channels' guide" % (len(streams), programmes, len(guide))
