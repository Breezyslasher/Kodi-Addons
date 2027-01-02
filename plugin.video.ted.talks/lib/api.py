"""TED (ted.com) through the GraphQL API its own website uses, plus the two
lists the website renders server-side. See docs/recon.md.

* graphql.ted.com (no account; introspection is off, so the fields below are
  the ones confirmed to exist):
  - videos(first, after, language)      newest talks, cursor paging
  - topic(slug) { videos(first, after) } a topic's talks
  - playlists(first, after); playlist(slug) { videos { nodes } }
  - topic(slug) { playlists }, series(slug) { playlists }, speaker(id) { videos }
  - translation(videoId, language)      a talk's transcript
  - search(q, page, perPage)            SearchTalk results, page paging
  - video(slug) { playerData }          JSON: an HLS master (every subtitle
                                        language as a track) and MP4s
* www.ted.com/topics and /speakers?page=N: the A-Z topic list and the speaker
  directory, read from the pages' __NEXT_DATA__; so are /series (which series
  there are) and /podcasts (the shows, whose episodes are in their RSS feeds).

The ted.com scraping the Kodi-repository add-on (5.0.0) did no longer works:
the talk page's talkPage.init data, /watch/topics and the old list markup are
gone, and its RSS feed is now TED's audio podcast.

No Kodi imports, so tools/ can drive it from plain Python.
"""

import html
import json
import random
import re
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

import requests

GQL = "https://graphql.ted.com/"
SITE = "https://www.ted.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
PER_PAGE = 24
VIDEO_FIELDS = ("id slug title description duration presenterDisplayName publishedAt recordedOn videoContext "
                "viewedCount featured hasDubbedStreams type { name } "
                "primaryImageSet { url aspectRatioName } topics { nodes { name slug } } "
                "speakers { nodes { id slug firstname middlename lastname photoUrl whoTheyAre } }")


PLAYLIST_FIELDS = ("id slug title description author seasonNumber videos { totalCount } "
                   "primaryImageSet { url aspectRatioName }")
EPISODES = 50                                  # of a podcast on a page
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


class ApiError(Exception):
    pass


def clean(data):
    """A JSON answer without lone halves of emoji, which crash Kodi 21 in a
    list item."""
    if isinstance(data, str):
        return data.encode("utf-8", "replace").decode("utf-8")
    if isinstance(data, list):
        return [clean(x) for x in data]
    return {k: clean(v) for k, v in data.items()} if isinstance(data, dict) else data


