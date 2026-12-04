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
        return "[COLOR FFFFC23D]%s[/COLOR]" % line["text"]
    sung, rest = "", ""
    for start, end, text in line["words"]:
        if start is not None and now >= start:
            sung += text
        else:
            rest += text
    return "[COLOR FFFFC23D]%s[/COLOR][COLOR FF8A8A90]%s[/COLOR]" % (sung, rest)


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

    MEDIA = os.path.dirname(BLACK)
    WHITE = os.path.join(MEDIA, "white.png")

    def media(name):
        return os.path.join(MEDIA, name)

    def clock(seconds):
        seconds = max(0, int(seconds))
        return "%d:%02d" % (seconds // 60, seconds % 60)

    SLIDE = [("visible", "effect=slide start=0,36 end=0,0 time=240 tween=cubic easing=out")]

    class LyricsView(xbmcgui.WindowDialog):
        """Vita_plex's full-screen lyrics view (resources/xml/activity/
        player_mobile.xml, lyrics_overlay; the row and highlight code in
        src/activity/player_activity.cpp), laid out for Kodi's 1280x720:

          * opaque #1B1B1D ground
          * header: collapse chevron, centred title (white) / artist
            (#B4B4BA) / SYNCED or UNSYNCED (#8A8A90), queue button
          * a centred lyric column, the current line held at its middle:
            sung #5C5C63, to come #8A8A90, current gold #FFC23D and larger
            (Vita sizes 19 rest / 27 active), words lighting gold one by one
          * mini transport: elapsed (#B4B4BA) / scrubber / remaining
            (#8A8A90), then previous, play/pause on a #E5A00D disc, next
          * stays open across track changes and loads the new song's lyrics
        """

        SUNG, TO_COME = "FF5C5C63", "FF8A8A90"
        REST_FONT, ACTIVE_FONT = "font13", "font30_title"
        COL_X, COL_W = 120, 1040
        TOP, BOTTOM = 128, 560            # lyric column
        ROW_H, ACTIVE_H = 48, 78

        def __init__(self, lines, title, artist, art, loader=None):
            super().__init__()
            self.player = xbmc.Player()
            self.loader = loader          # catalog id -> (lines, title, artist) for track changes
            self.running = True
            self.addControl(xbmcgui.ControlImage(0, 0, 1280, 720, WHITE, colorDiffuse="0xFF1B1B1D"))

            # Header
            self.back = self._icon_button(40, 26, 64, "chevron-down.png")
            self.queue = self._icon_button(1176, 26, 64, "format-list-group.png")
            self.title = xbmcgui.ControlLabel(160, 24, 960, 34, "", font="font13", textColor="FFFFFFFF",
                                              alignment=0x00000002)
            self.artist = xbmcgui.ControlLabel(160, 56, 960, 30, "", font="font12", textColor="FFB4B4BA",
                                               alignment=0x00000002)
            self.status = xbmcgui.ControlLabel(160, 86, 960, 26, "", font="font10", textColor="FF8A8A90",
                                               alignment=0x00000002)
            for c in (self.title, self.artist, self.status):
                self.addControl(c)

            # Lyric column, the current line at its middle
            mid = (self.TOP + self.BOTTOM) // 2
            self.above = max(1, (mid - self.ACTIVE_H // 2 - self.TOP) // self.ROW_H)
            self.below = self.above
            self.rows = []
            y = mid - self.ACTIVE_H // 2 - self.above * self.ROW_H
            for k in range(self.above + 1 + self.below):
                active = k == self.above
                h = self.ACTIVE_H if active else self.ROW_H
                color = "FFFFC23D" if active else (self.SUNG if k < self.above else self.TO_COME)
                box = xbmcgui.ControlLabel(self.COL_X, y, self.COL_W, h, "",
                                           font=self.ACTIVE_FONT if active else self.REST_FONT,
                                           textColor=color, alignment=0x00000002 | 0x00000004)
                self.addControl(box)
                box.setAnimations(SLIDE)
                self.rows.append(box)
                y += h

            # Mini transport
            self.elapsed = xbmcgui.ControlLabel(62, 578, 80, 30, "0:00", font="font12", textColor="FFB4B4BA")
            self.remaining = xbmcgui.ControlLabel(1138, 578, 80, 30, "0:00", font="font12", textColor="FF8A8A90",
                                                  alignment=0x00000001)
            self.bar_x, self.bar_w = 160, 960
            self.addControl(xbmcgui.ControlImage(self.bar_x, 590, self.bar_w, 6, WHITE, colorDiffuse="0xFF3A3A3E"))
            self.fill = xbmcgui.ControlImage(self.bar_x, 590, 1, 6, WHITE, colorDiffuse="0xFFE5A00D")
            self.knob = xbmcgui.ControlImage(self.bar_x - 8, 585, 16, 16, media("knob.png"))
            for c in (self.elapsed, self.remaining, self.fill, self.knob):
                self.addControl(c)
            self.prev = self._icon_button(490, 628, 64, "skip-previous.png")
            self.addControl(xbmcgui.ControlImage(598, 616, 84, 84, media("circle-gold.png")))
            self.play_icon = xbmcgui.ControlImage(622, 640, 36, 36, media("pause-ink.png"))
            self.addControl(self.play_icon)
            self.play = xbmcgui.ControlButton(592, 610, 96, 96, "", focusTexture=media("circle-focus.png"),
                                              noFocusTexture="")
            self.addControl(self.play)
            self.next = self._icon_button(726, 628, 64, "skip-next.png")

            # Remote navigation
            self.prev.controlRight(self.play)
            self.play.controlLeft(self.prev)
            self.play.controlRight(self.next)
            self.next.controlLeft(self.play)
            for c in (self.prev, self.play, self.next):
                c.controlUp(self.back)
            self.back.controlRight(self.queue)
            self.queue.controlLeft(self.back)
            self.back.controlDown(self.play)
            self.queue.controlDown(self.play)
            self.setFocus(self.play)

            self._show(lines, title, artist)
            self.thread = threading.Thread(target=self._follow, daemon=True)
            self.thread.start()

        def _icon_button(self, x, y, size, icon):
            pad = size // 4
            self.addControl(xbmcgui.ControlImage(x + pad, y + pad, size - 2 * pad, size - 2 * pad, media(icon)))
            btn = xbmcgui.ControlButton(x, y, size, size, "", focusTexture=media("circle-focus.png"),
                                        noFocusTexture="")
            self.addControl(btn)
            return btn

        def _show(self, lines, title, artist):
            self.lines = lines or []
            self.synced = bool(self.lines) and all(l["start"] is not None for l in self.lines)
            self.offset = 0               # manual scroll for unsynced lyrics
            self.title.setLabel(title or "")
            self.artist.setLabel(artist or "")
            self.status.setLabel("SYNCED" if self.synced else ("UNSYNCED" if self.lines else "NO LYRICS"))
            self.shown_idx = None

        def _texts(self, idx, now):
            out = []
            for k in range(len(self.rows)):
                i = idx + k - self.above
                if not 0 <= i < len(self.lines):
                    out.append("")
                elif k == self.above and self.synced:
                    out.append(karaoke(self.lines[i], now))
                else:
                    out.append(self.lines[i]["text"])
            return out

        def _follow(self):
            monitor = xbmc.Monitor()
            shown = None
            playing = None
            while self.running and not monitor.abortRequested():
                try:
                    if not self.player.isPlaying():
                        break
                    now = self.player.getTime()
                    total = self.player.getTotalTime() or 0
                    current = self.player.getPlayingFile()
                except Exception:
                    break
                if playing is None:
                    playing = current
                elif current != playing and self.loader:
                    playing = current
                    try:
                        self._show(*self.loader())
                    except Exception:
                        self._show([], "", "")
                idx = current_index(self.lines, now) if self.synced else self.offset
                texts = self._texts(idx, now)
                if idx != self.shown_idx:
                    for box, text in zip(self.rows, texts):
                        box.setVisible(False)
                        box.setLabel(text)
                        box.setVisible(True)
                    self.shown_idx = idx
                elif texts != shown:
                    self.rows[self.above].setLabel(texts[self.above])
                shown = texts
                self.elapsed.setLabel(clock(now))
                self.remaining.setLabel("-" + clock(total - now))
                frac = min(1.0, now / total) if total else 0.0
                self.fill.setWidth(max(1, int(self.bar_w * frac)))
                self.knob.setPosition(self.bar_x + int(self.bar_w * frac) - 8, 585)
                paused = xbmc.getCondVisibility("Player.Paused")
                self.play_icon.setImage(media("play-ink.png" if paused else "pause-ink.png"))
                monitor.waitForAbort(0.08)
            self.running = False
            self.close()

        def onControl(self, control):
            if control == self.back:
                self._close()
            elif control == self.queue:
                self._close()
                xbmc.executebuiltin("ActivateWindow(musicplaylist)")
            elif control == self.prev:
                xbmc.executebuiltin("PlayerControl(Previous)")
            elif control == self.play:
                xbmc.executebuiltin("PlayerControl(Play)")
            elif control == self.next:
                xbmc.executebuiltin("PlayerControl(Next)")

        def onAction(self, action):
            aid = action.getId()
            if aid in ACTION_CLOSE:
                self._close()
            elif not self.synced and aid in (3, 4):          # up / down scroll unsynced lyrics
                self.offset = max(0, min(len(self.lines) - 1, self.offset + (1 if aid == 4 else -1)))

        def _close(self):
            self.running = False
            self.close()
