#!/usr/bin/env python3
"""Two questions about YouTube TV's own app, asked of a signed-in TV.

YouTube TV's living-room app (www.youtube.com/tv/upg, the "ytvlr" bundles)
maps its commands to endpoints in one table, read 2026-12-07:

    unpluggedBellFollowEndpoint  -> /youtubei/v1/bell_follow {bellFollowParams}
    unpluggedGetSidesheetCommand -> /youtubei/v1/sidesheet
                                    {requestType, params, sidesheetId}

1. **Follow.** Where ``unpluggedBellFollowEndpoint`` sits on the pages the
   add-on reads -- the key path, the command it hangs under (onSelect /
   onUnselect / default / toggled), the button's own words -- and what its
   bellFollowParams are made of: protobuf field numbers and types, and for
   each string whether it is the page's own browse id.
2. **Tile menus.** What ``sidesheet`` answers for a Resume watching tile
   (and, to compare, a Library tile and a Top picks tile): each entry's
   label and the commands behind it, with the keys inside each command.
   ``sidesheet`` only fetches the panel; nothing here presses anything.

**Public output.** Key names, field numbers, counts, the interface's own
words with the title masked -- never a title, an id, a token or a url.

    YOUTUBETV_OAUTH='{"client_id":...}' python3 plugin.video.youtubetv/tools/api_menus.py
"""

import base64
import collections
import os
import sys
from urllib.parse import unquote

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

_TEXT_KEYS = ("title", "text", "primaryText", "label", "buttonText",
              "accessibilityText", "subtitle", "secondaryText")


def _text(node):
    from smoke_test import epg
    if isinstance(node, str):
        return node
    return epg.text(node) if isinstance(node, dict) else ""


def _varint(data, pos):
    shift = value = 0
    while pos < len(data):
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    return None, pos


def shape(raw, ids=(), depth=0):
    """A protobuf's fields as 'n:type' words; strings named, never shown."""
    out, pos = [], 0
    while pos < len(raw):
        key, pos = _varint(raw, pos)
        if key is None:
            return out + ["(unparsed)"]
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(raw, pos)
            out.append("%d:int=%s" % (number, value))
        elif wire == 2:
            length, pos = _varint(raw, pos)
            if length is None or pos + length > len(raw):
                return out + ["(unparsed)"]
            chunk = raw[pos:pos + length]
            pos += length
            try:
                word = chunk.decode("ascii")
                printable = word.isprintable()
            except UnicodeDecodeError:
                word, printable = "", False
            inner = shape(chunk, ids, depth + 1) if depth < 3 else []
            if printable and word in ids:
                out.append("%d:str(the page's browse id)" % number)
            elif printable and inner and "(unparsed)" not in inner and \
                    not word.isalnum():
                out.append("%d:{%s}" % (number, " ".join(inner)))
            elif printable:
                out.append("%d:str(%d)" % (number, len(word)))
            elif inner and "(unparsed)" not in inner:
                out.append("%d:{%s}" % (number, " ".join(inner)))
            else:
                out.append("%d:bytes(%d)" % (number, length))
        elif wire in (1, 5):
            pos += 8 if wire == 1 else 4
            out.append("%d:fixed" % number)
        else:
            return out + ["(unparsed)"]
    return out


def decode_b64(value):
    value = unquote(value or "")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except Exception:  # noqa: BLE001
        return b""


def _walk(node, path=()):
    if isinstance(node, dict):
        yield node, path
        for key, value in node.items():
            yield from _walk(value, path + (key,))
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value, path + ("[]",))


def _words_near(path_nodes):
    """The nearest label above a command, as the interface words it."""
    for node in reversed(path_nodes):
        for key in _TEXT_KEYS:
            if key in node:
                said = _text(node[key])
                if said:
                    return said
    return ""


def _labelled(node, stack=()):
    """(label, command key, its inner keys) for every command in a tree."""
    if isinstance(node, dict):
        stack = stack + (node,)
        for key, value in node.items():
            if (key.endswith("Endpoint") or key.endswith("Command")) and \
                    isinstance(value, dict) and key not in (
                        "navigationEndpoint", "serviceEndpoint",
                        "defaultServiceEndpoint", "toggledServiceEndpoint",
                        "onSelectCommand", "onUnselectCommand"):
                yield _words_near(stack), key, sorted(value)
            yield from _labelled(value, stack)
    elif isinstance(node, list):
        for value in node:
            yield from _labelled(value, stack)


