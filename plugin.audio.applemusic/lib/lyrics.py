"""Apple's TTML lyrics: parsing, LRC for Kodi's info tag, and a synced
full-screen lyrics view.

Apple serves two TTML files per song (the catalogue song's "lyrics" and
"syllable-lyrics" relationships): line-timed (<p begin end>) and word-timed
(each word a <span begin end> inside its line). The view uses the word
timing when it has it, so the current line fills in as it is sung.
"""

import re
import threading
import time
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


# Characters of the current-line font (font37) that fit the 730-wide
# column, from a screenshot where a 48-character line just fitted; a little
# under, since letters vary in width.
ROW_CHARS = 44


def rows(lines, per_row=ROW_CHARS):
    """Split each lyric line into rows of at most per_row characters
    (greedy word wrap), since a Kodi list row is one line high and every row
    the same height. Each row is {line, start, end}: its line's index and
    its character span in that line's text."""
    out = []
    for i, line in enumerate(lines):
        text = line["text"]
        a = 0
        while a < len(text):
            if len(text) - a <= per_row:
                b = len(text)
            else:
                cut = text.rfind(" ", a, a + per_row + 1)
                b = cut if cut > a else a + per_row
            out.append({"line": i, "start": a, "end": b})
            a = b + 1 if b < len(text) and text[b] == " " else b
    return out


def sung_chars(line, now):
    """How many characters of the line's text have been sung."""
    if not line["words"]:
        return 0
    sung = "".join(t for start, end, t in line["words"] if start is not None and now >= start)
    return len(re.sub(r"\s+", " ", sung).lstrip())


def row_karaoke(line, row, now):
    """One row of the current line: the part already sung white, the rest
    dimmed."""
    text = line["text"][row["start"]:row["end"]]
    if not line["words"]:
        return text
    n = max(0, min(len(text), sung_chars(line, now) - row["start"]))
    return "[COLOR %s]%s[/COLOR][COLOR 80FFFFFF]%s[/COLOR]" % (SUNG_COLOR, text[:n], text[n:])


