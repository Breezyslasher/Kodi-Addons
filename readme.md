# Kodi Addons Repository

Welcome to my personal Kodi addon repository! This collection includes various addons I've developed to enhance the Kodi media center experience.

## Available Addons


### [Audiobookshelf](plugin.audio.audiobookshelf/)
Stream audiobooks and podcasts from your Audiobookshelf server.

**Recent updates:**
- API key login — use an Audiobookshelf API key instead of username/password (overrides it when set)
- Each library is now listed separately instead of merged into single Audiobooks/Podcasts folders (toggle "Group libraries by type" to restore the old view)

See the [addon README](plugin.audio.audiobookshelf/README.md) for the full feature list.

**Requirements:** Kodi 19+, Audiobookshelf server 2.26+

---

### [Adult Swim](plugin.video.aswim/) *(unofficial)*
Adult Swim's episodes and its 24/7 live streams in Kodi: the free episodes with no account, the rest with your TV provider. A rebuild of the Kodi-repository add-on (4.0.0, by t1m).

**What was wrong:** the show list asked for `adultswim.com//videos`, which now answers 404, and every stream URL it played was on a turner.com host that is gone. Playback now follows the website's own player: Warner's NGTV media service, a short-lived CDN token, then AES-128 HLS (no DRM module needed).

- Every show, with its free episodes in season order
- The 13 24/7 live streams (Rick and Morty, Aqua Teen Hunger Force, The Venture Bros., Robot Chicken and more)
- TV-provider sign-in (YouTube TV, DIRECTV, Xfinity, Spectrum and ~400 more): scan a QR code, sign in on your phone, and every episode is listed and plays

**Known limits:** without a sign-in, free episodes only; US-only; ads are not played. See the [addon README](plugin.video.aswim/README.md).

**Requirements:** Kodi 20+, InputStream Adaptive

---

### [Apple TV](plugin.video.appletv/) *(experimental)*
Sign in with your Apple ID and browse Apple TV+ Originals, the MLS and Formula 1 tabs, and Search in Kodi, with playback through InputStream Adaptive using Widevine DRM.

**How it works:** Apple TV+ uses FairPlay DRM on Apple devices (which Kodi can't decrypt) but Widevine on its web client (which Kodi can). This addon mimics the Apple TV web client to receive Widevine streams.

**Resolution:** On a **Widevine-L1 Android device running Kodi 22** (most phones, Nvidia Shield, certified Android TV boxes) Apple's licence server grants the **HD and 4K tiers**: the addon detects hardware (L1) Widevine and plays **1080p automatically**, with HEVC tiers beyond that available by raising *Maximum video height* and turning off *H.264 only* (verified up to ~3K rendering on device). On desktop, playback tops out at **~540p** — Kodi ships the software Widevine **L3** CDM, and Apple flags the keys for tiers above ~540p as output-restricted (which an L3 CDM can't use), so the 540p tier is the ceiling there (verified: 540p plays, 720p is output-restricted). Live events (Formula 1, MLS) play in HD everywhere, since Apple licenses only that tier for them.

**Known limits:** Apple's private, undocumented endpoints may need updates whenever Apple changes them. See the [addon README](plugin.video.appletv/README.md) for the full reality check.

**Requirements:** an Apple ID, a Widevine CDM, and **Kodi 21+ on desktop** or **Kodi 22+ on Android** — Kodi 21's Android InputStream Adaptive can never license Apple's separately-keyed audio track (hardcoded single DRM session, fixed in ISA 22), so Android needs Kodi 22

---