def mask(said, titles):
    for title in sorted((t for t in titles if t), key=len, reverse=True):
        said = said.replace(title, "<title>")
    return said[:48]


def follow_section(client, epg):
    print("== where unpluggedBellFollowEndpoint sits")
    pages = []

    def ask(label, fetch, browse_id=""):
        try:
            pages.append((label, fetch(), browse_id))
        except Exception as exc:  # noqa: BLE001
            print("   %-24s %s" % (label, type(exc).__name__))

    ask("guide", lambda: client.epg(hours=2))
    ask("home", client.home)
    ask("library", client.library)
    ask("networks", client.networks)
    browse_ids = []
    for _label, response, _bid in list(pages):
        for row in epg.any_rows(response):
            for item in row.items[:8]:
                if item.browse_id and item.browse_id not in browse_ids:
                    browse_ids.append(item.browse_id)
    for station in epg.parse_epg(pages[0][1])[:20] if pages else []:
        for airing in station.airings[:1]:
            if airing.show_id and airing.show_id not in browse_ids:
                browse_ids.append(airing.show_id)
    for number, browse_id in enumerate(browse_ids[:24], 1):
        ask("a title page", lambda b=browse_id: client.browse(b), browse_id)

    places = collections.Counter()
    for label, response, browse_id in pages:
        stack_of = {}
        for node, path in _walk(response):
            stack_of[id(node)] = node
            if "unpluggedBellFollowEndpoint" not in node:
                continue
            command = node["unpluggedBellFollowEndpoint"]
            raw = decode_b64((command or {}).get("bellFollowParams"))
            carrier = next((p for p in reversed(path)
                            if p not in ("[]",)), "-")
            # The words: the nearest renderer above that has any.
            chain = [response]
            for step in path:
                here = chain[-1]
                if isinstance(here, dict):
                    chain.append(here.get(step))
                elif isinstance(here, list):
                    chain.append(None)
            words = ""
            for holder in reversed([c for c in chain if isinstance(c, dict)]):
                words = _words_near([holder])
                if words:
                    break
            state = sorted(k for k in (chain[-2] if len(chain) > 1 and
                                       isinstance(chain[-2], dict) else {})
                           if k.lower().startswith(("is", "selected",
                                                    "toggled", "default")))
            places[(label, "/".join(path[-5:]), carrier,
                    words if words.lower().startswith(
                        ("follow", "unfollow", "following")) else
                    ("(%d chars)" % len(words) if words else "-"),
                    " ".join(shape(raw, {browse_id} if browse_id else ())),
                    ", ".join(sorted(command)), ", ".join(state))] += 1
    if not places:
        print("   none on %d page(s)" % len(pages))
    for (label, path, carrier, words, fields, keys, state), count in \
            places.most_common(30):
        print("   x%-3d %-14s under %s" % (count, label, carrier))
        print("        path .../%s" % path)
        print("        words %s | command keys: %s | params %s"
              % (words, keys, fields or "(empty)"))
        if state:
            print("        state keys beside it: %s" % state)


def _sidesheet_of(item_node):
    for node, _path in _walk(item_node):
        command = node.get("unpluggedGetSidesheetCommand")
        if isinstance(command, dict):
            return command
    return None


def sidesheet_section(client, epg):
    print("\n== what sidesheet answers for a tile")
    home = client.home()
    pages = [home]
    token = epg.page_continuation(home)
    if token:
        try:
            pages.append(client.continuation(token))
        except Exception:  # noqa: BLE001
            pass
    try:
        pages.append(client.library())
    except Exception:  # noqa: BLE001
        pass
    wanted = {"resume watching": 3, "top picks for you": 1,
              "new in your library": 1, "most watched": 1}
    asked = 0
    for page in pages:
        for node, _path in _walk(page):
            shelf_title = ""
            for key in ("primaryText", "title", "headerText"):
                if key in node and isinstance(node.get(key), (dict, str)):
                    shelf_title = _text(node[key]).strip()
                    if shelf_title:
                        break
            name = shelf_title.lower()
            if name not in wanted or not wanted[name]:
                continue
            for item_node, _p in _walk(node):
                if not wanted[name]:
                    break
                if item_node is node:
                    continue
                command = _sidesheet_of(item_node)
                if not command:
                    continue
                titles = [_text(item_node.get(k)) for k in _TEXT_KEYS
                          if k in item_node]
                body = {k: command[k] for k in ("requestType", "params")
                        if command.get(k)}
                try:
                    response = client.call("sidesheet", body)
                except Exception as exc:  # noqa: BLE001
                    print("   %s tile: sidesheet %s: %s"
                          % (shelf_title, type(exc).__name__,
                             str(exc)[:80].replace(str(command.get(
                                 "params")), "<params>")))
                    wanted[name] -= 1
                    continue
                for _n, _q in _walk(response):
                    for key in ("title", "primaryText", "headerText"):
                        if key in _n:
                            titles.append(_text(_n[key]))
                wanted[name] -= 1
                asked += 1
                print("   %s tile (requestType %s): answer keys %s"
                      % (shelf_title, command.get("requestType"),
                         ", ".join(sorted(response))))
                seen = set()
                for label, key, inner in _labelled(response):
                    entry = (mask(label, titles), key, tuple(inner))
                    if entry in seen:
                        continue
                    seen.add(entry)
                    print("      %-48s %s [%s]"
                          % (entry[0] or "-", key, ", ".join(inner)))
    if not asked:
        print("   no tile with a side sheet on the rows asked for")


