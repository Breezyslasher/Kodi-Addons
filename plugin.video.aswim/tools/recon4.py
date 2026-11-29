#!/usr/bin/env python3
"""Recon, part four: the NGTV playback chain the website player uses.

  episode id -> NGTV media id (Adult Swim API / GraphQL)
  -> medium.ngtv.io media JSON (streams, captions)
  -> token.ngtv.io/token/token_spe (Akamai hdnts CDN token) for a stream path
  -> does the tokenised HLS play (variants, EXT-X-KEY)?
Also the site's appId and the /streams live channels. Never fails."""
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
                                "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                  "Origin": BASE, "Referer": BASE + "/"})
VID = "qgOWAF2iTT2r1ed58w3BvA"          # 12 oz. Mouse S1E1 "Hired", auth false


def show(label, r, n=1500):
    print("\n=== %s -> %s %s len=%d" % (label, r.status_code, r.headers.get("content-type"), len(r.content)))
    try:
        print(json.dumps(r.json(), indent=1)[:n])
        return r.json()
    except Exception:
        print(r.text[:n])


def ctx(text, kw, n=3, w=250, label=""):
    for m in list(re.finditer(kw, text))[:n]:
        print("  [%s %s] ...%s..." % (label, kw, re.sub(r"\s+", " ", text[max(0, m.start() - w):m.end() + w])))


try:
    # appId and the metadata the player is configured with.
    page = S.get(BASE + "/videos/12-oz-mouse/hired", timeout=25).text
    ctx(page, r"appId|app_id|ngtvAppId|mediaID|mediaId", label="page")
    for src in re.findall(r'<script[^>]+src="([^"]+)"', page):
        if "_app" in src or "show%5D" in src or "scripts.js" in src:
            js = S.get(urllib.parse.urljoin(BASE, src), timeout=25).text
            ctx(js, r"appId[\"']?\s*[:=]\s*[\"'][^\"']+|mediaID|mediaId|medium\.ngtv|token_spe|graphql|/api/[a-z]",
                n=6, label=src.rsplit("/", 1)[-1][:25])

    # Media id: the old REST API with more fields, then GraphQL.
    mid = None
    for f in ("mediaid", "media_id", "mediaID", "title%2Cmediaid%2Cauth%2Cstream"):
        j = show("api v1 fields=" + f, S.get(BASE + "/api/shows/v1/videos/%s?fields=%s" % (VID, f), timeout=25), 600)
        d = ((j or {}).get("data") or {}).get("video") or {}
        mid = mid or d.get("mediaid") or d.get("media_id") or d.get("mediaID")
    q = '{video(id:"%s"){id title mediaID auth}}' % VID
    for ep in ("/api/search", "/api/graphql", "/graphql"):
        j = show("graphql " + ep, S.post(BASE + ep, json={"query": q}, timeout=25), 800)
        try:
            mid = mid or j["data"]["video"]["mediaID"]
        except Exception:
            pass
    print("\nMEDIA ID:", mid)

    if mid:
        media = None
        for u in ("https://medium.ngtv.io/media/%s/tv" % mid, "https://medium.ngtv.io/media/%s/desktop" % mid,
                  "https://medium.ngtv.io/v2/media/%s/desktop" % mid, "https://medium.ngtv.io/v2/media/%s/tv" % mid):
            j = show(u, S.get(u, timeout=25), 2500)
            if j and not media and isinstance(j, dict) and "media" in j:
                media = j
        streams = []
        def walk(o):
            if isinstance(o, dict):
                if "url" in o and isinstance(o["url"], str) and ".m3u8" in o["url"]:
                    streams.append(o)
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(media)
        print("\nstreams found:", [(s.get("secureUrl") or s.get("url"))[-80:] for s in streams][:10])
        for s in streams[:3]:
            url = s.get("secureUrl") or s.get("url")
            path = urllib.parse.urlsplit(url).path
            secure = re.sub(r"[^/]+$", "*", path)
            for params in ({"path": secure, "videoId": mid}, {"path": secure}, {"path": secure, "appId": ""}):
                t = show("token_spe %s" % params, S.get("https://token.ngtv.io/token/token_spe",
                                                        params=params, timeout=25), 800)
                tok = (((t or {}).get("auth") or {}).get("token"))
                if tok:
                    play = url + ("&" if "?" in url else "?") + "hdnts=" + tok
                    r = S.get(play, timeout=20)
                    print("PLAY", r.status_code, r.headers.get("content-type"),
                          "variants=%d" % r.text.count("#EXT-X-STREAM-INF"), "key=%s" % re.findall(r"#EXT-X-KEY[^\n]*", r.text)[:1])
                    print(r.text[:600])
                    var = [l for l in r.text.splitlines() if l and not l.startswith("#")]
                    if var:
                        vr = S.get(urllib.parse.urljoin(r.url, var[0]), timeout=20)
                        print("  variant", vr.status_code, "segs=%d" % vr.text.count("#EXTINF"),
                              "key=%s" % re.findall(r"#EXT-X-KEY[^\n]*", vr.text)[:1])
                    break
            r = S.get(url, timeout=20)
            print("WITHOUT TOKEN", r.status_code, r.text[:120])

    # Live streams.
    r = S.get(BASE + "/streams", timeout=25)
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>', r.text, re.S)
    red = json.loads(m.group(1)).get("props", {}).get("__REDUX_STATE__", {}) if m else {}
    print("\n/streams:", len(red.get("streams") or []))
    for s in (red.get("streams") or [])[:13]:
        print("  ", json.dumps(s)[:400])
except Exception:
    traceback.print_exc()
