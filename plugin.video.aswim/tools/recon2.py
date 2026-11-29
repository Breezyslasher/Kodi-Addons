#!/usr/bin/env python3
"""Recon, part two (compact): exactly where 4.0.0 breaks, and whether the
streams it finds play. Prints a short summary per step. Never fails."""
import json
import re
import sys
import traceback

import requests

sys.stderr = sys.stdout
BASE = "https://www.adultswim.com/"
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"})


def pj(html, strict=False):
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>', html, re.S)
    if not m and not strict:
        m = re.search(r'type="application/json">(.+?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def probe(url):
    try:
        r = S.get(url, timeout=20)
        t = r.text
        key = re.findall(r"#EXT-X-KEY:[^\n]*", t)
        print("    %s -> %s %s variants=%d key=%s" % (url[-70:], r.status_code, r.headers.get("content-type"),
                                                    t.count("#EXT-X-STREAM-INF"), key[:1]))
        if "#EXT-X-STREAM-INF" in t:
            var = [l for l in t.splitlines() if l and not l.startswith("#")]
            if var:
                v = requests.compat.urljoin(r.url, var[0])
                vr = S.get(v, timeout=20)
                print("      first variant %s -> %s key=%s segs=%d" % (
                    v[-60:], vr.status_code, re.findall(r"#EXT-X-KEY:[^\n]*", vr.text)[:1], vr.text.count("#EXTINF")))
        return r.status_code
    except Exception as e:
        print("    ERR", url, e)


try:
    # 1. 4.0.0's show list.
    r = S.get(BASE + "/videos", timeout=25)
    print("1. GET //videos ->", r.status_code, r.url)
    j = pj(r.text)                       # 4.0.0 takes the FIRST application/json script
    first = re.search(r'type="application/json">(.+?)</script>', r.text, re.S)
    print("   first JSON script starts:", first.group(1)[:200] if first else None)
    nd = pj(r.text, strict=True)
    pp = (nd or {}).get("props", {}).get("pageProps", {})
    print("   __NEXT_DATA__ pageProps keys:", list(pp)[:30])
    print("   props keys:", list((nd or {}).get("props", {}))[:30])
    shows = pp.get("shows")
    if shows is None:
        red = (nd or {}).get("props", {}).get("__REDUX_STATE__") or {}
        print("   __REDUX_STATE__ keys:", list(red))
        for k, v in red.items():
            if isinstance(v, (list, dict)) and len(v):
                print("     %s: %s %s" % (k, type(v).__name__, json.dumps(v)[:600]))
    else:
        print("   shows:", len(shows), [s.get("title") for s in shows[:10]])

    # 2. One show page (12-oz-mouse worked last time) and a popular one.
    for slug in ("videos/12-oz-mouse", "videos/rick-and-morty", "videos/aqua-teen-hunger-force"):
        r = S.get(BASE + slug, timeout=25)
        st = (pj(r.text) or {}).get("props", {}).get("pageProps", {}).get("__APOLLO_STATE__") or {}
        vids = [v for k, v in st.items() if k.startswith("Video:")]
        free = [v for v in vids if v.get("auth", True) is False]
        print("2. %s -> %s videos=%d free=%d types=%s" % (slug, r.status_code, len(vids), len(free),
                                                         sorted(set(v.get("type") for v in vids))))
        if free:
            vid = free[0]
            # 3. 4.0.0's stream call, and its filter.
            a = S.get(BASE + "api/shows/v1/videos/%s?fields=title%%2Ctype%%2Cduration%%2Ccollection_title"
                      "%%2Cposter%%2Cstream%%2Csegments%%2Ctitle_id" % vid["id"], timeout=25).json()
            assets = (((a.get("data") or {}).get("video") or {}).get("stream") or {}).get("assets") or []
            hls = [x["url"] for x in assets if x.get("mime_type") == "application/x-mpegURL"]
            pick = [u for u in hls if u.endswith("stream_full.m3u8") or u.endswith("/stream.m3u8")]
            print("3.  %s: hls=%d 4.0.0-picks=%s vtt=%s" % (vid.get("title"), len(hls), pick[:1],
                  [x["url"][-50:] for x in assets if x.get("mime_type") == "text/vtt"][:1]))
            for u in hls:
                probe(u)

    # 4. Live streams.
    r = S.get(BASE + "streams", timeout=25)
    red = (pj(r.text) or {}).get("props", {}).get("__REDUX_STATE__") or {}
    streams = red.get("streams") or []
    print("4. /streams ->", r.status_code, "streams:", len(streams))
    for s in streams[:13]:
        print("   ", json.dumps({k: s.get(k) for k in list(s)[:14]})[:500])
    mar = red.get("marathon") or {}
    for k, v in mar.items():
        print("   marathon", k, len(v), json.dumps(v[0])[:800] if v else None)
    stream_js = re.findall(r'<script[^>]+src="([^"]+)"', r.text)
    print("   scripts:", stream_js[:20])
except Exception:
    traceback.print_exc()
