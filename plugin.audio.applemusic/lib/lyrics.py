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
    return "[COLOR FFFFFFFF]%s[/COLOR][COLOR FF8A8A90]%s[/COLOR]" % (sung, rest)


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

    WHITE = os.path.join(os.path.dirname(BLACK), "white.png")
    SLIDE = [("visible", "effect=slide start=0,40 end=0,0 time=260 tween=cubic easing=out")]

    class LyricsView(xbmcgui.WindowDialog):
        """The lyrics side sheet from Vita_plex (resources/xml/activity/
        player.xml, PlayerActivity::buildLyricsRows / the highlight code in
        src/activity/player_activity.cpp), drawn over Kodi's player:

          * a dim scrim (#08080973) over the player, which stays visible
          * a sheet on the right, 460 of the Vita's 960 units wide (613 of
            Kodi's 1280), #202022, padded 22, titled "Lyrics"
          * left-aligned lines in three states: sung #5C5C63, to come
            #8A8A90, the current one lit white and larger
          * the current line held 40% of the way down the sheet
          * word-timed lines light word by word
        """

        X, W = 1280 - 613, 613
        PAD = 29                      # 22 Vita units
        ANCHOR = 0.4
        SUNG, TO_COME = "FF5C5C63", "FF8A8A90"
        REST_FONT, ACTIVE_FONT = "font13", "font27"
        ROW_H, ACTIVE_H = 62, 84

        def __init__(self, lines, title, artist, art):
            super().__init__()
            self.lines = lines
            self.player = xbmc.Player()
            self.running = True
            self.addControl(xbmcgui.ControlImage(0, 0, 1280, 720, WHITE, colorDiffuse="0x73080809"))
            self.addControl(xbmcgui.ControlImage(self.X, 0, self.W, 720, WHITE, colorDiffuse="0xFF202022"))
            self.addControl(xbmcgui.ControlLabel(self.X + self.PAD, self.PAD, self.W - 2 * self.PAD, 36,
                                                 "Lyrics", font="font13", textColor="FFFFFFFF"))
            sub = " - ".join(x for x in (title, artist) if x)
            self.addControl(xbmcgui.ControlLabel(self.X + self.PAD, self.PAD + 34, self.W - 2 * self.PAD, 28,
                                                 sub, font="font12", textColor=self.TO_COME))
            # Rows laid out around the anchor: lines above it are sung, below
            # to come. The list area starts under the title.
            top, bottom = self.PAD + 80, 720 - 8
            anchor_y = int(top + (bottom - top) * self.ANCHOR)
            self.above = max(1, (anchor_y - top) // self.ROW_H)
            self.below = max(1, (bottom - anchor_y - self.ACTIVE_H) // self.ROW_H)
            self.rows = []
            y = anchor_y - self.above * self.ROW_H
            for k in range(self.above + 1 + self.below):
                active = k == self.above
                h = self.ACTIVE_H if active else self.ROW_H
                box = xbmcgui.ControlTextBox(self.X + self.PAD, y, self.W - 2 * self.PAD, h,
                                             font=self.ACTIVE_FONT if active else self.REST_FONT,
                                             textColor="FFFFFFFF" if active else (self.SUNG if k < self.above else self.TO_COME))
                self.addControl(box)
                box.setAnimations(SLIDE)
                self.rows.append(box)
                y += h
            self.thread = threading.Thread(target=self._follow, daemon=True)
            self.thread.start()

        def _texts(self, idx, now):
            out = []
            for k in range(len(self.rows)):
                i = idx + k - self.above
                if not 0 <= i < len(self.lines):
                    out.append("")
                elif k == self.above:
                    out.append(karaoke(self.lines[i], now))
                else:
                    out.append(self.lines[i]["text"])
            return out

        def _follow(self):
            monitor = xbmc.Monitor()
            shown_idx, shown = None, None
            while self.running and not monitor.abortRequested():
                try:
                    if not self.player.isPlaying():
                        break
                    now = self.player.getTime()
                except Exception:
                    break
                idx = current_index(self.lines, now)
                texts = self._texts(idx, now)
                if idx != shown_idx:
                    for box, text in zip(self.rows, texts):
                        box.setVisible(False)
                        box.setText(text)
                        box.setVisible(True)
                    shown_idx = idx
                elif texts != shown:
                    self.rows[self.above].setText(texts[self.above])
                shown = texts
                monitor.waitForAbort(0.08)
            self.running = False
            self.close()

        def onAction(self, action):
            if action.getId() in ACTION_CLOSE:
                self.running = False
                self.close()
