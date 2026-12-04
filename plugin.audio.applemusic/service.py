"""Runs the local playlist/licence proxy for as long as Kodi runs, and
reports plays of Apple Music songs and music videos back to Apple."""

import json
import os
from urllib.parse import parse_qs, urlparse

import xbmc
import xbmcgui

from lib import kodiutils, proxy as proxy_mod
from lib.api import Api, media_user_token
from lib.proxy import Proxy

NATURAL_END, SKIPPED, PAUSED = 7, 2, 3


def handover():
    """The addon gave Kodi's music player a silent clip in place of an Apple
    stream it can't play (see defer_from_music_player in default.py). Once
    the clip starts, jump to the song's playlist position: Player.GoTo plays
    it via TMSG_PLAYLISTPLAYER_PLAY, which names no player, so Kodi picks
    the video player."""
    home = xbmcgui.Window(10000)
    pos = home.getProperty("applemusic.goto")
    if not pos or not pos.isdigit():    # "jumped:N": the addon already jumped
        return False
    try:
        playing = xbmc.Player().getPlayingFile()
    except Exception:
        return False
    if not _on_clip(playing, int(pos)):
        if playing != _LAST_SEEN.get("file"):
            _LAST_SEEN["file"] = playing
            kodiutils.log("Hand-over to item %s waiting: playing %s" % (pos, playing[:120]))
        return False
    # Marks the jump, so the addon resolves the song normally rather than
    # treating the music player (playing the clip) as forcing it again.
    home.setProperty("applemusic.goto", "jumped:%s" % pos)
    players = json.loads(xbmc.executeJSONRPC(json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "Player.GetActivePlayers"}))).get("result") or []
    pid = next((pl["playerid"] for pl in players if pl.get("type") == "audio"),
               players[0]["playerid"] if players else 0)
    res = xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "Player.GoTo",
                                          "params": {"playerid": pid, "to": int(pos)}}))
    kodiutils.log("Handed playlist item %s from the music player to the video player: %s" % (pos, res))
    return True


_LAST_SEEN = {}


def _on_clip(playing, pos):
    """Whether the music player is on the silent clip given for item pos.
    After Next, Kodi reports the clip's own path. When a song ends and Kodi
    moves on by itself, it queued the clip seconds earlier, and may report
    the playlist entry's plugin:// path instead; then the playlist position
    tells."""
    if os.path.basename(playing) == "silence.wav":
        return True
    playlist = xbmc.PlayList(xbmc.PLAYLIST_MUSIC)
    if playlist.getposition() != pos or pos >= playlist.size():
        return False
    return playing == playlist[pos].getPath()


LYRICS_HANDLER = "lyricsview.handler"


def claim_lyrics(ours):
    """Tell Lyrics View (script.module.lyricsview, the player's Lyrics
    button) to hand this addon its own songs, which have Apple's word
    timing; any other item it shows itself."""
    home = xbmcgui.Window(10000)
    if ours:
        home.setProperty(LYRICS_HANDLER, "plugin.audio.applemusic")
    elif home.getProperty(LYRICS_HANDLER) == "plugin.audio.applemusic":
        home.clearProperty(LYRICS_HANDLER)


class Reporter(xbmc.Player):
    """Sends a PLAY_START when one of this addon's streams starts and a
    PLAY_END when it finishes, is skipped or is stopped, so the play counts
    towards Apple's Recently Played, recommendations and Replay."""

    def __init__(self):
        super().__init__()
        self.api = Api()
        self.cur = None

    def _enabled(self):
        return media_user_token() and kodiutils.get_setting_bool("report_plays", True)

    def _ours(self):
        try:
            f = self.getPlayingFile()
        except Exception:
            return None
        if not f.startswith(proxy_mod.base()):
            return None
        u = urlparse(f)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/master.m3u8" and q.get("adam"):
            return {"id": q["adam"], "lib": q.get("lib") == "1", "video": False}
        if u.path == "/mv/master.m3u8" and q.get("adam"):
            return {"id": q["adam"], "lib": False, "video": True}
        return None

    def _live(self):
        """Live radio through this addon's proxy (its lyrics come from the
        song on air)."""
        try:
            return self.getPlayingFile().startswith(proxy_mod.base() + "/live/")
        except Exception:
            return False

    def _send(self, start, cur, reason=None):
        try:
            ev = self.api.play_event(start, cur["id"], cur["lib"], cur["video"], cur["duration"],
                                     0, cur["pos"], reason)
            self.api.report_play(ev)
        except Exception as exc:
            kodiutils.log_error("Play activity failed: %s" % exc)

    def end(self, reason=None):
        cur, self.cur = self.cur, None
        if not cur:
            return
        if reason is None:
            reason = NATURAL_END if cur["pos"] >= cur["duration"] - 3 else SKIPPED
        self._send(False, cur, reason)

    def onAVStarted(self):
        if handover():
            return    # Kodi is between players now; the song's own start follows
        item = self._ours()
        claim_lyrics((item and not item["video"]) or self._live())
        if self.cur:
            self.end()
        if not self._enabled():
            return
        item = self._ours()
        if not item:
            return
        try:
            item["duration"] = self.getTotalTime() or 0
        except Exception:
            item["duration"] = 0
        item["pos"] = 0
        self.cur = item
        self._send(True, item)

    def onPlayBackStarted(self):
        handover()

    def onPlayBackEnded(self):
        self.end(NATURAL_END)

    def onPlayBackStopped(self):
        claim_lyrics(False)
        self._stopped()

    def _stopped(self):
        self.end(None if not self.cur else (NATURAL_END if self.cur["pos"] >= self.cur["duration"] - 3 else PAUSED))

    def tick(self):
        # In case Kodi moved onto the clip without a start callback (a song
        # ending and the next starting gaplessly).
        handover()
        if self.cur:
            try:
                if self.isPlaying():
                    self.cur["pos"] = self.getTime()
                    if not self.cur["duration"]:
                        self.cur["duration"] = self.getTotalTime() or 0
            except Exception:
                pass