def composite_section(client, epg):
    print("\n== which play links carry watchEndpointCompositeConfig")
    pages = [client.home()]
    token = epg.page_continuation(pages[0])
    for _ in range(2):
        if not token:
            break
        pages.append(client.continuation(token))
        token = epg.page_continuation(pages[-1])
    pages.append(client.epg(hours=2))
    counts = collections.Counter()
    inner = collections.Counter()
    fixed = ("watch in multiview", "resume watching", "top picks for you",
             "news", "sports", "shows", "movies")

    def visit(node, shelf):
        if isinstance(node, dict):
            for key in ("primaryText", "title", "headerText"):
                if key in node and isinstance(node.get(key), dict) and (
                        "contents" in node or "items" in node
                        or "content" in node):
                    shelf = _text(node[key]).strip() or shelf
                    break
            watch = node.get("watchEndpoint")
            if isinstance(watch, dict):
                config = watch.get("watchEndpointCompositeConfig")
                name = shelf if shelf.lower() in fixed else (
                    "(a titled row)" if shelf else "(no row)")
                counts[(name, bool(config))] += 1
                if isinstance(config, dict):
                    inner[", ".join(sorted(config))] += 1
            for value in node.values():
                visit(value, shelf)
        elif isinstance(node, list):
            for value in node:
                visit(value, shelf)

    for page in pages:
        visit(page, "")
    for (name, has), count in sorted(counts.items()):
        print("   %-22s composite config %-3s x%d"
              % (name, "yes" if has else "no", count))
    for keys, count in inner.most_common(5):
        print("   inside it: %s (x%d)" % (keys, count))


def _key_tree(node, depth=0, limit=7, out=None, prefix=""):
    """Key names only, nested, lists collapsed to their first element."""
    out = [] if out is None else out
    if depth > limit or len(out) > 160:
        return out
    if isinstance(node, dict):
        for key, value in node.items():
            kind = ("{}" if isinstance(value, dict) else
                    "[%d]" % len(value) if isinstance(value, list) else
                    type(value).__name__)
            out.append("%s%s %s" % ("  " * depth, key, kind))
            child = value[0] if isinstance(value, list) and value else value
            if isinstance(child, (dict, list)):
                _key_tree(child, depth + 1, limit, out)
    elif isinstance(node, list) and node:
        _key_tree(node[0], depth, limit, out)
    return out


def resume_section(client, epg):
    print("\n== a Resume watching tile, as keys")
    pages = [client.home()]
    token = epg.page_continuation(pages[0])
    for _ in range(3):
        if not token:
            break
        pages.append(client.continuation(token))
        token = epg.page_continuation(pages[-1])
    found = 0
    names = collections.Counter()
    for node, _path in (pair for page in pages for pair in _walk(page)):
        title = ""
        for key in ("primaryText", "title", "headerText"):
            if key in node and isinstance(node.get(key), (dict, str)):
                title = _text(node[key]).strip()
                if title:
                    break
        if title and any(k in node for k in ("contents", "items", "content")):
            names[title.lower() if title.lower() in (
                "resume watching", "top picks for you") else "(other)"] += 1
        if title.lower() != "resume watching":
            continue
        tile = None
        for inner, ipath in _walk(node):
            for key in ("contents", "items"):
                value = inner.get(key)
                if isinstance(value, list) and value and isinstance(
                        value[0], dict):
                    tile = value[0]
                    break
            if tile is not None:
                break
        if tile is None:
            print("   the row has no list of tiles; its keys: %s"
                  % ", ".join(sorted(node)))
            continue
        print("   tile keys:")
        for line in _key_tree(tile):
            print("     " + line)
        titles = [_text(v) for _n, _p in _walk(tile)
                  for k2, v in _n.items() if k2 in _TEXT_KEYS]
        print("   commands in it:")
        for line in dict.fromkeys("%s -> %s [%s]" % (
                mask(label, titles), command, ", ".join(inner))
                for label, command, inner in _labelled(tile)):
            print("     " + line)
        found += 1
        break
    print("   rows seen: %s" % dict(names))
    if not found:
        print("   no Resume watching row on Home")


