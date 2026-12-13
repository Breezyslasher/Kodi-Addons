#!/usr/bin/env python3
"""Does Friendly TV ever say where intros and credits are? (Skip Buttons step 1.)

Usage:
    python3 probe_markers.py

The captures already answer this for one programme: a ``page/stream`` response
carries ``analyticsInfo``, ``count``, ``playerSettings``, ``sessionInfo``,
``streamStatus`` and ``streams``, and the only time-valued field in it is
``streamStatus.seekPositionInMillis`` -- a resume position, not a cue point.
See docs/frndlytv-protocol.md.

What a capture of an already-loaded single-page app cannot answer is whether
the *player* knows about marker fields that this particular programme simply
did not carry. That is what this probe is for, and it needs no account: the
web player's JavaScript is a public static asset. It fetches the bundle and
greps it for every spelling of intro / credits / cue point, and -- because
``playerSettings`` is a ``fieldCode``/``value`` list and ``startTime`` is the
only code ever captured -- enumerates the ``fieldCode`` literals the player
knows, which is the one place a second code would show up.

Read-only, fetches only public static assets, sends no credentials, prints
only. The cloud dev container cannot reach watch.frndlytv.com (the proxy
refuses CONNECT with 403); GitHub's runners can, which is why this runs there.
"""

import os
import re
import sys
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))

# The host is stated once, in lib/auth.py. It is read out of the file rather
# than imported, because lib/auth.py imports lib/kodiutils.py and so needs a
# running Kodi; this probe deliberately does not.
def _origin():
    fallback = "https://watch.frndlytv.com"
    try:
        with open(os.path.join(os.path.dirname(HERE), "lib", "auth.py"),
                  encoding="utf-8") as fh:
            m = re.search(r'^ORIGIN\s*=\s*["\'](https://[^"\']+)["\']',
                          fh.read(), re.M)
        return m.group(1) if m else fallback
    except OSError:
        return fallback


SITE = _origin()
# A generic client name on purpose: nothing here identifies the person
# running it, and this probe sends no account details at all.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
MAX_ASSETS = 80

# Every spelling a player might use for the two boundaries, plus the
# neighbouring concepts (cue points, chapters, recaps, binge/up-next), plus
# the fields the captures *do* carry, so a hit on those confirms the grep is
# actually looking at player code and not at some unrelated chunk.
NEEDLES = (
    "introStart", "introEnd", "intro_st", "intro_et", "skipIntro", "SkipIntro",
    "skip_intro", "introDuration", "introMarker",
    "creditStart", "creditsStart", "endcredit", "endCredit", "skipCredits",
    "creditMarker", "outro", "recap", "skipRecap",
    "cuePoint", "cuepoint", "chapter", "markerType", "playbackMarker",
    # upNextVideo/nextVideosList, not "upNext": the identifier-boundary rule
    # means a needle has to be the whole identifier, and the site's own names
    # are the longer ones. The short spellings stay as negative probes.
    "binge", "upNextVideo", "nextVideosList", "upNext", "nextEpisode",
    "autoplayNext",
    "playerSettings", "fieldCode", "seekPositionInMillis", "streamPollKey",
)


