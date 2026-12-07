#!/usr/bin/env python3
"""What YouTube TV answers with that plugin.video.youtubetv does not read.

Signs in the way tools/smoke_test.py does (the YOUTUBETV_OAUTH secret), asks
for every page the add-on asks for -- and two it never asks for, ``next`` and
``suggest`` -- and, for each, lists the renderers, endpoints and commands in
the answer. Anything whose name appears nowhere in the add-on's own code is
marked NEW: something the service offers that nothing here reads. That is a
list of candidates, not a verdict -- a renderer can be skipped on purpose --
but it is a list made from what the service actually sent, not from memory.

**Public output.** This runs on GitHub's runners and the repository is
public, so its log is too. It prints *names* -- renderer and command types,
response keys, counts, HTTP statuses -- and never a title, an id, a url, a
token or anything else that belongs to the account.

    YOUTUBETV_OAUTH='{"client_id":...}' python3 plugin.video.youtubetv/tools/api_survey.py
"""

import collections
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import smoke_test  # noqa: E402  (sets up the Kodi stubs and the profile)
from smoke_test import api, epg  # noqa: E402

_RENDERER = re.compile(r"Renderer$")
_COMMAND = re.compile(r"(?:Endpoint|Command|Action)$")


def _addon_source():
    """Every word in the add-on's own code, to tell read from unread."""
    text = []
    for root, _dirs, names in os.walk(ADDON):
        if "/vendor" in root or "/tools" in root or "/docs" in root:
            continue
        for name in names:
            if name.endswith((".py", ".xml")):
                with open(os.path.join(root, name), encoding="utf-8") as handle:
                    text.append(handle.read())
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", "\n".join(text)))


KNOWN = _addon_source()
RESPONSES = []

# Skip Buttons needs a recap, an intro and where the credits start. Where a
# service has them, they are in the player's or the watch page's metadata
# under names like these -- searched by key name, so nothing has to be known
# about where they would be.
_MARKERISH = re.compile(r"marker|chapter|intro|credit|recap|skip|segment|"
                        r"cue|endscreen|keyplay|highlight|timeline|heatmap",
                        re.I)
_ENUM = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")
# Keys whose value is never printed, whatever it looks like: an id in
# capitals would otherwise pass for an enum.
_PRIVATE_KEY = re.compile(r"id$|ids$|token|params|url|key$|cpn|signature", re.I)


def hunt(node, path, found):
    """Every key that sounds like a marker: its path, type, and -- only for
    an ALL_CAPS enum -- its value. Indices collapse to [] so the paths
    count."""
    if isinstance(node, dict):
        for key, value in node.items():
            here = "%s.%s" % (path, key) if path else key
            if _MARKERISH.search(key):
                kind = type(value).__name__
                if (isinstance(value, str) and _ENUM.match(value)
                        and not _PRIVATE_KEY.search(key)):
                    kind = "str %s" % value
                elif isinstance(value, (list, dict)):
                    kind = "%s of %d" % (kind, len(value))
                found[(here, kind)] += 1
            hunt(value, here, found)
    elif isinstance(node, list):
        for value in node:
            hunt(value, path + "[]", found)
TOTALS = {"renderer": collections.Counter(), "command": collections.Counter()}
WHERE = collections.defaultdict(set)


def walk(node, renderers, commands, keys=None, depth=0):
    if isinstance(node, dict):
        for key, value in node.items():
            if _RENDERER.search(key):
                renderers[key] += 1
            elif _COMMAND.search(key):
                commands[key] += 1
            if keys is not None and depth == 0:
                keys.append(key)
            walk(value, renderers, commands, None, depth + 1)
    elif isinstance(node, list):
        for value in node:
            walk(value, renderers, commands, None, depth + 1)


