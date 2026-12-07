#!/usr/bin/env python3
"""Two questions, asked of a signed-in TV before building on the answers.

1. **Is ``next``'s autoplay pick the next episode?** A ``next`` answer
   carries ``playerOverlayAutoplayRenderer`` -- videoTitle, byline,
   countDownSecs and a nextButton whose watchEndpoint names the video -- for
   films and episodes alike. For a few episodes of one show from the guide,
   and a few films from Home, this says whether the pick is one of the same
   show's episodes, whether the byline is the show's title, and what the
   countdown is.
2. **Where does "remove from Resume watching" live?** Every
   ``feedbackEndpoint`` on Home's pages: the path of keys down to it, the
   shelf it sits in, the menu label beside it, and the keys inside it.

**Public output.** Yes/no answers, counts, key names and the interface's
own menu labels -- never a title, an id, a token or a url.

    YOUTUBETV_OAUTH='{"client_id":...}' python3 plugin.video.youtubetv/tools/api_autoplay.py
"""

import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _text(node):
    from smoke_test import epg
    return epg.text(node) if isinstance(node, dict) else ""


def _find(node, name):
    if isinstance(node, dict):
        if name in node:
            yield node[name]
        for value in node.values():
            yield from _find(value, name)
    elif isinstance(node, list):
        for value in node:
            yield from _find(value, name)


def overlay(response):
    """(next video id, videoTitle, byline, countdown) or None."""
    for found in _find(response, "playerOverlayAutoplayRenderer"):
        if not isinstance(found, dict):
            continue
        button = ((found.get("nextButton") or {}).get("buttonRenderer") or {})
        watch = ((button.get("navigationEndpoint") or {}).get("watchEndpoint") or {})
        return (watch.get("videoId") or "", _text(found.get("videoTitle")),
                _text(found.get("byline")), found.get("countDownSecs"))
    return None


def autonav(response):
    """The autoplay set's video id, the other place it is named."""
    for found in _find(response, "autonavEndpointRenderer"):
        watch = (((found or {}).get("endpoint") or {}).get("watchEndpoint") or {})
        if watch.get("videoId"):
            return watch["videoId"]
    return ""


def yes(value):
    return "yes" if value else "no"


def episodes_section(client, epg):
    print("== autoplay after an episode")
    guide = client.epg(hours=2)
    shows = []
    for station in epg.parse_epg(guide):
        for airing in station.airings:
            if airing.show_id and airing.show_id not in shows:
                shows.append(airing.show_id)
    asked = 0
    for show_id in shows[:12]:
        try:
            page = client.browse(show_id)
        except Exception as exc:  # noqa: BLE001
            print("   a show page: %s" % type(exc).__name__)
            continue
        header = epg.title_header(page) or {}
        show_title = epg.text(header.get("title")) if header else ""
        items = [i for i in epg.parse_items(page) if i.video_id]
        for section in epg.section_continuations(page)[:2]:
            try:
                items += [i for i in epg.parse_items(client.continuation(section[1]))
                          if i.video_id]
            except Exception:  # noqa: BLE001
                pass
        ids = {i.video_id for i in items}
        titles = {i.title for i in items}
        if len(ids) < 2:
            continue
        for item in items[:2]:
            try:
                response = client.call("next", {"videoId": item.video_id})
            except Exception as exc:  # noqa: BLE001
                print("   next: %s" % type(exc).__name__)
                continue
            found = overlay(response)
            if not found:
                print("   episode: no autoplay overlay; autonav %s"
                      % yes(autonav(response)))
                continue
            nxt, video_title, byline, countdown = found
            print("   episode: overlay yes | pick is one of the show's episodes "
                  "%s | pick is this same video %s | autonav names the same "
                  "pick %s | byline is the show's title %s | videoTitle is one "
                  "of the show's episode titles %s | countdown %s s"
                  % (yes(nxt in ids), yes(nxt == item.video_id),
                     yes(autonav(response) == nxt),
                     yes(show_title and byline == show_title),
                     yes(video_title in titles), countdown))
            asked += 1
        if asked >= 6:
            break
    if not asked:
        print("   no show with two or more playable episodes in the first 12")


def films_section(client, epg):
    print("\n== autoplay after a film")
    home = client.home()
    asked = 0
    for section in epg.page_shelves(home):
        if "movie" not in (section.title or "").lower():
            continue
        for item in section.items[:6]:
            if not item.browse_id or asked >= 3:
                continue
            try:
                page = client.browse(item.browse_id, item.params or None)
            except Exception:  # noqa: BLE001
                continue
            playable = next((i for i in epg.parse_items(page) if i.video_id), None)
            if not playable:
                continue
            header = epg.title_header(page) or {}
            film_title = epg.text(header.get("title")) if header else ""
            response = client.call("next", {"videoId": playable.video_id})
            found = overlay(response)
            if not found:
                print("   film: no autoplay overlay")
                continue
            nxt, video_title, byline, countdown = found
            print("   film: overlay yes | pick names a video %s | byline is the "
                  "film's title %s | videoTitle is the film's title %s | "
                  "countdown %s s"
                  % (yes(nxt), yes(film_title and byline == film_title),
                     yes(film_title and video_title == film_title), countdown))
            asked += 1
    if not asked:
        print("   no film reached from Home")


def feedback_section(client, epg):
    print("\n== feedbackEndpoint on Home's pages")
    pages = [client.home()]
    token = epg.page_continuation(pages[0])
    for _ in range(2):
        if not token:
            break
        pages.append(client.continuation(token))
        token = epg.page_continuation(pages[-1])
    places = collections.Counter()

    def walk(node, path, shelf, label):
        if isinstance(node, dict):
            title = _text(node.get("title")) if "title" in node else ""
            if title and any(k in node for k in ("contents", "items", "content")):
                shelf = title
            text = _text(node.get("text")) if "text" in node else ""
            if text:
                label = text
            if "feedbackEndpoint" in node and isinstance(node["feedbackEndpoint"], dict):
                inner = node["feedbackEndpoint"]
                places[(shelf, label, "/".join(path[-6:]),
                        ", ".join(sorted(inner)))] += 1
            for key, value in node.items():
                walk(value, path + [key], shelf, label)
        elif isinstance(node, list):
            for value in node:
                walk(value, path + ["[]"], shelf, label)

    for page in pages:
        walk(page, [], "", "")
    if not places:
        print("   none on %d page(s)" % len(pages))
    for (shelf, label, path, keys), count in places.most_common():
        # The shelf name and the menu label are the interface's own words,
        # not the account's -- except a shelf named after a title, which is
        # why only shelves named like the fixed rows are printed in full.
        fixed = shelf if shelf.lower() in ("resume watching", "continue watching",
                                           "top picks for you", "news",
                                           "sports") else "(a titled row)"
        print("   x%-3d shelf %-20s menu label %-36s keys: %s"
              % (count, fixed, (label or "-")[:36], keys))
        print("        under .../%s" % path)


def main():
    blob = os.environ.get("YOUTUBETV_OAUTH", "")
    if not blob:
        print("YOUTUBETV_OAUTH not set; nothing to ask")
        return 0
    import smoke_test
    from smoke_test import epg
    smoke_test.sign_in(blob)
    client = smoke_test.STATE["client"]
    for section in (episodes_section, films_section, feedback_section):
        try:
            section(client, epg)
        except Exception as exc:  # noqa: BLE001
            print("   %s: %s" % (section.__name__, type(exc).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
