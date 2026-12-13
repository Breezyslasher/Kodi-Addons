# Lyrics View (`script.module.lyricsview`)

Kodi shows lyrics only as plain text. This module adds the full-screen
lyrics view music apps have, for any add-on that has lyrics:

- The line being sung is large and white; with word timing it fills in
  word by word. Other lines are dimmed.
- The view follows the song. Scroll with the keys, the mouse wheel or touch;
  3 seconds after you stop it follows the song again.
- Click (or select) a line to play from it.
- Long lines are split into rows, so nothing is cut off.
- It sits over Kodi's player (the visualisation or video stays visible),
  with the player's artwork, title and artist in the header.

## Using it

In your `addon.xml`:

```xml
<import addon="script.module.lyricsview" version="2026.12.4"/>
```

In your add-on:

```python
from lyricsview import parse_lrc, parse_ttml, to_lrc, show

lines = parse_lrc(lrc_text)          # or parse_ttml(ttml_text)
show(lines)                          # returns when the viewer closes it
```

`show(lines, loader=None, title=None, subtitle=None, follow=True, art=None, watch=None)`:

- `lines`: what `parse_lrc` / `parse_ttml` return, or your own list of
  `{"start": seconds, "end": seconds, "text": str, "words": [(start, end, text)]}`.
  `start` is `None` for unsynced lyrics (the view is then a plain sheet);
  `words` may be empty.
- `loader`: called with no arguments when the playing item changes while the
  view is open; return the new item's lines (or `[]`).
- `title`, `subtitle`, `art`: replace the player's title, artist and artwork
  in the header.
- `watch`: a callable whose value changes when a new item starts, for streams
  whose address never changes (live radio). The `loader` may then return
  `(lines, title, subtitle, art)` to update the header as well.
- `follow=False`: for an item that isn't playing. A scrollable lyrics sheet
  that ignores the player (no following, no click to play) and stays open
  until Back; give it `title`/`subtitle`/`art`.

`to_lrc(lines)` gives `(lrc_text, plain_text, synced)`: LRC for a song's info
tag (`ListItem.getMusicInfoTag().setLyrics()`), which Kodi's own lyrics
display reads.

Formats read:

- **LRC**: `[mm:ss.xx]text`, several timestamps per line, and word-timed
  ("enhanced") LRC: `[00:12.00]<00:12.00>Hello <00:12.50>world`.
- **TTML**: each `<p begin end>` a line; timed `<span>`s inside give word
  timing (as in Apple Music's syllable lyrics); background vocals
  (`ttm:role="x-bg"`) are left out.

Keys while the view is open: up/down/page and the wheel scroll, select plays
from a line, Back closes it; play/pause, next, previous, stop, forward and
rewind go to the player.
