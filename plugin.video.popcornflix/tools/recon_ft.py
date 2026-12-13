#!/usr/bin/env python3
"""Recon, part two: popcornflix.com is now a Future Today site (siteId 1518).

Reads its config_<siteId>.json for the public client ids, then drives the
Future Today API client shared by the Fawesome / iFood.tv add-ons with
Popcornflix's constants: sections, rows, a feed page, a show, search, a title's
detail and its stream. Prints what it sees. Never fails.
"""
import importlib.util
import json
import os
import re
import sys
import traceback

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SITE = "https://popcornflix.com/"
SITE_ID = "1518"

spec = importlib.util.spec_from_file_location(
    "ftapi", os.path.join(REPO, "plugin.video.popcornflix", "lib", "api.py"))
ft = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ft)

S = requests.Session()
S.headers.update({"User-Agent": ft.UA, "Referer": SITE, "Origin": SITE.rstrip("/")})
home = S.get(SITE, timeout=20).text
build = re.search(r"new/(v\d+)/assets", home).group(1)
print("build", build)
for m in re.finditer(r"(siteId|site_id|appId|app_id|platform_id|auth-token)\W{1,4}([\w-]+)", home):
    print("home html:", m.group(0))

cfg = {}
for name in ("config_%s.json" % SITE_ID, "config.json", "config_1.json"):
    url = SITE + "home/new/%s/assets/data/%s" % (build, name)
    r = S.get(url, timeout=20)
    print("\n===", url, r.status_code, len(r.content))
    if r.ok:
        try:
            j = r.json()
            print(json.dumps(j, indent=1)[:5000])
            if name.startswith("config_%s" % SITE_ID):
                cfg = j
        except Exception:
            print(r.text[:800])

js = S.get(SITE + "home/new/%s/assets/js/iptv-main.js?ver=1220" % build, timeout=30).text
for kw in ("popcornflix", "1518", "appId", "platform_id", "getQueuelist", "liveChannel", "epg"):
    for m in list(re.finditer(re.escape(kw), js))[:3]:
        print("[js %s] ...%s..." % (kw, js[max(0, m.start() - 160):m.end() + 160].replace("\n", " ")))


def find(d, *keys):
    if isinstance(d, dict):
        for k, v in d.items():
            if k in keys and isinstance(v, (str, int)):
                return str(v)
        for v in d.values():
            r = find(v, *keys)
            if r:
                return r
    return None


ft.SITE = ft.PLAYER = SITE
ft.SITE_ID = SITE_ID
ft.APP_ID = find(cfg, "app_id", "appId") or ft.APP_ID
ft.PLATFORM_ID = find(cfg, "platform_id", "auth_token") or ft.PLATFORM_ID
ft.FALLBACK_BUILD = build
print("\nusing APP_ID=%s SITE_ID=%s PLATFORM_ID=%s" % (ft.APP_ID, ft.SITE_ID, ft.PLATFORM_ID))

api = ft.FtApi("popcornflix-recon-0001", log=print)


def step(label, fn):
    print("\n##### " + label)
    try:
        return fn()
    except Exception:
        traceback.print_exc()
        return None


def brief(it):
    keys = ("title", "name", "node_id", "url", "video_hls_url", "video_url", "video_format",
            "drm", "season", "episode", "series_name", "runtime", "content_genre")
    return {k: it.get(k) for k in keys if it.get(k)}


raw = step("index.php raw", lambda: api._get("index.php", {"parent": "home"}))
if raw:
    print(json.dumps(raw, indent=1)[:4000])
secs = step("sections", api.sections) or []
print(json.dumps(secs, indent=1))
all_feed_urls = set()
first_show = first_video = None
for sec in secs[:8]:
    rows = step("rows of %s" % sec["name"],
                lambda: api.rows(url=sec["url"]) if sec["url"] else api.rows(parent=sec["name"])) or []
    raw_rows = step("raw rows of %s" % sec["name"], lambda: api._get(sec["url"]) if sec["url"] else
                    api._get("sub-categories.php", {"parent": sec["name"]}))
    if raw_rows:
        for ch in raw_rows.get("channels") or []:
            u = ch.get("url") or ""
            all_feed_urls.add(u.split("?")[0].rsplit("/", 1)[-1])
    print(" rows:", [(r["name"], r["url"][:140]) for r in rows[:12]])
    for row in rows[:2]:
        items, more = step("feed %s" % row["name"], lambda: api.feed(row["url"])) or ([], False)
        print(" items=%d more=%s" % (len(items), more))
        for it in items[:4]:
            print("  ", ft.kind(it), json.dumps(brief(it))[:400])
            if ft.kind(it) == "video" and not first_video:
                first_video = it
            if ft.kind(it) == "folder" and not first_show:
                first_show = it
print("\nfeed files seen in rows:", sorted(all_feed_urls))

if first_show:
    res = step("series %s" % first_show.get("title"), lambda: api.series(first_show["url"]))
    if res:
        show, seasons, items = res
        print(" showdetails keys", list(show)[:30], "seasons", len(seasons), "items", len(items))
        for s in seasons[:3]:
            print("  season", json.dumps(s)[:300])
        if seasons:
            eps, more = step("season 1", lambda: api.feed(seasons[0].get("feed") or seasons[0].get("url"))) or ([], 0)
            for e in eps[:3]:
                print("  ep", json.dumps(brief(e))[:400])
                first_video = first_video or e

found = step("search 'love'", lambda: api.search("love"))
if found:
    print(" results", len(found[0]), [brief(x).get("title") for x in found[0][:6]])
if first_video:
    d = step("detail %s" % first_video.get("node_id"), lambda: api.detail(first_video["node_id"]))
    if d:
        print(json.dumps(d, indent=1)[:6000])
        url, k = ft.stream_for(d)
        print("stream_for ->", k, url)
        if url:
            r = S.get(url, timeout=20)
            print("stream answers", r.status_code, r.headers.get("content-type"), r.text[:400])
        print("markers", ft.skip_markers(d), "subs", ft.subtitle_tracks(d))
q = step("queue list", api.queue_list)
print(" queue:", q)
