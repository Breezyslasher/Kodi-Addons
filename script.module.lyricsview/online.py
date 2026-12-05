"""Lyrics from online sources for any song: local files, Plex, anything
Kodi plays that has no lyrics of its own (or, with "Prefer online lyrics",
before its own).

Sources, in the order the settings choose:
- Apple Music: found by title, artist and length with the tokens the Apple
  Music add-on saved (applemusic.py); word-timed when Apple has it.
- LRCLIB (lrclib.net): a free lyrics database, no account. /api/get
  matches title, artist, album and length (within 2 seconds); /api/search
  is the fallback, taking a result within 3 seconds. Line-timed LRC.
- NetEase Cloud Music (music.163.com): its public search and lyrics API,
  as CU LRC Lyrics' music163 scraper uses it; the same title, artist and
  3-second length match. Line-timed LRC; its Chinese credit lines
  (lyricist, composer...) are dropped and instrumentals count as none.

What a song was found as (or that nothing was) is remembered for the
session in a home window property, so each song is looked up once.
"""

import hashlib
import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui

import applemusic

MODULE_ID = "script.module.lyricsview"
LRCLIB = "https://lrclib.net"
UA = "Lyrics View (Kodi add-on script.module.lyricsview)"
ORDERS = {0: ("apple", "lrclib", "netease"), 1: ("lrclib", "netease", "apple"),
          2: ("lrclib", "apple", "netease"), 3: ("netease", "lrclib", "apple")}
NETEASE = "https://music.163.com"
NETEASE_UA = "Mozilla/5.0 (Windows NT 10.0; WOW64; rv:51.0) Gecko/20100101 Firefox/51.0"
NAMES = {"apple": "Apple Music", "lrclib": "LRCLIB", "netease": "NetEase"}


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


def _norm(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def _netease(path, params):
    req = Request(NETEASE + path + "?" + urlencode(params), headers={"User-Agent": NETEASE_UA})
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


# NetEase puts credits first as "作词 : ..." (lyricist), "作曲 : ..."
# (composer) and the like: a short Chinese label, then a colon.
_CREDIT = re.compile(r"^(\[[^\]]*\])+\s*[\u4e00-\u9fff]{1,8}\s*[:：]")
_INSTRUMENTAL = "纯音乐"   # "instrumental, please enjoy"


def netease_text(title, artist, duration):
    """NetEase's lyrics: (text, id) or ("", None)."""
    found = (_netease("/api/search/get", {"s": "%s %s" % (artist, title), "type": 1, "limit": 10})
             .get("result") or {}).get("songs") or []
    first = _norm(artist).split(" ")[0]
    for song in found:
        names = " ".join(a.get("name", "") for a in song.get("artists") or [])
        if _norm(song.get("name")) != _norm(title) or not first or first not in _norm(names):
            continue
        if duration and song.get("duration") and abs(song["duration"] / 1000.0 - duration) > 3:
            continue
        lrc = ((_netease("/api/song/lyric", {"id": song["id"], "lv": -1, "kv": -1, "tv": -1})
                .get("lrc") or {}).get("lyric") or "")
        if not lrc.strip() or _INSTRUMENTAL in lrc[:200]:
            continue
        return "\n".join(l for l in lrc.splitlines() if not _CREDIT.match(l)), song["id"]
    return "", None


def _sources():
    """The sources switched on, in the chosen order."""
    order = ORDERS.get(_setting(int, "online_order", 0), ORDERS[0])
    return tuple(src for src in order if _setting(bool, "online_" + src, True))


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
            elif source == "netease":
                lrc = ((_netease("/api/song/lyric", {"id": int(ident), "lv": -1, "kv": -1, "tv": -1})
                        .get("lrc") or {}).get("lyric") or "")
                got = parse_lrc("\n".join(l for l in lrc.splitlines() if not _CREDIT.match(l)))
                if got:
                    return got, "NetEase"
        except Exception as exc:
            log("%s %s again: %s" % (source, ident, type(exc).__name__))
    for source in _sources():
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
            elif source == "netease":
                text, nid = netease_text(title, artist, duration)
                got = parse_lrc(text) if text else []
                if got:
                    log("NetEase %s, for %s - %s" % (nid, artist, title))
                    _remember(key, "netease:%s" % nid)
                    return got, "NetEase"
        except LookupError as exc:     # Apple Music not signed in
            log("Apple Music skipped: %s" % exc)
        except Exception as exc:
            log("%s failed: %s" % (source, type(exc).__name__))
    log("nothing for %s - %s" % (artist, title))
    _remember(key, "none")
    return [], None