def plain(text):
    """The text of a podcast's HTML description, without the feed's own ad notice."""
    text = re.split(r"<hr\b|Hosted on Acast", text or "")[0]
    text = re.sub(r"<(?:br|/p|/li|/h\d)\b[^>]*>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def seconds(text):
    """An episode's length: '1234', '20:34' or '1:02:03'."""
    total = 0
    for part in (text or "").strip().split(":"):
        if not part.isdigit():
            return 0
        total = total * 60 + int(part)
    return total


def image(talk, ratio="16x9"):
    """A talk's image in the wanted aspect ratio (16x9 thumbnails, 4x3 posters)."""
    images = talk.get("primaryImageSet") or []
    for img in images:
        if img.get("aspectRatioName") == ratio and img.get("url"):
            return img["url"]
    return images[0].get("url", "") if images else (talk.get("thumb") or "")


def speaker_names(talk):
    """['Ken Robinson', ...] from a talk's speakers, or its presenter name."""
    names = []
    for s in ((talk.get("speakers") or {}).get("nodes") or []) if isinstance(talk.get("speakers"), dict) else []:
        name = " ".join(p for p in (s.get("firstname"), s.get("middlename"), s.get("lastname")) if p)
        if name:
            names.append(name)
    if not names and isinstance(talk.get("speakers"), list):
        names = [str(s) for s in talk["speakers"] if s]
    if not names and talk.get("presenterDisplayName"):
        names = [talk["presenterDisplayName"]]
    return names


def speaker_people(talk):
    """[(name, photo url, who they are)] of a talk's speakers."""
    out = []
    conn = talk.get("speakers")
    for s in (conn.get("nodes") or []) if isinstance(conn, dict) else []:
        name = " ".join(p for p in (s.get("firstname"), s.get("middlename"), s.get("lastname")) if p)
        if name:
            out.append((name, s.get("photoUrl") or "", re.sub(r"<[^>]+>", "", s.get("whoTheyAre") or "").strip()))
    return out


def kind(talk):
    """'TED Stage Talk', 'TED-Ed', 'Podcast (audio only)' ..."""
    return ((talk.get("type") or {}).get("name") or "").strip()


def dubbed_streams(player):
    """{language code: HLS master} of a talk's dubbed versions (AI-dubbed
    'Multilingual TED Talks')."""
    streams = player.get("dubbedVideoStreams") or {}
    return {k: v for k, v in streams.items() if isinstance(v, str) and v.startswith("http")} \
        if isinstance(streams, dict) else {}


def pick_streams(player):
    """(hls master, best MP4) from a talk's playerData."""
    res = player.get("resources") or {}
    hls = (res.get("hls") or {}).get("stream") or ""
    mp4s = sorted(res.get("h264") or [], key=lambda f: f.get("bitrate") or 0)
    return hls, (mp4s[-1].get("file") if mp4s else "")


class Ted(object):

    def __init__(self, session=None, log=None, language="en"):
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": UA, "Origin": SITE, "Referer": SITE + "/"})
        self.log = log or (lambda msg: None)
        self.language = language or "en"
        self.partial = False                   # the last answer came with errors

    # -- plumbing -------------------------------------------------------------

    def _gql(self, query, variables=None, url=GQL):
        r = self.s.post(url, json={"query": query, "variables": variables or {}}, timeout=25)
        try:
            body = clean(r.json())
        except ValueError:
            raise ApiError("GraphQL %s: not JSON" % r.status_code)
        if body.get("errors") and not body.get("data"):
            raise ApiError("GraphQL: %s" % "; ".join(str(e.get("message") if isinstance(e, dict) else e)
                                                     for e in body["errors"])[:300])
        self.partial = bool(body.get("errors"))
        if self.partial:
            self.log("GraphQL partial answer: %s" % str(body["errors"])[:300])
        return body.get("data") or {}

    def _page_data(self, path):
        """A ted.com page's server-rendered props (its __NEXT_DATA__)."""
        r = self.s.get(SITE + path, timeout=25)
        if not r.ok:
            raise ApiError("%s: %s" % (path, r.status_code))
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
        if not m:
            raise ApiError("%s: no page data" % path)
        return ((clean(json.loads(m.group(1))).get("props") or {}).get("pageProps") or {})

    @staticmethod
    def _args(**kw):
        """GraphQL arguments written inline (introspection is off, so the
        argument types -- String, ID, enum -- are not known for sure; a
        literal fits whichever it is). Strings are JSON-escaped."""
        out = []
        for k, v in kw.items():
            if v is None:
                continue
            out.append("%s: %s" % (k, json.dumps(v) if isinstance(v, str) else int(v)))
        return ", ".join(out)

    @staticmethod
    def _edges(conn):
        conn = conn or {}
        items = [e.get("node") for e in conn.get("edges") or [] if e.get("node")] or list(conn.get("nodes") or [])
        info = conn.get("pageInfo") or {}
        return items, (info.get("endCursor") if info.get("hasNextPage") else None)

    # -- lists ----------------------------------------------------------------

    def newest(self, after=None):
        """(talks, cursor of the next page or None), newest first."""
        data = self._gql("{ videos(%s) { edges { node { %s } } pageInfo { hasNextPage endCursor } } }"
                         % (self._args(first=PER_PAGE, after=after, language=self.language), VIDEO_FIELDS))
        return self._edges(data.get("videos"))

    def everything(self, after=None):
        """(talks, cursor) of all TED has, newest first: also the TEDx talks,
        most of which are on YouTube only (on_youtube)."""
        data = self._gql("{ videos(%s, channel: ALL, isPublished: true) { edges { node { %s videoPlayerData { external { service } } } }"
                         " pageInfo { hasNextPage endCursor } } }" % (self._args(first=PER_PAGE, after=after), VIDEO_FIELDS))
        talks, cursor = self._edges(data.get("videos"))
        for t in talks:
            service = ((t.pop("videoPlayerData", None) or {}).get("external") or {}).get("service")
            t["on_youtube"] = (service or "").lower() == "youtube"
        return talks, cursor

    def topics(self):
        """[(name, slug)] of every topic, A-Z (ted.com/topics)."""
        out = []
        for group in self._page_data("/topics").get("list") or []:
            for t in group.get("items") or []:
                if t.get("slug"):
                    out.append((t.get("name") or t["slug"], t["slug"]))
        return out

    def topic_talks(self, slug, after=None):
        data = self._gql("{ topic(%s) { name videos(%s) { edges { node { %s } } pageInfo { hasNextPage endCursor } } } }"
                         % (self._args(slug=slug), self._args(first=PER_PAGE, after=after), VIDEO_FIELDS))
        return self._edges((data.get("topic") or {}).get("videos"))

    def playlists(self, after=None):
        data = self._gql("{ playlists(%s) { edges { node { %s } } pageInfo { hasNextPage endCursor } } }"
                         % (self._args(first=PER_PAGE, after=after), PLAYLIST_FIELDS))
        return self._edges(data.get("playlists"))

    def topic_playlists(self, slug, after=None, first=PER_PAGE):
        """(playlists, cursor of the next page or None, how many) on a topic."""
        data = self._gql("{ topic(%s) { playlists(%s) { totalCount edges { node { %s } } pageInfo { hasNextPage endCursor } } } }"
                         % (self._args(slug=slug), self._args(first=first, after=after), PLAYLIST_FIELDS))
        found = (data.get("topic") or {}).get("playlists") or {}
        return self._edges(found) + (found.get("totalCount") or 0,)

    def series(self):
        """[(name, seasons)] of TED's original series; a season is a playlist.
        ted.com/series only links to them."""
        slugs = list(dict.fromkeys(re.findall(r'/series/([a-z0-9_-]+)', json.dumps(self._page_data("/series")))))
        if not slugs:
            raise ApiError("/series: no series")
        parts = " ".join("s%d: series(%s) { name playlists { nodes { %s } } }" % (i, self._args(slug=s), PLAYLIST_FIELDS)
                         for i, s in enumerate(slugs))
        data = self._gql("{ %s }" % parts)
        out = []
        for i, _slug in enumerate(slugs):
            found = data.get("s%d" % i) or {}
            seasons = [p for p in (found.get("playlists") or {}).get("nodes") or []
                       if (p.get("videos") or {}).get("totalCount")]
            if seasons and found.get("name") not in [name for name, _s in out]:
                seasons.sort(key=lambda p: int(p["seasonNumber"]) if str(p.get("seasonNumber") or "").isdigit() else 0)
                out.append((found["name"], seasons))
        return out

    def podcasts(self):
        """TED's podcasts that have a feed: [{slug, title, description, image,
        ended}], the running ones first."""
        return sorted(({"slug": s["uid"], "title": s.get("title") or s["uid"], "description": s.get("description") or "",
                        "image": s.get("artwork") or "", "ended": not s.get("active"), "feed": s["rssUrl"]}
                       for s in self._page_data("/podcasts").get("shows") or []
                       if s.get("uid") and str(s.get("rssUrl") or "").startswith("https://") and not s.get("hidden")),
                      key=lambda s: s["ended"])

    def episodes(self, slug, page=1):
        """(show, episodes, more) of a podcast, newest first. The feeds are
        long (TED Talks Daily has thousands of episodes), so no more of one is
        read than this page needs."""
        show = next((s for s in self.podcasts() if s["slug"] == slug), None)
        if not show:
            raise ApiError("no podcast %s" % slug)
        out, n, first = [], 0, (page - 1) * EPISODES
        with self.s.get(show["feed"], stream=True, timeout=25) as r:
            r.raise_for_status()
            r.raw.decode_content = True
            try:
                for _event, item in ElementTree.iterparse(r.raw):
                    if item.tag != "item":
                        continue
                    sound = item.find("enclosure")
                    address = sound.get("url") if sound is not None else ""
                    if (address or "").startswith("https://"):
                        n += 1
                        if n > first + EPISODES:
                            return show, out, True
                        if n > first:
                            out.append(self._episode(item, address, show))
                    item.clear()
            except ElementTree.ParseError as exc:
                raise ApiError("podcast feed: %s" % exc)
        return show, out, False

    @staticmethod
    def _episode(item, address, show):
        def text(tag):
            return (item.findtext(tag) or "").strip()
        picture = item.find(ITUNES + "image")
        try:
            date = parsedate_to_datetime(text("pubDate")).strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            date = ""
        return {"title": text("title"), "url": address, "date": date, "duration": seconds(text(ITUNES + "duration")),
                "description": plain(text("description")),
                "image": (picture.get("href") if picture is not None else "") or show["image"]}

    def playlist_talks(self, slug):
        data = self._gql("{ playlist(%s) { title description videos { nodes { %s } } } }"
                         % (self._args(slug=slug), VIDEO_FIELDS))
        return list(((data.get("playlist") or {}).get("videos") or {}).get("nodes") or [])

    def ribbons(self):
        """[(name, talks)] of ted.com's home-page rows ("Editor's Picks",
        "Multilingual TED Talks ..."): curated, only on the page."""
        out = []
        for rb in self._page_data("/").get("programmerRibbons") or []:
            if rb.get("live") is False:
                continue
            talks = [n.get("video") for n in ((rb.get("slots") or {}).get("nodes") or []) if (n.get("video") or {}).get("slug")]
            if rb.get("name") and talks:
                out.append((rb["name"].strip(), talks))
        return out

    def ribbon_talks(self, index, name):
        """One home-page row's talks, completed (see complete())."""
        rows = self.ribbons()
        talks = next((t for n, t in rows if n == name), None) or (rows[index][1] if index < len(rows) else [])
        return self.complete(list(talks))

    def related(self, slug):
        """Talks like this one (the talk page's 'Watch next')."""
        data = self._gql("{ video(%s) { relatedVideos { %s } } }" % (self._args(slug=slug), VIDEO_FIELDS))
        return list((data.get("video") or {}).get("relatedVideos") or [])

    def speakers(self, page=1):
        """([{slug, fullName, avatar, description}], more) from the speaker
        directory (30 a page)."""
        d = self._page_data("/speakers?page=%d" % page).get("directory") or {}
        info = d.get("pageInfo") or {}
        return list(d.get("speakers") or []), bool(info.get("hasNextPage"))

    def search(self, query, page=1):
        """(talks, more). Search results carry no image or duration, so a
        page's talks are completed in one batched video() query."""
        data = self._gql("{ search(%s) { results { ... on SearchTalk { slug title description speakers publishedAt } }"
                         " pageInfo { page pageCount } } }" % self._args(q=query, page=page, perPage=PER_PAGE))
        res = data.get("search") or {}
        talks = [t for t in res.get("results") or [] if t.get("slug")]
        info = res.get("pageInfo") or {}
        return self.complete(talks), (info.get("page") or page) < (info.get("pageCount") or 0)

    @staticmethod
    def _filters(topic=None, subtitles=None, shortest=None, longest=None):
        """ted.com/talks' filters; lengths in seconds."""
        out = ["topicGroups: [[%s]]" % json.dumps(topic)] if topic else []
        if subtitles:
            out.append("subtitleLanguage: %s" % json.dumps(subtitles))
        if shortest:
            out.append("minDuration: %d" % int(shortest))
        if longest:
            out.append("maxDurationExclusive: %d" % int(longest))
        return "{%s}" % ", ".join(out)

    def filter_choices(self, **filters):
        """(how many talks, [(topic, its value, talks)], [(language, its value,
        talks)]) there are with these filters."""
        data = self._gql('{ search(q: "", category: VIDEOS, talkSort: NEWEST, talkFilters: %s, perPage: 1) { pageInfo { totalCount }'
                         " talkFacets { topics { value label count } subtitleLanguages { value label count } } } }" % self._filters(**filters))
        res = data.get("search") or {}
        facets = res.get("talkFacets") or {}
        lists = [[(f.get("label") or f["value"], f["value"], f.get("count") or 0) for f in facets.get(k) or [] if f.get("value")]
                 for k in ("topics", "subtitleLanguages")]
        return (res.get("pageInfo") or {}).get("totalCount") or 0, lists[0], lists[1]

    def filtered(self, sort="NEWEST", page=1, **filters):
        """(talks, more) with these filters."""
        talks, pages = self._index("POPULAR" if sort == "POPULAR" else "NEWEST", page, **filters)
        return self.complete(talks), page < pages

    def _index(self, sort, page, **filters):
        """(talks, pages) of ted.com/talks, sorted as its menu does."""
        data = self._gql('{ search(q: "", category: VIDEOS, talkSort: %s, talkFilters: %s, page: %d, perPage: %d) {'
                         " results { ... on SearchTalk { slug title description speakers publishedAt } }"
                         " pageInfo { pageCount } } }" % (sort, self._filters(**filters), page, PER_PAGE))
        res = data.get("search") or {}
        return ([t for t in res.get("results") or [] if t.get("slug")],
                int((res.get("pageInfo") or {}).get("pageCount") or 0))

    def search_counts(self, query):
        """{"PLAYLISTS": 127, "PEOPLE": 217 ...} found for these words."""
        found = self._gql("{ search(%s) { categories { category count } } }" % self._args(q=query, perPage=1)).get("search") or {}
        return {c.get("category"): c.get("count") or 0 for c in found.get("categories") or []}

    def search_playlists(self, query, page=1):
        """(playlists, more) for these words."""
        data = self._gql("{ search(%s, category: PLAYLISTS) { results { ... on SearchPlaylist { id slug title description talkCount"
                         " thumbnailUrl } } pageInfo { pageCount } } }" % self._args(q=query, page=page, perPage=PER_PAGE))
        res = data.get("search") or {}
        out = [{"id": p.get("id"), "slug": p["slug"], "title": p.get("title"), "description": p.get("description"),
                "videos": {"totalCount": p.get("talkCount")}, "thumb": p.get("thumbnailUrl") or ""}
               for p in res.get("results") or [] if p.get("slug")]
        return out, page < ((res.get("pageInfo") or {}).get("pageCount") or 0)

    def search_speakers(self, query, page=1):
        """(speakers as speakers() has them, more) for these words."""
        data = self._gql("{ search(%s, category: PEOPLE) { results { ... on SearchPerson { id kind name role avatarUrl } }"
                         " pageInfo { pageCount } } }" % self._args(q=query, page=page, perPage=PER_PAGE))
        res = data.get("search") or {}
        out = [{"id": p.get("id"), "fullName": p["name"], "avatar": p.get("avatarUrl"), "description": p.get("role")}
               for p in res.get("results") or [] if p.get("name") and p.get("kind") == "SPEAKER"]
        return out, page < ((res.get("pageInfo") or {}).get("pageCount") or 0)

    def popular(self, page=1):
        """(talks, more), the most viewed first."""
        talks, pages = self._index("POPULAR", page)
        return self.complete(talks), page < pages

    def surprise(self):
        """Talks from anywhere in TED's archive, other ones each time."""
        talks, pages = self._index("NEWEST", 1)
        if pages > 1:
            talks = self._index("NEWEST", random.randint(1, pages))[0] or talks
        random.shuffle(talks)
        return self.complete(talks)

    def complete(self, talks):
        """Every field a talk node has (VIDEO_FIELDS), in one query, for
        talks from lists that carry fewer: search results (no images,
        speakers as names) and the home-page rows (no speaker photos or
        bios, no recording date, no audio)."""
        slugs = [t["slug"] for t in talks]
        if not slugs:
            return talks
        parts = " ".join('v%d: video(%s) { %s }' % (i, self._args(slug=s), VIDEO_FIELDS) for i, s in enumerate(slugs))
        try:
            data = self._gql("{ %s }" % parts)
        except (ApiError, requests.RequestException) as exc:
            self.log("search details: %r" % (exc,))
            return talks
        for i, t in enumerate(talks):
            full = data.get("v%d" % i) or {}
            t.update({k: v for k, v in full.items() if v not in (None, "", [], {})})
        return talks

    def speaker_talks(self, name, number=None, pages=3):
        """A speaker's talks, newest first. Without their number (a favourite
        made with an older version): a search for the name, keeping talks they
        give."""
        if number and str(number).isdigit():
            data = self._gql("{ speaker(%s) { videos { %s } } }" % (self._args(id=str(number)), VIDEO_FIELDS))
            talks = [t for t in (data.get("speaker") or {}).get("videos") or [] if t and t.get("slug")]
            if talks:
                return sorted(talks, key=lambda t: t.get("publishedAt") or "", reverse=True)
        out, want = [], name.strip().lower()
        for page in range(1, pages + 1):
            talks, more = self.search(name, page)
            out += [t for t in talks if any(want == s.strip().lower() for s in speaker_names(t))]
            if not more:
                break
        return out

    def transcript(self, slug, language="en"):
        """(title, [(headline, text, number)] key takeaways, [(milliseconds,
        paragraph)], [(title, text)] TED's notes and reading list) of a talk; the transcript in this language, else in the talk's own or
        English. TED's takeaways are in English."""
        data = self._gql("{ video(%s) { id title takeaways(active: true) { nodes { id text } } playerData"
                         " talkExtras { footnotes { annotation timecode text title author source } recommendations { recLists { title"
                         " recItems { headline note blurb linkUrl } } } } } }" % self._args(slug=slug))
        video = data.get("video") or {}
        if not video.get("id"):
            raise ApiError("no talk %s" % slug)
        takeaways = []
        for node in (video.get("takeaways") or {}).get("nodes") or []:
            try:
                point = json.loads(node.get("text") or "")
                takeaways.append((clean(point["headline"]), clean(point.get("body") or ""), node.get("id")))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        extras = self._extras(video.get("talkExtras") or {})
        try:
            native = json.loads(video.get("playerData") or "{}").get("nativeLanguage") or "en"
        except ValueError:
            native = "en"
        for code in dict.fromkeys((language, native, "en")):
            found = self._gql("{ translation(%s) { paragraphs { cues { text time } } } }"
                              % self._args(videoId=str(video["id"]), language=code)).get("translation") or {}
            lines = [(int(p["cues"][0].get("time") or 0), " ".join((c.get("text") or "").replace("\n", " ") for c in p["cues"]))
                     for p in found.get("paragraphs") or [] if p.get("cues")]
            if lines:
                return video.get("title") or "", takeaways, lines, extras
        return video.get("title") or "", takeaways, [], extras

    @staticmethod
    def _extras(extras):
        """[(title, text)]: the notes ("" as title) and the reading lists."""
        def words(*parts):
            # [words](address), which the notes are full of, without the address
            text = " ".join(str(p).strip() for p in parts if p)
            return re.sub(r"\s+", " ", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)).strip("> ")
        notes = [words(n.get("timecode"), n.get("author"), n.get("title"), n.get("source"), n.get("text"), n.get("annotation"))
                 for n in extras.get("footnotes") or []]
        out = [("", "\n\n".join(n for n in notes if n))] if any(notes) else []
        for block in extras.get("recommendations") or []:
            for found in block.get("recLists") or []:
                items = ["%s\n%s" % (words(i.get("headline")), words(i.get("note"), i.get("blurb"), i.get("linkUrl")))
                         for i in found.get("recItems") or []]
                if items:
                    out.append((found.get("title") or "", "\n\n".join(i.strip() for i in items)))
        return out

    # -- playback -------------------------------------------------------------

    def player(self, slug):
        """A talk's playerData (title, duration, thumb, resources ...)."""
        data = self._gql("{ video(%s) { id title description playerData } }" % self._args(slug=slug))
        video = data.get("video") or {}
        if not video.get("playerData"):
            raise ApiError("no player data for %s" % slug)
        player = json.loads(video["playerData"])
        player.setdefault("description", video.get("description") or "")
        player["talk"] = video.get("id")
        return player
