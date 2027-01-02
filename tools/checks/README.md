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
| `test_player_vm.py` | running the n transform of a string-table player under js2py, and the three js2py corrections it needs | player 05692067 moved every string into a table and made n a branch of a dispatcher, so there was no `set("n", ...)` left to extract and every play failed to sign its url. The check builds a small player with the same shape -- a decoy branch, helpers referenced as values, a `typeof` sentinel, a switch with `continue`, a date with an offset, a one-argument splice -- and compares against an answer worked out in Python. Taking out any one js2py correction fails it. Also a helper reached only inside a `try...finally` whose finally throws over the ReferenceError that would have named it -- player 4478f82b's interpreter -- which the solver has to find by loading what the loaded code mentions |
| `test_bridge_stall.py` | a segment request stuck behind the session's lock | a live channel froze ten seconds in on 2026.12.7.79: `mp4.aux_report`, a log-only diagnostic, searched the whole fragment for `trun`, so bytes in the media spelling it became a box with a random sample count and the report looped inside the session's lock. Both tracks timed out at 20 s, and the retry found the segment in the cache. Also covers a request that queued behind an exchange which brought its segment, and used to start one more instead of looking |
| `test_autoplay.py` | playing the next episode | YouTube TV's own up-next pick was another show's episode half the time, so the order comes from a season list's episode numbers: each episode's link carries the ones after it, the service follows Kodi's "ended" (not Stop) after a countdown, and hands the next episode to Up Next instead when it is installed, as plugin.video.starz does. With script.module.skipbuttons installed, its Next episode button is armed 15 s before the end and its countdown plays the next; with Up Next given the episode, the button is left to it. Ordering by listing order fails two checks; counting down alongside Up Next fails one |
| `test_switch_delay.py` | how long a segment ask is held at the live edge | an audio switch on a box took nine seconds: ISA stops a download only between attempts, and every switch waited for two asks the bridge was holding for segments YouTube had not made yet -- one to stop the old audio, one to stop the video for the seek. The first asks for a segment are now answered "not yet" after a short hold while the pump carries on in the background, and after four (half a second each, from .94) the next ask waits it out, so ISA's six-attempt limit is never spent on this. Holding the whole time fails three checks; never waiting it out fails one |
| `test_subtitles.py` | caption tracks to WebVTT files | one file per language, the first track YouTube lists for it, asked as `fmt=vtt` with the url's own query kept; a track that fails or a body that is not WebVTT is skipped and the rest still attach; nothing when the setting is off or the title has none. Shaped after the signed-in survey of 2026-12-07 |
| `test_menus.py` | what YouTube TV's own app does that the add-on now does too | read off YouTube TV's living-room app (www.youtube.com/tv/upg): clear watch and search history post exactly what its Privacy settings post, and nothing when the confirmation is declined; Follow sends a show page's own start or stop command to bell_follow, and nothing when the page has no Follow button; a multiview tile is told by its play link's composite config, and picking one of its channels plays that channel's own id, while a title that is not a multiview says so |
| `test_memory.py` | a live playback keeps only the last segments it fetched | the bridge kept every segment, over 3 GB an hour of 1080p live: the last KEEP_BEHIND of every track are kept, what is let go is no longer claimed as held, a rewind past them fetches the segment again from its own start time, and an on-demand title keeps everything |
| `test_selftest.py` | Settings > Test connection | each read reports counts and never a title; a refused sign-in fails and stops the rest; the muted test play reports licence refused, no licence, a stuck picture, a refused or missing heartbeat, and a busy Kodi, restoring the mute and stopping every time; a test play sends no position reports and fetches no subtitles, queue or resume point; every function the test calls exists |
| `test_guide.py` | a channel whose programme on now cannot be played | the airing on the air is kept without an id (a purchase prompt in its place) and is what is on now, never a future one; the channel route says it is not in the plan; its schedule draws no play link; Test connection names the purchase prompts |
| `test_sd_retry.py` | a bought film licensed for SD only | its first play asked above SD is marked at the licence and played again at 480p by the service, once; not for live, HD grants, a known licence or an SD quality setting |
| `test_follow.py` | the heartbeat follows only this add-on's plays | `is_ours`: the bridge's address on the proxy port or a plugin url, never another add-on's stream |
| `test_review.py` | what a review of the service found | a seek while paused; a live channel after a film; the same title picked again; the proxy's requested port; browse_section's fall-through; a revoked sign-in |
| `test_browse.py` | a page whose rows share one title | the NameError pyflakes found: such a page lists again |
| `test_multiview.py` | one switchable audio track per channel in a multiview | a mosaic's eight audio tracks share itags 149 and 148 and differ only in xtags, so the bridge gives each a virtual itag. A fake SABR endpoint answers with whichever audio it is offered; the check covers the tracks and names out of compositeVideoConfig, audio filed under the track the request offered, the switch, buffered claims and position counting only the playing track, priming, and a manifest with one labelled audio set per channel -- and an ordinary title described exactly as before. Also live second-audio and film-dub tracks, the setting that turns them off, and the switch that stalled on a box: ISA asking for the new track at a segment older than the session's position, which has to be asked for from inside the segment before it, because the server sends the segment after the one a player time falls in -- the fake endpoint does the same (taking the seek out fails three checks, seeking to the segment's own start fails two). The fake skips what a request claims to hold and, for a mosaic, never sends audio more than two segments behind the newest video it has sent, whatever a request carries. So below that floor a mosaic switch is served at once from what ISA was last given, without an exchange; a single channel's second audio is still asked for, as E!'s came from four behind its video; and an ask for the old track that outlives the switch gives up rather than select it again. Taking out the predicted floor, assuming it outside a mosaic, letting the orphan carry on, the stand-in, or claiming a track first-to-last each fails a check. A switch's stand-in is also served while another thread's exchange waits at the live edge -- on a box each switch waited for one, because choosing the track took the exchange lock; putting it back fails that check. And with the fake given a live edge (one segment made per step), a playing mosaic keeps every other channel's audio up with the video, so a switch three segments behind it gets the picked channel's own audio, not the stand-in -- turning that off fails two checks. A request waiting at the live edge no longer holds up a switch's ask (holding the lock through the request again fails that check), while a second plain ask for the same next segment still waits for the one out instead of sending its own (dropping that wait fails one) |
| `test_login.py` | Login with a code from Google | run against a fake Google and YouTube TV: what the dialog shows, asking at Google's pace, Back, a code that runs out and its replacement, a refusal, a dropped connection, a token YouTube TV turns away (which no longer costs the login that was there), nothing secret in the log; and that Login and Logout are not folders in the menu |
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
Also that a client the service keeps for hours sends the token stored now,
not the one it was built with (an hour into playback every heartbeat was
refused); reading it once again fails that check.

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
