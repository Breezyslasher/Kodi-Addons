# Adult Swim for Kodi *(unofficial)*

Adult Swim's free episodes and its 24/7 live streams in Kodi. No account needed.

## Why this replaces the Kodi-repository version

The Adult Swim add-on in the official Kodi repository (`plugin.video.aswim`
4.0.0, by t1m) no longer works:

- **Show list:** it asks for `adultswim.com//videos` (a double slash), which
  now answers 404.
- **Playback:** the stream URLs it plays are on turner.com hosts that are gone
  (one no longer resolves, the other answers 404).

This version plays the way the website's own player does now: Warner's NGTV
media service, a short-lived CDN token, then AES-128 HLS, which Kodi plays
without a DRM module. Its version (`2026.x`) is higher than 4.0.0, so it
updates over the old one. See [docs/recon.md](docs/recon.md).

## Features

- **Shows:** every show on adultswim.com, with its free episodes in season order
- **Live streams:** the 13 24/7 marathon channels (Rick and Morty, Aqua Teen
  Hunger Force, The Venture Bros., Metalocalypse, Robot Chicken, Samurai Jack
  and more)
- Plot, runtime, rating and first-aired date on episodes

## Known gaps

- **Free episodes only.** The rest of the catalogue needs a TV-provider
  login, which this add-on does not do; some shows have no free episodes.
- **Captions** are only in-band (CEA-608), and may not show in Kodi.
- **US-only** site; ads are not played.

## How it is tested

The cloud dev container cannot reach adultswim.com, so
`.github/workflows/aswim-check.yml` drives the add-on's own router against
the live site on every change (`tools/smoke_test.py`, Kodi stubbed), and the
daily endpoint checks run it too.

Not affiliated with or endorsed by Adult Swim or Warner Bros. Discovery.
