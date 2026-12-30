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
MARKER_TITLES = collections.defaultdict(set)
MARKER_VALUES = collections.defaultdict(list)
SHAPED = set()


def _value_at(node, path):
    """The first value at a hunt path (indices collapsed to [])."""
    parts = [p for p in re.split(r"\.", path) if p]
    def walk(node, parts):
        if not parts:
            return node
        head = parts[0]
        many = head.endswith("[]")
        key = head[:-2] if many else head
        while key.endswith("[]"):
            key = key[:-2]
        value = node.get(key) if isinstance(node, dict) else None
        if many:
            while isinstance(value, list):
                value = value[0] if value else None
        return walk(value, parts[1:]) if value is not None else None
    found = walk(node, parts)
    if isinstance(found, str) and found.isdigit():
        return int(found)
    return found if isinstance(found, (int, float)) else None

# Skip Buttons needs a recap, an intro and where the credits start. Where a
# service has them, they are in the player's or the watch page's metadata
# under names like these -- searched by key name, so nothing has to be known
# about where they would be.
_MARKERISH = re.compile(r"marker|chapter|intro|credit|recap|skip|segment|"
                        r"cue|endscreen|keyplay|highlight|timeline|heatmap|"
                        r"outro|ending|endcard|autoplay|countdown|upnext|"
                        r"nextepisode|binge|(?:ms|millis|seconds|secs)$",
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
                elif isinstance(value, bool):
                    kind = "bool %s" % value
                elif isinstance(value, (int, float)):
                    kind = "num"
                elif (isinstance(value, str) and value.isdigit()
                        and not _PRIVATE_KEY.search(key)):
                    kind = "num-as-str"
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


_PUBLIC_NAMES = re.compile(r"^(?:displayName|name|title|label|channelName|"
                           r"stationName|callSign|text|simpleText|"
                           r"accessibilityLabel)$")


def _shape(node, indent, key="", depth=0, public_names=False):
    pad = " " * indent * depth
    if depth > 7:
        return [pad + "%s ..." % key]
    if isinstance(node, dict):
        lines = [pad + ("%s {" % key if key else "{")]
        for name, value in node.items():
            lines.extend(_shape(value, indent, name, depth + 1, public_names))
        return lines + [pad + "}"]
    if isinstance(node, list):
        if not node:
            return [pad + "%s []" % key]
        lines = [pad + "%s [%d x" % (key, len(node))]
        for value in (node if public_names else node[:1]):
            lines.extend(_shape(value, indent, "", depth + 1, public_names))
        return lines + [pad + "]"]
    if isinstance(node, bool) or isinstance(node, (int, float)):
        return [pad + "%s = %r" % (key, node)]
    if isinstance(node, str):
        if public_names and _PUBLIC_NAMES.match(key or "") and len(node) <= 60:
            return [pad + "%s = %r" % (key, node)]
        if _PRIVATE_KEY.search(key or ""):
            return [pad + "%s = str(%d)" % (key, len(node))]
        if _ENUM.match(node) or (key in _SAFE_STRINGS and len(node) <= 12):
            return [pad + "%s = %r" % (key, node)]
        if node.isdigit() and len(node) <= 13:
            return [pad + "%s = %s (a number as a string)" % (key, node)]
        return [pad + "%s = str(%d)" % (key, len(node))]
    return [pad + "%s = %s" % (key, type(node).__name__)]


def _caption_line(label, response):
    """One title's captions: tracks by language, kind and name -- no text."""
    status = (response.get("playabilityStatus") or {}).get("status")
    renderer = (response.get("captions") or {}).get(
        "playerCaptionsTracklistRenderer") or {}
    tracks = renderer.get("captionTracks") or []
    states = sorted({t.get("captionsInitialState") for t in
                     renderer.get("audioTracks") or [] if t.get("captionsInitialState")})
    described = ["%s/%s/%s%s" % (t.get("languageCode", "?"), t.get("kind") or "-",
                                 t.get("trackName") or "-",
                                 "/translatable" if t.get("isTranslatable") else "")
                 for t in tracks]
    print("   %-28s %-9s %d track(s) %s %s"
          % (label[:28], status, len(tracks), ", ".join(described),
             ", ".join(states)))
    return tracks


def _fetch_formats(client, track):
    """The first track in each format the caption service offers: status,
    type, size, first token and cue count. Never the text."""
    from urllib.parse import urlencode, urlparse, parse_qsl, urlunparse
    base = track.get("baseUrl") or ""
    if not base:
        print("      no baseUrl")
        return
    if base.startswith("/"):
        base = "https://tv.youtube.com" + base
    parts = urlparse(base)
    query = dict(parse_qsl(parts.query))
    for fmt in ("", "vtt", "srv3", "json3", "ttml", "vtt+auth"):
        q = dict(query)
        if fmt:
            q["fmt"] = fmt.split("+")[0]
        url = urlunparse(parts._replace(query=urlencode(q)))
        headers = {"User-Agent": api.UA, "Origin": api.ORIGIN}
        if fmt.endswith("+auth"):
            headers = dict(client._headers(), **headers)
        try:
            reply = client.session.get(url, timeout=20, headers=headers)
        except Exception as exc:  # noqa: BLE001
            print("      fmt=%-8s %s" % (fmt or "(none)", type(exc).__name__))
            continue
        body = reply.text or ""
        head = body.lstrip()[:12].split("\n")[0]
        head = head if re.match(r"^[\w<?{\[ .:\-\\\"]*$", head) else "(other)"
        cues = (body.count("-->") or body.count("<p ") or body.count('"tStartMs"'))
        print("      fmt=%-8s HTTP %d %-28s %7d bytes  starts %-14r cues %d"
              % (fmt or "(none)", reply.status_code,
                 (reply.headers.get("Content-Type") or "")[:28], len(body),
                 head, cues))


def _xtags(value):
    """The tags inside a format's xtags: base64 protobuf of key/value pairs
    (acont=primary and the like), or the plain string if it is not that."""
    import base64
    if not isinstance(value, str) or not value:
        return "-"
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except Exception:  # noqa: BLE001
        return "plain:" + value[:40]
    words = re.findall(rb"[ -~]{2,}", raw)
    return "|".join(w.decode("ascii") for w in words)[:80] or "bytes(%d)" % len(raw)


def multiview_survey(client):
    """Multiview: the audio renditions a mosaic carries, one line each."""
    print("\n== multiview: audio renditions per title")
    titles = []
    for label, response in RESPONSES:
        if not label.startswith("home") or not response:
            continue
        for section in epg.page_shelves(response):
            if "multiview" not in (section.title or "").lower():
                continue
            for item in section.items:
                if item.video_id and item.video_id not in titles:
                    titles.append(item.video_id)
    if not titles:
        print("   no multiview row on Home")
        return
    for number, video_id in enumerate(titles[:6], 1):
        try:
            response = client.player(video_id, api.new_cpn())
        except Exception as exc:  # noqa: BLE001
            print("   multiview %d: %s" % (number, type(exc).__name__))
            continue
        formats = (response.get("streamingData") or {}).get("adaptiveFormats") or []
        audio = [f for f in formats if "audio/" in (f.get("mimeType") or "")]
        video = [f for f in formats if "video/" in (f.get("mimeType") or "")]
        live = (response.get("videoDetails") or {}).get("isLive")
        print("   multiview %d: live=%s, %d video, %d audio rendition(s)"
              % (number, live, len(video), len(audio)))
        for f in audio:
            track = f.get("audioTrack") or {}
            print("      itag %-4s %-34s %-22s xtags[%s] audioTrack{%s}"
                  % (f.get("itag"), (f.get("mimeType") or "")[:34],
                     f.get("audioQuality") or "",
                     _xtags(f.get("xtags")),
                     ", ".join("%s=%r" % (k, v) for k, v in sorted(track.items())
                               if not _PRIVATE_KEY.search(k) or k == "id")))
        # What the add-on makes of it: the tracks Kodi's audio menu will
        # list, named from the guide (public channel names), default first.
        from lib import sabr_bridge
        try:
            print("      add-on's audio menu: %s" % (
                "; ".join("%s = %s" % (label, track_id) for track_id, label in
                          sabr_bridge.audio_tracks(response)) or "(not a mosaic)"))
        except Exception as exc:  # noqa: BLE001
            print("      add-on's audio menu: %s" % type(exc).__name__)
        composite = (response.get("playerConfig") or {}).get("compositeVideoConfig")
        if composite and number == 1:
            # Station names and labels are public; ids stay hidden.
            print("      compositeVideoConfig:")
            for line in _shape(composite, 2, public_names=True):
                print("        " + line)
        found = collections.Counter()
        hunt_multi(response, "", found)
        for (path, kind), count in sorted(found.items()):
            print("      key %-80s %s x%d" % (path[-80:], kind, count))


_MULTI = re.compile(r"multi|mosaic|audiotrack|tile|layout|quad", re.I)


def hunt_multi(node, path, found):
    if isinstance(node, dict):
        for key, value in node.items():
            here = "%s.%s" % (path, key) if path else key
            if _MULTI.search(key) and not key.startswith("adaptiveFormats"):
                kind = type(value).__name__
                if isinstance(value, (list, dict)):
                    kind = "%s of %d" % (kind, len(value))
                elif isinstance(value, (bool, int, float)):
                    kind = "%s %r" % (kind, value)
                elif isinstance(value, str) and _ENUM.match(value):
                    kind = "str %s" % value
                found[(here, kind)] += 1
            hunt_multi(value, here, found)
    elif isinstance(node, list):
        for value in node:
            hunt_multi(value, path + "[]", found)


AUDIO_TOTALS = collections.Counter()


def audio_line(label, response):
    """A title's audio tracks: id, YouTube's own name for it, default or
    not, every other audioTrack field, and the codecs it comes in."""
    formats = (response.get("streamingData") or {}).get("adaptiveFormats") or []
    tracks = collections.OrderedDict()
    for f in formats:
        if "audio/" not in (f.get("mimeType") or ""):
            continue
        track = f.get("audioTrack") or {}
        key = track.get("id") or "(no audioTrack)"
        entry = tracks.setdefault(key, {"track": track, "codecs": [], "xtags": set()})
        entry["codecs"].append("%s:%s" % (f.get("itag"), (f.get("mimeType") or "")
                                          .split('codecs="')[-1].rstrip('"')))
        entry["xtags"].add(_xtags(f.get("xtags")))
    kind = label.split()[0]
    AUDIO_TOTALS[(kind, len(tracks))] += 1
    for key, entry in tracks.items():
        track = entry["track"]
        other = {k: v for k, v in track.items()
                 if k not in ("id", "displayName", "audioIsDefault")}
        print("      audio %-8s %-24r default=%-5s %s  xtags[%s]  %s"
              % (key, track.get("displayName"), track.get("audioIsDefault"),
                 " ".join(entry["codecs"]), "/".join(sorted(entry["xtags"])),
                 other or ""))


def caption_survey(client, stations):
    """Many titles: which carry captions, and in what shape."""
    print("\n== captions across titles (language/kind/trackName; no text)")
    films, episodes, lives = [], [], []
    for label, response in RESPONSES:
        if not label.startswith("home") or not response:
            continue
        for section in epg.page_shelves(response):
            title = (section.title or "").lower()
            target = films if "movie" in title else (
                episodes if "show" in title or "drama" in title
                or "comed" in title else None)
            if target is None:
                continue
            for item in section.items[:4]:
                if item.browse_id:
                    target.append(("home row", item.browse_id, item.params))
    seen = set()
    for station in stations:
        for airing in station.airings:
            if airing.show_id and airing.show_id not in seen and len(seen) < 14:
                seen.add(airing.show_id)
                episodes.append(("guide", airing.show_id, ""))
            if airing.on_air and airing.video_id and len(lives) < 40:
                lives.append(airing.video_id)

    def playable(browse_id, params):
        try:
            page = client.browse(browse_id, params or None)
        except Exception:  # noqa: BLE001
            return None
        found = _first(epg.parse_items(page), lambda i: i.video_id)
        return found.video_id if found else None

    samples = []
    for kind, pool, limit in (("film", films, 12), ("episode", episodes, 12)):
        count = 0
        for _where, browse_id, params in pool:
            if count >= limit:
                break
            video_id = playable(browse_id, params)
            if video_id:
                count += 1
                samples.append(("%s %d" % (kind, count), video_id))
    # Many live channels, because local ones are refused from GitHub's
    # runners; the loop below stops trying once eight have played.
    samples.extend(("live %d" % (i + 1), v) for i, v in enumerate(lives))

    fetched = 0
    totals = collections.Counter()
    played_live = 0
    for label, video_id in samples:
        if label.startswith("live") and played_live >= 8:
            break
        try:
            response = client.player(video_id, api.new_cpn())
        except Exception as exc:  # noqa: BLE001
            if not label.startswith("live"):
                print("   %-28s %s" % (label, type(exc).__name__))
            continue
        if label.startswith("live"):
            played_live += 1
        # Markers, title by title: player and the watch page (next).
        for where, answer in (("player", response), ("next", None)):
            if answer is None:
                try:
                    answer = client.call("next", {"videoId": video_id})
                except Exception as exc:  # noqa: BLE001
                    MARKER_TITLES[label].add(("%s failed" % where, type(exc).__name__))
                    continue
            found = collections.Counter()
            hunt(answer, "", found)
            for (path, kind), _count in found.items():
                MARKER_TITLES[label].add((where + ": " + path, kind))
                if kind in ("num", "num-as-str"):
                    value = _value_at(answer, path)
                    if value is not None:
                        MARKER_VALUES[(where + ": " + path, label.split()[0])].append(value)
            for name in ("playerOverlayAutoplayRenderer", "unpluggedEndScreenRenderer",
                         "autoplay", "endscreen", "endScreen"):
                if (name, label.split()[0]) in SHAPED:
                    continue
                for node in _find_all(answer, name):
                    SHAPED.add((name, label.split()[0]))
                    print("      shape of %s on %s (%s):" % (name, label, where))
                    for line in _shape(node, 2):
                        print("        " + line)
                    break
        tracks = _caption_line(label, response)
        totals[(label.split()[0], bool(tracks))] += 1
        audio_line(label, response)
        if tracks and label.split()[-1] in ("1", "2"):
            # The add-on's own path, on real data: files written, languages,
            # and how many cues each holds. Not the text.
            from lib import subtitles
            paths = subtitles.fetch(response)
            print("      add-on fetch: %s" % (", ".join(
                "%s (%d cues)" % (os.path.basename(p).split(".", 1)[1],
                                  open(p, "rb").read().count(b"-->"))
                for p in paths) or "nothing attached"))
        if tracks and fetched < 4:
            fetched += 1
            _fetch_formats(client, tracks[0])
    print("   totals: " + ", ".join("%s %s: %d" % (k, "with" if w else "without", n)
                                    for (k, w), n in sorted(totals.items())))
    print("   audio tracks per title: " + ", ".join(
        "%s with %d: %d" % (k, n, c) for (k, n), c in sorted(AUDIO_TOTALS.items())))

    print("\n== markers across titles: every key named like one, and on how"
          " many of the titles asked")
    asked = collections.Counter(label.split()[0] for label in MARKER_TITLES)
    on = collections.defaultdict(collections.Counter)
    for label, hits in MARKER_TITLES.items():
        for path, kind in hits:
            on[(path, kind)][label.split()[0]] += 1
    if not on:
        print("   none, on any title")
    for (path, kind), kinds in sorted(on.items()):
        values = ""
        if kind in ("num", "num-as-str"):
            sample = sorted({v for k in kinds
                             for v in MARKER_VALUES.get((path, k), [])})
            values = " values %s" % (sample[:6],)
        print("   %-90s %-20s %s%s" % (path[-90:], kind, ", ".join(
            "%s %d/%d" % (k, n, asked[k]) for k, n in sorted(kinds.items())),
            values))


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

    multiview_survey(client)
    caption_survey(client, stations)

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
