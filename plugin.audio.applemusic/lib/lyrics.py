"""Apple's TTML lyrics: parsing, LRC for Kodi's info tag, and a synced
full-screen lyrics view.

Apple serves two TTML files per song (the catalogue song's "lyrics" and
"syllable-lyrics" relationships): line-timed (<p begin end>) and word-timed
(each word a <span begin end> inside its line). The view uses the word
timing when it has it, so the current line fills in as it is sung.
"""

import re
import threading
import xml.etree.ElementTree as ET

try:
    import xbmc
    import xbmcgui
except ImportError:      # parsing is usable (and tested) outside Kodi
    xbmc = xbmcgui = None


def _seconds(value):
    """TTML clock values as Apple writes them: "12.345", "1:02.345",
    "00:01:02.345", optionally with a trailing "s"."""
    if not value:
        return None
    value = value.strip().rstrip("s")
    try:
        parts = [float(p) for p in value.split(":")]
    except ValueError:
        return None
    total = 0.0
    for part in parts:
        total = total * 60 + part
    return total


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse(ttml):
    """[{start, end, text, words: [(start, end, text)]}] for each line.

    words is filled from timed <span>s (syllable lyrics); start/end are None
    for unsynced lyrics."""
    root = ET.fromstring(ttml)
    lines = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        # Apple wraps background vocals in <span ttm:role="x-bg">; they
        # overlap the lead line, so they are left out of the line and its
        # word timing.
        for parent in list(p.iter()):
            for child in list(parent):
                if any(k.endswith("role") and "bg" in (v or "") for k, v in child.attrib.items()):
                    tail = child.tail
                    parent.remove(child)
                    if tail and len(parent):
                        parent[-1].tail = (parent[-1].tail or "") + tail
        words = []
        for span in p.iter():
            if span is p or _local(span.tag) != "span" or span.get("begin") is None:
                continue
            text = "".join(span.itertext()) + (span.tail or "")
            words.append((_seconds(span.get("begin")), _seconds(span.get("end")), text))
        text = re.sub(r"\s+", " ", "".join(p.itertext())).strip()
        if text:
            lines.append({"start": _seconds(p.get("begin")), "end": _seconds(p.get("end")),
                          "text": text, "words": words})
    return lines


def convert(ttml):
    """(lyrics text for the song's info tag, plain text, synced?).

    Line-synced lyrics become LRC ("[mm:ss.xx]line"), the format Kodi's
    lyrics scripts read; unsynced lyrics are plain lines."""
    lines = parse(ttml)
    if not lines:
        return "", "", False
    plain = "\n".join(l["text"] for l in lines)
    if all(l["start"] is not None for l in lines):
        lrc = "\n".join("[%02d:%05.2f]%s" % (int(l["start"] // 60), l["start"] % 60, l["text"]) for l in lines)
        return lrc, plain, True
    return plain, plain, False


# Sung words are white, the same as the focused line itself; the words not
# yet sung are dimmed, so the word-by-word fill still shows.
SUNG_COLOR = "FFFFFFFF"


def karaoke(line, now):
    """The line with the words already sung in white and the rest dimmed."""
    if not line["words"]:
        return line["text"]
    sung, rest = "", ""
    for start, end, text in line["words"]:
        if start is not None and now >= start:
            sung += text
        else:
            rest += text
    return "[COLOR %s]%s[/COLOR][COLOR 80FFFFFF]%s[/COLOR]" % (SUNG_COLOR, sung, rest)


def current_index(lines, now):
    idx = -1
    for i, line in enumerate(lines):
        if line["start"] is not None and line["start"] <= now:
            idx = i
        else:
            break
    return idx


if xbmcgui is not None:
    import os
    import xbmcaddon

    ADDON_PATH = xbmcaddon.Addon("plugin.audio.applemusic").getAddonInfo("path")
    # Back, previous menu and stop close; transport keys go to the player.
    CLOSE = (9, 10, 92)
    PASS = {12: "PlayerControl(Play)", 14: "PlayerControl(Next)", 15: "PlayerControl(Previous)",
            13: "PlayerControl(Stop)", 77: "PlayerControl(Forward)", 78: "PlayerControl(Rewind)"}

    LONG_LINE = 36

    class LyricsDialog(xbmcgui.WindowXMLDialog):
        """Lyrics over Kodi's player, from the addon's skin file
        (resources/skins/Default/1080i/script-applemusic-lyrics.xml): the
        visualisation stays visible, the header is the player's own info
        labels, and a fixedlist keeps the current line focused while Kodi
        scrolls the rest past it. Word-timed lines fill in as they are sung."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.lines = kwargs.get("lines") or []
            self.loader = kwargs.get("loader")
            self.player = xbmc.Player()
            self.running = True

        @classmethod
        def create(cls, lines, loader=None):
            return cls("script-applemusic-lyrics.xml", ADDON_PATH, "Default", "1080i",
                       lines=lines, loader=loader)

        def onInit(self):
            self.list = self.getControl(100)
            self.status = self.getControl(201)
            self._fill(self.lines)
            threading.Thread(target=self._follow, daemon=True).start()

        def _fill(self, lines):
            self.lines = lines or []
            self.synced = bool(self.lines) and all(l["start"] is not None for l in self.lines)
            self.list.reset()
            items = []
            for l in self.lines:
                item = xbmcgui.ListItem(l["text"])
                # About 40 characters of font37 fit the 730-wide column (two
                # screenshots: a 40-character line just fitted, a 54-character
                # one was cut); past 36 the current line uses the wrapping
                # textbox, leaving room for wide letters.
                if len(l["text"]) > LONG_LINE:
                    item.setProperty("long", "1")
                items.append(item)
            self.list.addItems(items or [xbmcgui.ListItem("No lyrics for this song")])
            words = any(l["words"] for l in self.lines)
            self.status.setLabel("Synced lyrics, word by word" if words else
                                 "Synced lyrics" if self.synced else "Lyrics" if self.lines else "")
            self.shown = -1

        def _follow(self):
            monitor = xbmc.Monitor()
            playing = None
            while self.running and not monitor.abortRequested():
                try:
                    if not self.player.isPlaying():
                        break
                    now = self.player.getTime()
                    current = self.player.getPlayingFile()
                except Exception:
                    break
                if playing is None:
                    playing = current
                elif current != playing:
                    playing = current
                    try:
                        self._fill(self.loader() if self.loader else [])
                    except Exception:
                        self._fill([])
                if self.synced:
                    idx = max(0, current_index(self.lines, now))
                    if idx != self.shown:
                        if 0 <= self.shown < len(self.lines):
                            self.list.getListItem(self.shown).setLabel(self.lines[self.shown]["text"])
                        self.list.selectItem(idx)
                        self.shown = idx
                    if self.lines[idx]["words"]:
                        self.list.getListItem(idx).setLabel(karaoke(self.lines[idx], now))
                monitor.waitForAbort(0.1)
            self.running = False
            self.close()

        def onAction(self, action):
            aid = action.getId()
            if aid in CLOSE:
                self.running = False
                self.close()
            elif aid in PASS:
                xbmc.executebuiltin(PASS[aid])
