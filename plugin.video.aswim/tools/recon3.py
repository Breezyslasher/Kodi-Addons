#!/usr/bin/env python3
"""Recon, part three: the show list at /videos, and how the website's own
player gets a playable stream now (the API's turner.com URLs are dead).
Never fails."""
import json
import re
import sys
import traceback
import urllib.parse

import requests

sys.stderr = sys.stdout
BASE = "https://www.adultswim.com"
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"})


def nd(html):
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else {}


def section(t):
    print("\n##### " + t)


try:
    section("1. /videos show list")
    r = S.get(BASE + "/videos", timeout=25)
    j = nd(r.text)
    pp = j.get("props", {}).get("pageProps", {})
    print("HTTP", r.status_code, "buildId", j.get("buildId"), "page", j.get("page"), "pageProps keys", list(pp)[:20])
    shows = pp.get("shows") or []
    print("shows:", len(shows), "first:", json.dumps(shows[0])[:600] if shows else None)
    print("titles:", [s.get("title") for s in shows][:80])

    section("2. one episode page")
    r = S.get(BASE + "/videos/12-oz-mouse", timeout=25)
    st = nd(r.text).get("props", {}).get("pageProps", {}).get("__APOLLO_STATE__") or {}
    vids = [v for k, v in st.items() if k.startswith("Video:")]
    v = next(x for x in vids if x.get("auth") is False)
    print("Video keys:", sorted(v))
    print(json.dumps(v)[:1500])
    other = sorted(set(k.split(":")[0] for k in st))
    print("Apollo object types:", other)
    ep_url = "%s/videos/%s/%s" % (BASE, v.get("collectionSlug"), v.get("slug"))
    r = S.get(ep_url, timeout=25)
    j = nd(r.text)
    print("episode page", ep_url, r.status_code, "page", j.get("page"))
    pp = j.get("props", {}).get("pageProps", {})
    print("pageProps keys:", list(pp))
    st = pp.get("__APOLLO_STATE__") or {}
    for k, val in st.items():
        if k.startswith("Video:") and val.get("slug") == v.get("slug"):
            print("full Video entry:", json.dumps(val)[:3000])
    for kw in ("mediaID", "mediaId", "media_id", "ngtv", "medium.", "token", "spe", "m3u8", "playlist", "appId",
               "turner.com", "cvp", "videoId", "auth"):
        hits = [m.start() for m in re.finditer(re.escape(kw), r.text)][:2]
        for h in hits:
            print("  [%s] ...%s..." % (kw, re.sub(r"\s+", " ", r.text[max(0, h - 200):h + 250])))

    section("3. the player's scripts")
    srcs = [urllib.parse.urljoin(BASE, s) for s in re.findall(r'<script[^>]+src="([^"]+)"', r.text)]
    print("scripts:", srcs)
    hosts = set()
    for s in srcs:
        try:
            js = S.get(s, timeout=25).text
        except Exception:
            continue
        for u in re.findall(r'https?://[a-zA-Z0-9.-]+(?:/[a-zA-Z0-9_./{}$:-]*)?', js):
            if re.search(r"ngtv|medium|token|media|stream|m3u8|play|video|turner|cdn|api", u, re.I):
                hosts.add(u)
        for kw in ("ngtv", "medium.ngtv", "/v2/media", "mediaToken", "accessToken", "getToken", "token?",
                   "playlist", "m3u8", "appId", "spe.", "tokenizer"):
            for m in list(re.finditer(re.escape(kw), js))[:2]:
                print("  [%s %s] ...%s..." % (s.rsplit("/", 1)[-1][:30], kw,
                                             re.sub(r"\s+", " ", js[max(0, m.start() - 220):m.end() + 220])))
    print("stream-ish URLs in scripts:", sorted(hosts)[:80])
except Exception:
    traceback.print_exc()