def library_artwork():
    """Give the songs and albums this addon added to Kodi's music library
    their Apple artwork. Kodi's scanner drops an add-on item's artwork, so
    after each scan the songs from this addon without a thumb get the one
    the listing saved (default.py's library_art.json), and each of their
    albums without a thumb gets its first song's."""
    artwork = kodiutils.read_json("library_art.json", {}) or {}
    if not artwork:
        return

    def rpc(method, params):
        return json.loads(xbmc.executeJSONRPC(json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))).get("result") or {}
    songs = rpc("AudioLibrary.GetSongs", {
        "properties": ["file", "albumid", "art"],
        "filter": {"field": "path", "operator": "startswith", "value": "plugin://plugin.audio.applemusic/"}
    }).get("songs") or []
    if not songs:
        # In case the path filter doesn't match plugin:// paths: all songs,
        # this addon's picked out here.
        songs = [x for x in (rpc("AudioLibrary.GetSongs", {"properties": ["file", "albumid", "art"]})
                             .get("songs") or []) if x.get("file", "").startswith("plugin://plugin.audio.applemusic/")]
    done_songs, album_art = 0, {}
    for song in songs:
        thumb = artwork.get(song.get("file"))
        if not thumb:
            continue
        album_art.setdefault(song.get("albumid"), thumb)
        if not (song.get("art") or {}).get("thumb"):
            rpc("AudioLibrary.SetSongDetails", {"songid": song["songid"], "art": {"thumb": thumb}})
            done_songs += 1
    done_albums = 0
    for albumid, thumb in album_art.items():
        if not albumid:
            continue
        current = (rpc("AudioLibrary.GetAlbumDetails", {"albumid": albumid, "properties": ["art"]})
                   .get("albumdetails") or {}).get("art") or {}
        if not current.get("thumb"):
            rpc("AudioLibrary.SetAlbumDetails", {"albumid": albumid, "art": {"thumb": thumb}})
            done_albums += 1
    # Artists from this addon's songs without a picture get Apple's, matched
    # by name (an artist from another source with the same name and no
    # picture gets it too: the same artist).
    pictures = kodiutils.read_json("library_artist_art.json", {}) or {}
    done_artists = 0
    if pictures:
        for artist in rpc("AudioLibrary.GetArtists", {"properties": ["art"], "albumartistsonly": False}
                          ).get("artists") or []:
            thumb = pictures.get(artist.get("artist") or artist.get("label"))
            if thumb and not (artist.get("art") or {}).get("thumb"):
                rpc("AudioLibrary.SetArtistDetails", {"artistid": artist["artistid"], "art": {"thumb": thumb}})
                done_artists += 1
    kodiutils.log("Library artwork: %d of %d song(s) from this addon; %d song(s), %d album(s) and "
                  "%d artist(s) given artwork" % (len([s for s in songs if s.get("file") in artwork]),
                                                  len(songs), done_songs, done_albums, done_artists))


def addon_songs():
    def rpc(method, params):
        return json.loads(xbmc.executeJSONRPC(json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))).get("result") or {}
    return [x for x in (rpc("AudioLibrary.GetSongs", {"properties": ["file"]}).get("songs") or [])
            if x.get("file", "").startswith("plugin://plugin.audio.applemusic/")]


class LibraryMonitor(xbmc.Monitor):
    def onNotification(self, sender, method, data):
        if method == "AudioLibrary.OnScanFinished":
            home = xbmcgui.Window(10000)
            if home.getProperty("applemusic.kodilib.remove"):
                if not home.getProperty("applemusic.kodilib.remove.served"):
                    # Another scan finished (e.g. Kodi's own update); the
                    # removal's scan hasn't read the empty list yet.
                    kodiutils.log("A music scan finished before the removal's scan; waiting for it")
                    return
                home.clearProperty("applemusic.kodilib.remove")
                home.clearProperty("applemusic.kodilib.remove.served")
                left = len(addon_songs())
                kodiutils.log("Kodi library removal: %d song(s) from this addon left" % left)
                kodiutils.notify("Removed your Apple Music songs from Kodi's library" if not left else
                                 "Kodi kept %d Apple Music song(s); see the log" % left)
                return
            try:
                library_artwork()
            except Exception as exc:
                kodiutils.log_error("Library artwork failed: %s" % exc)


if __name__ == "__main__":
    proxy = Proxy()
    try:
        proxy.start()
    except Exception as exc:
        kodiutils.log_error("Failed to start the proxy: %s" % exc)
        proxy = None
    reporter = Reporter()
    monitor = LibraryMonitor()
    while not monitor.waitForAbort(1):
        reporter.tick()
    if proxy:
        proxy.stop()
        kodiutils.log("Proxy stopped")