### [Heroic Games Launcher for AKL](script.akl.heroic/)
Bring your Heroic Games Launcher library (Epic Games Store, GOG, Amazon Games and sideloaded games) into Kodi on Linux, Windows and macOS through [Advanced Kodi Launcher](https://github.com/chrisism/plugin.program.akl).

**Highlights:**
- Scans Heroic's local library cache directly — no accounts, credentials or API keys needed
- Launches games through Heroic itself (`heroic://launch/...`), so Proton/Wine settings, cloud saves and playtime tracking keep working
- Works with Flatpak and native Heroic installs on Linux, the standard Windows install, and Heroic.app on macOS, with auto-detection
- Scrapes titles, descriptions, developers and artwork from the data Heroic already keeps on disk

See the [addon README](script.akl.heroic/README.md) for details.

**Requirements:** Kodi 19+ on Linux, Windows or macOS, Advanced Kodi Launcher (`script.module.akl` 1.2.0+), Heroic Games Launcher

---

### [NASA+](plugin.video.nasa/) *(unofficial)*
NASA+ in Kodi: NASA's free 24/7 channel, its live events and its on-demand library -- no account, no ads. A rebuild of the Kodi-repository add-on (3.0.3, by Tristan Fischer and enen92).

**What was wrong:** 3.0.3 only wrapped YouTube -- its "live streams" were five fixed YouTube videos from 2022, some now deleted -- and needed xbmcswift2. This version plays from NASA+ (plus.nasa.gov) directly.

- Live: the 24/7 NASA+ channel and live events (launches, dockings, spacewalks), with upcoming events
- On demand: latest videos, series, topics and search
- NASA's YouTube channels (through the YouTube add-on)

**Known limits:** NASA+ publishes no programme guide for its 24/7 channel. See the [addon README](plugin.video.nasa/README.md).

**Requirements:** Kodi 20+, InputStream Adaptive

---

### [Netflix Games](plugin.program.netflixgames/) *(unofficial, experimental)*
Plays the cloud games of Netflix in Kodi on Linux, without a web browser.

- Lists the cloud games of your Netflix profile and plays them inside of Kodi, in its own game player
- Keyboard, gamepad and remote for the games that accept them, a phone as controller (QR code) for the others
- Uses the login of the Netflix add-on and changes nothing in it

**Known limits:** Netflix supports its games only in its own apps and some browsers, so this can stop working at any time and is at your own risk. Not for Android, Windows or macOS. See the [addon README](plugin.program.netflixgames/README.md).

**Requirements:** Linux on x86_64 or arm64, the Netflix add-on of this repository, Kodi's Libretro Compatibility add-on

---

### [PlexKodiConnect Download](context.plexkodiconnect.download/)
Context-menu addon for downloading Plex media (movies, shows, music) for offline viewing, including bulk and smart-unwatched downloads.

See the [addon README](context.plexkodiconnect.download/README.md) for details.

**Requirements:** Kodi 19+, PlexKodiConnect addon

---

### [Steamlink](plugin.program.steamlink/)
Launch Valve's Steam Link from Kodi on LibreELEC to stream games from your gaming PC. Fork of [meekys/plugin.program.steamlink](https://github.com/meekys/plugin.program.steamlink).

**Recent updates:**
- Now works on LibreELEC Generic x86_64: runs the Flathub Steam Link in a Docker container on a kiosk Wayland compositor, with audio on Kodi's ALSA device
- Exit hotkey on x86_64 (no Exit button there): Ctrl+Alt+Backspace, or hold L1+R1+Select+Start; configurable in the add-on settings

See the [addon README](plugin.program.steamlink/README.md) for details.

**Requirements:** LibreELEC 12+ on Raspberry Pi 4/5 or x86_64 (Intel/AMD graphics), the LibreELEC Docker add-on

---

### [scrcpy Launcher](script.scrcpy-launcher/)
Stream your Android device screen — or the Samsung DeX desktop — to Kodi using scrcpy (USB or Wi-Fi, with LibreELEC/OSMC/Flatpak handling).

**Recent updates:**
- Samsung DeX mirroring with auto-detected display id (no root, no miraclecast)
- Virtual Desktop mode (`--new-display`) for phones without an active DeX session
- Bundled scrcpy updated to v4.0 on x86_64 (SDL3, self-contained binary)

See the [addon README](script.scrcpy-launcher/README.md) for details.

**Requirements:** Kodi 19+, Android device with USB debugging enabled

---

### [Watch Party](service.watchparty/)
Synchronized playback across Kodi devices — a SyncLounge-style watch party, native to Kodi. Host a party on one device (or a standalone relay server), friends join with a room code, and play/pause/seek stay in sync everywhere with automatic drift correction.

**Highlights:**
- Works on the couch (embedded relay in Kodi) and over the internet (standalone relay on a VPS/Pi/Docker — nobody port-forwards)
- Addon streams (YouTube, Disney+, …) follow by `plugin://` path, so every device resolves its own stream with its own account
- Prebuilt multi-arch Docker image: `ghcr.io/breezyslasher/kodi-watchparty-relay` with a live `/status` dashboard of rooms and members
- Saved relay address + room code — rejoining the usual party is just OK, OK

See the [addon README](service.watchparty/README.md) for setup and details.

**Requirements:** Kodi 19+ on all devices; for remote parties a reachable relay (Docker one-liner)

---

### [Starz](plugin.video.starz/) *(experimental)*
Sign in with your Starz account and browse the full Starz catalogue in Kodi, with playback through InputStream Adaptive using Widevine DRM.

**Highlights:**
- Movies, series and episodes with English/Spanish audio and subtitles, trailers and extras
- Continue Watching, My List, watched marks and resume points shared with Starz's own apps
- Genres, categories, filters and sort, search, cast & crew pages and recommendations
- TV Schedule for the STARZ, Encore and Plex channels, and Kodi's TV guide through IPTV Manager
- Skip recap, Skip intro and Next episode buttons, Up Next support, profiles with parental controls, and device management for Starz's 6-device limit

**Resolution:** movies and series up to 1080p, desktop included: Starz encrypts every resolution with one key, so the software Widevine L3 CDM can play HD (InputStream Adaptive caps the stream at your screen's size). Live STARZ tops out at 576p.

**Known limits:** Starz's private web endpoints may change without notice; a daily GitHub check watches them. See the [addon README](plugin.video.starz/README.md).

---

### [Skip Buttons](script.module.skipbuttons/)
A shared module that gives video add-ons **Skip recap**, **Skip intro** and a **Next episode** countdown (with **Watch credits**) over the video, from times the add-on supplies. Installed automatically with add-ons that use it, such as Starz. See the [module README](script.module.skipbuttons/README.md) to use it in your own add-on.

### [Lyrics View](script.module.lyricsview/)
A shared module that gives add-ons a full-screen **synced lyrics** view over the player: the line being sung large and filling in **word by word**, following the song, scrollable with keys, the mouse wheel or touch, and **click a line to play from it**. Reads LRC (including word-timed LRC) and TTML. Installed automatically with add-ons that use it, such as Apple Music. See the [module README](script.module.lyricsview/README.md) to use it in your own add-on.

**Requirements:** a Starz subscription (US), a Widevine CDM, and Kodi 21+

---

### [Plex On Demand](plugin.video.plexondemand/) *(experimental, unofficial)*
Plex's free, ad-supported Movies & Shows catalogue in Kodi, with no Plex Media Server and no account needed.

- Featured rows, Movies and TV Shows by genre, and search
- Clear titles play as HLS with subtitles; DRM titles play as Widevine DASH through InputStream Adaptive
- Optional plex.tv/link sign-in, which syncs watch progress to your Plex account

**Known limits:** the catalogue is mainly US-only; Plex blocks some titles on VPN or datacenter connections; Plex's ads are not played. See the [addon README](plugin.video.plexondemand/README.md).

**Requirements:** Kodi 21+, InputStream Adaptive, and a Widevine CDM for DRM titles

### [Popcornflix](plugin.video.popcornflix/) *(unofficial)*
Popcornflix's free movies and TV shows in Kodi -- no account needed. A rebuild of the Kodi-repository add-on (7.0.0, by t1m), kept here so it can be maintained as the site changes.

**What was wrong:** Popcornflix left the `api.unreel.me` API the old add-on was written for -- every one of its calls (menu, shows, episodes, movies, play URL) now answers HTTP 404, so nothing in it worked. popcornflix.com now runs on Future Today's platform, the same backend as Fawesome and iFood.tv, so the add-on is rebuilt on that shared code with Popcornflix's site id, verified against the live service from GitHub's runners.

- Home, Movies and TV shows with their rows, shows by season, search and My List
- Clear HLS through InputStream Adaptive, with subtitles; Skip intro and a Next episode countdown (Skip Buttons)

**Known limits:** US-centric; Popcornflix's ads are not played. See the [addon README](plugin.video.popcornflix/README.md).

**Requirements:** Kodi 20+, InputStream Adaptive

### [Red Bull TV](plugin.video.redbull.tv/) *(unofficial)*
Red Bull TV in Kodi: the 24/7 World of Red Bull stream, live events, films, shows and clips. piejanssens' add-on (3.2.2, unchanged since 2021), kept working here.

**What was wrong:** Red Bull's API still works; the add-on broke on Kodi itself. It logged with `xbmc.LOGNOTICE` (gone since Kodi 19), so no video could play, and used `xbmc.translatePath` (gone since Kodi 20).

- Live 24/7 stream, live and upcoming events (LIVE / UPCOMING labels with start times), replays
- Discover, Channels, Events, search; films, shows, episodes and clips with subtitles
- TV guide for the 24/7 stream through IPTV Manager

**Known limits:** two Discover rows Red Bull no longer serves show "No Results". See the [addon README](plugin.video.redbull.tv/README.md).

**Requirements:** Kodi 20+, InputStream Adaptive

---

### [Shout! TV](plugin.video.shoutfactorytv/) *(unofficial)*
Shout! TV (formerly Shout! Factory TV) in Kodi: cult films, classic TV and its live channels, most of it without an account. A rebuild of the Kodi-repository add-on (4.0.1, by t1m).

**What was wrong:** 4.0.1 crashed on start on Kodi 20+ (`HTMLParser().unescape`, removed in Python 3.9), and the shoutfactorytv.com pages and Zype streams it scraped are gone -- the site now redirects to watch.shout-tv.com, on Endeavor's DICE platform. This version uses the new web app's API.

- Home rows, film and TV genres, shows by season, search
- Live channels, also in Kodi's TV guide through IPTV Manager
- Resume, watch history and progress sync with your Shout! TV account
- My List: add / remove titles, create / rename / delete lists
- Next-episode autoplay; subtitles; clear HLS (no DRM module)

**Known limits:** some titles, My List, history and progress sync need a free Shout! TV account; ads are not played. See the [addon README](plugin.video.shoutfactorytv/README.md).

**Requirements:** Kodi 20+, InputStream Adaptive

---

### [TubiTV](plugin.video.tubitv/)
Browse and watch Tubi — free, ad-supported films and TV shows — from inside Kodi. A fork of Lunatixz's addon, kept here so it can be maintained as Tubi changes its API.

**What was wrong:** Tubi retired the `/oz` endpoints the addon was built on, so it was not one broken call — **nothing in the addon reached a live server**. Browsing, categories, search, series and episodes, and playback were all pointed at endpoints that no longer answered, and sign-in failing on startup killed the addon before any of that even got a chance to fail. Every call has been moved onto the API the Tubi website itself uses, reconstructed from packet captures and verified request by request against them.

**Rebuilt:**
- **Sign-in** — with a QR code or a code entered at `tubitv.com/activate` (Google and emailed codes work there), a link by email, or the web client's own handshake: a signed anonymous device token, the account login authorised by it, then the web session handover that yields the cookie the content calls need. Tokens are cached instead of re-fetched on every browse, and a failed sign-in is no longer fatal — Tubi is free to browse, so the addon carries on anonymously
- **Sign out** that stays out, which took three goes: the addon signs in on every invocation, and the settings dialog writes the credentials back after the button clears them
- **Browsing** — categories with paging, search, series by season with episode numbers and cast, Home, My List, Continue Watching with resume points that follow you across devices, related titles, trailers, ratings, kids mode, kids profiles you can add and manage, My Reminders, and Tubi's English/Spanish/French metadata
- **Playback** — Widevine through InputStream Adaptive for the titles Tubi encrypts, plain HLS for the rest. Tubi stamps HDCP on every rendition above 576p, which a desktop's software CDM cannot use, so the addon picks the rendition that will actually decode; some titles' only unencrypted stream is an `hlsv3` and it now asks for those too
- **Live TV** — around 150 linear channels, with IPTV Manager integration so they appear in the Kodi TV guide with a programme schedule

See the [addon README](plugin.video.tubitv/README.md) for the endpoint table, the DRM findings and how sign-in works.

**Requirements:** Kodi 19+. `script.module.t1mlib` comes from the official Kodi repository, and a Tubi account is optional — the anonymous device token is accepted for browsing and playback alike.

---

### [Webhook Runner](script.webhook.runner/)
Fire Home Assistant (or any) webhooks from Kodi — either by remote-button press or automatically on Kodi events.

**Recent updates:**
- Expanded event triggers to 40+ Kodi events (playback, playlist, screensaver/DPMS, system power, library, input, volume) with per-event webhook mapping
- Button mapping via Keymap Editor integration (long-press and raw button codes)
- Optional default URL prefix so adding new webhooks is one-field paste

See the [addon README](script.webhook.runner/README.md) for details.

**Requirements:** Kodi 21+, Home Assistant instance (or any HTTP webhook target)

---

### [YouTube TV](plugin.video.youtubetv/) *(experimental)*
Your YouTube TV subscription in Kodi: the live channel list, the 7-day guide, Home, your Library, Networks, YouTube TV's own categories, search, and recording a series from the context menu.

**How it works:** Signing in used to mean exporting a cookie jar from a browser, and on cookies YouTube TV does hand out a `dashManifestUrl` — the DASH path worked and is what most of the protocol notes were written against. A **device-code token is never offered one**: eight request shapes were tried, five sending less than the browser and three sending more, and all eight came back `dash=False`. So retiring the cookie jar for a one-off Google API project meant there was no manifest left to fetch, and the addon now speaks Google's own **SABR** protocol and bridges the result back to InputStream Adaptive as DASH over localhost. Beside it runs a licence proxy for YouTube's JSON-wrapped, rotating-key Widevine exchange, which ISA cannot speak on its own. The `n` parameter every media URL carries is solved by a JavaScript interpreter written in Python, so no box needs node or deno installed.

**Confirmed working:** Kodi 21.3 and 22.0 on Linux x86-64, and Kodi 21.2 on Android ARM64 — live channels and films, with metadata, artwork and 1080p Widevine playback. Should also work on Windows, macOS, Linux ARM (LibreELEC, Raspberry Pi) and other Android devices, which meet the same requirements. **Cannot work on iOS, tvOS or Xbox**, which have no Widevine CDM.

**Known limits:** private, undocumented endpoints that may change without notice. The guide's live preview mosaic is the one feature of the official app not implemented. Sign-in needs your own Google API project — the addon ships none, and reuses the YouTube addon's if you have it set up.

See the [addon README](plugin.video.youtubetv/README.md) for the full picture, and [the protocol notes](plugin.video.youtubetv/docs/youtube-tv-protocol.md) for how it was worked out.

**Requirements:** a paid YouTube TV subscription, Kodi 21+, InputStream Adaptive 21.5.22+ with a working Widevine CDM, and the addon's service enabled

---

## Installation

### Method 1: Repository Installation (Recommended)

1. In Kodi: Settings → Add-ons → Install from repository
2. Add my repository URL: `https://raw.githubusercontent.com/Breezyslasher/Kodi-Addons/main/zips/repository.breezyslasher/repository.breezyslasher-2026.8.31.zip`
3. Install "Breezyslasher Repository"
4. Browse and install addons from the repository

### Method 2: Manual Installation

1. Download the desired addon ZIP file from the [Zips](https://github.com/Breezyslasher/Kodi-Addons/tree/main/zips) page
2. In Kodi: Settings → Add-ons → Install from zip file
3. Select the downloaded ZIP file

## System Requirements

- **Kodi Version**: 19 (Matrix) or later
- **Python**: 3.0.0 or later
- **Network Connection**: Required for server-based addons
- **Storage Space**: For offline download features

## Development & Building

This repository uses automated workflows to build and distribute addons:

- **GitHub Actions**: `.github/workflows/generate-repo.yml` builds the addon ZIP files and the
  repository metadata (`zips/addons.xml`, `zips/addons.xml.md5`) on every push to `main`
- **Version Management**: Each addon maintains its own versioning. A published version's zip is
  never rebuilt: if files that ship in an addon's zip change without a version bump in its
  `addon.xml`, the workflow fails and names the addon (Markdown-only changes are exempt)
- **Local builds**: `tools/build_addon_zip.py <addon>` builds one addon's zip

### Repository Structure
```
Kodi-Addons/
├── plugin.audio.audiobookshelf/     # Audiobookshelf addon
├── context.plexkodiconnect.download/ # Plex download addon
├── script.akl.heroic/               # Heroic Games Launcher AKL plugin
├── plugin.program.steamlink/        # Steamlink launcher addon
├── script.scrcpy-launcher/          # scrcpy launcher addon
├── script.webhook.runner/           # Webhook runner addon
├── service.watchparty/              # Watch Party sync addon
├── plugin.video.tubitv/             # TubiTV addon
├── plugin.video.youtubetv/          # YouTube TV addon
├── repository.breezyslasher/        # Repository metadata
├── zips/                           # Generated ZIP files
├── tools/                          # Local build helpers
└── .github/workflows/              # CI/CD workflows (generate-repo.yml builds zips/)
```

## Contributing

While these are personal projects, I welcome feedback and suggestions:

- **Bug Reports**: Please open an issue with details about the problem
- **Feature Requests**: Open an issue describing the desired feature
- **Questions**: Use the issue tracker for any questions

## License

Each addon has its own license:
- **Audiobookshelf**: GPL-3.0-or-later
- **Heroic Games Launcher for AKL**: GPL-2.0
- **PlexKodiConnect Download**: MIT
- **scrcpy Launcher**: MIT
- **Steamlink**: GPL-3.0-or-later
- **Watch Party**: MIT
- **Webhook Runner**: MIT
- **TubiTV**: GPL-2.0-or-later
- **YouTube TV**: GPL-3.0-or-later

## Links

- **Repository**: https://github.com/Breezyslasher/Kodi-Addons
- **Issues**: https://github.com/Breezyslasher/Kodi-Addons/issues

## Support

If you find these addons useful, consider giving the repository a star! For support:

1. Check the individual addon documentation
2. Search existing issues for solutions
3. Create a new issue with detailed information about your problem

---

**Note**: These addons are provided as-is with no warranty. Use at your own risk and ensure you have proper backups of your Kodi setup.
