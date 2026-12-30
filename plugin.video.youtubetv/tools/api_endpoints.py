#!/usr/bin/env python3
"""Every InnerTube endpoint YouTube TV uses, and which ones the add-on does not.

Three lists, put side by side:

1. **The TV app's code** (public, no sign-in). www.youtube.com/tv, asked as
   a smart TV, serves the living-room app; its "kabuki" bundles name every
   ``/youtubei/v1/...`` path the app can call -- the same client family the
   add-on signs in as (TVHTML5 / TVHTML5_UNPLUGGED).
2. **What the service hands out** (signed in, YOUTUBETV_OAUTH). Every
   command in a page answer carries ``commandMetadata.webCommandMetadata``
   with the endpoint that performs it -- ``apiUrl``, or ``url`` for a few.
   The guide, Home and its pages, the Library, the networks, a search, a
   show, a film and ``next`` are walked, and each endpoint is listed with the
   command types that point at it and on which pages.
3. **What the add-on calls**, read from its own code: ``call("...")``,
   ``BASE + "..."`` and any literal ``youtubei/v1/...``.

Then every endpoint the add-on does not call is **probed, if and only if
its name says it only reads** -- a reading word such as ``get``, ``list`` or
``browse`` and no changing word -- with nothing but the client context. That answers
"does the TV client reach this at all", not "what does it hold": most answer
400 without their parameters, which still says the endpoint exists and
which argument it wants. Anything that could change the account -- record,
delete, like, subscribe, set, create, feedback and the rest -- is listed
and never called.

**Public output.** This runs on GitHub's runners and the repository is
public. It prints endpoint paths (public: they are in the app's own code),
command and key names, HTTP statuses and Google's error status words; never
a title, an id, a token, a url parameter or a response value.

    YOUTUBETV_OAUTH='{"client_id":...}' python3 plugin.video.youtubetv/tools/api_endpoints.py
"""

import collections
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import requests  # noqa: E402

TV_PAGE = "https://www.youtube.com/tv"
# A living-room client: anything else gets a "not supported" page with no
# app in it.
TV_UA = ("Mozilla/5.0 (Linux armeabi-v7a; Android 9) Cobalt/23.lts.4.308271-gold "
         "(unlike Gecko) v8/8.8.278.17-jit gles Starboard/14, "
         "SystemIntegratorName_ChipsetModelNumber_2020/FirmwareVersion "
         "(Sony, BRAVIA 4K, Wired)")
_PATH = re.compile(r"/youtubei/v1/([A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*)")
_BUNDLE = re.compile(r"/s/_/kabuki/_/js/[^\"'\s\\]+")
# What a name says, word by word (split on "_" and "/"). A read-only word
# with no changing word gets probed; a changing word means never called; a
# name with neither is reported and left alone.
_READS = {"get", "list", "accounts", "next", "browse", "search", "suggest",
          "guide", "resolve", "transcript", "offers", "details", "menu",
          "count", "form"}
_CHANGES = {"record", "delete", "remove", "add", "create", "set", "update",
            "edit", "like", "dislike", "removelike", "subscribe",
            "unsubscribe", "feedback", "log", "event", "share", "flag",
            "report", "purchase", "buy", "block", "mark", "clear", "upload",
            "dismiss", "hide", "save", "rate", "send", "ack", "join", "leave",
            "pin", "unpin", "modify", "change", "redeem", "cancel", "pause",
            "resume", "stats", "ping", "heartbeat", "attestation", "register",
            "unregister", "sign", "token", "license", "drm", "handoff",
            "transaction", "commerce", "action", "perform", "submit", "watch",
            "reminder", "preference", "blacklist", "upsell", "cart", "flow",
            "selector", "survey", "welcome", "streaming"}


def kind_of(path):
    """"reads", "changes" or "unknown", from the words in the name."""
    words = set(re.split(r"[_/]", path.lower()))
    if words & _CHANGES:
        return "changes"
    if words & _READS:
        return "reads"
    return "unknown"


