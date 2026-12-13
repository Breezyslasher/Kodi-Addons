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

## Channels, menus and search (2026-11-30)

- The 24/7 channels: the API's own list comes back empty; redbull.tv's home
  page state lists them (`rrn:content:video-channels:<uuid>`), and each plays
  through `dms.redbull.tv` like a video (`play.redbull.com` behind it). The
  add-on reads them off the page, with a fallback list of the nine.
- `products/shows`, `products/films`, `products/calendar` are the website's
  Shows, Films and Calendar menus.
- `search?q=` groups results (Videos, Films, Shows, Events ...); the add-on
  used to show only `top_results`.

## Films, shows, paging

- Lists name a film or show by its page (`page:rrn:content:films:<uuid>`); the
  id without `page:` is the film's stream on `dms.redbull.tv`.
- The v3 API's show page lists no episodes (only "Play Show" and related).
  Its seasons are collections `<show id>:season:<n>`, which `v3/collections`
  serves; the list of them comes from redbull.tv's own catalogue,
  `tv-api.redbull.com/products/v5.3/rbtv/en_US/us/<show id>` (no sign-in).
- Collections answer `meta: {total, limit, offset}`; the add-on pages by 20.

## The Red Bull account

From the owner's browser captures (HAR) of redbull.com and redbull.tv;
nothing secret is kept here or in CI logs.

**Sign-in** is Auth0 at `login.redbull.com`, redbull.com's public client,
authorization code + PKCE with a passwordless email code:
`/authorize` -> `/u/login/identifier` (email) ->
`/u/login/passwordless-email-challenge` (code) -> `/authorize/resume` ->
`www.redbull.com/accounts/callback?code=` -> `POST /oauth/token`
(access, refresh and id tokens, ~10 h; renewed with the refresh token).
The identifier step carries a Cloudflare Turnstile captcha (`auth0_v2`):
from GitHub's runners Red Bull always demands it; from a home connection it
did not. Kodi cannot show it, so the add-on then offers the other way: the
Android TV app's activation code (`account.redbull.com/api/v1/activation/
new-token` -> code + QR, `/poll/<uuid>` until claimed on a phone). The
device-code and password grants are not enabled for the web client.

**Data services** take the id_token, bare, in `Authorization`; the user id is
its `sub`:

| | |
|---|---|
| `GET actions-service.redbull.com/actions/v3/rbtv/<locale>/<country>/users/<sub>/favorites/v5.3/rail` | My List (cards like the catalogue's items) |
| `POST` / `DELETE .../actions/v3/rbtv/users/<sub>/favorites/<id>` | add / remove (208: already so) |
| `GET history.redbull.com/history/v2/rbtv/<locale>/<country>/users/<sub>/continueWatching/v5.3/rail` | Continue watching |
| `GET bookmarks.redbull.com/bookmark/v3/rbtv/users/<sub>[/<id>]` | playhead (ms), percentage, isComplete |
| `wss://bookmarks.redbull.com/ws/bookmark/save?namespace=rbtv&uid=<sub>&token=<id_token>` | progress: `{productId, userId, playhead, duration, version: "v1.0"}` (ms), sent by the web player every 5 s; the add-on every 30 s and on stop |

## The 24/7 schedule is gone (2026-12-03)

`v3/epg` (and `?complete=`, `epg/linear-borb`) answers 404. The website's own
config names `api_ids.epg_product = "epg"`; that product
(`tv-api.redbull.com/products/v5.3/rbtv/en_US/us/epg`) is now just one
collection, "Streaming 24/7", listing the nine channels, with no times. Each
channel card's `upnext` (`/upnext/v5.1/rbtv/en_US/us/<channel>`) answers an
empty list. So Red Bull publishes no programme schedule any more. The
add-on gives IPTV Manager all nine channels, each with one two-day block
under its own name, and reads `v3/epg` again if it comes back.
