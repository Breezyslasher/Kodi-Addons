"""IPTV Manager integration (same approach as plugin.video.shoutfactorytv).

https://github.com/add-ons/service.iptv.manager/wiki/Integration

IPTV Manager finds this add-on through the iptv.* settings, then calls
plugin://plugin.video.nasa/iptv/channels?port=N and .../iptv/epg?port=N and
reads a JSON-STREAMS / JSON-EPG document back on that TCP port.

Two channels: NASA+ (the 24/7 channel) and NASA Live Events, which plays
whatever event NASA is streaming now; its guide is NASA+'s schedule of
events (launches, dockings, spacewalks, briefings).
"""

import json
import re
import socket
import time
from datetime import datetime, timezone

VERSION = 1
TIMEOUT = 30
CHANNELS_ROUTE = "/iptv/channels"
EPG_ROUTE = "/iptv/epg"
PLUGIN = "plugin://plugin.video.nasa/"
GROUP = "NASA+"
LOGO = "special://home/addons/plugin.video.nasa/icon.png"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
CHANNELS = (("nasa.plus", "NASA+", "plus"), ("nasa.events", "NASA Live Events", "events"))


def send(port, produce):
    # Connect first: IPTV Manager gives up if the add-on has not connected
    # within ten seconds.
    conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn.settimeout(TIMEOUT)
    try:
        conn.connect(("127.0.0.1", int(port)))
        conn.settimeout(None)
        conn.sendall(json.dumps(produce()).encode("utf-8"))
    finally:
        conn.close()


def _clean(text):
    return _CONTROL.sub("", text or "").strip()


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def channels(api=None):
    return {"version": VERSION, "streams": [
        {"id": cid, "name": name, "stream": PLUGIN + "?action=play_live&ch=%s" % key, "group": GROUP, "logo": LOGO}
        for cid, name, key in CHANNELS]}


def epg(api, log=lambda m: None):
    out = {cid: [] for cid, _n, _k in CHANNELS}
    try:
        events = api.events(playable=False)
    except Exception as exc:  # noqa: BLE001  channels still list without a guide
        log("IPTV EPG: %r" % exc)
        events = []
    for e in events:
        if not (e["start"] and e["end"] and e["end"] > e["start"]):
            continue
        entry = {"start": _iso(e["start"]), "stop": _iso(e["end"]), "title": _clean(e["title"])}
        if e.get("plot"):
            entry["description"] = _clean(e["plot"])
        if e.get("image"):
            entry["image"] = e["image"]
        out["nasa.events"].append(entry)
    return {"version": VERSION, "epg": out}


def handle(argv0, port, api, log=lambda m: None):
    """Answer an IPTV Manager call. True when argv0 was one of its routes."""
    route = "/" + argv0.split("://", 1)[-1].split("/", 1)[-1].rstrip("/")
    if route not in (CHANNELS_ROUTE, EPG_ROUTE):
        return False
    if not port:
        log("IPTV Manager call without a port: %s" % argv0)
        return True
    started = time.time()
    send(port, lambda: channels(api) if route == CHANNELS_ROUTE else epg(api, log))
    log("IPTV Manager: served %s in %.1fs" % (route, time.time() - started))
    return True
