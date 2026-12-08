# Fawesome: confirmed endpoints (M0 gate)

Everything below was read from fawesome.tv's web player and **confirmed against
the live service** by the `fawesome-recon` workflow
(`.github/workflows/fawesome-recon.yml`) on GitHub's runners. The dev container's
network cannot reach fawesome.tv, so that workflow is the add-on's network:
it crawls the site, runs `tools/probe_api.py` and `tools/smoke_test.py`, and
commits the results to `docs/recon/` on the branch that ran it.

Captured 2026-11-21, site build `v469`.

## Where the API lives

- The marketing pages are a React app (`/static/js/main.*.js`). The **player** is
  a jQuery app: `/home/new/<build>/assets/js/iptv-main.js`. All of the below
  comes from the player.
- **API base:** `https://fawesome.tv/home/new/<build>/api/`. `<build>` (`v469`)
  changes with site releases; the add-on reads it from the home page
  (`/home/new/(v\d+)/`) and caches it for a day.
- Backend: Future Today's PHP API (`rapi.ifood.tv`, the same platform as their
  other channels). Feed URLs inside responses point at `rapi.ifood.tv`; the player
  **rewrites** them onto the API base (same file name and query). `rapi.ifood.tv`
  itself answers `5002 Unauthorized` to the website's token.

## Client identity (no account)

Fawesome has no accounts. Every call carries the website's public client ids:

| param | value | note |
|---|---|---|
| `appId` | `9` | Fawesome |
| `siteId` | `236` | Fawesome website |
| `auth-token`, `platform_id` | `1217575` | website platform id (not a secret) |
| `deviceId` | random uuid | the add-on generates and keeps one |
| `apiEnv` | `production` | |

## Token

`GET getSecurityToken.php?<ids>` → `{"securityToken": "..."}` (108 chars). Every
other call sends it as a **`token` request header**. Without it the API answers
HTTP 200 with `{"status":"fail","data":{"code":"5002","description":"Unauthorized access."}}`;
`5003` = expired → fetch a new one and retry (the player does exactly this).

Note: the API sends JSON as `text/html`, and reports errors in the body with
HTTP 200 -- check `status`.

## Catalogue

| call | returns |
|---|---|
| `index.php?parent=home` | `channels[]`: top menu -- Home, Live, Collections, Shows, Movies, En Español, Handpicked (`feed_type: category`) |
| `sub-categories.php?parent=<Name>` | `channels[]`: that section's rows, `{name, url}`. Some rows are ads/bug ads/screensaver (`springserve`, `getFTNlAds.php`, `getFTIScreensaver.php`) -- skip them |
| `recipes.php?searchType=new-qid\|nodeid\|mixedcontent\|general&keys=...` | a row: `count`, `params.limit` (20), `results[]` of titles |
| `recipes.php?searchType=listoflist&keys=...` | `results[]` of `type: listoflist` items, each a `shows.php` URL (genre lists, collections) |
| `shows.php?searchType=listoflist&keys=<id>` | a show: `showdetails{}` + `channels{}` keyed "1", "2"… one per season (`title`, `feed`, `season_no`); or a list's `results[]` |
| `recipes.php?searchType=search&keys=<q>` | search, same shape as a row |
| `recipes.php?searchType=nodeid&nid=<id>&max-results=1&dltype=1&gridstyle=flat-movie` | one title's detail |

**Pagination:** `start-index` is a **page number** (0, 1, 2 …), not an offset
(`start-index=20` → `1003 No Recipe found`). More pages while
`(page+1) * limit < count`.

"Live" on the website is a single "General" row of VOD, not linear channels; the
add-on hides it. The live channels come from the TV apps' API -- see "Live TV".

### Title fields the add-on reads

`node_id, title, episode_title, description, series_name, season, episode,
runtime (s), release_date ("01 January 2021 - 12:00 am"), content_genre
(comma list), actors[], directors[], age_appropriate_rating, main_picture
(poster), bg_image_landscape / hero_image (fanart), content_logo, cc_path
(WebVTT), video_hls_url, video_url, video_format, drm`.

## Playback

- `video_hls_url` -> `https://ftmain.cachefly.net/files/a8wn4hw/vi/../<nid>/s<nid>.m3u8`:
  **clear HLS** (master with `hls-hi/mi/lo/xlo` variants, MPEG-TS segments, **no
  `EXT-X-KEY`**). No token, cookie or referer needed.
- Titles with `drm: 1` have `video_format: mpd` and a Widevine/PlayReady DASH
  `video_url` (`.../idrm/stream.mpd`, licences via KeyOS:
  `wv-keyos.licensekeyserver.com`, `drm.php` gives the `customdata`). **Every**
  `drm: 1` title seen (48 of 194 sampled) also had a clear `video_hls_url`, which
  is what the add-on plays -- so no DRM machinery is needed.
- A few titles have only an `.mp4` `video_url` (`video_format: mp4`); played
  directly.
- Subtitles: `cc_path`, a WebVTT file on the same CDN.

## Ads

Client-side: the player builds a VMAP from the title's `ad_breaks` cue points
at `https://iptv.fawesome.tv/vmap-create.php` and plays it with Google IMA
(SpringServe demand). Nothing is stitched into the HLS. The add-on plays the
programme stream only and does not insert ads; this is stated in the add-on's
description.

## Checks

