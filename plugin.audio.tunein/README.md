# TuneIn Radio for Kodi

Live radio and podcasts from TuneIn's directory, for Kodi 19 and later.
Unofficial: not made or supported by TuneIn.

## What it does

- **Browse:** local radio (FM, AM, internet), music by genre, talk, sports,
  by country/place and language, and podcasts.
- **Search** for stations, shows and podcasts.
- **My Favourites:** add or remove from any station's or show's context menu.
  - **Signed in**, they are your TuneIn account's favourites, the same as in
    the TuneIn app and website.
  - **Signed out**, they are kept on this Kodi (and can be copied to your
    account when you sign in).
- **Sign in** (root menu or Settings > Account), two ways:
  - **With a code:** the add-on shows a short code; enter it at
    `tunein.com/auto` on your phone or computer.
  - **With username (or email) and password.** The password is kept in the
    add-on's settings so the add-on can sign in again by itself when TuneIn
    ends the session.
  - **Sign out** in Settings > Account.
- **Now playing:** a small service shows the song on air with cover art,
  from TuneIn's now-playing service.

TuneIn Premium stations and content are not available.

## Checks

`tools/smoke_test.py` runs the add-on's router against TuneIn's live API
(daily on GitHub, and on every change). Set `TUNEIN_USERNAME` /
`TUNEIN_PASSWORD` to also test sign-in and account favourites.