# Interface words a toggle may use; any other word is printed as "*" so no
# title, team or channel name reaches the public log.
_UI_WORDS = set("""add to library remove from follow following unfollow followed
record recording recorded stop new episodes only all mark as watched unwatched
favorite favorites favourite channel more info watch live start beginning the
in your notify me remind reminder cancel undo series show team league hide not
interested delete on off this go episode program programme save saved saving
subscribe subscribed unsubscribe get alerts alert notifications done""".split())


def _ENUM(value):
    """An enum's name (BELL_FOLLOW_STATE_...): safe to print."""
    return (8 <= len(value) <= 64 and value.replace("_", "").isalnum()
            and value.upper() == value and "_" in value)


def _ui_words(said):
    return " ".join(w if w.lower().strip(".,!?:") in _UI_WORDS else "*"
                    for w in (said or "").split())[:60]


def _state_tree(node, depth=0, out=None):
    """Keys, nested; true/false and small numbers printed, interface words
    masked; each command reduced to its own name."""
    out = [] if out is None else out
    if depth > 5 or len(out) > 60 or not isinstance(node, dict):
        return out
    for key, value in node.items():
        pad = "  " * depth
        if key in ("trackingParams", "clickTrackingParams", "loggingContext"):
            continue
        if isinstance(value, bool) or (isinstance(value, int)
                                       and abs(value) < 1000):
            out.append("%s%s = %r" % (pad, key, value))
        elif isinstance(value, (int, float)):
            out.append("%s%s number" % (pad, key))
        elif isinstance(value, str) and _ENUM(value):
            out.append("%s%s = %s" % (pad, key, value))
        elif isinstance(value, str):
            out.append("%s%s str%s" % (pad, key, (" '%s'" % _ui_words(value))
                                       if key in ("simpleText", "text",
                                                  "label", "iconType",
                                                  "style", "size")
                                       or key.endswith("Type") else ""))
        elif isinstance(value, dict) and (key.endswith("Endpoint")
                                          or key.endswith("Command")):
            inner = [k for k in value if k not in ("clickTrackingParams",
                                                   "commandMetadata")]
            out.append("%s%s -> %s" % (pad, key, ", ".join(inner)))
        elif isinstance(value, dict) and set(value) & {"simpleText", "runs"}:
            out.append("%s%s '%s'" % (pad, key, _ui_words(_text(value))))
        elif isinstance(value, dict):
            out.append("%s%s {}" % (pad, key))
            _state_tree(value, depth + 1, out)
        elif isinstance(value, list):
            out.append("%s%s [%d]" % (pad, key, len(value)))
            if value and isinstance(value[0], dict):
                _state_tree(value[0], depth + 1, out)
    return out


_TOGGLES = ("toggleMenuServiceItemRenderer",
            "unpluggedBellFollowButtonRenderer", "toggleButtonRenderer",
            "unpluggedToggleButtonRenderer")


