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

Compared with the Android app 8.0.16, whose `gql.ted.com` names (`learningHub`,
`page`, `recommendations`, `newestVideos`, `paginatedVideos`, `transcript`) do not
exist on `graphql.ted.com`. Found there, by query:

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

`videos` takes `channel`, an enum of which only `ALL` is known. There is no way to
sort talks by views. Favourites, the watch-later list and personal
recommendations need a TED account (OAuth 2, for TED's own apps): not used.
