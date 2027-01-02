# TED Talks: what broke, and what ted.com serves now

Checked from GitHub's runners on 2026-12-06 (the dev container cannot reach
ted.com).

## What broke in 5.0.0

| 5.0.0 read | Now |
|---|---|
| a talk page's `<script data-spec="q">` with `talkPage.init` (the stream) | gone: no talk plays |
| `www.ted.com/watch/topics` | 404 |
| `/talks?topics[]=` and `/people/speakers` old markup (`talk-link`, `results__result`) | Next.js pages, no such markup: empty lists |
| `feeds.feedburner.com/tedtalks_video` ("new talks") | TED's audio podcast: MP3s on Acast (so is `ted.com/feeds/talks.rss`) |

`www.ted.com/api/search` answers 410 "retired".

## What the add-on reads

`graphql.ted.com` (no account). Introspection is off; these fields were
confirmed by query (validation errors name what does not exist):

| | |
|---|---|
| `videos(first, after, language)` | newest talks; `pageInfo { hasNextPage endCursor }` |
| `topic(slug) { videos(first, after) }` | a topic's talks |
| `playlists(first, after)`, `playlist(slug) { videos { nodes } }` | TED's playlists |
| `search(q, page, perPage) { results { ... on SearchTalk { slug title description speakers publishedAt } } pageInfo { page pageCount totalCount } }` | search; results carry no image or duration, so a page is completed with one aliased `video(slug)` query |
| `video(slug) { playerData }` | JSON: `resources.hls.stream` (an HLS master with every subtitle language as an `#EXT-X-MEDIA:TYPE=SUBTITLES` track), `resources.h264` (MP4s), `thumb`, `languages` |

A talk node: `id slug title description duration presenterDisplayName
publishedAt recordedOn videoContext primaryImageSet { url aspectRatioName }
topics { nodes { name slug } } speakers { nodes { slug firstname middlename
lastname } }`.

Server-rendered (`__NEXT_DATA__`):
- `www.ted.com/topics` -> `list[].items[] {name, slug}` (387 topics)
- `www.ted.com/speakers?page=N` -> `directory.speakers[] {slug, fullName,
  avatar, description}`, 30 a page, 4,172 speakers

A speaker's page carries no talk list (and `speaker(id)` takes a numeric
id); a speaker's talks are a search for their name, filtered to their talks.

## More of the API (2027-01-02)

The names the Android app 8.0.16 uses inside (`learningHub`, `page`,
`recommendations`, `newestVideos`, `transcript`) are not fields of the API, on
`graphql.ted.com` or on `gql.ted.com`. The same things under their real names are
in the website's scripts. Found by query:

| | |
|---|---|
| `speaker(id) { videos { ... } }` | a speaker's talks, a plain list; `id` is in `/speakers` and in a talk's `speakers.nodes` |
| `topic(slug) { playlists(first, after) { totalCount ... } }` | Science has 83 |
| `series(slug) { name playlists { nodes { seasonNumber ... } } }` | TED's series; a season is a playlist. Which there are: the links on `/series` |
| `translation(videoId, language) { paragraphs { cues { text time } } }` | the transcript (`time` in ms), null when there is none in that language |
| `video { takeaways { nodes { text } } }` | `text` is JSON: `headline`, `body`; in English |
| `playlists` nodes: `primaryImageSet`, `videos { totalCount }`, `seasonNumber` | |

`/podcasts` -> `shows[]` with `rssUrl` (Acast); 28 of 30 have one. The episodes'
MP3s need nothing. TED Talks Daily's feed is 8.7 MB with 2,900 episodes, so the
add-on stops reading at the page it needs.

`videos` takes `channel` (`FEATURED`, the default: 5,339; `ALL`: 105,063 by its
count, nearly all TEDx talks that are on YouTube only:
`videoPlayerData.external.service`; at most 50 a page, and nothing came past
20,000)  and `id: [..]` (answers in its own
order). `search(q: "", category: VIDEOS, talkSort: POPULAR | NEWEST | RELEVANCE,
talkFilters: {}, page, perPage)` is ted.com/talks' sorted index, 7,767 talks; a
`SearchTalk.id` is not the talk's `id` (a `SearchPlaylist`'s and `SearchPerson`'s are).
`talkFilters: {topicGroups: [["science"]], subtitleLanguage: "german", minDuration,
maxDurationExclusive}` in seconds; the values are in `talkFacets`. `category` is also
`PLAYLISTS`, `PEOPLE`, `BLOG_POSTS`, `PAGES`, `TEDX_EVENTS`.

## The account (from ted.com's scripts, 2027-01-02)

Sign-in, `auth.ted.com`: `GET /session/new.json` -> `authenticity_token`; `POST
/session.json` with it, `user[email]`, `user[password]`, `user[remember_me]` (401 +
`error` when refused). No captcha there; creating an account has one. Cookies
carry it from then on; `GET /session/logout` ends it. There is no device code. The
page also mails a sign-in link, which signs in the browser that opens it.

`gql.ted.com/graphql`, same schema, with the cookies. `viewer` is null when signed out:

| | |
|---|---|
| `viewer.savedTalks { nodes { itemId } }` | saved list ("My list") |
| `viewer.favorites(filter) { nodes { favoriteable { id type } } }` | likes; `{type: "TalkTakeaway"}` + `favoriteableEntity` = saved takeaways |
| `viewer.watchedVideos`, `watchedTopics`, `watchedVideosByTopic(topic)` | history; the Learning Hub's topics |
| `viewer { userPlaylists savedUserPlaylists savedPlaylists }`, `userPlaylist(id, shareToken) { talks }` | playlists |
| `yourListItem(itemId, itemType: VIDEO) { id }`, `doYouLikeItem(...)` | the entry, whose `id` removes it |
| `saveVideoToYourList(id, secondsPlayed)`, `removeYourListItem(id)`, `likeItem(id, itemType)`, `unlikeItem(id)` | changes |
| `createUserPlaylist(title, talkIds)`, `updateUserPlaylist(id, title)`, `deleteUserPlaylist(id)`, `removeUserPlaylistTalk(playlistId, talkId)` | own playlists |
| `updateUserPlaylistTalkMemberships(playlistIds, talkId)` | every own playlist the talk is to be in, not only the new one |
| `toggleSavedPlaylist(playlistId, shouldSaveForLater)`, `toggleFavorite(favoriteable: {id, type: "TalkTakeaway"}, shouldFavorite)`, `clearSavedTalks` | TED's playlists, takeaways, the whole saved list |
| `viewer.watchedTalks { secondsPlayed }` | not used: the website only ever sends 0 when a talk starts |
| `addWatchedTalk(talkInput: {talkId, secondsPlayed, autoplayed})` | history |

ted.com's own "recommended for you" row comes from Sailthru, a marketing service
that follows the visitor; the add-on builds its list from `relatedVideos` of the
talks watched last.
