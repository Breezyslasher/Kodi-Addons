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


def karaoke(line, now):
    """The line with the words already sung in white and the rest dimmed."""
    if not line["words"]:
        return "[COLOR FFFFFFFF]%s[/COLOR]" % line["text"]
    sung, rest = "", ""
    for start, end, text in line["words"]:
        if start is not None and now >= start:
            sung += text
        else:
            rest += text
    return "[COLOR FFFFFFFF]%s[/COLOR][COLOR 66FFFFFF]%s[/COLOR]" % (sung, rest)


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
    BLACK = os.path.join(xbmcaddon.Addon("plugin.audio.applemusic").getAddonInfo("path"),
                         "resources", "media", "black.png")
    ACTION_CLOSE = (9, 10, 92, 13)      # parent dir, previous menu, back, stop
    CENTER = 0x00000002 | 0x00000004    # XBFONT_CENTER_X | XBFONT_CENTER_Y

    class LyricsView(xbmcgui.WindowDialog):
        """Full-screen synced lyrics over the album art, following the player."""

        def __init__(self, lines, title, artist, art):
            super().__init__()
            self.lines = lines
            self.player = xbmc.Player()
            self.running = True
            # Black backdrop, the album art darkened over it (colorDiffuse
            # multiplies the texture), cropped to fill the screen.
            self.addControl(xbmcgui.ControlImage(0, 0, 1280, 720, BLACK))
            if art:
                self.addControl(xbmcgui.ControlImage(0, 0, 1280, 720, art, aspectRatio=1,
                                                     colorDiffuse="0xFF3A3A3A"))
            self.addControl(xbmcgui.ControlLabel(60, 40, 1160, 40, "[B]%s[/B]" % title, font="font30_title",
                                                 textColor="FFFFFFFF", alignment=CENTER))
            self.addControl(xbmcgui.ControlLabel(60, 82, 1160, 30, artist, font="font13",
                                                 textColor="99FFFFFF", alignment=CENTER))
            # Two lines before, the current line, three after.
            rows = [(170, "font13", "55FFFFFF"), (230, "font13", "77FFFFFF"),
                    (310, "font30_title", "FFFFFFFF"),
                    (400, "font13", "77FFFFFF"), (460, "font13", "55FFFFFF"), (520, "font13", "44FFFFFF")]
            self.rows = []
            for y, font, color in rows:
                label = xbmcgui.ControlLabel(40, y, 1200, 70 if font != "font13" else 50, "", font=font,
                                             textColor=color, alignment=CENTER)
                self.addControl(label)
                self.rows.append(label)
            self.thread = threading.Thread(target=self._follow, daemon=True)
            self.thread.start()

        def _follow(self):
            monitor = xbmc.Monitor()
            shown = None
            while self.running and not monitor.abortRequested():
                try:
                    if not self.player.isPlaying():
                        break
                    now = self.player.getTime()
                except Exception:
                    break
                idx = current_index(self.lines, now)
                around = [idx + k for k in (-2, -1, 0, 1, 2, 3)]
                texts = []
                for k, i in enumerate(around):
                    if 0 <= i < len(self.lines):
                        texts.append(karaoke(self.lines[i], now) if k == 2 else self.lines[i]["text"])
                    else:
                        texts.append("")
                if texts != shown:
                    for label, text in zip(self.rows, texts):
                        label.setLabel(text)
                    shown = texts
                monitor.waitForAbort(0.1)
            self.running = False
            self.close()

        def onAction(self, action):
            if action.getId() in ACTION_CLOSE:
                self.running = False
                self.close()
