"""Lyrics View as a lyrics add-on (xbmc.python.lyrics): what the player's
Lyrics button runs once it is chosen there (Estuary's MusicOSD runs
RunScript($INFO[Skin.String(LyricScript_Path)]), and lists the
xbmc.python.lyrics add-ons when that is empty).

For the item playing, in order:

1. An add-on that has better lyrics for it: one that put its id in the
   home window property "lyricsview.handler" while its item plays (Apple
   Music does, for its word-timed lyrics) is run instead.
2. The lyrics on the item's music info tag (MusicPlayer.Lyrics): embedded
   lyrics of local files, or LRC an add-on attached.
3. A .lrc file next to a local or network file (song.mp3 -> song.lrc).
"""

import os
import sys

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from lyricsview import MODULE_ID, parse_lrc, show  # noqa: E402

HANDLER = "lyricsview.handler"


def log(msg):
    xbmc.log("[%s] %s" % (MODULE_ID, msg), xbmc.LOGINFO)


def handler():
    """The add-on that asked to show its own item's lyrics, if installed."""
    addon_id = xbmcgui.Window(10000).getProperty(HANDLER)
    if not addon_id or addon_id == MODULE_ID:
        return None
    try:
        xbmcaddon.Addon(addon_id)
    except RuntimeError:
        return None
    return addon_id


def sidecar(path):
    """The text of path's .lrc file, for files Kodi can read directly."""
    if not path or "://" in path and not path.split("://", 1)[0] in ("smb", "nfs", "file", "special"):
        return ""
    lrc = os.path.splitext(path)[0] + ".lrc"
    if not xbmcvfs.exists(lrc):
        return ""
    f = xbmcvfs.File(lrc)
    try:
        return f.read()
    finally:
        f.close()


def current_lines():
    text = xbmc.getInfoLabel("MusicPlayer.Lyrics")
    source = "the song's info tag"
    if not text.strip():
        text = sidecar(xbmc.getInfoLabel("Player.FilenameAndPath"))
        source = "a .lrc file"
    lines = parse_lrc(text) if text.strip() else []
    log("Lyrics from %s: %d line(s)" % (source, len(lines)) if lines else "No lyrics for this item")
    return lines


def main():
    if not xbmc.Player().isPlaying():
        return xbmcgui.Dialog().notification("Lyrics", "Nothing is playing", xbmcgui.NOTIFICATION_INFO, 3000)
    other = handler()
    if other:
        log("Handing the lyrics to %s" % other)
        return xbmc.executebuiltin("RunScript(%s)" % other)
    lines = current_lines()
    if not lines:
        s = xbmcaddon.Addon(MODULE_ID).getLocalizedString
        return xbmcgui.Dialog().notification("Lyrics", s(30000), xbmcgui.NOTIFICATION_INFO, 3000)
    show(lines, loader=current_lines)


if __name__ == "__main__":
    main()
