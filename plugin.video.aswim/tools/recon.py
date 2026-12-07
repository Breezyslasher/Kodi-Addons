#!/usr/bin/env python3
"""Recon for plugin.video.aswim: replays the three steps 4.0.0 takes against
the live adultswim.com, and shows what each returns now.

  1. /videos -> the page's JSON (<script type="application/json">):
     props.pageProps.shows[] {title, url, poster}
  2. a show page -> props.pageProps.__APOLLO_STATE__ "Video:*" entries with
     auth == False (the free episodes)
  3. api/shows/v1/videos/<id>?fields=...stream... -> data.video.stream.assets[]
     with an application/x-mpegURL url
Also looks at /streams (the 24/7 live channels). The dev container cannot
reach adultswim.com; GitHub's runners can. Never fails.
"""
import json
import re
import traceback

import requests

BASE = "https://www.adultswim.com/"
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"})


def get(path, **kw):
    url = path if path.startswith("http") else BASE + path.lstrip("/")
    r = S.get(url, timeout=25, **kw)
    print("\n=== GET %s -> HTTP %s final=%s type=%s len=%d" % (
        url, r.status_code, r.url, r.headers.get("content-type"), len(r.content)))
    return r


def page_json(html):
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>', html, re.S) or \
        re.search(r'type="application/json">(.+?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def keys(d, depth=0, maxd=3):
    if isinstance(d, dict) and depth < maxd:
        for k, v in list(d.items())[:40]:
            print("  " * depth + "- %s: %s" % (k, type(v).__name__ + (" len=%d" % len(v) if isinstance(v, (list, dict, str)) else "")))
            keys(v, depth + 1, maxd)


def step(label, fn):
    print("\n##### " + label)
    try:
        return fn()
    except Exception:
        traceback.print_exc()


show_url = None
video_ids = []


def one():
    global show_url
    r = get("videos")
    j = page_json(r.text)
    if not j:
        print("no JSON script on /videos; head:", r.text[:1500])
        return
    print("build:", j.get("buildId"), "page:", j.get("page"))
    keys(j.get("props", {}))
    shows = (j.get("props", {}).get("pageProps", {}) or {}).get("shows")
    print("4.0.0 path props.pageProps.shows:", type(shows).__name__, len(shows or []))
    if shows:
        print(json.dumps(shows[0], indent=1)[:1200])
        show_url = shows[0].get("url")
        for s in shows[:8]:
            print("  show", s.get("title"), s.get("url"))
    else:
        print(json.dumps(j.get("props"), indent=1)[:5000])


def two():
    global video_ids
    if not show_url:
        return
    r = get(show_url)
    j = page_json(r.text)
    if not j:
        print("no JSON on show page; head:", r.text[:1500])
        return
    pp = j.get("props", {}).get("pageProps", {})
    st = pp.get("__APOLLO_STATE__")
    print("pageProps keys:", list(pp)[:40], "apollo:", type(st).__name__, len(st or {}))
    if st:
        vids = [v for k, v in st.items() if k.startswith("Video:")]
        free = [v for v in vids if v.get("auth", True) is False]
        print("Video entries:", len(vids), "auth==False:", len(free))
        for v in (free or vids)[:3]:
            print(json.dumps(v, indent=1)[:1500])
        video_ids = [v.get("id") for v in (free or vids) if v.get("id")]
    else:
        print(json.dumps(pp, indent=1)[:5000])


def three():
    for vid in video_ids[:2]:
        r = get("api/shows/v1/videos/%s?fields=title%%2Ctype%%2Cduration%%2Ccollection_title%%2Cposter%%2Cstream"
                "%%2Csegments%%2Ctitle_id" % vid)
        try:
            j = r.json()
        except Exception:
            print(r.text[:1500])
            continue
        print(json.dumps(j, indent=1)[:4000])
        assets = (((j.get("data") or {}).get("video") or {}).get("stream") or {}).get("assets") or []
        for a in assets:
            print("  asset", a.get("mime_type"), a.get("url"))
            if a.get("mime_type") == "application/x-mpegURL":
                m = S.get(a["url"], timeout=20)
                print("    ->", m.status_code, m.headers.get("content-type"), m.text[:500])


def streams():
    r = get("streams")
    j = page_json(r.text)
    if j:
        keys(j.get("props", {}), maxd=4)
        print(json.dumps(j.get("props", {}).get("pageProps", {}), indent=1)[:5000])
    for kw in ("m3u8", "ngtv", "medium.", "turner", "warnermedia", "token", "appId", "auth"):
        for m in list(re.finditer(re.escape(kw), r.text))[:2]:
            print("[%s] ...%s..." % (kw, re.sub(r"\s+", " ", r.text[max(0, m.start() - 200):m.end() + 200])))


step("1. /videos show list", one)
step("2. show page episodes", two)
step("3. video stream", three)
step("4. /streams live channels", streams)