def toggle_section(client, epg):
    """Whether a follow or record toggle says which way it is set.

    The add-on offers both "follow" and "stop following" (and both record
    entries) because no answer it had read said which applies. Home's
    second page carries toggleMenuServiceItemRenderer x32 -- default and
    toggled commands, record and follow -- and toggles usually carry their
    state. This prints every toggle's keys and true/false values, on Home,
    the Library, show pages and the guide's tile menus (sidesheet)."""
    print("\n== do follow and record toggles say which way they are set")
    pages = []

    def ask(label, fetch):
        try:
            pages.append((label, fetch()))
        except Exception as exc:  # noqa: BLE001
            print("   %-24s %s" % (label, type(exc).__name__))

    ask("home", client.home)
    token = epg.page_continuation(pages[0][1]) if pages else None
    for number in range(2, 5):
        if not token:
            break
        ask("home page %d" % number, lambda t=token: client.continuation(t))
        token = epg.page_continuation(pages[-1][1])
    ask("library", client.library)
    ask("guide", lambda: client.epg(hours=2))
    show_ids, sheets = [], []
    for label, response in list(pages):
        for node, _path in _walk(response):
            command = node.get("unpluggedGetSidesheetCommand")
            if isinstance(command, dict) and len(sheets) < 12 and \
                    label.startswith(("guide", "library", "home")):
                kind = "%s tile menu" % label.split(" ")[0]
                if sum(1 for k, _c in sheets if k == kind) < 4:
                    sheets.append((kind, command))
        for station in (epg.parse_epg(response) if label == "guide" else []):
            for airing in station.airings[:1]:
                if airing.show_id and airing.show_id not in show_ids:
                    show_ids.append(airing.show_id)
        for row in (epg.any_rows(response) if label != "guide" else []):
            for item in row.items[:4]:
                if item.browse_id and item.browse_id not in show_ids:
                    show_ids.append(item.browse_id)
    for browse_id in show_ids[:12]:
        ask("a show page", lambda b=browse_id: client.browse(b))
    for kind, command in sheets:
        body = {k: command[k] for k in ("requestType", "params",
                                        "sidesheetId") if command.get(k)}
        ask(kind, lambda b=body: client.call("sidesheet", b))

    shapes = collections.Counter()
    where = collections.defaultdict(collections.Counter)
    for label, response in pages:
        for node, _path in _walk(response):
            for name in _TOGGLES:
                if isinstance(node.get(name), dict):
                    tree = tuple(_state_tree(node[name]))
                    shapes[(name, tree)] += 1
                    where[(name, tree)][label] += 1
    # The show page's header, where a record button would sit beside the
    # reminder one, and every tile menu's items: what each offers.
    heads = collections.Counter()
    items = collections.Counter()
    for label, response in pages:
        if label == "a show page":
            header = response.get("header") or {}
            for name, renderer in header.items():
                if isinstance(renderer, dict):
                    heads[(name, tuple(
                        line for line in _state_tree(renderer)
                        if not line.lstrip().startswith(
                            ("thumbnail", "url", "width", "height",
                             "sources", "accessibility")))[:45])] += 1
        if label.endswith("tile menu"):
            for node, _path in _walk(response):
                content = node.get("unpluggedSidesheetContentRenderer")
                if not isinstance(content, dict):
                    continue
                for item in content.get("items") or []:
                    for name, renderer in (item or {}).items():
                        text = ""
                        for key in ("text", "defaultText", "title"):
                            if isinstance(renderer, dict) and key in renderer:
                                text = _ui_words(_text(renderer[key]))
                                break
                        commands = sorted(
                            k for n2, _p2 in _walk(renderer)
                            for k in n2 if k.endswith(("Endpoint", "Command"))
                            and k not in ("defaultServiceEndpoint",
                                          "toggledServiceEndpoint",
                                          "navigationEndpoint", "command",
                                          "serviceEndpoint"))
                        toggled = renderer.get("isToggled") if isinstance(
                            renderer, dict) else None
                        items[(label, name, text, ", ".join(commands),
                               repr(toggled))] += 1
    for (name, tree), count in heads.most_common(4):
        print("   x%-3d show page header %s" % (count, name))
        for line in tree:
            print("        " + line)
    for (label, name, text, commands, toggled), count in \
            sorted(items.items()):
        print("   x%-3d %-18s %-34s '%s' -> %s  isToggled=%s"
              % (count, label, name, text, commands, toggled))
    if not shapes:
        print("   no toggle on %d answer(s)" % len(pages))
    for (name, tree), count in shapes.most_common(14):
        print("   x%-3d %s  on: %s" % (count, name, ", ".join(
            "%s x%d" % pair for pair in where[(name, tree)].most_common())))
        for line in tree:
            print("        " + line)


def main():
    blob = os.environ.get("YOUTUBETV_OAUTH", "")
    if not blob:
        print("YOUTUBETV_OAUTH not set; nothing to ask")
        return 0
    import smoke_test
    from smoke_test import epg
    smoke_test.sign_in(blob)
    client = smoke_test.STATE["client"]
    sections = (toggle_section,)
    if "--all" in sys.argv:
        sections = (follow_section, sidesheet_section, composite_section,
                    resume_section, toggle_section)
    for section in sections:
        try:
            section(client, epg)
        except Exception as exc:  # noqa: BLE001
            print("   %s: %s" % (section.__name__, type(exc).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
