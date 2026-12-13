#!/usr/bin/env python3
"""Recon, part four: details for six features, on all three Future Today sites
(Popcornflix, Fawesome, iFood.tv share the player and the API).

1. How the player calls searchType=similar and =popular (code + live answer).
2. drm.php / drmService.php: what the player sends and what comes back.
3. trailer_url, leaving_soon, new_overlay, new_episode_overlay, rating_average,
   user_rating, cast, primary_genre, mood_tags, bg_image_portrait: sample
   values across titles.
4. How many titles are DRM-only (no clear HLS / MP4), per site.
Prints only; never fails.
"""
import importlib.util
import json
import os
import re
import traceback
import urllib.parse

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ADDONS = {"popcornflix": "FtApi", "ifoodtv": "FtApi", "fawesome": "FawesomeApi"}
FIELDS = ("trailer_url", "trailer_format", "leaving_soon", "new_overlay", "new_episode_overlay", "top_overlay",
          "misc_overlay_image", "rating_average", "rating_count", "user_rating", "cast", "primary_genre",
          "mood_tags", "bg_image_portrait", "popularity_rating", "drm", "video_format", "description_multi_lang")


def load(addon):
    spec = importlib.util.spec_from_file_location("api_" + addon, os.path.join(REPO, "plugin.video." + addon, "lib", "api.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def context(js, pattern, n=3, width=260):
    out = []
    for m in re.finditer(pattern, js):
        out.append(js[max(0, m.start() - width):m.end() + width].replace("\n", " "))
        if len(out) >= n:
            break
    return out


first = True
for addon, cls in ADDONS.items():
    print("\n\n################ %s" % addon)
    try:
        mod = load(addon)
        api = getattr(mod, cls)("recon-" + "1" * 12)
        if first:
            first = False
            js = api.s.get(mod.SITE + "home/new/%s/assets/js/iptv-main.js" % api.build(), timeout=30).text
            for cfgname in ("config_%s.json" % mod.SITE_ID, "config.json"):
                r = api.s.get(mod.SITE + "home/new/%s/assets/data/%s" % (api.build(), cfgname), timeout=20)
                hits = re.findall(r'"(drm\w*)"\s*:\s*("[^"]*"|\w+)', r.text)
                print("config %s: HTTP %s drm keys %s" % (cfgname, r.status_code, hits[:10]))
            for label, pat in (("similar", r"similar"), ("popular", r"\bpopular\b"), ("drm.php", r"drm\.php"),
                               ("drmService.php", r"drmService\.php"), ("trailer", r"trailer_url"),
                               ("leaving_soon", r"leaving_soon"), ("new_overlay", r"new_overlay"),
                               ("drmWidevineServerUrl", r"drmWidevineServerUrl\s*[:=]"),):
                print("\n== player code: %s" % label)
                for c in context(js, pat, n=4, width=300):
                    print("   ..." + c + "...")
        # Walk rows and collect titles.
        titles, rows_seen = [], 0
        for sec in api.sections()[:4]:
            for row in api.rows(parent=sec["name"])[:8]:
                rows_seen += 1
                try:
                    items, _ = api.feed(row["url"], 0)
                except Exception as exc:  # noqa: BLE001
                    print("  row %s: %s" % (row["name"], exc))
                    continue
                titles += [i for i in items if mod.kind(i) == "video"]
        print("\n== %d titles from %d rows" % (len(titles), rows_seen))
        drm_only = [t for t in titles if mod.stream_for(t)[0] is None]
        drm_flag = [t for t in titles if str(t.get("drm")) == "1"]
        print("   drm=1: %d; no playable clear stream (add-on would refuse): %d" % (len(drm_flag), len(drm_only)))
        for t in drm_only[:5]:
            print("     DRM-only: %s nid=%s fmt=%s video_url=%s" % (t.get("title"), t.get("node_id"), t.get("video_format"),
                                                                  str(t.get("video_url"))[:90]))
        for f in FIELDS:
            vals = [t.get(f) for t in titles if t.get(f) not in (None, "", [], {}, "false", "0", 0)]
            sample = sorted({json.dumps(v)[:90] for v in vals})[:4]
            print("   %-22s set on %3d/%d  e.g. %s" % (f, len(vals), len(titles), sample))
        nid = (titles[0] if titles else {}).get("node_id")
        if nid:
            for st in ("similar", "popular"):
                for params in ({"searchType": st, "nid": nid}, {"searchType": st, "keys": nid}, {"searchType": st}):
                    try:
                        data = api._get("recipes.php", dict(params, **{"start-index": 0}))
                        res = data.get("results") or []
                        print("   recipes %s -> status %s, %d results, count %s, e.g. %s" % (
                            params, data.get("status"), len(res), data.get("count"),
                            [r.get("title") for r in res[:3]] if isinstance(res, list) else type(res).__name__))
                        if res:
                            break
                    except Exception as exc:  # noqa: BLE001
                        print("   recipes %s -> %s" % (params, exc))
        target = (drm_only or drm_flag or titles or [{}])[0]
        if target.get("node_id"):
            for name in ("drm.php", "drmService.php"):
                try:
                    full = api._build_url(name, {"r": "1", "drmType": "widevine"})
                    r = api.s.get(full, headers={"token": api.token()}, timeout=20)
                    print("   %s -> HTTP %s %s" % (name, r.status_code, r.text[:300].replace("\n", " ")))
                except Exception as exc:  # noqa: BLE001
                    print("   %s -> %s" % (name, exc))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
