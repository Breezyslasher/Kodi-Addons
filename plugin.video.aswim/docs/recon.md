# Adult Swim recon

Captured from GitHub's runners on 2026-11-29 (the cloud dev container cannot
reach adultswim.com); see `.github/workflows/aswim-recon.yml`. `tools/recon.py`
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

Only `auth: false` episodes play without a TV-provider sign-in (below). On 2026-11-29: 12 oz.
Mouse 33 of 33, Aqua Teen Hunger Force 19 of 121, Robot Chicken 12 of 240, Smiling
Friends 5 of 27, Rick and Morty 1 of 16.

## Live streams

`/streams` -> `__NEXT_DATA__` `props.__REDUX_STATE__.streams[]` (13 on 2026-11-29:
Rick and Morty, Aqua Teen Hunger Force, The Venture Bros., Off the Air/Smalls,
Metalocalypse, Primal, Robot Chicken, Samurai Jack, The Eric Andre Show, Channel 5,
Infomercials, Black Jesus, Your Pretty Face Is Going to Hell), each with a `stream`
video id. `api/shows/v1/videos/<stream>?fields=title,stream` -> an HLS asset on
`adultswim-vodlive.cdn.turner.com/live/<slug>/stream.m3u8`: plain HLS, no token.

## TV-provider sign-in (Adobe Pass)

Researched from GitHub's runners and tested with YouTube TV on the owner's
Kodi. The website's auth library (in `scripts.js`) is Adobe's clientless REST
API; the add-on does the device ("second screen") flow a TV app does.

- **Requestor** `AdultSwim`. The software statement is in the site's scripts
  (`withSoftwareStatement("...")`, a JWT; claims show the app "AS-SS-Web"); the
  add-on reads it at run time (cached a day).
- **Client:** `POST api.auth.adobe.com/o/client/register {"software_statement"}`
  -> `client_id` / `client_secret`; `POST /o/client/token`
  (`grant_type=client_credentials`) -> bearer access token for the calls below.
- **Code:** `POST /reggie/v1/AdultSwim/regcode` (`deviceId`, `deviceType`,
  `ttl=1800`) -> a 7-character code.
- **Sign-in link:** `/api/v1/authenticate?reg_code=&requestor_id=AdultSwim&mso_id=<provider>&domain_name=turner.com&noflash=true&no_iframe=true&redirect_url=`
  -> 302 to `sp.auth.adobe.com`, whose page posts a SAML request to the
  provider (YouTube TV: `youtube.auth-gateway.net`). Opening it twice (a
  reload or Back) re-posts a spent request, which the provider answers 400.
  `adultswim.com/activate`, the code-entry page TV apps used, no longer exists
  (S3 AccessDenied), so Kodi shows the link as a QR code.
- **Providers:** `tvem.cdn.turner.com/v2/getConfig?platform=web&brand=AdultSwim`
  -> `mvpd[]` `{id, displayName}` (414 on 2026-11-29; YouTube TV is
  `YouTubeTV`).
- **Waiting:** `/api/v1/checkauthn/<code>` and `/api/v1/tokens/authn`
  (`requestor`, `deviceId`) answer 403 / 404 until the sign-in lands.
- **Per locked episode:** `/api/v1/authorize?requestor=AdultSwim&deviceId=&resource=AdultSwim`
  then `/api/v1/tokens/media` (same) -> `serializedToken`. The site's library
  sends the plain channel name as the resource (it builds an MRSS string only
  when given episode metadata, which the site does not pass). An account
  without Adult Swim answers `403 noAuthz`.
- **Stream token:** `token_spe` as for free episodes plus
  `accessToken=<serializedToken, base64-decoded>&accessTokenType=adobe`
  (the site's library decodes it, `Utf8.stringify(Base64.parse(t))`; the
  encoded form answers 2505 "Invalid token format"). Without it, a locked
  episode answers 2509 "Missing Authentication token".
- **Sign out:** `DELETE /api/v1/logout?requestor=&deviceId=`.

## The whole catalogue (2027-01-02)

`POST /api/search` takes any query of the site's GraphQL schema, which
describes itself (`__schema`). Checked against the Android app 3.1.20:

- `videos(first:1000, after:)` lists all 7,844 videos in some 4 s. `after` is base64 of
  `arrayconnection:<index>`. It cannot sort by `launchDate` or `title`.
- `mediaID` is 40 hex characters, or `me` and 40 hex for all 4,244 clips and 344
  episodes. Of 18 + 18 of those tried, every one plays like any other through NGTV.
- The 787 `EPISODE_CLIP` videos (old episodes cut in parts) have no `mediaID`; 4 of 18
  still had a stream. They are left out.
- `expirationDate` is set on nearly every episode. 33 shows have videos but no place in
  `/videos`; `videoCollections` has the shows' descriptions.
- Captions: `api/shows/v1/videos/<id>?fields=stream` lists a WebVTT file for an older
  copy of the same cut (the lengths match); about half of them still exist.
- The same call's `application/x-mpegURL` file is the add-on's backup when NGTV fails
  (free videos only). Tried: 15 of 18 clips, 16 of 18 `me` episodes and 9 of 18 others
  play from it. It needs no token.
- `lightning.warnermediacdn.com/cdp/psm/brands/` is not a video service: the app's
  `assets/psm.json` switches telemetry, promos, surveys, QR codes, privacy events and id
  matching; every address tried is 403, and the website's player (asvp.js) uses NGTV.
- `streams` has three channels more than `/streams` (Holiday Marathon, Festival,
  [as] Stream); their videos are 404.
- Gone (404): `/api/schedule/marathons`, and the app's `/api/apps/v1/` navigation,
  featured videos and live shows lists. There is no rating mutation.
