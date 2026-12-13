#!/usr/bin/env python3
"""Recon for plugin.video.popcornflix: what does the live service answer today?

Probes every endpoint the imported 7.0.0 add-on calls (api.unreel.me), then
the popcornflix.com website itself: its HTML, its script bundles, and any API
hosts / paths found in them. Prints everything; the dev container cannot
reach these hosts, GitHub's runners can. Never fails.
"""
import json
import re
import sys
import urllib.parse

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept": "*/*"})


def show(label, url, body_chars=1500, **kw):
    print("\n=== %s\n%s" % (label, url))
    try:
        r = S.get(url, timeout=25, **kw)
    except Exception as e:
        print("ERROR %r" % e)
        return None
    print("HTTP %s  final=%s  type=%s  len=%d" % (
        r.status_code, r.url, r.headers.get("content-type"), len(r.content)))
    for h in ("server", "location", "x-powered-by", "cf-ray", "set-cookie"):
        if h in r.headers:
            print("  %s: %s" % (h, r.headers[h][:200]))
    try:
        j = r.json()
        if isinstance(j, dict):
            print("  json keys:", list(j.keys())[:40])
        elif isinstance(j, list):
            print("  json list len", len(j))
        print(json.dumps(j, indent=1)[:body_chars])
    except Exception:
        print(r.text[:body_chars])
    return r


OLD = [
    ("discover", "https://api.unreel.me/api/assets/5977ea0d32ef9f015341c987/discover?__site=popcornflix&__source=web&onlyEnabledChannels=true"),
    ("series", "https://api.unreel.me/v2/sites/popcornflix/channels/tv_shows_series/series?__site=popcornflix&__source=web&page=0&pageSize=80"),
    ("site", "https://api.unreel.me/v2/sites/popcornflix?__site=popcornflix&__source=web"),
    ("channels", "https://api.unreel.me/v2/sites/popcornflix/channels?__site=popcornflix&__source=web"),
]
for label, url in OLD:
    show("old:" + label, url)

pages = {}
for url in ("https://www.popcornflix.com/", "https://popcornflix.com/",
            "https://www.popcornflix.com/movies", "https://www.popcornflix.com/robots.txt",
            "https://www.popcornflix.com/sitemap.xml"):
    r = show("site", url, body_chars=4000)
    if r is not None and r.ok:
        pages[r.url] = r.text

hosts, paths, scripts = set(), set(), set()
for base, html in pages.items():
    for s in re.findall(r'<script[^>]+src="([^"]+)"', html):
        scripts.add(urllib.parse.urljoin(base, s))
    for m in re.findall(r'https?://[a-zA-Z0-9.-]+', html):
        hosts.add(m)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if m:
        print("\n=== __NEXT_DATA__ from", base)
        print(m.group(1)[:6000])
    for m in re.finditer(r'window\.__[A-Z_]+__\s*=\s*(.{0,3000})', html):
        print("\n=== window state from", base)
        print(m.group(1))

print("\n=== scripts:", len(scripts))
for s in sorted(scripts):
    print(" ", s)
for s in sorted(scripts)[:40]:
    try:
        js = S.get(s, timeout=25).text
    except Exception as e:
        print("ERR", s, e)
        continue
    for m in re.findall(r'https?://[a-zA-Z0-9.-]+(?:/[a-zA-Z0-9_./{}$-]*)?', js):
        hosts.add(m)
    for m in re.findall(r'["\'`](/(?:api|v\d)/[a-zA-Z0-9_./{}$-]+)', js):
        paths.add(m)
    for kw in ("unreel", "__site", "play-url", "apiKey", "api_key", "x-api-key", "graphql"):
        for m in re.finditer(re.escape(kw), js):
            print("[%s] %s ...%s..." % (s.rsplit('/', 1)[-1], kw,
                                        js[max(0, m.start() - 200):m.end() + 200].replace("\n", " ")))
            break

print("\n=== URLs/hosts seen")
for h in sorted(hosts):
    if not re.search(r'w3\.org|schema\.org|googleapis\.com/css|reactjs|github\.com', h):
        print(" ", h)
print("\n=== API-like paths seen")
for p in sorted(paths):
    print(" ", p)
