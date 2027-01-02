"""The signed-in side of TED: what ted.com shows under "My TED".

Sign-in is auth.ted.com's own email and password form. What stays is the
cookie TED answers with, as in a browser ("remember me"); the password is used
once and never kept. The website's API (gql.ted.com) then knows who asks:
`viewer` is the account, or null when nobody is signed in. See docs/recon.md.

No Kodi imports.
"""

import json

import requests

from lib.api import PER_PAGE, PLAYLIST_FIELDS, VIDEO_FIELDS, ApiError, Ted, clean

AUTH = "https://auth.ted.com"
ACCOUNT_GQL = "https://gql.ted.com/graphql"
COOKIE_KEYS = ("name", "value", "domain", "path", "secure", "expires")


class NotSignedIn(ApiError):
    """Nobody is signed in, or TED has ended the sign-in."""


class BadLogin(ApiError):
    """TED does not take this email and password; its text says why."""


def ours(cookie):
    domain = (cookie.domain or "").lstrip(".").lower()
    return domain == "ted.com" or domain.endswith(".ted.com")


class Account(Ted):

    def __init__(self, login=None, **kw):
        """login: what login_data() gave, saved by the caller."""
        super().__init__(**kw)
        self.signed_in = bool(login)
        for c in login or []:
            self.s.cookies.set(c["name"], c["value"], domain=c["domain"], path=c.get("path") or "/",
                               secure=bool(c.get("secure")), expires=c.get("expires"))

    def login_data(self):
        """TED's cookies, to save; None when not signed in."""
        if not self.signed_in:
            return None
        return [{k: getattr(c, k) for k in COOKIE_KEYS} for c in self.s.cookies if ours(c)]

    # -- signing in -----------------------------------------------------------

    def login(self, email, password):
        self.forget()
        r = self.s.get(AUTH + "/session/new.json", timeout=25)
        r.raise_for_status()
        r = self.s.post(AUTH + "/session.json", timeout=25, headers={"Accept": "application/json"}, data={
            "authenticity_token": r.json().get("authenticity_token") or "",
            "user[email]": email, "user[password]": password, "user[remember_me]": "1"})
        if r.status_code in (400, 401, 403, 422):
            try:
                why = clean(r.json()).get("error")
            except (ValueError, AttributeError):
                why = ""
            self.forget()
            raise BadLogin(why if isinstance(why, str) else "")
        r.raise_for_status()
        self.signed_in = True
        try:
            return self._viewer("name { full }")
        except NotSignedIn:
            self.forget()
            raise ApiError("signed in, but the API does not know it")

    def forget(self):
        self.s.cookies.clear()
        self.signed_in = False

    def logout(self):
        """End the sign-in at TED too; here it is gone whatever TED answers."""
        try:
            self.s.get(AUTH + "/session/logout", timeout=15)
        except requests.RequestException as exc:
            self.log("sign-out: %s" % type(exc).__name__)
        self.forget()

    # -- plumbing -------------------------------------------------------------

    def _account(self, query):
        return self._gql(query, url=ACCOUNT_GQL)

    def _viewer(self, fields):
        if not self.signed_in:
            raise NotSignedIn("not signed in")
        data = self._account("{ viewer { id %s } }" % fields)
        if not data.get("viewer"):
            if "viewer" in data and not self.partial:
                raise NotSignedIn("TED has ended the sign-in")
            raise ApiError("no answer about the account")  # TED has trouble: still signed in
        return data["viewer"]

    def by_id(self, numbers):
        """Talks by their number, in this order."""
        numbers = [int(n) for n in numbers if str(n).isdigit()]
        if not numbers:
            return []
        data = self._gql("{ videos(id: %s, channel: ALL, first: %d) { nodes { %s } } }"
                         % (json.dumps(numbers), len(numbers), VIDEO_FIELDS))
        found = {str(t.get("id")): t for t in (data.get("videos") or {}).get("nodes") or [] if t}
        return [found[str(n)] for n in numbers if str(n) in found]

    # -- lists ----------------------------------------------------------------

    def saved(self, after=None):
        """(talks, cursor of the next page or None) of the saved list."""
        items, cursor = self._edges(self._viewer(
            "savedTalks(%s) { nodes { itemId } pageInfo { hasNextPage endCursor } }"
            % self._args(first=PER_PAGE, after=after)).get("savedTalks"))
        return self.by_id([n.get("itemId") for n in items if n]), cursor

    def likes(self, after=None):
        """TED keeps liked talks, playlists and takeaways in one list: a page
        of it can have few talks, and is read on until there are some."""
        while True:
            items, after = self._edges(self._viewer(
                "favorites(%s) { nodes { favoriteable { id type } } pageInfo { hasNextPage endCursor } }"
                % self._args(first=PER_PAGE, after=after)).get("favorites"))
            liked = [(n or {}).get("favoriteable") or {} for n in items]
            talks = self.by_id([f.get("id") for f in liked if (f.get("type") or "").lower() in ("talk", "video")])
            if talks or not after:
                return talks, after

    def history(self, after=None, topic=None):
        """Watched talks, all of them or those on a topic."""
        field = "watchedVideosByTopic" if topic else "watchedVideos"
        talks, cursor = self._edges(self._viewer(
            "%s(%s) { edges { node { %s } } pageInfo { hasNextPage endCursor } }"
            % (field, self._args(topic=topic, first=PER_PAGE, after=after), VIDEO_FIELDS)).get(field))
        return talks, cursor

    def watched_topics(self):
        """[(name, slug, talks)] of the Learning Hub, the most watched first."""
        found = (self._viewer("watchedTopics { topics { topic { name slug } count } }").get("watchedTopics") or {}).get("topics")
        out = [(t["topic"].get("name") or t["topic"]["slug"], t["topic"]["slug"], int(t.get("count") or 0))
               for t in found or [] if (t.get("topic") or {}).get("slug")]
        return sorted(out, key=lambda t: -t[2])

    def takeaways(self, after=None):
        """([(headline, text, talk)], cursor) of the saved key takeaways."""
        items, cursor = self._edges(self._viewer(
            'favorites(filter: {type: "TalkTakeaway"}, %s) { nodes { favoriteableEntity { ... on TalkTakeaway '
            '{ text talkstarTalkId } } } pageInfo { hasNextPage endCursor } }'
            % self._args(first=PER_PAGE, after=after)).get("favorites"))
        points = []
        for n in items:
            entity = (n or {}).get("favoriteableEntity") or {}
            try:
                point = json.loads(entity.get("text") or "")
                points.append((clean(point["headline"]), clean(point.get("body") or ""), str(entity.get("talkstarTalkId"))))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        talks = {str(t["id"]): t for t in self.by_id(dict.fromkeys(p[2] for p in points))}
        return [(head, body, talks[number]) for head, body, number in points if number in talks], cursor

    def playlists_of_mine(self):
        """(own and shared playlists, TED's playlists that were saved)."""
        fields = "id title description talkCount coverTalks { primaryImageSet { url aspectRatioName } }"
        v = self._viewer("userPlaylists { %s } savedUserPlaylists { %s shareMetadata { token } } savedPlaylists { %s }"
                         % (fields, fields, PLAYLIST_FIELDS))
        return ([p for p in (v.get("userPlaylists") or []) + (v.get("savedUserPlaylists") or []) if p and p.get("id")],
                [p for p in v.get("savedPlaylists") or [] if p and p.get("slug")])

    def user_playlist(self, number, token=None):
        data = self._account("{ userPlaylist(%s) { talks { %s } } }"
                             % (self._args(id=str(number), shareToken=token), VIDEO_FIELDS))
        return [t for t in (data.get("userPlaylist") or {}).get("talks") or [] if t]

    def recommended(self):
        """TED's "Watch next" of the talks watched last (else of the saved
        ones), without those already watched."""
        watched, _more = self.history()
        start = (watched or self.saved()[0])[:4]
        if not start:
            return []
        parts = " ".join("r%d: video(%s) { relatedVideos { %s } }" % (i, self._args(slug=t["slug"]), VIDEO_FIELDS)
                         for i, t in enumerate(start))
        data = self._gql("{ %s }" % parts)
        lists = [(data.get("r%d" % i) or {}).get("relatedVideos") or [] for i in range(len(start))]
        seen, out = {t["slug"] for t in watched + start}, []
        for n in range(max(len(x) for x in lists)):       # one of each in turn
            for found in lists:
                if n < len(found) and found[n].get("slug") and found[n]["slug"] not in seen:
                    seen.add(found[n]["slug"])
                    out.append(found[n])
        return out

    # -- changes --------------------------------------------------------------

    def _change(self, text):
        """A change, and TED's word on whether it was made."""
        if not self.signed_in:
            raise NotSignedIn("not signed in")
        answer = next(iter(self._account("mutation { %s }" % text).values()), None)
        if answer is None:
            self._viewer("name { full }")                 # says so when the sign-in has ended
            raise ApiError("TED did not make the change")
        if answer.get("errors"):
            raise ApiError("TED: %s" % str(answer["errors"])[:200])

    def _entry(self, field, number):
        """The number of a talk's entry in a list, or None: what the calls
        that take it out want."""
        data = self._account("{ viewer { id } entry: %s(%s, itemType: VIDEO) { id } }" % (field, self._args(itemId=str(number))))
        if not data.get("viewer") or self.partial:
            self._viewer("name { full }")                 # says so when the sign-in has ended
            raise ApiError("no answer about the talk")
        return (data.get("entry") or {}).get("id")

    def set_saved(self, number, on):
        entry = self._entry("yourListItem", number)
        if on and not entry:
            self._change("saveVideoToYourList(%s) { errors }" % self._args(id=str(number), secondsPlayed=0))
        elif entry and not on:
            self._change("removeYourListItem(%s) { errors }" % self._args(id=str(entry)))

    def set_liked(self, number, on):
        entry = self._entry("doYouLikeItem", number)
        if on and not entry:
            self._change("likeItem(%s, itemType: VIDEO) { errors }" % self._args(id=str(number)))
        elif entry and not on:
            self._change("unlikeItem(%s) { errors }" % self._args(id=str(entry)))

    def watched(self, number):
        """Put a talk in the watch history, as the website does when one starts."""
        self._change("addWatchedTalk(talkInput: {talkId: %s, secondsPlayed: 0, autoplayed: false}) { success }"
                     % json.dumps(str(number)))
