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
    chans = root.get("channels") or []
    print("root: HTTP %s status=%s %d entries" % (st, root.get("status"), len(chans)))
    for c in chans:
        print("  - %-22s feed_type=%-10s actiontype=%-10s url=%s" % (
            short(c.get("title") or c.get("name"), 22), c.get("feed_type"), c.get("actiontype"), short(c.get("url"), 90)))
    if not chans:
        print("  body:", short(json.dumps(root), 600))
        return
    # Every section's rows: which carry row_type / feed_type "live"?
    total, samples, seen, live_rows = 0, [], set(), []
    for c in chans:
        if c.get("feed_type") != "category":
            continue
        st, cat = get(c["url"])
        rows = cat.get("channels") or []
        types = {}
        for row in rows:
            types[str(row.get("row_type"))] = types.get(str(row.get("row_type")), 0) + 1
            if re.search(r"live", "%s %s %s %s" % (row.get("row_type"), row.get("feed_type"),
                                                    row.get("title"), row.get("rowstyle")), re.I):
                live_rows.append(row)
        print("\n== %s: HTTP %s %d rows, row_types=%s" % (c.get("title"), st, len(rows), types))
        for row in rows[:4]:
            print("  row %-30s row_type=%-8s feed_type=%-8s style=%s url=%s" % (
                short(row.get("title"), 30), row.get("row_type"), row.get("feed_type"),
                row.get("rowstyle"), short(row.get("url"), 70)))
    # The "Live" section's own items, whatever they are
    lv_sec = [c for c in chans if str(c.get("title")).lower() == "live"]
    if lv_sec:
        st, cat = get(lv_sec[0]["url"])
        for row in (cat.get("channels") or [])[:2]:
            st, vods = get(row["url"])
            for x in (vods.get("results") or [])[:6]:
                print("  Live item %-30s feed_type=%s actiontype=%s type=%s url=%s hls=%s" % (
                    short(x.get("title"), 30), x.get("feed_type"), x.get("actiontype"), x.get("type"),
                    short(x.get("url"), 70), short(x.get("video_hls_url"), 70)))
    print("\nlive-looking rows: %d" % len(live_rows))
    for row in live_rows[:6]:
        st, vods = get(row["url"])
        res = vods.get("results") or []
        if isinstance(res, dict):
            res = list(res.values())
        lv = [x for x in res if x.get("feed_type") == "live" or x.get("actiontype") == "live"]
        total += len(lv)
        print("\n  -- row %s (row_type=%s): HTTP %s count=%s results=%d live=%d drm=%d epg_types=%s" % (
            row.get("title"), row.get("row_type"), st, vods.get("count"), len(res), len(lv),
            sum(1 for x in lv if str(x.get("drm")) == "1"), sorted(set(str(x.get("epg_type")) for x in lv))))
        for x in (lv or res)[:3]:
            print("     ch %-30s id=%s node_id=%s feed_type=%s drm=%s epg_type=%s" % (
                short(x.get("title"), 30), x.get("id"), x.get("node_id"), x.get("feed_type"),
                x.get("drm"), x.get("epg_type")))
        if lv:
            print("     keys:", sorted(lv[0]))
        for x in lv:
            key = (x.get("epg_type"), str(x.get("drm")))
            if key not in seen and len(samples) < 4:
                seen.add(key)
                samples.append(x)
    print("\nlive channels seen: %d" % total)
    for ch in samples:
        print("\n== sample %s (epg_type=%s drm=%s)" % (ch.get("title"), ch.get("epg_type"), ch.get("drm")))
        print("    art        : %s" % {k: short(ch.get(k), 70) for k in ("main_picture", "squareIcon", "hero_image")})
        print("    dynamic    : %s" % short(ch.get("dynamic_image"), 120))
        check_stream(ch)
        check_epg(ch)
    print("\n%d requests. DONE" % count[0])


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001  research only
        print("probe error: %r" % (exc,))
    sys.exit(0)
