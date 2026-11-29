#!/usr/bin/env python3
"""Fawesome live TV, as the Android TV app (19.7) gets it -- check the notes
read off the APK against the live server.

Usage:
    python3 probe_livetv.py

App ids (GlobalObject.initApis): appId 7, siteId 1285, auth-token 1216525,
version sv6.0, deviceId = 16 hex chars; base https://rapi.ifood.tv/, no
custom headers. Walks root -> the Live TV entry -> its rows (row_type live)
-> channels (feed_type live), then for a few channels fills the stream URL
macros and fetches the playlist, and fetches the EPG. About 40 requests.
Read-only; prints only; never fails the job.
"""

import json
import re
import sys
import urllib.parse
import uuid

import requests

BASE = "https://rapi.ifood.tv/"
DID = uuid.uuid4().hex[:16]
COMMON = {"appId": "7", "siteId": "1285", "auth-token": "1216525", "version": "sv6.0", "deviceId": DID}
UA = "okhttp/4.9.2"
s = requests.Session()
s.headers["User-Agent"] = UA
count = [0]


def get(url, **extra):
    count[0] += 1
    if not url.startswith("http"):
        url = BASE + url
    params = {k: v for k, v in COMMON.items() if k + "=" not in url}
    params.update(extra)
    r = s.get(url, params=params, timeout=20)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"_text": r.text[:300]}


def short(v, n=110):
    v = str(v)
    return v if len(v) <= n else v[:n] + "..."


def fill_macros(u):
    rep = {"[WURL:DEVICELANGUAGE]": "English", "[US_PRIVACY]": "1---", "[FT_US_PRIVACY]": "1---",
           "[WURL:NAME]": "Fawesome", "[WURL:BUNDLE]": "com.future.moviesByFawesomeAndroidTV",
           "[WURL:OPT]": "0", "[WURL:IFA]": str(uuid.uuid4()), "[FT_DID]": DID, "[WURL:IPX]": ""}
    for k, v in rep.items():
        u = u.replace(k, v)
    return re.sub(r"\[[A-Za-z_:]+\]", "", u).replace(" ", "%20")


def check_stream(ch):
    raw = ch.get("url") or ""
    url = fill_macros(raw)
    print("    stream raw : %s" % short(raw, 200))
    print("    macros     : %s" % sorted(set(re.findall(r"\[[A-Za-z_:]+\]", raw))))
    try:
        count[0] += 1
        r = s.get(url, timeout=20, allow_redirects=True)
    except Exception as exc:  # noqa: BLE001
        print("    stream GET : error %r" % (exc,))
        return
    body = r.text[:4000] if "mpegurl" in r.headers.get("content-type", "") or r.text.startswith("#EXTM3U") else ""
    print("    stream GET : %s %s final=%s" % (r.status_code, r.headers.get("content-type"), short(r.url, 120)))
    if not body:
        print("    body       : %r" % r.content[:120])
        return
    print("    EXT-X-KEY  : %s | variants=%d | media=%s" % (
        "yes " + short(re.search(r"#EXT-X-KEY[^\n]*", body).group(0), 80) if "#EXT-X-KEY" in body else "no",
        body.count("#EXT-X-STREAM-INF"), "#EXT-X-MEDIA" in body))
    print("    head       : %s" % " | ".join(body.splitlines()[:6]))
    var = [l for l in body.splitlines() if l and not l.startswith("#")]
    if var and "#EXT-X-STREAM-INF" in body:
        vu = urllib.parse.urljoin(r.url, var[0])
        count[0] += 1
        v = s.get(vu, timeout=20)
        print("    variant    : %s key=%s segs=%d %s" % (v.status_code, "#EXT-X-KEY" in v.text,
                                                        v.text.count("#EXTINF"), short(v.text[:160].replace("\n", " | "), 160)))


