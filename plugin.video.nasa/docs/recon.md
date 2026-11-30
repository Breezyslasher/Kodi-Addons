# NASA+: how the service works

Notes from researching plus.nasa.gov for this add-on, from GitHub's runners
(the dev container cannot reach it). Nothing here needs an account or key.

## The old add-on

3.0.3+matrix.1 (Tristan Fischer, enen92) had no NASA code of its own: it
listed five fixed YouTube video ids as "live streams" and five NASA YouTube
channels, all played through the YouTube (or Tubed) add-on, and needed
`script.module.xbmcswift2`. On 2026-11-29 the "ISS Live Stream" video and the
Hubble channel were gone (404); the other ids were ended broadcasts from 2022.

## NASA+

plus.nasa.gov is WordPress with a public REST API at `/wp-json`:

| | |
|---|---|
| `GET /wp/v2/video?per_page=&page=&_fields=` | on-demand videos (608 on 2026-11-29), newest first; `X-WP-TotalPages` for paging |
| `meta` of a video | `video-url` (HLS on `nasaplus.akamaized.net/output/<id>.m3u8`), `runtime` (s), `rating`, `video-quality`, `episode-num`, `youtube-url` |
| `featured_image` | the poster URL (a string) |
| `GET /wp/v2/video?series=<id>` / `?topic=` / `?genre=` / `?search=` | filtered lists |
| `GET /wp/v2/series`, `/wp/v2/topic`, `/wp/v2/genre` | taxonomies (`hide_empty=true`); `/wp/v2/taxonomies` gives each one's `rest_base` |
| `GET /nasaplus/v1/live-streams` | what is live now: the 24/7 NASA+ channel (AWS MediaTailor channel assembly, `.../channel/NASAPrime/NASAPlus.m3u8`, its title is "MediaTailor \| NASA+") and any event (`ntv1.akamaized.net/hls/live/...`) |
| `GET /wp/v2/scheduled_video` | events: `meta` `first_aired_date` / `end_aired_date` (epoch s), `video-url`, `youtube-url` |
| `/nasaplus/v1/live`, `/live-detail` | answer `false` |
| `/nasaplus/v1/video/info` | not a lookup: instructions for NASA's editors to push metadata |

Playlists (`/wp/v2/playlist`) carry no video list in the API (`meta` is
empty), so the add-on does not show them.

Streams are clear HLS (no DRM, no token), MPEG-TS with the audio muxed in:
one AAC-LC stereo track (ffprobe), live 24/7 through MediaTailor.

**Audio labels:** the master playlists label that same audio two ways --
the lower variants `CODECS="avc1...,mp4a.40.5"` (HE-AAC), the top variant and
an audio-only variant (`mp4a.40.2` with an MJPEG still) AAC-LC. InputStream
Adaptive then offers two audio tracks and picks the HE-AAC one, which plays
silent (the owner's Kodi: sound only after switching to the second track).
Handing InputStream Adaptive a corrected copy from a local file does not
work (it only downloads manifests over HTTP: "Download failed, internal
error"), so the add-on plays NASA+ with Kodi's own player by default, which
probes the real streams and plays the one AAC track. The InputStream
Adaptive setting is still there, off.

Kodi's own player, given a master playlist, opens every variant before it
starts (13-24 s for NASA+'s nine on the owner's Kodi). The add-on reads the
master and hands it one variant instead: the highest resolution up to the
Maximum quality setting.

## Guide

There is no programme guide for the 24/7 NASA+ channel (no schedule page or
endpoint; `/schedule/` redirects to `/scheduled-events/`, the event list).
The only schedule is the scheduled events, which is thin: on 2026-11-29 one
of the newest 100 had not ended. With no guide to give it, the add-on
does not offer IPTV Manager channels (an earlier build did; the guide rows
came up empty); the Live folder lists the channel, what is on now and what
is coming up.
