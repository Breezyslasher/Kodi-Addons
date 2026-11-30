# Red Bull TV: what was broken, and what the API sends

Checked from GitHub's runners on 2026-11-29 (the dev container cannot reach
Red Bull), by replaying the add-on's calls and by running its own router
with Kodi stubbed as Kodi 21 (`tools/smoke_test.py`).

## The API still works

The add-on's API (unchanged since 2021) answers as before:

| | |
|---|---|
| `GET api.redbull.tv/v3/session?category=smart_tv&os_family=android` | a token, sent as `Authorization` on the calls below |
| `GET /v3/products/<id>` (`discover`, `events`, a film or show page) | `links`, `collections`, `items` |
| `GET /v3/collections/<id>?limit=&offset=` | items |
| `GET /v3/search?q=` | a `top_results` collection |
| `GET /v3/epg?complete=true` | the 24/7 channel's schedule (57 programmes) |
| `dms.redbull.tv/v3/<id>/<token>/playlist.m3u8` | HLS for a clip, episode, film or live event; `linear-borb` (World of Red Bull, 24/7) redirects to `freqsyndlin.redbull.com` |

The website (redbull.tv, Next.js) now plays through
`play.redbull.com/main/v1/rbtv/<lang>/<country>/personal_computer/http/<id>.m3u8`;
the add-on's `dms.redbull.tv` URLs play the same streams. Two Discover
collections ("Athletes", "Latest action you don't want to miss") answer 404:
retired on Red Bull's side but still listed.

## What was broken: Kodi, not Red Bull

- `kodilogging.py` mapped log levels with `xbmc.LOGNOTICE`, removed in Kodi
  19; building that map raised AttributeError on every log line, and
  playback logs, so nothing played. Now `xbmc.LOGINFO`.
- `kodiutils.addon_profile()` used `xbmc.translatePath`, removed in Kodi 20.
  Now `xbmcvfs.translatePath`.
- `generate_list_item()` called `setPath()` with three arguments for an
  "Upcoming" event, a TypeError whenever one was listed.

## What the API sends that the add-on did not use

Tallied over ~120 pages of Discover, Channels, Events and search:

- content types: film, clip, show, episode, live_program, subchannel, stop
  (event pages), button (Play Film / Play Trailer / Watch Replay)
- `status.label`: Live, Upcoming, Time TBA, Replay available, Past Event --
  now shown in the label (LIVE, UPCOMING + start time)
- `season_number`, `episode_number`, `show_name`, `year`, `maturity` -- now
  set on the list items
- Streams carry English WebVTT subtitles and, on some videos, other audio
  languages (German); InputStream Adaptive offers them in the player.
- Channels (`subchannel_type: linear`) are browsable collections; the only
  live 24/7 stream is `linear-borb`.
