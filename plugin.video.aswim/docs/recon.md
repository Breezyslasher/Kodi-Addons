# Adult Swim recon

Captured from GitHub's runners on 2026-11-29 (the cloud dev container cannot
reach adultswim.com); see `.github/workflows/aswim-check.yml`. `tools/recon.py`
replays the Kodi-repository add-on's (4.0.0) three calls; the later probes that
traced the website player are summarised here.

## What broke in 4.0.0

| 4.0.0 step | Now |
|---|---|
| `ASBASE + '/videos'` = `https://www.adultswim.com//videos` | **404** (the double slash); `/videos` itself works: `__NEXT_DATA__` `props.pageProps.shows[]` {title, url, poster}, 136 shows |
| Show page `__APOLLO_STATE__` `Video:*` with `auth == false` | still works |
| `api/shows/v1/videos/<id>?fields=...stream...` -> `stream_full.m3u8` | the API answers, but its URLs are dead: `adultswim-ott.cdn.turner.com` no longer resolves, `amd.cdn.turner.com/.../stream_full.m3u8` is 404 |

## How the website player plays a free episode now

The player is `static.cdn.adultswim.com/lib/asvp@^6.4.0/asvp.js`, on Warner's NGTV platform:

1. **Media id**: `api/shows/v1/videos/<videoId>?fields=media_id` -> `data.video.media_id`
   (40 hex; `fields=mediaid` / `mediaID` return nothing).
2. **Media JSON**: `https://medium.ngtv.io/media/<mediaId>/desktop` -> `media.desktop`
   with `bulkaes`, `widevine`, `fairplay`, `primetime` entries. Despite the names they
   carry the same **AES-128** HLS (`master_bk_de.m3u8`, 5 variants up to 852x480,
   CEA-608 captions in-band, no DRM). `playlistProtection: "spe"`.
   On some titles one entry points at `tve.cdn.turner.com`, whose master answers but
   whose variants are empty; the `tve-vod-aka.warnermediacdn.com` copies work. The
   add-on checks each candidate rather than trusting the label.
3. **CDN token**: `https://token.ngtv.io/token/token_spe?path=/adultswim/<asset>/*&videoId=<mediaId>&appId=<appId>`
   -> XML `<token>exp=...~acl=...~hmac=...</token>` (TTL 300 s), appended to the
   master as `hdnts=`. Without `appId` the answer is "Missing App ID" (3500).
   `appId` is the player's public NGTV app id, `companyId:"...",appId:"..."` in
   asvp.js; the add-on reads it from there (cached a day, re-read on refusal).
4. **Playback**: the master sets an Akamai `hdntl` cookie (and puts `hdntl=` on the
   variant URLs, valid ~8 h); the variant playlists are empty without the cookie, so
   the add-on passes it to InputStream Adaptive as a header. Segments and `seg.key`
   need nothing.

`medium.ngtv.io/v2/media/...` answers 403 "Provide a valid appId." (not needed).

## Free episodes

Only `auth: false` episodes play without a TV-provider login. On 2026-11-29: 12 oz.
Mouse 33 of 33, Aqua Teen Hunger Force 19 of 121, Robot Chicken 12 of 240, Smiling
Friends 5 of 27, Rick and Morty 1 of 16.

## Live streams

`/streams` -> `__NEXT_DATA__` `props.__REDUX_STATE__.streams[]` (13 on 2026-11-29:
Rick and Morty, Aqua Teen Hunger Force, The Venture Bros., Off the Air/Smalls,
Metalocalypse, Primal, Robot Chicken, Samurai Jack, The Eric Andre Show, Channel 5,
Infomercials, Black Jesus, Your Pretty Face Is Going to Hell), each with a `stream`
video id. `api/shows/v1/videos/<stream>?fields=title,stream` -> an HLS asset on
`adultswim-vodlive.cdn.turner.com/live/<slug>/stream.m3u8`: plain HLS, no token.
