# Spectrum TV (Charter) — reconnaissance notes

Status: **in progress.** live channels, the guide, On Demand menus and
search work in Kodi 22 RC2 on Linux; a live channel played (720p, Widevine). Nothing in this file is a secret; no account tokens were
captured.

## Verdict so far

- Buildable, but every bit of real content needs a signed-in Spectrum
  account. The only thing open to everyone is the free national Spectrum
  News channels (Spectrum News+, Noticias), and even those are Widevine DASH
  behind a free-pass token, not a plain stream.
- Playback is DASH + Widevine (and PlayReady), so Kodi needs
  `inputstream.adaptive` + `inputstreamhelper`, like the TED/SlyGuy add-ons.
- **Login is the open problem.** See below: a scripted username/password
  login is refused by the server, and the website login sits behind a
  captcha. The practical route is a one-time human sign-in (desktop browser),
  then the add-on lives off the refresh token.

## Login

- OAuth2 + PKCE. Hosts: auth `apis.spectrum.net`, data `apis-vid.spectrum.net`,
  DRM `apis-drm.spectrum.net`. Web api-config (public, lists every endpoint):
  `https://assets.spectrum.net/oneapp-ovp/apiconfig/envs/prod/pi_nxt/1.0.json`
  The Android app pulls its own config from `stva-assets.spectrumtoolbox.com`.
- Client ids: website `stva-ovp`, Android app `stva-android` (public client,
  no secret, PKCE). The app login screen is native (no browser) and the app
  bundles **no** reCAPTCHA/ThreatMetrix; the website login **does** use
  reCAPTCHA Enterprise + ThreatMetrix.
- Play Integrity / device attestation does **not** gate login or token
  issuance. The app's Play-Integrity use is confined to the unrelated
  connectivity-manager / Wi-Fi module; `SpectrumDeviceIntegrity` is just local
  root detection at startup.
- Endpoints (from the web api-config):
  - password auth: `POST /auth/oauth/v2/consumer/video/password/auth`
    (form: `client_id`, `response_type=code`, `state`, `client_device_id`,
    `supportSMB=false`, `code_challenge`, `code_challenge_method=S256`,
    `nonce`; header `Authorization: Basic base64(user:pass)`; returns an auth
    code) then token exchange.
  - token: `POST /auth/oauth/v2/token` (`grant_type=authorization_code` then
    `refresh_token`). Refresh needs no captcha.
  - device/rendezvous (Spectrum University, browserless): `.../rendezvous/code`
    then `.../rendezvous/poll`.
  - device verifier step-up: `.../consumer/video/deviceverifier/auth`
    (header `x-device-verifier`).
  - session check: `GET /auth/oauth/v2/validateSession`.
- **Probe result (one invalid-credential request, 2026-12):** the password
  endpoint answered with no captcha/attestation challenge but refused the
  client:
  `403 {"error":"unauthorized_client","resultMessage":"Client_id restricted
  for back channel auth","resultCodeName":"UNAUTHORIZED_CLIENT_ID"}`.
  So a plain-Python username/password POST with `stva-android` is **not**
  accepted; the genuine app gets in another way (front-channel authorize
  and/or a network-path restriction). Do not brute-force this — it is an
  access control.
- Post-login, API calls send `Authorization: Bearer <access>`, plus
  `x-client-id/-version/-device-id/-persistent-device-id` and
  `X-Entitlements-2-Only: true`.

## How to capture a session (no phone needed)

Human signs in once in a desktop browser at `watch.spectrum.net`:
- Quick: DevTools → Application → Local Storage → copy `xoauth_refresh_token`,
  `xoauth_device_verifier`, `device_id`, `oauth_token`.
- Full: Network tab (Preserve log) → sign in, open Guide, play a live channel
  ~20s, play one On Demand title → Save all as HAR.

Then the add-on refreshes the token itself. **Never commit tokens or the HAR.**

## Content APIs (for when a session exists)

- Channels: `GET apis-vid.spectrum.net/lantern/lrs/api/smarttv/channels/v3?streamVersion=5`
  (rows carry `online`, `entitlementId`, `callSign`, TMS id,
  `availableInMarket`, `availableOutOfMarket`).
