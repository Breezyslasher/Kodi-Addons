#!/usr/bin/env python3
"""Recon, part five: Adult Swim's public NGTV appId (the website ships it to
every browser), then the tokenised stream: does it play, and is it clear,
AES-128 or DRM? Also one live stream. Never fails."""
import json
import re
import sys
import traceback
import urllib.parse

import requests

sys.stderr = sys.stdout
BASE = "https://www.adultswim.com"
MID = "901bd0dbc058f43de3e2e72e92c1a9ebfac0709a"   # 12 oz. Mouse S1E1, from part four
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                  "Origin": BASE, "Referer": BASE + "/"})

try:
    texts = {}
    for page in ("/videos/12-oz-mouse/hired", "/streams/rick-and-morty"):
        h = S.get(BASE + page, timeout=25).text
        texts[page] = h
        for src in re.findall(r'<script[^>]+src="([^"]+)"', h):
            u = urllib.parse.urljoin(BASE, src)
            if u not in texts:
                try:
                    texts[u] = S.get(u, timeout=25).text
                except Exception:
                    pass
        # Next.js chunks referenced from the build manifest.
    cands = set()
    for name, t in texts.items():
        for m in re.finditer(r'appI[dD]["\']?\s*[:=]\s*["\']([^"\'${}]{8,})["\']', t):
            cands.add(m.group(1))
            print("[%s] appId= %s ...%s..." % (name.rsplit("/", 1)[-1][:30], m.group(1)[:80],
                  re.sub(r"\s+", " ", t[max(0, m.start() - 150):m.end() + 60])))
        for m in re.finditer(r'eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}', t):
            cands.add(m.group(0))
            print("[%s] JWT %s ...%s..." % (name.rsplit("/", 1)[-1][:30], m.group(0)[:60],
                  re.sub(r"\s+", " ", t[max(0, m.start() - 200):m.start()])))
        for m in list(re.finditer(r'ngtv|NGTV', t))[:3]:
            print("[%s ngtv] ...%s..." % (name.rsplit("/", 1)[-1][:30],
                  re.sub(r"\s+", " ", t[max(0, m.start() - 150):m.end() + 150])))
    print("\nappId candidates:", [c[:40] for c in cands])

    media = S.get("https://medium.ngtv.io/media/%s/desktop" % MID, timeout=25).json()
    st = media["media"]["desktop"]["unprotected"] if "unprotected" in media["media"]["desktop"] else \
        list(media["media"]["desktop"].values())[0]
    print("desktop stream kinds:", list(media["media"]["desktop"]))
    url = st.get("secureUrl") or st.get("url")
    secure = re.sub(r"[^/]+$", "*", urllib.parse.urlsplit(url).path)
    for c in sorted(cands):
        t = S.get("https://token.ngtv.io/token/token_spe",
                  params={"path": secure, "videoId": MID, "appId": c}, timeout=25)
        print("\ntoken_spe appId=%s -> %s %s" % (c[:30], t.status_code, t.text[:300]))
        m = re.search(r"<token>([^<]+)</token>", t.text) or re.search(r'"token"\s*:\s*"([^"]+)"', t.text)
        if not m:
            continue
        play = url + ("&" if "?" in url else "?") + "hdnts=" + m.group(1)
        r = S.get(play, timeout=20)
        print("PLAY", r.status_code, "variants=%d" % r.text.count("#EXT-X-STREAM-INF"))
        print(r.text[:900])
        var = [l for l in r.text.splitlines() if l and not l.startswith("#")]
        if var:
            vu = urllib.parse.urljoin(r.url, var[0])
            vr = S.get(vu, timeout=20)
            print("variant", vr.status_code, "segs=%d" % vr.text.count("#EXTINF"),
                  "keys=%s" % sorted(set(re.findall(r"#EXT-X-KEY:METHOD=[A-Z0-9-]+", vr.text))),
                  "map=%s" % re.findall(r"#EXT-X-MAP[^\n]*", vr.text)[:1])
            print(vr.text[:700])
        break

    # One live stream: its media JSON.
    for sid in ("jqX79_YeQkm3I9kHJYGAXA", "5801264b1bb9661440d5f845"):
        for u in ("https://medium.ngtv.io/media/%s/desktop" % sid,
                  BASE + "/api/vod-to-live/streams/%s" % sid, BASE + "/api/shows/v1/videos/%s?fields=stream" % sid):
            r = S.get(u, timeout=25)
            print("\nLIVE", u, r.status_code, r.text[:700])
except Exception:
    traceback.print_exc()