def tv_app_endpoints(session=None):
    """{path: [bundles it appears in]} from the TV app's own code."""
    session = session or requests.Session()
    headers = {"User-Agent": TV_UA}
    page = session.get(TV_PAGE, headers=headers, timeout=30)
    found = collections.defaultdict(set)
    bundles = sorted(set(m.replace("\\u003d", "=").replace("\\u0026", "&")
                         for m in _BUNDLE.findall(page.text or "")))
    print("== the TV app: %s -> HTTP %d, %d bundle(s)"
          % (TV_PAGE, page.status_code, len(bundles)))
    for path in _PATH.findall(page.text or ""):
        found[path].add("page")
    for number, bundle in enumerate(bundles, 1):
        try:
            reply = session.get("https://www.youtube.com" + bundle,
                                headers=headers, timeout=60)
        except requests.RequestException as exc:
            print("   bundle %d: %s" % (number, type(exc).__name__))
            continue
        module = re.search(r"/m=([^/?]+)", bundle)
        name = module.group(1) if module else "bundle %d" % number
        paths = set(_PATH.findall(reply.text or ""))
        print("   bundle %s -> HTTP %d, %d KB, %d endpoint path(s)"
              % (name, reply.status_code, len(reply.content) // 1024, len(paths)))
        for path in paths:
            found[path].add(name)
    return found


def addon_endpoints():
    """Endpoints the add-on's own code calls."""
    used = set()
    for root, _dirs, names in os.walk(ADDON):
        if "/vendor" in root or "/tools" in root or "/docs" in root:
            continue
        for name in names:
            if not name.endswith(".py"):
                continue
            with open(os.path.join(root, name), encoding="utf-8") as handle:
                text = handle.read()
            used.update(re.findall(r'\.call\(\s*"([a-z_/]+)"', text))
            # Through a helper that passes its first argument on to call():
            # start_dvr and stop_dvr go through _dvr("start_dvr", ...).
            used.update(re.findall(r'self\._[a-z]\w*\(\s*"([a-z]+_[a-z_]+)"\s*,',
                                   text))
            used.update(re.findall(r'BASE\s*\+\s*"([a-z_/]+)"', text))
            used.update(_PATH.findall(text))
    return used


def _command_endpoints(node, found, page, holder=None):
    """Walk an answer: every endpoint a command points at, by command type."""
    if isinstance(node, dict):
        meta = (node.get("commandMetadata") or {}).get("webCommandMetadata")
        if isinstance(meta, dict):
            for key in ("apiUrl", "url"):
                value = meta.get(key)
                if isinstance(value, str):
                    hit = _PATH.match(value.split("?", 1)[0])
                    if hit:
                        kinds = [k for k in node if k.endswith(
                            ("Endpoint", "Command", "Action"))] or [holder or "?"]
                        for kind in kinds:
                            found[hit.group(1)][kind].add(page)
        for key, value in node.items():
            _command_endpoints(value, found, page,
                               key if key.endswith(("Endpoint", "Command",
                                                    "Action")) else holder)
    elif isinstance(node, list):
        for value in node:
            _command_endpoints(value, found, page, holder)


_GENERIC_FIELDS = {"params", "id", "browseId", "videoId", "clickTrackingParams",
                   "commandMetadata", "trackingParams", "loggingContext",
                   "playlistId", "url", "target", "canonicalBaseUrl"}


def _commands(node, found, page):
    """Every command in an answer: type -> {"count", "pages", "fields"}."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key.endswith(("Endpoint", "Command", "Action")) and isinstance(value, dict):
                entry = found.setdefault(key, {"count": 0, "pages": set(),
                                               "fields": set()})
                entry["count"] += 1
                entry["pages"].add(page)
                entry["fields"].update(k for k in value if k not in _GENERIC_FIELDS)
            _commands(value, found, page)
    elif isinstance(node, list):
        for value in node:
            _commands(value, found, page)


def addon_words():
    """Every identifier in the add-on's own code."""
    words = set()
    for root, _dirs, names in os.walk(ADDON):
        if "/vendor" in root or "/tools" in root or "/docs" in root:
            continue
        for name in names:
            if name.endswith(".py"):
                with open(os.path.join(root, name), encoding="utf-8") as handle:
                    words.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", handle.read()))
    return words


COMMANDS = {}


def served_endpoints(client):
    """{path: {command type: {pages}}} from the answers a signed-in TV gets."""
    from smoke_test import epg
    found = collections.defaultdict(lambda: collections.defaultdict(set))
    pages = []

    def ask(label, fetch):
        try:
            response = fetch()
        except Exception as exc:  # noqa: BLE001
            print("   %-28s %s" % (label, type(exc).__name__))
            return None
        pages.append(label)
        _command_endpoints(response, found, label)
        _commands(response, COMMANDS, label)
        return response

    guide = ask("guide", lambda: client.epg(hours=2))
    home = ask("home", client.home)
    token = epg.page_continuation(home) if home else None
    for number in (2, 3):
        if not token:
            break
        nxt = ask("home page %d" % number,
                  lambda token=token: client.continuation(token))
        token = epg.page_continuation(nxt) if nxt else None
    ask("library", client.library)
    networks = ask("networks", client.networks)
    ask("search", lambda: client.search("news"))
    ask("suggest", lambda: client.call("suggest", {"input": "new"}))

    # One page of each kind something on Home or the networks leads to, and
    # `next` for something live and something on demand.
    browse_ids, video_ids = [], []
    for response in (home, networks):
        for item in (epg.any_rows(response) if response else []):
            for entry in item.items[:6]:
                if entry.browse_id and len(browse_ids) < 6:
                    browse_ids.append(entry.browse_id)
                if entry.video_id and len(video_ids) < 2:
                    video_ids.append(entry.video_id)
    for station in (epg.parse_epg(guide) if guide else [])[:1]:
        for airing in station.airings[:1]:
            if airing.video_id:
                video_ids.append(airing.video_id)
    for number, browse_id in enumerate(dict.fromkeys(browse_ids), 1):
        ask("a title page (%d)" % number,
            lambda browse_id=browse_id: client.browse(browse_id))
    for number, video_id in enumerate(dict.fromkeys(video_ids), 1):
        ask("next (%d)" % number,
            lambda video_id=video_id: client.call("next", {"videoId": video_id}))
    print("   walked %d answer(s)" % len(pages))
    return found


def probe(client, path):
    """(HTTP status, what came back) for one bare call -- names only."""
    from smoke_test import api
    session = client.session
    try:
        reply = session.post(api.BASE + path, params={"alt": "json"},
                             json={"context": api.context(
                                 client_name=client.client_name)},
                             headers=client._headers(None), timeout=20)
    except requests.RequestException as exc:
        return None, type(exc).__name__
    try:
        body = reply.json()
    except ValueError:
        return reply.status_code, "not JSON"
    if reply.status_code == 200:
        return 200, "keys: " + ", ".join(sorted(body)[:10])
    error = body.get("error") or {}
    words = error.get("status") or ""
    fields = [d.get("fieldViolations") for d in error.get("details") or []
              if isinstance(d, dict) and d.get("fieldViolations")]
    named = sorted({v.get("field") for group in fields for v in group
                    if isinstance(v, dict) and v.get("field")})
    return reply.status_code, words + (" wants: %s" % ", ".join(named)
                                        if named else "")


def main():
    used = addon_endpoints()
    print("== the add-on calls %d endpoint(s): %s"
          % (len(used), ", ".join(sorted(used))))

    try:
        app = tv_app_endpoints()
    except requests.RequestException as exc:
        print("== the TV app could not be fetched: %s" % type(exc).__name__)
        app = {}

    served = {}
    client = None
    blob = os.environ.get("YOUTUBETV_OAUTH", "")
    if blob:
        import smoke_test
        print("\n== what a signed-in TV is handed")
        smoke_test.sign_in(blob)
        client = smoke_test.STATE["client"]
        served = served_endpoints(client)
    else:
        print("\n== YOUTUBETV_OAUTH not set: no signed-in answers, no probes")

    every = sorted(set(app) | set(served) | used)
    print("\n== every endpoint (%d): app = in the TV app's code; served = a "
          "command on a page points at it" % len(every))
    print("   %-44s %-5s %-6s %-6s %s" % ("endpoint", "app", "served", "add-on",
                                         "commands that point at it"))
    for path in every:
        kinds = served.get(path) or {}
        print("   %-44s %-5s %-6s %-6s %s"
              % (path, "yes" if path in app else "",
                 "yes" if path in served else "",
                 "USES" if path in used else "-",
                 ", ".join("%s (%d page%s)" % (k, len(v), "" if len(v) == 1 else "s")
                           for k, v in sorted(kinds.items()))[:200]))

    if COMMANDS:
        words = addon_words()
        print("\n== every command on a signed-in TV's pages (%d): the TV client's "
              "answers name the action, not the endpoint" % len(COMMANDS))
        print("   %-44s %-6s %-8s %-5s %s" % ("command", "count", "add-on",
                                              "pages", "fields inside it"))
        for name, entry in sorted(COMMANDS.items(),
                                  key=lambda i: (-i[1]["count"], i[0])):
            fields = sorted(entry["fields"])
            handled = name in words or any(f in words for f in fields)
            print("   %-44s %-6d %-8s %-5d %s"
                  % (name, entry["count"], "reads" if handled else "-",
                     len(entry["pages"]), ", ".join(fields)[:120]))

    unused = [p for p in every if p not in used]
    print("\n== not used by the add-on: %d" % len(unused))
    for path in unused:
        kind = kind_of(path)
        if kind == "changes":
            print("   %-44s not called: its name says it changes something"
                  % path)
        elif kind == "unknown":
            print("   %-44s not called: its name does not say it only reads"
                  % path)
        elif client is None:
            print("   %-44s read-only by name; not probed (no sign-in)" % path)
        else:
            status, said = probe(client, path)
            print("   %-44s probed: HTTP %s %s" % (path, status, said))
    return 0


if __name__ == "__main__":
    sys.exit(main())