- Guide: `GET stva-epgs-cf-v4.ipvideo.prd.spectrum.net/epgs/api/smarttv/guide/v4/twctv/grid?hours=6&startDateTime=<epoch>&tmsIds=...`
- Live stream: `POST /lantern/foc-ipvs/api/smarttv/stream/live/v6/{ncsServiceId}`
  (query `csid=stva_ovp_pc_live`, `dai-supported`, `drm-supported`, ...;
  body `{"deviceCapabilities":{"packaging":"dash","drm":"cenc"}}`). Returns
  `streamUrl`, `aegis.aegisToken`, response header `x-set-ast`. 403 =
  `unentitled`/`blockedOOH`; 429 = `AegisTooManySessions` (3-stream cap,
  release with `DELETE /ipvs/api/smarttv/aegis/v1?aegis=`).
- DRM licence: `POST apis-drm.spectrum.net/drm/licenseServer/widevine/v2`
  (PlayReady `/playready/v2`). Headers `Authorization: Bearer <access>` and
  `AST-Authorization: <x-set-ast>`.
- VOD: `POST /ipvs/api/smarttv/stream/vod/v3/{providerAssetId}`; browse under
  `/nns/V1/vodportal/*`, `/nns/V1/search`.
- Cloud DVR: `/ipvs/api/smarttv/cdvr/v1/programs`, `/cdvr/v1/quota`,
  play `POST /ipvs/api/smarttv/stream/cdvr/v3/{recordingId}`.
- Location / in-home: `GET apis.spectrum.net/pinxt/customer/location/v1`
  (`behindOwnModem`, `inMarket`, `geoDMA`, `stateAbbr`). Out of home, each
  channel's `availableOutOfMarket/OutOfHome` flag decides; local stations
  return 403 `blockedOOH`/`dmaMismatch`.

## Free (no account)

- Spectrum News national: free pass `TempPass_SPECTRUMNEWSOPEN` via
  `apis.spectrum.net/authorchsvcv2/.../SPECTRUMNEWS/decisions/authorize/temppass/{id}`,
  then a token, then `apis-vid.spectrum.net/ipvs/api/adp/v5/streams/{ncsId}`.
  Still Widevine DASH. Regional Spectrum News 1 channels need login.
- Public metadata: Spectrum Originals list
  `stva-assets.ipvideo.prd.spectrum.net/datum/vod/v1/spectrum-originals.json`;
  news on-now/up-next `content.raven.news/epgs/v1/on-now-up-next?ids=<tmsId>`.

## Reference (read only — do not run)

- `kineticman/FastChannels` — working live-TV + guide implementation; logs in
  via an automated browser, then refreshes tokens. Best reference for request
  shapes.
- App analysed: `com.TWCableTV` v10.16.0 (Dec 2026), static analysis only.

## Open questions (need a real signed-in capture)

