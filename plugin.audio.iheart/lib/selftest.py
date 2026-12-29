"""The test of the connection (Settings > Test connection): does the add-on
work here, with these settings?

It uses the add-on's own API functions and changes nothing (no follows, no
listens registered, nothing saved). The report holds counts, HTTP codes and
the type names of errors only: no station or podcast names, no e-mail, no
city, no addresses. The full errors go to Kodi's log. No dialogs here."""

import platform
import time

import xbmc
import xbmcaddon

from lib import iptv
from lib import kodiutils as ku
from lib.api import IHeart, stream_url

ADDON_ID = "plugin.audio.iheart"


class Canceled(Exception):
    pass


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
            self.lines.append("[COLOR red]FAIL[/COLOR]  %s: %s" % (name, type(exc).__name__))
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
    report.note("iHeartRadio %s" % version_of(ADDON_ID))
    report.note("Kodi %s, %s %s" % (xbmc.getInfoLabel("System.BuildVersion"), platform.system(), platform.machine()))
    report.note("Lyrics View %s, IPTV Manager %s" % (version_of("script.module.lyricsview"),
                                                       version_of("service.iptv.manager")))
    report.note("")
    # The saved session as the add-on keeps it; this test never saves it.
    api = IHeart(ku.read_json("state.json", {}) or {}, ku.get_setting("email"), ku.get_setting("password"))
    try:
        report.step("Login", lambda: check_login(api))
        market = report.step("Location", lambda: check_location(api))
        stations = report.step("Live stations", lambda: check_stations(api, market))
        if stations:
            station = report.step("Station details", lambda: check_station(api, stations[0]))
            if station:
                report.step("Station stream", lambda: check_stream(api, station))
                report.step("Station guide", lambda: check_guide(api, station))
        report.step("Genres", lambda: check_count(api.genres(), "genres"))
        categories = report.step("Podcast categories", lambda: check_count(api.podcast_categories(), "categories"))
        if categories:
            podcasts = report.step("Podcasts", lambda: check_count(api.podcast_category(categories[0]["id"]),
                                                                    "podcasts"))
            if podcasts:
                episodes = report.step("Episodes", lambda: check_count(api.episodes(podcasts[0]["id"])[0],
                                                                        "episodes"))
                if episodes:
                    report.step("Episode audio address", lambda: check_episode(api, episodes[0]))
    except Canceled:
        report.note("Canceled")
    report.note("")
    report.note("%d failed, the log of Kodi has the details" % report.failed if report.failed else "No problem found")
    return report.failed, "\n".join(report.lines)


def check_login(api):
    """The saved session, or the one the add-on makes (an anonymous one
    without an e-mail in settings); a followed-stations call proves iHeart
    accepts it."""
    api.ensure_session()
    follows = api.followed_station_ids()
    who = "signed in" if api.signed_in else "not signed in, anonymous"
    return True, "%s, %d followed stations" % (who, len(follows))


def check_location(api):
    """The city for Live radio near you: the one chosen in settings, else by
    internet address. Not placed is no failure: the add-on offers choosing
    a city then."""
    market = ku.get_setting("home_market")
    if market:
        return market, "city chosen in settings"
    nearby = api.markets(nearby=True)
    if nearby:
        return nearby[0]["marketId"], "found by internet address"
    return None, "not found by internet address, the add-on offers choosing a city"


def check_stations(api, market):
    """Live radio near you, else the stations of the first city of the
    list (By city), as when the user picks one."""
    if not market:
        cities = api.markets()
        if not cities:
            raise RuntimeError("no cities")
        market = cities[0]["marketId"]
    found, total = api.stations(market=market)
    if not found:
        raise RuntimeError("no stations")
    return found, "%d of %d stations" % (len(found), total)


def check_station(api, st):
    full = api.station(st["id"])
    streams = [k for k, v in (full.get("streams") or {}).items() if v]
    if not streams:
        raise RuntimeError("the station has no streams")
    return full, "%d stream addresses" % len(streams)


def check_stream(api, st):
    """The address play() would hand to Kodi, and its first bytes: an HLS
    playlist or audio. Not played."""
    url = stream_url(st, prefer_hls=ku.get_setting_bool("use_hls", False))
    if not url:
        raise RuntimeError("no stream address")
    r = api.s.get(url, stream=True, timeout=20, headers={"Accept": "*/*"})
    try:
        r.raise_for_status()
        head = next(r.iter_content(4096), b"")
        kind = r.headers.get("Content-Type", "").split(";")[0].strip()
    finally:
        r.close()
    if not head:
        raise RuntimeError("the stream sends nothing")
    if head.lstrip().startswith(b"#EXTM3U"):
        return True, "HLS manifest, %d" % r.status_code
    if kind.startswith("audio/") or kind in ("application/octet-stream", "video/mp2t"):
        return True, "%s audio, %d" % (kind or "unknown", r.status_code)
    raise RuntimeError("not audio: %s" % (kind or "no type"))


def check_guide(api, st):
    """What IPTV Manager's guide shows for the station (programmes from its
    song history; talk stations have none)."""
    now = int(time.time())
    start, stop = (now // 86400 - 1) * 86400, (now // 86400 + 1) * 86400
    songs = api.track_history(st["id"])
    programmes = iptv.station_guide(st, songs, start, stop)
    if not programmes:
        raise RuntimeError("no programmes")
    return True, "%d songs, %d programmes" % (len(songs), len(programmes))


def check_count(items, what):
    if not items:
        raise RuntimeError("no %s" % what)
    return items, "%d %s" % (len(items), what)


def check_episode(api, ep):
    e = api.episode(ep["id"])
    if not e.get("mediaUrl"):
        raise RuntimeError("no audio address")
    return True, "found"
