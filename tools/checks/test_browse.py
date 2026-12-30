"""A page whose rows all share one title still lists.

pyflakes, 2026-12-30: route_browse logged what a page's renderers carry
when its titles collide -- a syndicated show's episodes, "Family Feud" 186
times -- through ``epg.item_fields(shelf)``, a name from the function the
line was copied out of. Every such page raised NameError instead of
listing. It reads ``response`` now.
"""
import os, sys
SP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SP + "/stubs")
sys.argv = ["plugin://plugin.video.youtubetv/", "1", ""]
sys.path.insert(0, os.path.join(SP, "..", "..", "plugin.video.youtubetv"))
from lib import kodiutils
logged = []
kodiutils.log = lambda message, *a, **k: logged.append(message)
import xbmcplugin
added = []
xbmcplugin.addDirectoryItem = lambda handle, url, item, isFolder=False: (
    added.append(url) or True)
import default

fails = 0


def check(label, got, want):
    global fails
    ok = got == want
    fails += not ok
    print("  %-62s %s" % (label, "ok" if ok else "FAIL: got %r, want %r"
                          % (got, want)))


def tile(name, video_id):
    return {"unpluggedTileRenderer": {
        "title": {"simpleText": name},
        "navigationEndpoint": {"watchEndpoint": {"videoId": video_id}}}}


class Client(object):
    def browse(self, browse_id, params=None):
        return {"contents": [tile("Family Feud", "v%d" % n) for n in range(8)]}

    def continuation(self, token):
        return {}


default._client = lambda quiet=False: Client()
error = None
try:
    default.route_browse("show-id", "Family Feud")
except Exception as exc:  # noqa: BLE001
    error = "%s: %s" % (type(exc).__name__, exc)
check("a page of same-titled rows lists, raising nothing",
      (error, len(added)), (None, 8))

print("failures:", fails)
sys.exit(1 if fails else 0)