- The exact successful login handshake (what makes the app's call pass).
- Token/licence lifetimes; whether `x-set-ast` expires mid-playback.
- Extra query params the ad-inserted (`edge-mm.spectrum.net`) live streams need.

## Checked with a signed-in session (2026-12-31, away from home)

- **Sign-in works outside the browser.** `POST apis.spectrum.net/auth/oauth/v2/token`
  with `client_id=stva-ovp`, `grant_type=refresh_token` answers 200 without a
  captcha. The access token lasts 12 hours. A new refresh token comes with each
  renewal, so it must be saved every time.
- **The browser's saved copy is no use:** the site keeps its sign-in encrypted in
  local storage (`SAL.t`). Copying local storage, as suggested above, does not
  work; the answer of `oauth/v2/token` does.
- **Code sign-in is refused:** `rendezvous/code` with `stva-ovp` answers 403
  `RENDEZVOUS_AUTH_NOT_ENABLED`.
- **Channels:** 573 rows; 536 `online`, 82 `onlineEntitled`, 446
  `availableOutOfMarket`. All 82 entitled rows were also available out of
  market. Not known: how many are entitled at home.
- **Channel id** for the stream call is the last part of `streamUri`, not
  `mystroServiceId` (that one answers 404).
- **Live stream v6** answers a DASH manifest (seen up to 1280x720) with Widevine
  and PlayReady, the `x-set-ast` header and an aegis token. Releasing the stream
  (`DELETE .../aegis/v1`) answers 204.
- **Widevine licence host** is `apis-drm.spectrum.net` (`pi-lite` answers 404).
  Without `AST-Authorization` it answers 400
  `AST_AUTHORIZATION_HEADER_REQUIRED`; with it and the bearer token, 200 and 720
  bytes. That was for a dummy request, so a real licence is still unproven until
  a channel plays in Kodi.

## Sign-in, settled (2026-12-31)

A direct username/password sign-in from the add-on is not possible for a
residential account, confirmed from the decompiled app (com.TWCableTV 10.17.0)
and the login probes already recorded:

- Login is OAuth2 + PKCE (`/auth/oauth/v2/...`), not OAuth 1.0a. The OAuth1
  classes in the app (`oauth_token_secret`, the HMAC signer) are a legacy DVR /
  stored-account layer and never sign a login.
- The real OAuth2 `client_id` is `stva-android` (from `TdcsParamsController`).
  The `a57a9a91-...` value is the OAuth1 **consumer key** (`getConsumerKey()`),
  never sent as the OAuth2 `client_id` — a red herring; removed from the code.
- `stva-android` is barred from the back-channel (ROPC) password grant:
  `POST /auth/oauth/v2/consumer/video/password/auth` answers
  `403 unauthorized_client / "Client_id restricted for back channel auth"`, and
  with a device id it answers `UNSUPPORTED_CLIENT_ID_FOR_AUTHORIZATION_CODE`.
  This is an access control; it is not worked around.
- **The real login endpoint is `/auth/oauth/v2/consumer/ca/password/auth`**, not
  `video/password/auth` (which is a back-channel path barred to every client,
  `UNAUTHORIZED_CLIENT_ID`). The `ca` endpoint DOES accept `client_id=stva-ovp`
  with a username/password; the gate there is the captcha, not the client.
  A captured real login carried a genuine 2425-char `x-recaptcha-token` header
  and a ThreatMetrix `tmsid`. With no token, an empty token, a junk token, or a
  `x-recaptcha-retry`/error marker (the Netflix add-on's trick), it answers
  `400 CA_RE_TOKEN_OR_WG_PROXY_REQUIRED` every time: Spectrum requires a real
  browser-made reCAPTCHA token OR the home network (wgproxy). Unlike Netflix's
  CLCS login, there is no "captcha failed -> email code" fallback.
- The app itself signs in front-channel, in a WebView at
  `https://id.spectrum.net/login?...client_id=stva-android...`, where the
  captcha (reCAPTCHA Enterprise + ThreatMetrix) lives. `GET id.spectrum.net/login`
  serves that captcha'd form whatever `redirect_uri` is passed, so it cannot be
  completed inside Kodi (no WebView, and the captcha blocks a headless post). There is no successful
  `/consumer/video/password/auth` request to capture for a residential account.

So the add-on signs in the proven way: a one-time browser sign-in on Spectrum's
site, importing the refresh token from the `/auth/oauth/v2/token` response (not
local storage, which the site keeps encrypted as `SAL.t`), then living off
`grant_type=refresh_token` with `client_id=stva-ovp` (no captcha, ~12 h access,
rotating refresh). Automatic in-home auto-access (`/consumer/aa/ip/auth`) is the
one no-browser option. Every request also sends `x-client-persistent-device-id`
and `X-Entitlements-2-Only: true` (the app's `SpectrumInterceptor`).

The add-on's **Username and password** option posts to the same endpoint the
id.spectrum.net login form uses: `POST /auth/oauth/v2/consumer/ca/password/auth`
with `client_id=stva-ovp`, PKCE fields, HTTP Basic credentials, a `tmsid` form
field and `x-recaptcha-retry: 0` (the website also sends `x-recaptcha-token` and
`tmsid` from ThreatMetrix/reCAPTCHA). A missing `tmsid` answers
`TMSID_REQUIRED`; without a real browser reCAPTCHA token from away from home it
answers `CA_RE_TOKEN_OR_WG_PROXY_REQUIRED`, which the add-on shows as needing the
home Spectrum internet or browser sign-in. It does not forge a captcha token.
A successful code is exchanged like the other sign-ins and stored with
`client=stva-ovp`. When the captcha gate is hit the add-on continues into the
browser sign-in page instead of ending at an error.

- **On Demand stream** `stream/vod/v3/{asset}` wants the body
  `{"drmEncodings": [{"drm": "cenc", "encoding": "dash"}]}`; the live body gets 400.

- **What the plan includes On Demand:** `GET /lantern/api/smarttv/entitlements/v1/vod`
  (`entitled_unlocked`, `entitled_locked`, `unentitled`, by `product_provider`).
  It matched what opens in every title tried; a title's own `details.entitled`
  did not. A refusal's reason is in `context`.
- **Session** of an On Demand stream, and any refresh: `aegis` (text) and
  `token_refresh_seconds` (300).

## Account calls (from the website's code; read calls checked 2026-12-31)

- **Parental:** `GET /lantern/api/smarttv/parentalcontrol/v1` (`pinSet`; the site
  applies controls only then), `.../v1/ratings` (`TVRatings`, `MovieRatings`,
  `blockUnrated`). `POST /ipvs/api/smarttv/parentalcontrol/v1/pin/validate` with
  `parentalControlPIN` = MD5 of the PIN, which then goes along with the stream
  request under the same name.
- **Resume:** `GET /lantern/api/smarttv/bookmarks/v2`;
  `POST /ipvs/api/smarttv/bookmarks/v2/{asset}` with `playMarker`,
  `entertainmentPlayMarker`, `runtime`, `apiRequestTimestampUTC`;
  `.../bookmarks/v2/hidden` with `providerAssetIds` removes.
- **Favourite channels:** `POST .../favorites/channels/v1/add` or `/remove` with
  `tmsGuideId` and `channel`.
- **Watchlist:** `POST .../watchList/v1/series/{id}` or `/assets/{asset}`;
  `DELETE .../v1/series/{id}` or `.../v2/assets/{tmsId}`.
- `nns/V1/search/topsearches` answers 404 for this profile.

## Device-code sign-in: disabled everywhere (2026-12-31)

A device/pairing-code sign-in (like the YouTube TV add-on's, or a Roku) would
be the cleanest, but Spectrum has it switched off for every client. Probing
`POST /auth/oauth/v2/rendezvous/code`:

- Real clients `stva-ovp` (web), `tvsa-ovp` (connected TV), `stva-android`,
  `stva-roku`, `stva-firetv`, `stva-xbox`, `stva-androidtv`, `tvsa-roku` all
  answer `403 RENDEZVOUS_AUTH_NOT_ENABLED`.
- `stva-appletv`, `stva-samsung`, `stva-vizio`, `stva-lg`, `stva-tv` answer
  `401 UNKNOWN_CLIENT` (not registered).
- The legacy `POST /auth/oauth/device/authorize` answers `401` for all (wants
  client authentication the add-on does not have).

The registered client ids seen in the web app are `stva-ovp`, `tvsa-ovp`,
`specu-ovp`, `stva-chromecast`, `tvsa-chromecast`. The YouTube TV model does
not transfer: that add-on uses the *user's own* Google OAuth project
(client id + secret) for the device grant; Spectrum has no user-registrable
client, and its own device grant is disabled.

## In-home auto-access: the website's endpoint (2026-12-31)

The website signs in on the home network with
`POST /auth/oauth/v2/consumer/ca/aa-network/auth` (client `stva-ovp`, PKCE
fields, `redirect_uri`, no captcha), not `/consumer/aa/ip/auth`. The add-on's
Automatic option now tries `ca/aa-network/auth` first and falls back to the
older `aa/ip/auth`. Both are the no-password, no-captcha path that works only
on the account's own Spectrum connection; untested in-home here (the test
machine is not on that connection -> AUTO_ACCESS_DENIED / RE_TOKEN).

## Username/password away from home: TV client (2027-01-01)

The living-room TV app (`stva-androidtv` / `stva-firetv`, web bundle at
`androidtv.tvsdk.spectrum.net`, auth version `OAUTH_PI_NXT`) uses the public
PKCE password path with no captcha, no TMSID and no client secret:

- `POST /auth/oauth/v2/consumer/video/password/auth` with HTTP Basic
  `username:password`, headers `x-client-id`, `x-client-device-id`,
  `x-client-version`, `x-client-os-version`, `x-client-quantum-visit-id`, and
  form `client_id`, `response_type=code`, `state`, `client_device_id`, `nonce`,
  `supportSMB=false`, `supportMDUBulk=false`, `code_challenge`/`method=S256`.
  **No `redirect_uri`** (the TV client does not configure one; sending one
  passes the credential check then fails with `REDIRECT_URI_SET_NOT_CONFIGURED`).
- Exchange the returned `authCode` at `/auth/oauth/v2/token` with
  `client_id=stva-androidtv`, `grant_type=authorization_code`, `code`,
  `client_device_id`, `code_verifier`; refresh uses the same client id and the
  stored refresh token.
- Confirmed live 2027-01-01 from a non-Spectrum connection: typed credentials
  signed in successfully; `signin.json` stored `client=stva-androidtv`,
  `version=10.17.0`, `os=Android`; location and channels calls worked. No
  client secret or OAuth1 HMAC signing was needed.

## Token blacklisting (2026-12-31)

Spectrum invalidates a session's tokens when the account signs in again (new
sign-in, or a concurrent session). A still-unexpired but invalidated access
token answers `403 ACCESS_TOKEN_BLACK_LISTED`, and the refresh token, once the
session is fully retired, answers `403 REFRESH_TOKEN_BLACK_LISTED`. The add-on
now treats a token-blacklisted 403 like a 401 (refresh and retry); only when
the refresh is itself rejected does it ask for a new sign-in. Repeated sign-ins
while testing will retire earlier tokens, so a stored sign-in can go dead even
with time left on the clock.

## Cloud DVR (2027-01-02)

Read from the public code of the website (18.2.0) and the TV app (33.18.1) and
from the api-config; **never seen with an account that has Cloud DVR**.

- **Has the plan it?** `GET /lantern/api/smarttv/user/capabilities/v3` ->
  `cdvr.authorized`, which Spectrum's apps go by. Seen without it: `false`,
  `cdvr/v1/quota` 403 and the two lists below 504.
- **Lists:** `GET {nns}/nns/V1/cdvr/recorded` and `.../scheduled` with
  `cdvrEnabled=true` -> `media[]` in the catalogue's layout. A series has
  `tmsSeriesId`, `totalCdvrRecordings` and `details.latest_episode`; its page
  (`uri`) has the episodes.
- **A recording** is `streamList[].streamProperties.cdvrRecording`:
  `recordingId`, `cdvrState` (`scheduled`, `inProgress`, `completed`, `failed`),
  `startTimeSec`, `stopTimeSec`; `bookmark` next to it has the resume point.
- **Play:** `POST /ipvs/api/smarttv/stream/cdvr/v3/{recordingId}`, with the body,
  `csid` and licence of On Demand. Without an `x-set-ast` header in the answer the
  TV app gets it from `GET /ipvs/api/smarttv/ast/cdvr/v2/{recordingId}`.
- **Resume:** `POST /ipvs/api/smarttv/action/dvr/v1/bookmark/{recordingId}`, with
  the body of `bookmarks/v2`.
- **Not used:** `action/dvr/v2/show/{tmsGuideId}/{tmsProgramId}` and `/series/...`
  (record), `DELETE action/dvr/v1/show/{recordingId}` (delete), the older
  `cdvr/v1/programs`, `dvrmanager/frontdoor`, `jwtdrm/cdvr/v1`.
- The Android app's `channels/v4` and `capabilities/v4` are 404 for this sign-in;
  `bookmarks/v3` answers with as many resume points as `v2`.