def session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept": "*/*"})
    return s


def assets(s):
    """Every JavaScript asset the site's entry page leads to.

    Two layouts are tried because the site could be either: assets named
    directly in the HTML, and a webpack chunk map inside an entry bundle
    (``"static/js/" + id + "." + hash + ".chunk.js"``), which is how a
    create-react-app build lazy-loads the player.
    """
    r = s.get(SITE, timeout=30)
    print("== %s -> http %d, %d bytes of HTML" % (SITE, r.status_code,
                                                  len(r.content)))
    html = r.text
    found, seen = [], set()

    def add(url):
        url = urllib.parse.urljoin(SITE, url.strip())
        if url.startswith(("http://", "https://")) and url not in seen:
            seen.add(url)
            found.append(url)

    for m in re.finditer(r'<script[^>]+src=["\']([^"\']+)["\']', html, re.I):
        add(m.group(1))
    for m in re.finditer(r'["\']([\w./-]*static/[\w./-]+\.js)["\']', html):
        add(m.group(1))
    print("   entry scripts named in the HTML: %d" % len(found))
    if not found:
        head = re.sub(r"\s+", " ", html[:1200])
        print("   no <script src> at all; first 1200 chars of the page:")
        print("   " + head)

    # Pull further chunks out of the entry bundles.
    entries = list(found)
    for url in entries:
        try:
            body = s.get(url, timeout=60).text
        except requests.RequestException as exc:
            print("   ! %s: %s" % (url, exc))
            continue
        before = len(found)
        for m in re.finditer(r'["\']([\w./-]*static/[\w./-]+\.js)["\']', body):
            add(m.group(1))
        # The webpack chunk map: a prefix template plus an id -> hash table.
        prefix = re.search(r'["\']((?:[\w./-]*/)?static/js/)["\']', body)
        if prefix:
            for table in re.finditer(r"\{((?:\d+:\"[0-9a-f]{4,}\",?){2,})\}",
                                     body):
                for cid, chash in re.findall(r'(\d+):"([0-9a-f]{4,})"',
                                             table.group(1)):
                    add("%s%s.%s.chunk.js" % (prefix.group(1), cid, chash))
        if len(found) > before:
            print("   %s -> %d more chunk(s)" % (url.rsplit("/", 1)[-1],
                                                 len(found) - before))
    return found[:MAX_ASSETS]


def site_code(body):
    """Is this the site's own code, or a third-party library it bundles?

    Worth telling apart: the JW Player bundle supports chapters generically,
    which is the library's capability and not something Friendly TV sends. The
    site's own code is the code that knows the service's API.
    """
    return ("revlet" in body) or ("frndlytv" in body)


def grep(s, urls):
    print("\n== grepping %d asset(s) for marker fields ==" % len(urls))
    hits = {}
    in_site_code = set()
    total = 0
    for url in urls:
        try:
            body = s.get(url, timeout=60).text
        except requests.RequestException as exc:
            print("  ! %s: %s" % (url, exc))
            continue
        total += len(body)
        mine = site_code(body)
        for needle in NEEDLES:
            # Identifier boundaries, not a bare substring: searching for
            # "outro" plainly matches the middle of "outrodRes" inside a
            # minified string blob, which is how the first run of this probe
            # talked itself into a hit that was not there.
            pat = r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(needle)
            for i in [m.start() for m in re.finditer(pat, body)]:
                hits.setdefault(needle, [])
                if mine:
                    in_site_code.add(needle)
                if len(hits[needle]) < 3:
                    ctx = " ".join(body[max(0, i - 150):i + 350].split())
                    hits[needle].append(
                        ("%s%s" % (url.rsplit("/", 1)[-1],
                                   "" if mine else " [third-party]"), ctx))
    print("  fetched %.1f KB of JavaScript" % (total / 1024.0))
    print()
    for needle in NEEDLES:
        got = hits.get(needle)
        if not got:
            print("  [%s] not found" % needle)
            continue
        print("  [%s] %d shown" % (needle, len(got)))
        for name, ctx in got:
            print("      (%s) %s" % (name, ctx))
    return hits, in_site_code


def field_codes(s, urls):
    """Which ``fieldCode`` values does the player know?

    ``playerSettings`` is a list of ``{fieldCode, value}`` and ``startTime`` is
    the only code any capture has shown. If the player reads others, their
    names are string literals near the word, so this is where a skip marker
    delivered that way would be visible.
    """
    print("\n== fieldCode literals ==")
    codes = set()
    for url in urls:
        try:
            body = s.get(url, timeout=60).text
        except requests.RequestException:
            continue
        for m in re.finditer(r"fieldCode", body):
            window = body[max(0, m.start() - 400):m.start() + 400]
            codes.update(re.findall(r'["\']([a-zA-Z][a-zA-Z0-9_]{2,40})["\']',
                                    window))
    noise = {"fieldCode", "value", "string", "object", "undefined", "function",
             "default", "length", "prototype", "constructor"}
    codes -= noise
    if codes:
        print("  %d candidate literal(s) near fieldCode:" % len(codes))
        print("  " + ", ".join(sorted(codes)))
    else:
        print("  the word fieldCode does not appear in the fetched assets")


def main():
    s = session()
    try:
        urls = assets(s)
    except requests.RequestException as exc:
        print("could not reach %s: %s" % (SITE, exc))
        return 0
    if not urls:
        print("\nno JavaScript assets found -- nothing to grep")
        return 0
    print("\n== assets ==")
    for u in urls:
        print("  " + u)
    hits, in_site_code = grep(s, urls)
    field_codes(s, urls)

    # Only an intro/credits identifier counts here. The rest of NEEDLES are
    # controls: fields the captures already show (so a hit on them proves the
    # grep is reading player code), and the neighbouring features that are not
    # skip markers -- Up Next, and the chapter support any JW Player build has.
    CONTROLS = ("playerSettings", "fieldCode", "seekPositionInMillis",
                "streamPollKey", "upNextVideo", "nextVideosList", "upNext",
                "nextEpisode", "autoplayNext", "binge", "markerType",
                "chapter")
    markers = [n for n in NEEDLES
               if n in in_site_code and n not in CONTROLS]
    elsewhere = [n for n in NEEDLES
                 if n in hits and n not in in_site_code and n not in CONTROLS]
    print("\n== verdict ==")
    if markers:
        print("  the site's own code mentions: %s" % ", ".join(markers))
        print("  -> worth a credentialed API sweep to see which titles carry")
        print("     them; the captured page/stream for one programme did not.")
    else:
        print("  no intro/credits/cue-point identifier appears in the site's")
        print("  own code, which agrees with the captures: Friendly TV sends")
        print("  no skip markers. Skip Intro / Skip Credits cannot be built")
        print("  against this service without guessing at offsets.")
        if elsewhere:
            print("  (seen only in bundled third-party code, which says")
            print("   nothing about the service: %s)" % ", ".join(elsewhere))
    controls_seen = [n for n in CONTROLS if n in in_site_code]
    print("  grep reached the site's own player code: %s"
          % (", ".join(controls_seen) if controls_seen
             else "NO -- treat the above as inconclusive"))
    print("\nDONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
