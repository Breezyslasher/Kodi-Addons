# TED Talks for Kodi

TED talks in Kodi: the newest talks, every topic, TED's playlists and series, the
speaker directory, search, and TED's podcasts. Talks play in HD through InputStream Adaptive, with
subtitles in every language TED has for them (often 40 or more), picked in
Kodi's subtitle menu. No account needed.

**My TED** signs in with the email and password of a free TED account: saved
talks, likes, playlists, watch history, recommendations and the Learning Hub.
Playlists can be made, renamed and deleted there. Talks can be saved, liked and
put in a playlist from their context menu, and the ones played go
into the watch history (a setting). The password is not kept, only TED's own
sign-in cookie. An account made with Google, Apple or Facebook first needs a
password: "Forgot password" at auth.ted.com.

A talk's context menu has its **Transcript** (in Kodi's language when TED has it)
with TED's key takeaways, similar talks, other languages and the speaker's talks.

**This copy** (Breezyslasher/Kodi-Addons) is a rebuild of the Kodi-repository
add-on by moreginger and rwparris2 (5.0.0), under the same id so it updates
it. 5.0.0 scraped ted.com pages that no longer exist: no talk played, topics
and speakers were empty, and its "new talks" RSS feed is now TED's audio
podcast. This version reads the GraphQL API ted.com's own website uses. See
[docs/recon.md](docs/recon.md).

The endpoint checks (`.github/workflows/endpoint-checks.yml`) run
`tools/smoke_test.py` on every change and daily: it drives the add-on's own
router with Kodi stubbed through every menu, plays a talk and checks the
stream and its subtitle tracks.

## Reporting a problem

Run **Settings > Test connection** and add its report to the bug report. It
checks each step the add-on needs here and holds no private data; Kodi's log
has the details (read it before you share it). It asks first whether to
also play a talk for a few seconds, muted; nothing is saved by that play.

Not affiliated with or endorsed by TED Conferences LLC.