- `tools/smoke_test.py`: the add-on's router against the live API, Kodi stubbed.
- `tools/endpoints.json`: the daily endpoint check (`Fawesome` in
  `.github/workflows/endpoint-checks.yml`).

## Skip markers (Skip Buttons)

Confirmed live 2026-11-21 (`tools/probe_markers.py`, research job):

- Every title record -- listing, search, detail and My List alike -- carries
  `intro_st`, `intro_et`, `endcredit_st`, `endcredit_et` in **seconds**;
  `0` means unset (an intro starting at 0 is normal). Also `shorts_*` and
  `ad_breaks` (client-side ad cue points -- **not** markers, never used).
- Sampled 202 episodes from 8 series: intro end set on 96, credits on 113.
  120 movies: intro end on 86, credits on 98. No recap field is ever set.
  E.g. Looney Tunes S01E04: runtime 407, intro 0-45, credits 402-407;
  *Revenge*: runtime 7423, intro 1-57, credits 7228-7422.
- The web player (`iptv-main.js`): Skip Intro while
  `intro_st <= t < intro_et` (when `intro_et > intro_st`), seeking to
  `intro_et`; at `endcredit_st` (both credit times set) a 10 s "Watch Next"
  countdown with "Watch Credits" for episodes; without credit times it falls
  back to 10 s before the end. The add-on follows the first two and skips
  the guessed fallback: a no-marker episode plays the next one at its end.
- Next episode: the detail call gives `show_id` (listings do not); the player
  loads `shows.php?searchType=listoflist&keys=<show_id>`, takes the seasons'
  feeds in order and pages to this episode (by `node_id`, or season and
  episode number) -> the next; the last of a season -> the next season's
  first. Confirmed: Looney Tunes S01E01 -> E02 (10389419); Tarzan S01's last
  -> S02E01 (10382633). The website wraps from the last episode to the first;
  the add-on stops instead.
- The add-on looks the next episode up **after** `setResolvedUrl` (Kodi is
  already starting the stream) and starts at the episode's own season
  (`season_no`), so it never delays playback; `service.py` picks it up from
  the `fawesome.next` home-window property, matched by `nid`.


## Live TV (the TV apps' line-up)

Read off the Android TV app (`com.future.moviesByFawesomeAndroidTV` 19.7,
`GlobalObject.initApis`) and confirmed live 2026-11-29 by
`tools/probe_livetv.py` (run on every push by the check job; ~20 requests):

- Base `https://rapi.ifood.tv/`, the app's public ids: `appId=7`,
  `siteId=1285`, `auth-token=1216525`, `version=sv6.0`, `deviceId` = 16 hex.
  No token header, no Referer.
- The line-up is **not** a "Live TV" menu entry: `index.php` -> `Home` ->
  the row with `row_type: "live"`
  (`recipes.php?searchType=live&keys=46053`). 188 results, 20 a page
  (`start-index` = page; past the end: "No Recipe found"); one duplicate
  node, so 187 channels. All `feed_type: live`, `drm: 0`, English; genre in
  `primary_genre`.
- Stream: the channel's **`video_url`** (`url` is empty). Clear HLS, up to
  1080p, no `EXT-X-KEY`, English subtitles/CC: Amagi playouts (181),
  getpublica (6), cdn01 (1). The URLs carry `[FT_*]` ad macros; blanked,
  every host plays.
- Guide: the channel's `epg_url` (`epg.php`, `epg_type: publica` on all) ->
  `{"channel": {display-name, channel-image, streamUrl, ...}, "epg": [...]}`,
  about two days of `{title, description, image, category, rating,
  start_time (epoch s), duration (s)}`. Its `channel.streamUrl` (publica)
  answers 400 with its parameters blank, so the add-on plays `video_url`.
- In the add-on: `lib/live.py` (line-up cached 6 h), Live TV on the home
  screen (genres -> channels), and IPTV Manager (`lib/iptv.py`,
  `/iptv/channels` and `/iptv/epg`, guide fetched 8 channels at a time).

## What the API offers beyond the add-on (2026-11-30)

An audit of the shared web player (`tools/recon_player.py`, run on all three
Future Today sites: Popcornflix, Fawesome, iFood.tv) against what the add-on
calls and reads. Added:

| | |
|---|---|
| `recipes.php?searchType=popular` | Popular (main menu); up to 1000 titles |
| `recipes.php?searchType=similar&keys=<node_id>` | More like this (context menu); up to 100 (`nid=` answers "fail") |
| `trailer_url` / `trailer_format` (hls, mp4) | Play trailer; on ~7% of iFood.tv / Fawesome titles, none on Popcornflix |
| `leaving_soon`, `new_overlay`, `new_episode_overlay` | label overlays |
| a stream field `comingsoon-<YYYY-MM-DD>` | the player's isComingSoon: "Coming soon. Stay tuned!"; shown with the date |
| `bg_image_portrait`, `primary_genre`, `mood_tags`, `cast` ([{name, role}]) | poster, genre, tags, cast |
| `drm.php` -> `customdata`; Widevine licence `https://wv-keyos.licensekeyserver.com/` with header `CustomData` | a title with only a Widevine DASH stream (none seen yet: every drm=1 title also has a clear HLS) |

Left out: `getSuggestions.php` (type-ahead), `tp.php` (seek thumbnails),
`applogger.php` / `vmap-create.php` (ad and view logging), `get-ip.php`,
share links. `rating_average`, `user_rating`, `top_overlay` came back empty
on every title read.
