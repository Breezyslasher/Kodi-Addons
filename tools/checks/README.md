# Offline checks for plugin.video.youtubetv

Kodi is not importable outside Kodi, so these run the addon against the small
`stubs/` package instead. They exist because of three bugs that reached a real
box, each of which the previous check would have missed:

| check | what it catches | the bug it was written for |
| --- | --- | --- |
| `import_all.py` | a module that no longer imports | -- |
| `check_attrs.py` | `module.attr` where `attr` was deleted | callers of removed functions after the cookie path was cut |
| `test_proxy.py` | the licence proxy's HTTP routes | `do_POST` deleted with the `/manifest` handler beside it: ISA reported `License server returned failure (HTTP error 501)`, the CDM session never opened, and the video stream was dropped with `Codec id 27 require extradata` -- three messages, none naming the missing handler, and neither check above sees it because nothing *references* `do_POST` |
| `test_bootstrap.py` | the player-js lookup across candidate pages | signing out took the ytcfg with it, so `n` could not be solved and every media url was a 403 |
| `test_subsamples.py` | re-signalling whole-sample audio encryption as one subsample | ISA 21.5.22 mishandles `saiz default=8`; on-demand died at 9.5 s |
| `test_pages.py` | the Home and Library readers | four traps at once: the Library's filter/sort grid is a flattened cross product, so pairing selector *i* with content *i* names the wrong row; a scheduled recording that is on the air carries its videoId only inside a popup dialog and was dropped; two airings of one show deduplicated to one because they share a destination; and Home's first `nextContinuationData` belongs to its first shelf, not to the page. Also covers `any_rows`, the reader that needs no container name, which must return the innermost titled renderers and not the page that holds them. Also covers `any_rows`, the reader that needs no container name; the Browse tab, whose five category chips share one browseId and are told apart only by `params`; `action_text`, which reads what a DVR call was answered with out of its `actions` block without letting a button's own label win; and `browse_tabs`, where a network's tabs title themselves with a plain string, the selected tab's own shelf continuation must not be mistaken for the tab's token, and a tab arriving with no `content` at all must still be read by the token or browse endpoint it does carry |
| `test_player_vm.py` | running the n transform of a string-table player under js2py, and the three js2py corrections it needs | player 05692067 moved every string into a table and made n a branch of a dispatcher, so there was no `set("n", ...)` left to extract and every play failed to sign its url. The check builds a small player with the same shape -- a decoy branch, helpers referenced as values, a `typeof` sentinel, a switch with `continue`, a date with an offset, a one-argument splice -- and compares against an answer worked out in Python. Taking out any one js2py correction fails it |
| `test_bridge_stall.py` | a segment request stuck behind the session's lock | a live channel froze ten seconds in on 2026.12.7.79: `mp4.aux_report`, a log-only diagnostic, searched the whole fragment for `trun`, so bytes in the media spelling it became a box with a random sample count and the report looped inside the session's lock. Both tracks timed out at 20 s, and the retry found the segment in the cache. Also covers a request that queued behind an exchange which brought its segment, and used to start one more instead of looking |
| `test_subtitles.py` | caption tracks to WebVTT files | one file per language, the first track YouTube lists for it, asked as `fmt=vtt` with the url's own query kept; a track that fails or a body that is not WebVTT is skipped and the rest still attach; nothing when the setting is off or the title has none. Shaped after the signed-in survey of 2026-12-07 |
| `test_multiview.py` | one switchable audio track per channel in a multiview | a mosaic's eight audio tracks share itags 149 and 148 and differ only in xtags, so the bridge gives each a virtual itag. A fake SABR endpoint answers with whichever audio it is offered; the check covers the tracks and names out of compositeVideoConfig, audio filed under the track the request offered, the switch, buffered claims and position counting only the playing track, priming, and a manifest with one labelled audio set per channel -- and an ordinary title described exactly as before. Also live second-audio and film-dub tracks, the setting that turns them off, and the switch that stalled on a box: ISA asking for the new track at a segment older than the session's position, which has to be asked for from inside the segment before it, because the server sends the segment after the one a player time falls in -- the fake endpoint does the same (taking the seek out fails three checks, seeking to the segment's own start fails two). The fake skips what a request claims to hold, never sends audio more than two segments behind the newest video it has sent, and keeps that floor either in the cookie the client echoes or out of any request's reach. With the cookie, a switch's segment has to be asked for once without it (and the answer's cookie not kept); without, the stand-in has to cover it, using what ISA was last given for that sequence. Taking out the cookieless ask, keeping its cookie, the stand-in, or its memory of what was heard each fails a check, and so does claiming a track first-to-last instead of run by run |
| `test_routes.py` | a url the addon draws with no route to answer it | 2026.8.31.32 shipped a context menu entry pointing at `action=browse_suggested` whose route never reached the file: an edit failed and only the label was reapplied, so the entry fell through `main()` to `route_root` and silently opened the front page. Nothing else sees it -- the file imports, no attribute is missing, and the readers are all correct; what is wrong is a string on one side and no match on the other |

`test_pages.py` also checks what a listed item *becomes* -- whether a film
is playable and what its context menu offers -- because the readers being
right is not the same as the right screen getting them: search results were
typed where the rows were listed, which is folder names and a log line, and
not where the items are, so a film from search stayed a folder.

Run them all:

    for f in tools/checks/*.py; do python3 "$f" || echo "FAILED: $f"; done

They need no network and no credentials.

`test_credentials.py` covers where the Google API project comes from: this
addon's settings, then plugin.video.youtube's if that addon is installed, then
one baked into the build -- and that half a pair is skipped rather than sent.

Each check in `test_pages.py` was verified by breaking the fix it covers and
watching it fail: removing the popup lookup fails three, the start-time
dedupe key two, the page-level continuation one, the row-major cell index two.

## The online check

Everything above runs offline. `plugin.video.youtubetv/tools/smoke_test.py`
is the one that talks to Google, and it runs on GitHub as the "YouTube TV"
line in `.github/endpoint-check/addons.json`: daily on `main` (a failure
opens or updates one issue labelled `youtubetv-endpoint`), and on any push
that touches the add-on.

    python3 plugin.video.youtubetv/tools/smoke_test.py

Without credentials it checks what breaks playback most often and needs no
account: that a page still names a player, and that `n` can be found and
solved in it. With the `YOUTUBETV_OAUTH` repository secret -- a JSON object
of `client_id`, `client_secret` and `refresh_token`, which the add-on shows
under Settings > Account > "Export sign-in for the GitHub check" -- it also
signs in and
reads the guide, Home, the Library and search, and asks `player` for what is
on the first channel. It fetches no media and sends no heartbeat.
