# NASA+ for Kodi *(unofficial)*

NASA+ in Kodi: NASA's free 24/7 channel, its live events, and its on-demand
library. No account, no ads.

## Why this replaces the Kodi-repository version

The NASA add-on in the official Kodi repository (`plugin.video.nasa`
3.0.3, by Tristan Fischer and enen92) only wrapped YouTube: its "live
streams" were five fixed YouTube videos from 2022 (some now deleted, the
rest ended broadcasts), and it needed `script.module.xbmcswift2`.

This version plays from NASA+ (plus.nasa.gov), NASA's own streaming
service, through the public API the website is built on. Its version
(`2026.x`) is higher than 3.0.3, so it updates over the old one. See
[docs/recon.md](docs/recon.md).

## Features

- **Live:** the 24/7 NASA+ channel and NASA's live events (launches,
  dockings, spacewalks, briefings), with upcoming events and their start
  times
- **Latest videos:** NASA+'s on-demand library, newest first, with posters,
  runtime and rating
- **Series** (in episode order) and **Topics**
- **Search**
- **TV guide:** NASA+ and NASA Live Events in Kodi's TV section through
  [IPTV Manager](https://github.com/add-ons/service.iptv.manager); NASA Live
  Events' guide is NASA's event schedule (NASA+ publishes no guide for its
  24/7 channel)
- **NASA on YouTube:** NASA's YouTube channels, played by the YouTube add-on
  (optional)
- Clear HLS, played by Kodi's own player (NASA+'s playlists mislabel their
  audio, which gives InputStream Adaptive a silent first track) at the
  quality you set (Maximum quality: best available by default); no DRM

## How it is tested

The cloud dev container cannot reach plus.nasa.gov, so
`.github/workflows/nasa-check.yml` runs `tools/smoke_test.py` on every
change, and the daily endpoint checks run it too: it drives the add-on's own
router with Kodi stubbed, plays the NASA+ channel, a video and a series
episode (checking the playlist and its segments), and checks topics, search,
the YouTube folder and the IPTV Manager channels and guide.

Not affiliated with or endorsed by NASA.
