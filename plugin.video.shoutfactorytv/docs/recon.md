# Shout! TV: how the service works

Notes from researching watch.shout-tv.com for this add-on, from GitHub's
runners (the dev container cannot reach it), the owner's free test account
and two browser captures (HAR) from the owner. Nothing here is secret: the
API key and search keys are public values the web app ships, read again at
run time.

## The old add-on

4.0.1 scraped shoutfactorytv.com HTML and played
`player.zype.com/manifest/<videoId>.m3u8?api_key=...`. shoutfactorytv.com
now redirects to watch.shout-tv.com, and the add-on also crashed on start
(`HTMLParser().unescape`, gone in Python 3.9).

## Platform

watch.shout-tv.com is Endeavor Streaming's DICE web app, realm `dce.shout`.

- API: `https://dce-frontoffice.imggaming.com` (catalogue, playback) and
  `https://web.api.onvesper.com` (the web app's current host for the same
  back end; My List and the heartbeat are called here). The app's config
  (`ENV_CONF` in `app.<hash>.js`) lists `httpapi`, `beaconapi`
  (`.../v1/heartbeat`), `API_KEY`.
- Headers on every call: `x-api-key` (read from the web app's scripts),
  `Realm: dce.shout`, `app: dice`, and `Authorization: Bearer <token>` once
  signed in.
- Paging: `rpp` (at most 25) and `lastSeen` from `pagingInfo`.

## Sign-in

- `POST /api/v2/login {"id": email, "secret": password}` ->
  `authorisationToken`, `refreshToken`. A wrong email or password answers
  404 (or 401).
- `POST /api/v2/token/refresh {"refreshToken"}` -> a new
  `authorisationToken`.
- Without an account: `POST /api/v2/login/guest/checkin` `{}` -> 201 with the
  same two tokens, which live as long as an account's. With no token at all
  the catalogue answers 401.
- `accessLevel`, per title: `GRANTED` plays; `GRANTED_ON_SIGN_IN` needs a
  free account (a guest gets no `playerUrlCallback`); `DENIED` needs a paid
  plan (shown as Premium, hidden by default).
- As a guest on 2027-01-02, of the first 3,220 films and episodes A-Z: 2,744
  `GRANTED`, 455 `GRANTED_ON_SIGN_IN`, 21 `DENIED`; 7 of 9 live channels play.
- A guest's history, favourites and lists answer empty, without an error.

## Catalogue

- Home: `GET /api/v4/content/home` (buckets; `displaySectionLinkBuckets`,
  `displayEpgBuckets` ... as the web app sends).
- A row: `GET /api/v4/content/home/bucket/<exid>?rpp=&lastSeen=` (a row on
  a section page: `/api/v4/content/<sectionName>/bucket/<exid>`); a section
  page (genres): `GET /api/v4/content/<sectionName>`.
- Series: `GET /api/v4/series/<id>` (seasons); season:
  `GET /api/v4/season/<id>?rpp=&lastSeen=` (episodes).
- Items carry `type` (`VOD`, `VOD_SERIES`, `SECTION_LINK`, `LIVE`),
  `watchProgress` (seconds), `watchStatus` (`IN_PROGRESS`,
  `FULLY_WATCHED`), `episodeInformation`, art URLs.
- History: `GET /api/v2/customer/history/vod` -> `vods[]`.

## Playback

- Film or episode: `GET /api/v4/vod/<id>?includePlaybackDetails=URL`; live:
  `GET /api/v4/event/<id>?includePlaybackDetails=URL`. The answer has
  `playerUrlCallback` and `sessionId`.
- `GET <playerUrlCallback>` -> `hls[]` (clear HLS on dve-streams.akamaized.net
  through AWS MediaTailor, an Akamai `hdnea` token in the URL), subtitles,
  `skipMarkers` (always empty on Shout! TV).
- The web app now asks `POST /api/v5/manifest/video/<id>` with media
  capabilities; the v4 route still works and is what the add-on uses.

## Live and guide

- Channels: the home's `LIVE` bucket; Now/Next in `programmingInfo`.
- Guide: `GET /api/v4/epg?startDate=&endDate=` (48 hours is what the add-on
  hands IPTV Manager).

## Search

The web app searches with Algolia: app `H99XLDR8MJ`, index
`prod-dce.shout-livestreaming-events`, search-only key from the app's
`APP_CONF`. Hits are `VOD_VIDEO`, `VOD_SERIES`, `VOD_PLAYLIST` or
`LIVE_EVENT` (title in `name`); `facetFilters` `type:...` narrows by kind.

## My List (watchlists)

From the owner's capture (URLs) and the web app's code (bodies), on
web.api.onvesper.com:

| | |
|---|---|
| `GET /api/v3/user/watchlist?rpp=25` | the account's lists: `watchlistExternalId`, `ownerExternalId`, `name` |
| `POST /api/v3/user/watchlist {"name"}` | create -> `{"id"}` |
| `PUT /api/v3/user/watchlist/<id> {"name"}` | rename |
| `DELETE /api/v3/user/watchlist/<ownerExternalId>/<id>` | delete |
| `GET /api/v4/user/watchlist/<id>?rpp=25` | a list's titles (`content[]`) |
| `POST /api/v4/user/watchlist/<id>/content {"content": [{"id": "<id>", "contentType": "VOD"}]}` | add (204; 409 `duplicatedContent` if already there) |
| `DELETE /api/v4/user/watchlist/<id>/content/<type>/<contentId>` | remove (204) |

Changes take a moment to read back; a remove straight after an add can
answer 404 `invalidIndexForContentId` for a second or two.

## Progress (heartbeat)

From the owner's capture:

```
POST https://web.api.onvesper.com/v1/heartbeat
[{"video": 870841, "cid": "<sessionId from the vod answer>",
  "startedAt": <ms when playback began>, "action": 2, "ctx": 0,
  "progress": <seconds>}]                                      -> 202
```

Exactly one object in the list ("List of heartbeats must have exactly one
item"), and unknown fields are refused ("Unable to process JSON"). The web
player sends one every few seconds; the add-on sends one every 30 s and when
playback stops. Confirmed on the owner's Kodi: the position shows on the
website.

GitHub's runners: after a few hundred probe requests to `/v1/heartbeat`,
Shout! TV's firewall (Akamai) answered the runners with 403 HTML pages, on
My List calls as well, for a while; so the smoke test's heartbeat check is
opt-in.

## Checked live on 2027-01-02 (guest session) against the Android app 4.1.0

Used by the add-on since 2027.1.2:

| | |
|---|---|
| `POST /api/v5/manifest/<video\|event>/<id>?includePlaybackDetails=URL` with `{"mediaCapabilities": [{protocols, audioCodecs, videoCodecs, keySystems?}]}` | title, `sessionId`, `streams[]` (`url`, `protocol`, `subtitles`, `adUnits`); MediaTailor inserts the ads. Fallback when v4 fails |
| `GET /api/v1/view/content-grid?facet=contentType:<VOD\|SERIES\|PLAYLIST>&sort=title&lastSeen=` | the whole catalogue; no `sort` is newest first; a direction (`title:ASC` and the like) is refused |
| `GET /api/v4/playlist/<id>?rpp=` | a collection, `vods[]` |
| `GET /api/v2/favourite/vods?rpp=&p=`, `PUT`/`DELETE /api/v2/favourite/vods/<id>` | favourites, in `events[]`; a change shows within some 4 s |
| `POST /api/v2/epg/favourite/channel/<add\|remove>` `{"channels": [<channelId>]}` | `favouriteChannel` is only in `/api/v4/event/<id>` |
| `GET /api/v2/popular`, `GET /api/v2/event/upcoming` | both empty |
| `POST /api/v3/token/alt/pin` `{"meta": {}}` | sign-in code: `{pin, anchor, expiry}`, good for about 5 minutes, entered at watch.shout-tv.com/tv-login; `/tv-login?pin=<code>` fills it in and enters it |
| `POST /api/v2/token/alt/pin` `{"anchor", "pin"}` | 404 `failedAuthentication` until it was entered, then the tokens |
| `POST /api/v3/token/alt/pin/<pin>/session`, then `POST /api/v3/token/alt/pin/session/<id>` `{"refreshToken", "journey": "SIGN_IN"}` | how the website approves a code (only the test does) |
| `POST /api/v2/token/refresh` `{"refreshToken"}` | a token lives 10 minutes, a refresh token 60 days; 429 until 90 s before the token ends |
| `GET /api/v2/licence` | the plans, each `status` ACTIVE or INACTIVE |

Not used:

- `/api/v1/token/alt/otp` takes the refresh token of a session already signed in
  (it hands a sign-in on to another app); it does not send a code by email.
- Profiles: 404 "Profiles feature is disabled for realm"; `parentalControlStatus`
  and `scheduleSection` are DISABLED, and `/api/v1/view/schedule` has no entries.
- `/devices/` and `/devices-apns2/` are PubNub's push registration, not DICE's.
- `/v1/subscriptions/...` and `/v1/products/` are 404 here: another service's.
- Widevine: `X-DRM-INFO` is base64 of `{"system": "com.widevine.alpha"}`, next to the
  stream's own `jwtToken`. No title with DRM was seen.
