"""Build resources/concert_cities.json, the Concerts location list.

From GeoNames (https://www.geonames.org, CC BY 4.0): every city of 15,000
people or more (cities15000.txt), its state or region (admin1CodesASCII.txt)
and its country (countryInfo.txt), each with the 4-character geohash Apple's
concerts hub takes as geoHashLocation (the web player's own level: longer
ones are refused).

    python3 tools/concert_cities.py DIR_WITH_GEONAMES_FILES

Output: {"source": ..., "countries": {"US": {"name": "United States",
"states": {"California": [["Los Angeles", "9q5c"], ...]}}}}, cities largest
first. A country whose cities have no state gets one state named "".
"""
import io
import json
import os
import sys
import zipfile

BASE32 = "0123456789bcdefghjkmnpqrstuvwxyz"


def geohash(lat, lon, length=4):
    lat_r, lon_r = [-90.0, 90.0], [-180.0, 180.0]
    out, bits, ch, even = "", 0, 0, True
    while len(out) < length:
        rng, val = (lon_r, lon) if even else (lat_r, lat)
        mid = (rng[0] + rng[1]) / 2
        if val >= mid:
            ch = (ch << 1) | 1
            rng[0] = mid
        else:
            ch <<= 1
            rng[1] = mid
        even = not even
        bits += 1
        if bits == 5:
            out += BASE32[ch]
            bits, ch = 0, 0
    return out


def main(src):
    countries = {}
    for line in io.open(os.path.join(src, "countryInfo.txt"), encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        f = line.rstrip("\n").split("\t")
        countries[f[0]] = f[4]
    states = {}
    for line in io.open(os.path.join(src, "admin1CodesASCII.txt"), encoding="utf-8"):
        f = line.rstrip("\n").split("\t")
        states[f[0]] = f[1]
    with zipfile.ZipFile(os.path.join(src, "cities15000.zip")) as z:
        rows = z.read("cities15000.txt").decode("utf-8").splitlines()
    cities = []
    for line in rows:
        f = line.split("\t")
        # name, lat, lon, feature code, country, admin1, population
        if f[7] in ("PPLX", "PPLH", "PPLQ", "PPLW"):   # sections, historical, abandoned, destroyed
            continue
        cities.append((f[1], float(f[4]), float(f[5]), f[8], f[10], int(f[14] or 0)))
    cities.sort(key=lambda c: -c[5])
    out = {}
    for name, lat, lon, cc, adm, _ in cities:
        if cc not in countries:
            continue
        country = out.setdefault(cc, {"name": countries[cc], "states": {}})
        state = states.get("%s.%s" % (cc, adm), "")
        country["states"].setdefault(state, []).append([name, geohash(lat, lon)])
    data = {"source": "GeoNames (geonames.org), CC BY 4.0: cities of 15,000 people or more",
            "countries": dict(sorted(out.items(), key=lambda kv: kv[1]["name"]))}
    dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "resources", "concert_cities.json")
    with io.open(dest, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    print("%d countries, %d states, %d cities -> %s (%d KB)" % (
        len(out), sum(len(c["states"]) for c in out.values()),
        sum(len(v) for c in out.values() for v in c["states"].values()), dest, os.path.getsize(dest) // 1024))


if __name__ == "__main__":
    main(sys.argv[1])
