"""Settings > Test connection: does the add-on work here, with this account?

Uses the add-on's own client (lib/api.py) and the saved sign-in. It changes
nothing: no list is created, renamed or changed, no position is reported,
and nothing is played (a stream address is asked for and its manifest read
once). The report holds counts, HTTP codes and error types only, no titles,
channel names, e-mail, tokens or addresses; the full errors go to Kodi's log.
No dialogs here.
"""

import platform
import time

import xbmc
import xbmcaddon

from .api import BadLogin, LoginRequired, NotEntitled

ADDON_ID = "plugin.video.shoutfactorytv"
LOCKED = ("DENIED", "GRANTED_ON_SUBSCRIPTION", "GRANTED_ON_PURCHASE")
GUIDE_HOURS = 3
SEARCH_WORD = "the"


class Canceled(Exception):
    pass


class Problem(RuntimeError):
    """A failure with a short, fixed reason that is safe to show."""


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
        except Exception as exc:
            # The full error goes to the log only: it can hold private data
            xbmc.log("[%s] test, %s: %s %s" % (ADDON_ID, name, type(exc).__name__, exc), xbmc.LOGWARNING)
            self.failed += 1
            # A Problem's reason is a fixed text; anything else shows its type only
            reason = str(exc) if isinstance(exc, Problem) else type(exc).__name__
            self.lines.append("[COLOR red]FAIL[/COLOR]  %s: %s" % (name, reason))
            return None
        spent = time.monotonic() - start
        self.lines.append("[COLOR limegreen]OK[/COLOR]  %s: %s (%.1f s)" % (name, text, spent))
        return result


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo("version")
    except RuntimeError:
        return "not installed"


def run(on_step, api):
    """api: the add-on's ShoutTV with the saved settings and state (the caller
    saves api.state afterwards, as every other action does).
    Returns (number of failures, text). on_step(name) shows the progress, it returns False to stop."""
    report = Report(on_step)
    report.note("Shout! TV %s" % version_of(ADDON_ID))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("InputStream Adaptive %s, Widevine: not needed (clear HLS)" % version_of("inputstream.adaptive"))
    report.note("IPTV Manager %s" % version_of("service.iptv.manager"))
    report.note("")
    canceled = False
    try:
        # Needs no account: the web app's key and the search
        report.step("Service", lambda: check_service(api))
        report.step("Search", lambda: check_search(api))
        if report.step("Login", lambda: check_login(api)):
            rows = report.step("Home rows", lambda: check_rows(api))
            if rows:
                video = report.step("Details", lambda: check_details(api, rows))
                if video:
                    report.step("Stream address", lambda: check_stream(api, video))
            channels = report.step("Live channels", lambda: check_channels(api))
            if channels:
                report.step("Live stream address", lambda: check_live_stream(api, channels[0]))
            report.step("TV guide", lambda: check_guide(api))
    except Canceled:
        report.note("Canceled")
        canceled = True
    report.note("")
    if report.failed:
        report.note("%d failed, the log of Kodi has the details" % report.failed)
    elif not canceled:
        report.note("No problem found")
    return report.failed, "\n".join(report.lines)


# ---------------------------------------------------------------- steps

def check_service(api):
    if not api.api_key():
        raise Problem("no API key from the web app")
    return True, "Shout! TV answers"


def check_search(api):
    items, _more = api.search(SEARCH_WORD)
    if not items:
        raise Problem("no search results")
    return True, "%d results" % len(items)


def check_login(api):
    try:
        api.ensure_login()          # the saved token, renewed only when it is old, as for any other page
    except BadLogin:
        raise Problem("Shout! TV refuses the e-mail or password in the settings")
    except LoginRequired:
        raise Problem("not signed in: Shout! TV needs a free account, set it in the settings")
    if not api.signed_in():
        raise Problem("not signed in")
    return True, "signed in"


def check_rows(api):
    rows = api.home()
    if not rows:
        raise Problem("no home rows")
    titles = sum(len(r["items"]) for r in rows)
    if not titles:
        raise Problem("the home rows are empty")
    return rows, "%d rows, %d titles" % (len(rows), titles)


def _free(items, kind):
    return next((i for i in items if i.get("type") == kind and i.get("id")
                 and i.get("accessLevel") not in LOCKED), None)


def check_details(api, rows):
    """A show's seasons and episodes (or else a film from a row): returns the video to try."""
    items = [i for r in rows for i in r["items"]]
    show = _free(items, "VOD_SERIES")
    if show:
        _info, seasons = api.series(show["id"])
        if not seasons:
            raise Problem("a show without seasons")
        sid = seasons[0].get("id") or seasons[0].get("seasonId")
        _info, episodes, _more, _last = api.season(sid)
        episode = _free(episodes, "VOD") or (episodes[0] if episodes else None)
        if not episode:
            raise Problem("a season without episodes")
        return episode, "show: %d seasons, %d episodes in the first" % (len(seasons), len(episodes))
    film = _free(items, "VOD")
    if not film:
        raise Problem("no free show or film in the home rows")
    return film, "a film from a row"


def _get_manifest(api, url):
    """One GET of a manifest, nothing is played."""
    resp = api.s.get(url, timeout=20)
    if resp.status_code >= 400:
        raise Problem("HTTP %d" % resp.status_code)
    if not resp.text.lstrip().startswith("#EXTM3U"):
        raise Problem("the answer is not an HLS manifest")
    return True, "HLS manifest, %d" % resp.status_code


def check_stream(api, video):
    try:
        _info, url, subs, _markers = api.vod(video["id"])
    except NotEntitled:
        raise Problem("the title is not playable on this account")
    done, text = _get_manifest(api, url)
    return done, "%s, %d subtitle languages" % (text, len(subs))


def check_channels(api):
    channels = api.channels()
    if not channels:
        raise Problem("no live channels")
    return channels, "%d channels" % len(channels)


def check_live_stream(api, channel):
    _info, url = api.live(channel["id"])
    return _get_manifest(api, url)


def check_guide(api):
    guide = api.guide(hours=GUIDE_HOURS)
    programmes = sum(len(p) for p in guide.values())
    if not programmes:
        raise Problem("no programmes")
    return True, "%d channels, %d programmes in %d hours" % (len(guide), programmes, GUIDE_HOURS)
