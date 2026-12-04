"""Apple's TTML lyrics to LRC (line-synced) or plain text for Kodi."""

import re
import xml.etree.ElementTree as ET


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


def _lines(ttml):
    """[(start seconds or None, text)] for every <p> in the TTML body."""
    root = ET.fromstring(ttml)
    out = []
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] != "p":
            continue
        text = re.sub(r"\s+", " ", "".join(el.itertext())).strip()
        if text:
            out.append((_seconds(el.get("begin")), text))
    return out


def convert(ttml):
    """(lyrics text for the song's info tag, plain text, synced?).

    Line-synced lyrics become LRC ("[mm:ss.xx]line"), the format Kodi's
    lyrics scripts read; unsynced lyrics are plain lines."""
    lines = _lines(ttml)
    if not lines:
        return "", "", False
    plain = "\n".join(t for _, t in lines)
    if all(start is not None for start, _ in lines):
        lrc = "\n".join("[%02d:%05.2f]%s" % (int(s // 60), s % 60, t) for s, t in lines)
        return lrc, plain, True
    return plain, plain, False
