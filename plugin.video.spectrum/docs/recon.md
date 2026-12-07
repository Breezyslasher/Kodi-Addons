# Spectrum TV (Charter) — reconnaissance notes

Status: **research only, not started.** No add-on code yet. Parked here so the
work can resume. Nothing in this file is a secret; no account tokens were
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
