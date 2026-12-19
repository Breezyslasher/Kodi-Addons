"""Now playing: while a TuneIn station plays, the player shows the song on
air (title, artist, cover) from TuneIn's now-playing service, refreshed
when TuneIn says it may have changed (its "Ttl", 10 s to 5 min)."""

import json

import xbmc
import xbmcgui

from lib import kodiutils as ku
from lib.api import TuneIn

PLAYING = "tunein.playing"       # set by default.py when it starts a station
TICK = 1


class Player(xbmc.Player):
    def onPlayBackStopped(self):
        xbmcgui.Window(10000).clearProperty(PLAYING)

    def onPlayBackEnded(self):
        xbmcgui.Window(10000).clearProperty(PLAYING)


def current(home):
    try:
        return json.loads(home.getProperty(PLAYING) or "{}")
    except ValueError:
        return {}


def show(player, info, station):
    try:
        li = player.getPlayingItem()
    except RuntimeError:
        return
    tag = li.getMusicInfoTag()
    tag.setTitle(info.get("title") or station.get("name") or "")
    tag.setArtist(info.get("artist") or info.get("station") or station.get("name") or "")
    tag.setAlbum(info.get("station") or station.get("name") or "")
    art = info.get("image") or station.get("image") or ""
    if art:
        li.setArt({"thumb": art, "icon": art})
    player.updateInfoTag(li)


def run():
    monitor, player, home = xbmc.Monitor(), Player(), xbmcgui.Window(10000)
    api = TuneIn()
    playing_id, wait, last = None, 0, None
    while not monitor.waitForAbort(TICK):
        station = current(home)
        gid = station.get("id")
        if gid != playing_id:
            playing_id, wait, last = gid, 2, None    # a moment for the stream to start
        if not gid or not gid.startswith("s") or not player.isPlayingAudio():
            continue
        if not ku.get_setting_bool("now_playing", True):
            continue
        wait -= TICK
        if wait > 0:
            continue
        try:
            playing = player.getPlayingFile()
        except RuntimeError:
            continue
        if station.get("url") and playing != station["url"] and "plugin.audio.tunein" not in playing:
            home.clearProperty(PLAYING)              # something else is playing now
            continue
        info = api.now_playing(gid)
        wait = min(300, max(10, int(info.get("ttl") or 60)))
        key = (info.get("title"), info.get("artist"), info.get("image"))
        if info and key != last:
            last = key
            show(player, info, station)
            if ku.get_setting_bool("debug_log"):
                ku.log("now playing %s: %s - %s" % (gid, info.get("artist"), info.get("title")))


if __name__ == "__main__":
    run()
