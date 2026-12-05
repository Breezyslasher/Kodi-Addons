"""Lyrics from online sources for any song: local files, Plex, anything
Kodi plays that has no lyrics of its own (or, with "Prefer online lyrics",
before its own).

Sources, in the order the settings choose:
- Apple Music: found by title, artist and length with the tokens the Apple
  Music add-on saved (applemusic.py); word-timed when Apple has it.
- LRCLIB (lrclib.net): a free lyrics database, no account. /api/get
  matches title, artist, album and length (within 2 seconds); /api/search
  is the fallback, taking a result within 3 seconds. Line-timed LRC.

What a song was found as (or that nothing was) is remembered for the
session in a home window property, so each song is looked up once.
"""

import hashlib
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui

import applemusic

MODULE_ID = "script.module.lyricsview"
LRCLIB = "https://lrclib.net"
UA = "Lyrics View (Kodi add-on script.module.lyricsview)"
ORDERS = {0: ("apple", "lrclib"), 1: ("lrclib", "apple"), 2: ("apple",), 3: ("lrclib",)}


def log(msg):
    xbmc.log("[%s] Online lyrics: %s" % (MODULE_ID, msg), xbmc.LOGINFO)


def _setting(kind, key, default):
    try:
        addon = xbmcaddon.Addon(MODULE_ID)
        return addon.getSettingBool(key) if kind is bool else addon.getSettingInt(key)
    except Exception:
        return default


def enabled():
    return _setting(bool, "online_enabled", True)


def prefer_online():
    return _setting(bool, "online_prefer", False)


def playing_song():
    """(title, artist, album, length in seconds) of what is playing."""
    try:
        length = int(xbmc.Player().getTotalTime() or 0)
    except Exception:
        length = 0
    return (xbmc.getInfoLabel("MusicPlayer.Title"), xbmc.getInfoLabel("MusicPlayer.Artist"),
            xbmc.getInfoLabel("MusicPlayer.Album"), length)


def _lrclib(path, params):
    req = Request(LRCLIB + path + ("?" + urlencode(params) if params else ""), headers={"User-Agent": UA})
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def lrclib_text(title, artist, album, duration):
    """LRCLIB's lyrics (timed when it has them): (text, id) or ("", None)."""
    hit = None
    try:
        params = {"track_name": title, "artist_name": artist}
        if album:
            params["album_name"] = album
        if duration:
            params["duration"] = duration
        hit = _lrclib("/api/get", params)
    except Exception as exc:
        if getattr(exc, "code", None) != 404:
            log("LRCLIB get: %s %s" % (type(exc).__name__, getattr(exc, "code", "")))
    if not hit or not (hit.get("syncedLyrics") or hit.get("plainLyrics")):
        try:
            found = _lrclib("/api/search", {"track_name": title, "artist_name": artist}) or []
        except Exception as exc:
            log("LRCLIB search: %s" % type(exc).__name__)
            found = []
        near = [h for h in found if not duration or not h.get("duration")
                or abs(float(h["duration"]) - duration) <= 3]
        near.sort(key=lambda h: (not h.get("syncedLyrics"), abs(float(h.get("duration") or duration) - duration)))
        hit = next((h for h in near if h.get("syncedLyrics") or h.get("plainLyrics")), None)
    if not hit or hit.get("instrumental"):
        return "", None
    return hit.get("syncedLyrics") or hit.get("plainLyrics") or "", hit.get("id")


def _remembered(key):
    return xbmcgui.Window(10000).getProperty("lyricsview.online." + key)


def _remember(key, value):
    xbmcgui.Window(10000).setProperty("lyricsview.online." + key, value)


def lines(parse_lrc, parse_ttml):
    """(lines, source name) for the playing song from the online sources,
    or ([], None)."""
    title, artist, album, duration = playing_song()
    if not title or not artist:
        return [], None
    key = hashlib.md5(("%s\\n%s\\n%s" % (title, artist, duration)).lower().encode("utf-8")).hexdigest()
    seen = _remembered(key)
    if seen == "none":
        return [], None
    if seen:
        # Found before this session: fetch it again by its id, no search.
        source, _, ident = seen.partition(":")
        try:
            if source == "apple":
                got = applemusic.song_lines(ident, parse_ttml)
                if got:
                    return got, "Apple Music"
            elif source == "lrclib":
                hit = _lrclib("/api/get/%s" % int(ident), {})
                got = parse_lrc(hit.get("syncedLyrics") or hit.get("plainLyrics") or "")
                if got:
                    return got, "LRCLIB"
        except Exception as exc:
            log("%s %s again: %s" % (source, ident, type(exc).__name__))
    order = ORDERS.get(_setting(int, "online_order", 0), ORDERS[0])
    for source in order:
        try:
            if source == "apple":
                got, sid = applemusic.find_song_lines(title, artist, duration, parse_ttml)
                if got:
                    log("Apple Music, song %s, for %s - %s" % (sid, artist, title))
                    _remember(key, "apple:%s" % sid)
                    return got, "Apple Music"
            elif source == "lrclib":
                text, lid = lrclib_text(title, artist, album, duration)
                got = parse_lrc(text) if text else []
                if got:
                    log("LRCLIB %s, for %s - %s" % (lid, artist, title))
                    _remember(key, "lrclib:%s" % lid)
                    return got, "LRCLIB"
        except LookupError as exc:     # Apple Music not signed in
            log("Apple Music skipped: %s" % exc)
        except Exception as exc:
            log("%s failed: %s" % (source, type(exc).__name__))
    log("nothing for %s - %s" % (artist, title))
    _remember(key, "none")
    return [], None