if xbmcgui is not None:
    import os
    import xbmcaddon

    ADDON_PATH = xbmcaddon.Addon("plugin.audio.applemusic").getAddonInfo("path")
    # Back, previous menu and stop close; transport keys go to the player.
    CLOSE = (9, 10, 92)
    PASS = {12: "PlayerControl(Play)", 14: "PlayerControl(Next)", 15: "PlayerControl(Previous)",
            13: "PlayerControl(Stop)", 77: "PlayerControl(Forward)", 78: "PlayerControl(Rewind)"}

    class LyricsDialog(xbmcgui.WindowXMLDialog):
        """Lyrics over Kodi's player, from the addon's skin file
        (resources/skins/Default/1080i/script-applemusic-lyrics.xml): the
        visualisation stays visible, the header is the player's own info
        labels, and a fixedlist holds the lyrics, so Kodi itself scrolls,
        follows keys and the mouse, and animates (build 22's list). Long
        lines are split into rows before they reach the list, so every row
        is one line and none is cut off or leaves a gap; the rows of the
        line being sung are shown large, and fill in word by word."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.lines = kwargs.get("lines") or []
            self.loader = kwargs.get("loader")
            self.player = xbmc.Player()
            self.running = True
            self.last_user = 0.0         # when the lyrics were last scrolled by hand
            self.selected = None         # the row the addon last selected
            self.expect = None           # ...and is waiting for Kodi to apply

        IDLE = 5.0                       # seconds after scrolling before following again

        @classmethod
        def create(cls, lines, loader=None):
            return cls("script-applemusic-lyrics.xml", ADDON_PATH, "Default", "1080i",
                       lines=lines, loader=loader)

        def onInit(self):
            self.list = self.getControl(100)
            self.status = self.getControl(201)
            self._fill(self.lines)
            self.setFocusId(100)
            threading.Thread(target=self._follow, daemon=True).start()

        def _fill(self, lines):
            self.lines = lines or []
            self.synced = bool(self.lines) and all(l["start"] is not None for l in self.lines)
            self.rows = rows(self.lines)
            self.first_row = {}
            items = []
            for n, row in enumerate(self.rows):
                self.first_row.setdefault(row["line"], n)
                items.append(xbmcgui.ListItem(self.lines[row["line"]]["text"][row["start"]:row["end"]]))
            self.list.reset()
            self.list.addItems(items or [xbmcgui.ListItem("No lyrics for this song")])
            words = any(l["words"] for l in self.lines)
            self.status.setLabel("Synced lyrics, word by word" if words else
                                 "Synced lyrics" if self.synced else "Lyrics" if self.lines else "")
            self.shown = -1
            self.shown_text = {}
            self.selected = None
            self.last_user = 0.0          # a new song starts by following

        def _line_rows(self, idx):
            return [n for n, r in enumerate(self.rows) if r["line"] == idx]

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
                        # The old line's rows back to plain text and small;
                        # the new line's rows large. As in build 22, the list
                        # is moved only when a new line starts, so browsing
                        # stays put until then.
                        if 0 <= self.shown < len(self.lines):
                            for n in self._line_rows(self.shown):
                                item = self.list.getListItem(n)
                                r = self.rows[n]
                                item.setLabel(self.lines[self.shown]["text"][r["start"]:r["end"]])
                                item.setProperty("current", "")
                        for n in self._line_rows(idx):
                            self.list.getListItem(n).setProperty("current", "1")
                        self.shown = idx
                        self.shown_text = {}
                    # Follow the song unless the lyrics were scrolled by hand
                    # in the last IDLE seconds: then the sung line is only
                    # highlighted where it is, and the list stays put.
                    self._watch_user()
                    target = self.first_row.get(idx, 0)
                    if time.time() - self.last_user > self.IDLE and target != self.selected:
                        self._select(target)
                    if self.lines[idx]["words"]:
                        for n in self._line_rows(idx):
                            text = row_karaoke(self.lines[idx], self.rows[n], now)
                            if self.shown_text.get(n) != text:
                                self.list.getListItem(n).setLabel(text)
                                self.shown_text[n] = text
                monitor.waitForAbort(0.1)
            self.running = False
            self.close()

        def _select(self, row):
            # selectItem is applied by Kodi's GUI thread, so the list reports
            # the old row for a moment; that isn't the user scrolling.
            self.expect = (self.list.getSelectedPosition(), time.time() + 1.0)
            self.list.selectItem(row)
            self.selected = row

        def _watch_user(self):
            """Notice the list moved by hand: keys, the wheel, touch or the
            mouse all change the selected row without the addon."""
            pos = self.list.getSelectedPosition()
            if self.expect:
                old, until = self.expect
                if pos == old and pos != self.selected and time.time() < until:
                    return                    # Kodi hasn't applied our selectItem yet
                self.expect = None
            if self.selected is not None and pos != self.selected:
                self.last_user = time.time()
                self.selected = pos

        def onClick(self, control_id):
            """Click (or select) on a lyric plays the song from its line."""
            if control_id != 100 or not self.synced or not self.rows:
                return
            pos = self.list.getSelectedPosition()
            if 0 <= pos < len(self.rows):
                start = self.lines[self.rows[pos]["line"]]["start"]
                if start is not None:
                    self.player.seekTime(max(0.0, start - 0.05))
                    self.last_user = 0.0      # follow the song again from there

        def onAction(self, action):
            aid = action.getId()
            if aid in CLOSE:
                self.running = False
                self.close()
            elif aid in PASS:
                xbmc.executebuiltin(PASS[aid])
            elif aid in (3, 4, 5, 6, 104, 105):              # keys, page keys, wheel
                self.last_user = time.time()