def check_epg(ch):
    eu = ch.get("epg_url")
    if not eu:
        print("    epg        : no epg_url")
        return
    try:
        count[0] += 1
        r = s.get(fill_macros(eu), timeout=20)
        data = r.json()
    except Exception as exc:  # noqa: BLE001
        print("    epg        : %s error %r" % (short(eu), exc))
        return
    print("    epg        : %s %s type=%s keys=%s" % (r.status_code, short(eu, 90), ch.get("epg_type"),
                                                     list(data)[:8] if isinstance(data, dict) else type(data)))
    progs = (data.get("entities") or data.get("epg") or []) if isinstance(data, dict) else data
    print("    programmes : %d; first: %s" % (len(progs), short(json.dumps(progs[:2])[:600], 600)))
    if isinstance(data, dict) and data.get("channel"):
        print("    channel    : %s" % short(json.dumps(data["channel"]), 300))


def main():
    st, root = get("index.php")
    home = [c for c in root.get("channels") or [] if str(c.get("title") or c.get("name")).lower() == "home"]
    st, cat = get(home[0]["url"])
    row = [r for r in cat.get("channels") or [] if r.get("row_type") == "live"][0]
    print("live row: %s url=%s" % (row.get("title") or row.get("name"), short(row.get("url"), 160)))
    lineup, page = [], 0
    while page < 15:
        st, vods = get(row["url"], **{"start-index": page})
        res = vods.get("results") or []
        if isinstance(res, dict):
            res = list(res.values())
        lineup += res
        print("  page %d: HTTP %s count=%s got=%d params=%s" % (page, st, vods.get("count"), len(res),
                                                              short(json.dumps(vods.get("params")), 160)))
        if not res or len(lineup) >= int(vods.get("count") or 0):
            break
        page += 1
    ids = [x.get("node_id") for x in lineup]
    print("channels: %d (unique %d)" % (len(lineup), len(set(ids))))
    tally = {}
    for x in lineup:
        k = "epg_type=%s drm=%s url=%s video_url=%s hls=%s" % (
            x.get("epg_type"), x.get("drm"), "set" if x.get("url") else "empty",
            "set" if x.get("video_url") else "empty", "set" if x.get("video_hls_url") else "empty")
        tally[k] = tally.get(k, 0) + 1
    for k, v in sorted(tally.items(), key=lambda kv: -kv[1]):
        print("  %3d  %s" % (v, k))
    print("  languages:", sorted(set(str(x.get("content_language")) for x in lineup)))
    print("  genres   :", sorted(set(str(x.get("primary_genre")) for x in lineup))[:30])
    x = lineup[0]
    print("  sample fields:", {k: short(x.get(k), 90) for k in (
        "title", "node_id", "actionkey", "actiontype", "type", "item_type", "video_url", "video_format",
        "tp_url", "ssaiName", "squareIcon", "main_picture", "content_logo", "primary_genre",
        "dynamic_image", "epg_url")})
    # One sample per epg_type: the EPG, its streamUrl, and the playlist
    seen = set()
    for x in lineup:
        et = str(x.get("epg_type"))
        if et in seen or len(seen) >= 4:
            continue
        seen.add(et)
        print("\n== %s (epg_type=%s)" % (x.get("title"), et))
        try:
            count[0] += 1
            r = s.get(x["epg_url"], timeout=20)
            data = r.json()
        except Exception as exc:  # noqa: BLE001
            print("    epg error %r" % (exc,))
            continue
        ch = data.get("channel") or {}
        epg = data.get("epg") or data.get("entities") or []
        print("    epg HTTP %s keys=%s programmes=%d channel keys=%s" % (
            r.status_code, list(data), len(epg), sorted(ch)))
        if epg:
            first, last = epg[0], epg[-1]
            print("    first: %s" % short(json.dumps(first), 400))
            if first.get("start_time"):
                import time
                print("    span : %s .. %s (now %s)" % (time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(first["start_time"]))),
                      time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(last["start_time"]) + int(last.get("duration") or 0))),
                      time.strftime("%Y-%m-%d %H:%M", time.gmtime())))
        su = ch.get("streamUrl") or x.get("url") or ""
        print("    streamUrl raw: %s" % su)
        check_stream({"url": su})
    print("\n%d requests. DONE" % count[0])


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  research only
        print("probe error: %r" % (exc,))
    sys.exit(0)