def survey(label, fetch):
    """One page: what came back, by name only."""
    try:
        response = fetch()
    except Exception as exc:  # noqa: BLE001
        status = getattr(exc, "status", "") or ""
        print("\n== %s: %s %s" % (label, type(exc).__name__,
                                  re.sub(r"https?://\S+", "<url>", str(exc))[:160]
                                  if not status else status))
        return None
    RESPONSES.append((label, response))
    renderers, commands, keys = collections.Counter(), collections.Counter(), []
    walk(response, renderers, commands, keys)
    print("\n== %s: top-level keys %s" % (label, ", ".join(sorted(keys))))
    for kind, counter in (("renderer", renderers), ("command", commands)):
        for name, count in sorted(counter.items(), key=lambda i: (-i[1], i[0])):
            new = name not in KNOWN
            TOTALS[kind][name] += count
            if new:
                WHERE[name].add(label)
            print("   %-4s %-9s %-58s x%d" % ("NEW" if new else "", kind,
                                             name, count))
    return response


_SHAPES = ("unpluggedEndScreenRenderer", "playerOverlayAutoplayRenderer",
           "autonavEndpointRenderer", "playerCaptionsTracklistRenderer",
           "playbackStartConfig")
_SAFE_STRINGS = ("languageCode", "kind", "vssId")


def _find_all(node, name):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == name:
                yield value
            else:
                for found in _find_all(value, name):
                    yield found
    elif isinstance(node, list):
        for value in node:
            for found in _find_all(value, name):
                yield found


def _shape(node, indent, key="", depth=0):
    pad = " " * indent * depth
    if depth > 7:
        return [pad + "%s ..." % key]
    if isinstance(node, dict):
        lines = [pad + ("%s {" % key if key else "{")]
        for name, value in node.items():
            lines.extend(_shape(value, indent, name, depth + 1))
        return lines + [pad + "}"]
    if isinstance(node, list):
        if not node:
            return [pad + "%s []" % key]
        lines = [pad + "%s [%d x" % (key, len(node))]
        lines.extend(_shape(node[0], indent, "", depth + 1))
        return lines + [pad + "]"]
    if isinstance(node, bool) or isinstance(node, (int, float)):
        return [pad + "%s = %r" % (key, node)]
    if isinstance(node, str):
        if _PRIVATE_KEY.search(key or ""):
            return [pad + "%s = str(%d)" % (key, len(node))]
        if _ENUM.match(node) or (key in _SAFE_STRINGS and len(node) <= 12):
            return [pad + "%s = %r" % (key, node)]
        if node.isdigit() and len(node) <= 13:
            return [pad + "%s = %s (a number as a string)" % (key, node)]
        return [pad + "%s = str(%d)" % (key, len(node))]
    return [pad + "%s = %s" % (key, type(node).__name__)]


def _first(items, test):
    for item in items:
        if test(item):
            return item
    return None


