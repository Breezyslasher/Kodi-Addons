# Popcornflix recon

Captured from GitHub's runners on 2026-11-29 (the cloud dev container cannot
reach popcornflix.com); see `.github/workflows/popcornflix-recon.yml`
(`tools/recon.py`, `tools/recon_ft.py`).

## The old API is gone

Every endpoint the Kodi-repository add-on (7.0.0) called answers **HTTP 404**
(empty body, `server: awselb/2.0`):

| Old call | Now |
|---|---|
| `api.unreel.me/api/assets/5977ea0d32ef9f015341c987/discover?__site=popcornflix...` | 404 |
| `api.unreel.me/v2/sites/popcornflix/channels/tv_shows_series/series...` | 404 |
| `api.unreel.me/v2/sites/popcornflix/series/<uid>/episodes...` | 404 |
| `api.unreel.me/v1/videos/channel/<id>...` | 404 |
| `api.unreel.me/v2/sites/popcornflix/videos/<uid>/play-url...` | 404 |

## What popcornflix.com runs on now

popcornflix.com (Cloudflare, PHP) serves Future Today's shared web player:
`/home/new/v444/assets/js/iptv-main.js`, the same player as fawesome.tv and
ifood.tv. The player maps the hostname to a siteId (`popcornflix` -> **1518**;
the share image is even `splash-1518.jpg`).

| | |
|---|---|
| Player page | `https://popcornflix.com/` |
| API base | `https://popcornflix.com/home/new/<build>/api/` (build `v444` on 2026-11-29, read from the player page) |
| appId / **siteId** / auth-token (= platform_id) | `9` / **`1518`** / `1217575` |
| Headers | `token` (from `getSecurityToken.php`), plus the site's `Referer`/`Origin` |

`index.php?parent=home` answers `site_name: "Popcornflix"`.

Sections: **Home** (`l1id=2955`), **Movies** (2956), **TV shows** (2970). Rows
are `recipes.php?searchType=new-qid` (movies) or `searchType=listoflist`
(shows); a show is `shows.php?searchType=listoflist&keys=<id>` with one
`channels` entry per season (e.g. 21 Jump Street, 4 seasons), each season a
`recipes.php?searchType=new-qid` feed of episodes titled `S01 E01 - ...`.

Titles (`item_type: movie`, `drm: 0`) have `video_hls_url` -- a clear HLS
master (`#EXTM3U`, 5 Mbit/s and 2 Mbit/s variants, no EXT-X-KEY) on
`d8mvsutu6vcns.cloudfront.net` -- plus an MP4 `video_url`. Search
(`searchType=search&keys=love`) returns 20 per page. My List
(`getQueuelist.php`) answers an empty list for a new device id.

## Skip markers

`intro_st/intro_et/endcredit_st/endcredit_et` are filled in: e.g. *Stolen*
(10596037) has intro 0-56 s and credits from 5435 s of 5743 s. Subtitles:
`cc_path` (English) plus `cc_path_multi_lang` (French, AI-generated).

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
