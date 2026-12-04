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

    def wrapped_lines(text, per_line):
        """How many lines a textbox wraps text into: greedy word wrap on an
        estimated characters-per-line (measured on screenshots of Estuary:
        ~58 characters of font27 and ~40 of font37 fill the 730 column)."""
        lines, used = 1, 0
        for word in text.split():
            need = len(word) + (1 if used else 0)
            if used and used + need > per_line:
                lines += 1
                used = len(word)
            else:
                used += need
        return lines

    class LyricsDialog(xbmcgui.WindowXMLDialog):
        """Lyrics over Kodi's player, from the addon's skin file
        (resources/skins/Default/1080i/script-applemusic-lyrics.xml): the
        visualisation stays visible and the header is the player's own info
        labels. The lines are laid out here rather than in a Kodi list, whose
        rows all share one height: each lyric is as tall as its wrapped text,
        the current one is centred in the column, and word-timed lines fill
        in as they are sung."""

        TOP, BOTTOM = 215, 1060          # the lyric column (1080 units)
        ANCHOR = 600                     # centre of the current line
        # Characters per line, from screenshots: a 48-character line fits
        # font37 on one line; font27 wrapped a 59-character line after 53.
        CUR_CHARS, CUR_LINE = 48, 52     # font37
        REST_CHARS, REST_LINE = 53, 40   # font27
        GAP, CUR_GAP = 16, 34            # between lines / around the current one
        POOL = range(301, 321)

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.lines = kwargs.get("lines") or []
            self.loader = kwargs.get("loader")
            self.player = xbmc.Player()
            self.running = True
            self.browse = 0              # lines browsed away from the song
            self.sung = 0
            self.lock = threading.Lock()  # the follow thread and key presses both lay out

        @classmethod
        def create(cls, lines, loader=None):
            return cls("script-applemusic-lyrics.xml", ADDON_PATH, "Default", "1080i",
                       lines=lines, loader=loader)

        def onInit(self):
            self.current = self.getControl(300)
            self.pool = [self.getControl(i) for i in self.POOL]
            self.buttons = [self.getControl(i) for i in range(400, 421)]
            self.button_line = {}
            self.moves = 0
            self.status = self.getControl(201)
            self._fill(self.lines)
            self.setFocusId(400)
            threading.Thread(target=self._follow, daemon=True).start()

        def _fill(self, lines):
            with self.lock:
                self.lines = lines or []
                self.synced = bool(self.lines) and all(l["start"] is not None for l in self.lines)
                words = any(l["words"] for l in self.lines)
                self.status.setLabel("Synced lyrics, word by word" if words else
                                     "Synced lyrics" if self.synced else "Lyrics" if self.lines else "")
                self.browse = 0
                self.sung = 0
                self.shown = None
                self.shown_text = None
                self._layout(0, 0.0)

        def _place(self, label, button, y, h, line):
            label.setPosition(1140, y)
            label.setHeight(h)
            button.setPosition(1140, y)
            button.setHeight(h)
            self.button_line[button.getId()] = line

        def _layout(self, idx, now):
            """Place the line in view centred on ANCHOR and stack the others
            above and below it, each as tall as its wrapped text. Near the
            start, where the lines above can't fill the space over the
            centre, the lyrics start at the top instead, as a list does."""
            self.button_line = {}
            used = []
            if not self.lines:
                self.current.setLabel("No lyrics for this song")
                self._place(self.current, self.buttons[0], self.ANCHOR - self.CUR_LINE // 2,
                            self.CUR_LINE + 8, None)
                used = [self.current]
            else:
                idx = max(0, min(idx, len(self.lines) - 1))
                cur = self.lines[idx]
                h = wrapped_lines(cur["text"], self.CUR_CHARS) * self.CUR_LINE + 8
                heights = [wrapped_lines(self.lines[i]["text"], self.REST_CHARS) * self.REST_LINE + 6
                           for i in range(idx)]
                top = self.ANCHOR - h // 2
                above = sum(heights) + self.GAP * max(0, idx - 1) + (self.CUR_GAP if idx else 0)
                if top - above > self.TOP:
                    top = self.TOP + above
                self._place(self.current, self.buttons[0], top, h, idx)
                self.current.setLabel(karaoke(cur, now) if self.synced and now >= 0 else cur["text"])
                used = [self.current, self.buttons[0]]
                free = list(zip(self.pool, self.buttons[1:]))
                # Lines before the one in view, upward
                y = top - self.CUR_GAP
                i = idx - 1
                while i >= 0 and free:
                    lh = heights[i]
                    if y - lh < self.TOP:
                        break
                    label, button = free.pop()
                    self._place(label, button, y - lh, lh, i)
                    label.setLabel(self.lines[i]["text"])
                    used += [label, button]
                    y -= lh + self.GAP
                    i -= 1
                # Lines after it, downward
                y = top + h + self.CUR_GAP
                i = idx + 1
                while i < len(self.lines) and free:
                    lh = wrapped_lines(self.lines[i]["text"], self.REST_CHARS) * self.REST_LINE + 6
                    if y + lh > self.BOTTOM:
                        break
                    label, button = free.pop()
                    self._place(label, button, y, lh, i)
                    label.setLabel(self.lines[i]["text"])
                    used += [label, button]
                    y += lh + self.GAP
                    i += 1
            # Only hide what is unused: hiding and re-showing everything
            # would flicker.
            for c in [self.current] + self.pool + self.buttons:
                c.setVisible(c in used)

        def _show(self, now):
            """Lay out the line in view (the sung line plus browsing), or
            just refresh the word-by-word fill when it hasn't changed."""
            with self.lock:
                if not self.lines:
                    if self.shown is None:
                        self._layout(0, now)
                        self.shown = 0
                    return
                idx = max(0, min(len(self.lines) - 1, self.sung + self.browse))
                self.browse = idx - self.sung        # stop at the first and last line
                self.view_idx = idx
                if idx != self.shown:
                    if self.shown is not None:
                        # Slide the lyrics a line, like the old list's
                        # scrolltime; alternating the value replays the
                        # skin's conditional animation.
                        self.moves += 1
                        self.setProperty("move", ("d" if idx > self.shown else "u") + str(self.moves % 2 + 1))
                    self._layout(idx, now if idx == self.sung else -1)
                    self.shown = idx
                    self.shown_text = None
                elif self.synced and idx == self.sung and self.lines[idx]["words"]:
                    text = karaoke(self.lines[idx], now)
                    if text != self.shown_text:
                        self.current.setLabel(text)
                        self.shown_text = text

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
                sung = max(0, current_index(self.lines, now)) if self.synced else 0
                if sung != self.sung:
                    # A new line is sung: back to the song, as the old
                    # list's selectItem did (browsing stays put until then).
                    self.sung = sung
                    self.browse = 0
                self._show(now)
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
            elif aid in (3, 4, 104, 105) and self.lines:      # up / down, mouse wheel: browse
                self.browse += 1 if aid in (4, 105) else -1
                if aid in (3, 4):
                    self.setFocusId(400)      # select then plays the line in view
                try:
                    now = self.player.getTime()
                except Exception:
                    now = 0.0
                self._show(now)               # straight away, as a list moves

        def onClick(self, control_id):
            """A click on a line (or select on the focused one) plays from it."""
            line = self.button_line.get(control_id)
            if line is None or not self.synced:
                return
            start = self.lines[line]["start"]
            if start is not None:
                self.player.seekTime(max(0.0, start - 0.05))
            self.browse = 0
