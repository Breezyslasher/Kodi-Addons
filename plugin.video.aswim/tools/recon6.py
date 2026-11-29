#!/usr/bin/env python3
"""Recon, part six: drive lib/api.py end to end against the live site, then
work out what the segments and the AES key need (nothing, the playlist's
hdntl query, or its cookies) -- that decides the InputStream settings. Also
whether the live streams' turner.com URLs answer. Never fails."""
import os
import sys
import traceback
import urllib.parse

import requests

sys.stderr = sys.stdout
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lib.api import AdultSwim, UA  # noqa: E402

try:
    a = AdultSwim(log=print)
    shows = a.shows()
    print("shows:", len(shows))
    checked = 0
    for slug in ("/videos/rick-and-morty", "/videos/aqua-teen-hunger-force", "/videos/12-oz-mouse",
                 "/videos/robot-chicken", "/videos/smiling-friends"):
        eps = a.episodes(slug)
        allv = a.episodes(slug, free_only=False)
        print("\n%s: %d free of %d episodes" % (slug, len(eps), len(allv)))
        if not eps or checked >= 2:
            continue
        checked += 1
        ep = eps[0]
        print(" first free: S%sE%s %s (%s)" % (ep.get("seasonNumber"), ep.get("episodeNumber"), ep.get("title"), ep["id"]))
        for f in ("mediaid", "mediaID", "media_id", None):
            r = a.s.get("https://www.adultswim.com/api/shows/v1/videos/%s" % ep["id"],
                        params={"fields": f} if f else None, timeout=20)
            print("  fields=%s -> %s %s" % (f, r.status_code, r.text[:260]))
        url, media, _headers = a.stream(ep["id"])
        print(" stream:", url[:140])
        print(" variants:", list(media["media"]["desktop"]))
        sess = requests.Session()
        sess.headers["User-Agent"] = UA
        m = sess.get(url, timeout=20)
        print(" master", m.status_code, "cookies:", list(sess.cookies.keys()))
        var = [l for l in m.text.splitlines() if l and not l.startswith("#")]
        top = var[-1]
        vu = urllib.parse.urljoin(m.url, top)
        v = sess.get(vu, timeout=20)
        lines = v.text.splitlines()
        seg = next(l for l in lines if l and not l.startswith("#"))
        key = next((l.split('URI="')[1].split('"')[0] for l in lines if l.startswith("#EXT-X-KEY")), None)
        print(" variant", v.status_code, "cookies now:", list(sess.cookies.keys()), "seg:", seg, "key:", key)
        q = urllib.parse.urlsplit(vu).query
        for name, rel in (("segment", seg), ("key", key)):
            if not rel:
                continue
            plain = urllib.parse.urljoin(vu, rel)
            withq = plain + ("&" if "?" in plain else "?") + q if q else plain
            r1 = requests.get(plain.split("?")[0], headers={"User-Agent": UA}, timeout=20, stream=True)
            r2 = requests.get(withq, headers={"User-Agent": UA}, timeout=20, stream=True)
            r3 = sess.get(plain, timeout=20, stream=True)
            print("  %s: bare=%s  +variant-query=%s  +cookies=%s" % (name, r1.status_code, r2.status_code, r3.status_code))
        print(" master text:", m.text[:300].replace("\n", " | "))

    # Live streams: the api/shows/v1 asset URL.
    for sid in ("jqX79_YeQkm3I9kHJYGAXA", "C0o6M1oAT6Sm2SZ-wqWWaw"):
        j = a.s.get("https://www.adultswim.com/api/shows/v1/videos/%s" % sid,
                    params={"fields": "title,mediaid,stream"}, timeout=20).json()
        v = (j.get("data") or {}).get("video") or {}
        print("\nlive", v.get("title"), "mediaid:", v.get("mediaid"))
        for asset in ((v.get("stream") or {}).get("assets") or []):
            try:
                r = requests.get(asset["url"], timeout=15)
                print("  ", asset["url"], "->", r.status_code, r.text[:80])
            except Exception as e:
                print("  ", asset["url"], "-> ERR", type(e).__name__)
        if v.get("mediaid"):
            try:
                print("   media:", str(a.media(v["mediaid"]))[:600])
            except Exception as e:
                print("   media ERR", e)
except Exception:
    traceback.print_exc()