def main():
    blob = os.environ.get("YOUTUBETV_OAUTH", "")
    if not blob:
        print("YOUTUBETV_OAUTH not set; nothing to survey")
        return 0
    smoke_test.sign_in(blob)
    client = smoke_test.STATE["client"]

    guide = survey("guide (epg)", lambda: client.epg(hours=2))
    stations = epg.parse_epg(guide) if guide else []

    home = survey("home", client.home)
    token = epg.page_continuation(home) if home else None
    for page in range(2, 4):
        if not token:
            break
        nxt = survey("home page %d" % page,
                     lambda token=token: client.continuation(token))
        token = epg.page_continuation(nxt) if nxt else None

    survey("library", client.library)
    networks = survey("networks", client.networks)
    for name in sorted(n for n in dir(api) if n.isupper()):
        value = getattr(api, name)
        if (isinstance(value, str) and value.startswith("FEunplugged_")
                and value not in (api.EPG_BROWSE_ID,)
                and "library" not in value):
            survey("browse %s" % name, lambda value=value: client.browse(value))

    # One of each kind of page a listed item leads to.
    items = []
    for response in (home, networks):
        if response:
            items.extend(epg.parse_items(response))
    shows = [a.show_id for s in stations for a in s.airings if a.show_id]
    if shows:
        survey("a show page (from the guide)",
               lambda: client.browse(shows[0]))
    seen_kinds = set()
    for item in items:
        kind = "playable" if item.video_id else ("page" if item.browse_id else "")
        if not item.browse_id or (kind, bool(item.params)) in seen_kinds:
            continue
        seen_kinds.add((kind, bool(item.params)))
        survey("an item's page (%s%s)" % (kind, ", with params" if item.params else ""),
               lambda item=item: client.browse(item.browse_id, item.params or None))
        if len(seen_kinds) >= 3:
            break

    survey("search", lambda: client.search("news"))
    survey("suggest (not used by the add-on)", lambda: client.suggest("new"))

    live = _first([(s, a) for s in stations for a in s.airings],
                  lambda pair: pair[1].video_id and pair[1].on_air)
    vod = _first(items, lambda item: item.video_id)
    # The kinds of title a skip marker would be on: a recording, an episode
    # of a series, a film.
    # A recording: the Library's filter tabs, the way route_library reads
    # them -- a tab's own items, or the page its token leads to.
    library = next((r for l, r in RESPONSES if l == "library"), None)
    recording = None
    if library:
        _rows, filters = epg.parse_library(library)
        for section in filters:
            candidates = list(section.items or [])
            if not candidates and section.token:
                try:
                    candidates = epg.parse_items(client.continuation(section.token))
                except Exception:  # noqa: BLE001
                    candidates = []
            recording = _first(candidates, lambda item: item.video_id)
            if recording:
                break
    show = next((r for l, r in RESPONSES
                 if l == "a show page (from the guide)"), None)
    episode = _first(epg.parse_items(show) if show else [],
                     lambda item: item.video_id)
    # A film: Home's films row leads to each film's page, and the page has
    # the playable item -- the way route_play_movie gets there.
    film = None
    for label, response in RESPONSES:
        if not label.startswith("home") or not response:
            continue
        for section in epg.page_shelves(response):
            if "movie" not in (section.title or "").lower():
                continue
            for item in section.items:
                if not item.browse_id:
                    continue
                try:
                    page = client.browse(item.browse_id, item.params or None)
                except Exception:  # noqa: BLE001
                    continue
                film = _first(epg.parse_items(page), lambda i: i.video_id)
                if film:
                    break
            if film:
                break
        if film:
            break
    for label, video_id in (("live", live[1].video_id if live else ""),
                            ("on demand", vod.video_id if vod else ""),
                            ("a recording", recording.video_id if recording else ""),
                            ("an episode", episode.video_id if episode else ""),
                            ("a film", film.video_id if film else "")):
        if not video_id:
            print("\n== player (%s): nothing to ask for" % label)
            continue
        response = survey("player (%s)" % label,
                          lambda video_id=video_id: client.player(video_id, api.new_cpn()))
        if response:
            for key in ("streamingData", "playerConfig", "captions",
                        "storyboards", "microformat", "playbackTracking"):
                part = response.get(key)
                if isinstance(part, dict):
                    print("   %-14s keys: %s" % (key, ", ".join(sorted(part))))
        survey("next (%s; not used by the add-on)" % label,
               lambda video_id=video_id: client.call("next", {"videoId": video_id}))

    print("\n== marker hunt: keys named like a marker, on every page")
    any_found = False
    for label, response in RESPONSES:
        found = collections.Counter()
        hunt(response, "", found)
        for (path, kind), count in sorted(found.items()):
            any_found = True
            print("   %-34s %-72s %-22s x%d" % (label[:34], path[-72:], kind, count))
    if not any_found:
        print("   none on any page")

    # The insides of what could say where the credits are, or what captions
    # there are: key names, numbers and booleans. Strings only as a length,
    # except an ALL_CAPS enum and a caption track's language code and kind.
    print("\n== shapes: what could mark the credits, and the caption tracks")
    shown = set()
    for label, response in RESPONSES:
        for name in _SHAPES:
            for node in _find_all(response, name):
                if (name, label) in shown:
                    continue
                shown.add((name, label))
                print("   %s on %s:" % (name, label))
                for line in _shape(node, 2):
                    print("     " + line)

    print("\n== NEW across every page: in the answers, nowhere in the add-on")
    for kind in ("renderer", "command"):
        for name, count in TOTALS[kind].most_common():
            if name in WHERE:
                print("   %-9s %-58s x%-4d on: %s"
                      % (kind, name, count, "; ".join(sorted(WHERE[name]))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
