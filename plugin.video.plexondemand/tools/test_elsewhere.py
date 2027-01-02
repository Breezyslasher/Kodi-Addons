#!/usr/bin/env python3
"""lib/elsewhere.py: a service's link, as Plex gives it -> its add-on's address.

Links seen in Plex's answers on 2027-01-02; the movies' addresses are also the
ones Watch Party's tests have. No network.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from lib import elsewhere  # noqa: E402

U = "86cd0f62-cec4-4426-9e35-9f8263a550a6"
AFF = "https://disneyplus.bn5x.net/c/6453328/564546/9358?u=https%3A%2F%2Fwww.disneyplus.com%2Fbrowse%2Fentity-" + U
CASES = [   # platform, link, show?, address (None: not opened)
    ("netflix", "https://www.netflix.com/us/title/82054606", False, "plugin://plugin.video.netflix/play/movie/82054606/"),
    ("netflix", "https://www.netflix.com/us/title/81664607", True, "plugin://plugin.video.netflix/directory/show/81664607/"),
    ("disney-plus", AFF, False, "plugin://slyguy.disney.plus/?_=play&deeplink_id=" + U),
    ("disney-plus", AFF, True, "plugin://slyguy.disney.plus/?_=show&show_id=entity-" + U),
    ("appletv", "https://tv.apple.com/us/movie/coda/umc.cmc.3eh9r5iz32ggdm4ccvw5igiir?itscg=30200", False,
     "plugin://plugin.video.appletv/?action=play&item_id=umc.cmc.3eh9r5iz32ggdm4ccvw5igiir&item_type=Movie"),
    ("appletv", "https://tv.apple.com/us/show/severance/umc.cmc.1srk2goyh2q2zdxcx605w8vtx?at=1", True,
     "plugin://plugin.video.appletv/?action=show&show_id=umc.cmc.1srk2goyh2q2zdxcx605w8vtx"),
    ("paramount", "https://tv.apple.com/us/movie/top-gun-maverick/umc.cmc.670544bajp6s4pysx4rvctczz", False, None),
    ("tubi-tv", "https://tubitv.com/movies/100057699", False, "plugin://plugin.video.tubitv/?mode=GV&url=100057699"),
    ("tubi-tv", "https://tubitv.com/series/300024830", True, "plugin://plugin.video.tubitv/?mode=GE&url=300024830"),
    ("shout-factory-tv", "https://watch.shout-tv.com/video/913296?showInterstitial=true", False,
     "plugin://plugin.video.shoutfactorytv/?action=play&id=913296"),
    ("shout-factory-tv", "https://watch.shout-tv.com/series/2533", True,
     "plugin://plugin.video.shoutfactorytv/?action=series&id=2533"),
    ("adult-swim", "http://www.adultswim.com/videos/bobs-burgers", True,
     "plugin://plugin.video.aswim/?action=show&url=%2Fvideos%2Fbobs-burgers&title=T"),
    ("amazon-prime-video", "https://www.amazon.com/gp/video/detail?gti=amzn1.dv.gti.414eb1af-ee27-476c-bc46-bedd48595f59&tag=x", False,
     "plugin://plugin.video.amazon-test/?mode=PlayVideo&asin=amzn1.dv.gti.414eb1af-ee27-476c-bc46-bedd48595f59&name=T&adult=0"),
    ("peacock", "https://www.peacocktv.com/watch/asset/movies/apocalypto/cf514248-79da-3899-8709-62ae08ffdd60", False,
     "plugin://plugin.video.skyott/?action=play&slug=%2Fmovies%2Fapocalypto%2Fcf514248-79da-3899-8709-62ae08ffdd60"),
    ("starz-2", "https://www.peacocktv.com/watch/asset/tv/power-book-ii-ghost/6591519176583907112", True, None),
    ("max", "https://play.max.com/movie/c932101c-a9b0-412e-97a9-0771a5b80f1b", False, None),
    ("x", "https://evil.example/?u=https://notnetflix.com.evil.example/title/1", False, None),
    ("x", "", False, None), ("x", None, True, None),
]


def main():
    bad = 0
    for platform, link, show, want in CASES:
        got = elsewhere.addon_path(platform, link, show, "T")
        ok = (got[2] if got else None) == want and (not got or got[3] is (not show))
        bad += not ok
        print("%s %-20s %-5s %s" % ("PASS" if ok else "FAIL", platform, "show" if show else "movie", got and got[2]))
    offers = [("netflix", "https://www.netflix.com/title/1", "subscription", "a"),
              ("netflix-basic-with-ads", "https://www.netflix.com/title/1", "subscription", "b"),
              ("tubi-tv", "https://tubitv.com/movies/2", "free", "c"),
              ("shout-factory-tv", "https://watch.shout-tv.com/video/3", "buy", "d")]
    once = [o[0] for o in elsewhere.openers(offers, False, "T", lambda a: a != "plugin.video.tubitv")]
    ok = once == ["Netflix"]       # once, only what is installed, nothing for sale
    bad += not ok
    print("%s openers: %s" % ("PASS" if ok else "FAIL", once))
    print("%d failure(s)" % bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
