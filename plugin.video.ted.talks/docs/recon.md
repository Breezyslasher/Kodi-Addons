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
