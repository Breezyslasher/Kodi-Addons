"""TED Talks for Kodi: router and ListItem building."""

import sys
import urllib.parse

import requests
import xbmc
import xbmcgui
import xbmcplugin

from lib import kodiutils as ku
from lib import selftest
from lib.account import Account, BadLogin, NotSignedIn
from lib.api import (ApiError, dubbed_streams, image, kind, pick_streams, speaker_names,
                     speaker_people)

HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else -1
BASE = sys.argv[0] if sys.argv else "plugin://plugin.video.ted.talks/"
LOGIN_FILE = "login.json"                     # TED's sign-in cookies, never the password
ICON = "special://home/addons/plugin.video.ted.talks/icon.png"


def url_for(**kw):
    return BASE + "?" + urllib.parse.urlencode({k: v for k, v in kw.items() if v is not None})


def get_api():
    log = ku.log if ku.get_setting_bool("debug_log") else (lambda m: None)
    lang = (xbmc.getLanguage(xbmc.ISO_639_1) or "en").lower() if ku.get_setting_bool("own_language") else "en"
    return Account(login=ku.read_json(LOGIN_FILE), log=log, language=lang)


def save_login(api):
    """Keep what TED's cookies are now, or that nobody is signed in."""
    data = api.login_data()
    if not data:
        ku.delete_file(LOGIN_FILE)
    elif data != ku.read_json(LOGIN_FILE):
        ku.write_json(LOGIN_FILE, data)


def end(content="videos", cache=True):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=cache)


def filled(number, value):
    """A text with its %s filled in. Not with the % operator: Kodi gives ""
    for the texts of an add-on copied in while it runs, and "" % x fails."""
    return ku.localize(number).replace("%s", str(value))


def folder(label, url, icon="DefaultFolder.png", plot="", art=None):
    li = xbmcgui.ListItem(label, offscreen=True)
    a = {"icon": icon, "thumb": icon}
    a.update(art or {})
    li.setArt(a)
    if plot:
        li.getVideoInfoTag().setPlot(plot)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, True)


def add_playlists(items, seasons=False):
    """Playlists, or the seasons of a series (which are playlists too)."""
    for p in items:
        name, count = p.get("title") or p["slug"], (p.get("videos") or {}).get("totalCount")
        if seasons and p.get("seasonNumber") and "season" not in name.lower():
            name = ku.localize(32138).format(number=p["seasonNumber"], name=name)
        picture = image(p)
        folder("%s (%d)" % (name, count) if count else name, url_for(action="playlist", slug=p["slug"]), "DefaultPlaylist.png",
               p.get("description") or "", {"thumb": picture, "fanart": picture, "poster": image(p, "1x1")} if picture else None)


def next_page(**kw):
    folder(ku.localize(32100), url_for(**kw), "DefaultFolder.png")


def language_name(code):
    """'pt-br' -> 'Portuguese (Brazil)', via Kodi's own language list."""
    base, _, region = code.partition("-")
    try:
        name = xbmc.convertLanguage(base, xbmc.ENGLISH_NAME) or code
    except Exception:  # noqa: BLE001
        name = code
    return "%s (%s)" % (name, region.upper()) if region else name


def views(n):
    n = int(n or 0)
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= size:
            return ("%.1f" % (n / size)).rstrip("0").rstrip(".") + unit
    return str(n)


def talk_item(t, api, mine=""):
    """A playable ListItem for a talk (from any list). mine: the account's own
    list it is shown in ("saved", "liked"), whose menu takes it out."""
    title = (t.get("title") or t.get("slug") or "").strip()
    speakers = speaker_names(t)
    label = "%s: %s" % (", ".join(speakers), title) if speakers and ku.get_setting_bool("speaker_in_label", True) else title
    audio_only = "audio only" in kind(t).lower()
    if audio_only:
        label += "  [COLOR gray](%s)[/COLOR]" % ku.localize(32129)
    li = xbmcgui.ListItem(label, offscreen=True)
    thumb, poster = image(t, "16x9"), image(t, "4x3")
    li.setArt({"thumb": thumb, "icon": thumb, "fanart": thumb, "poster": poster or thumb, "landscape": thumb})
    tag = li.getVideoInfoTag()
    tag.setMediaType("video")
    tag.setTitle(title)
    # What TED shows around a talk: the kind of talk, where and when it was
    # recorded, how often it was watched; then who the speakers are.
    facts = [x for x in (kind(t), t.get("videoContext"),
                         filled(32127, t["recordedOn"]) if t.get("recordedOn") else "",
                         filled(32128, views(t["viewedCount"])) if t.get("viewedCount") else "") if x]
    plot = t.get("description") or ""
    if facts:
        plot = "[B]%s[/B]\n%s" % (" \u00b7 ".join(facts), plot)
    people = speaker_people(t)
    for name, _photo, who in people:
        if who:
            plot += "\n\n[B]%s[/B]: %s" % (name, who)
    tag.setPlot(plot)
    if people:
        tag.setCast([xbmc.Actor(name, ku.localize(32130), i, photo) for i, (name, photo, _w) in enumerate(people)])
    if t.get("duration"):
        tag.setDuration(int(t["duration"]))
    if speakers:
        tag.setArtists(speakers)
        tag.setDirectors(speakers)  # skins show the director line under the title
    date = (t.get("publishedAt") or "")[:10]
    if date:
        tag.setPremiered(date)
        tag.setYear(int(date[:4]))
    topics = [n.get("name") for n in ((t.get("topics") or {}).get("nodes") or [])] if isinstance(t.get("topics"), dict) else []
    if topics:
        tag.setGenres([x for x in topics if x][:6])
    if t.get("videoContext"):
        tag.setStudios([t["videoContext"]])  # the event: TED2026, TEDxLondon ...
    if kind(t):
        tag.setTags([kind(t)] + (["Featured"] if t.get("featured") else []))
    li.setProperty("IsPlayable", "true")
    slug = t.get("slug")
    menu = [(ku.localize(32123), "Container.Update(%s)" % url_for(action="related", slug=slug)),
            (ku.localize(32135), "RunPlugin(%s)" % url_for(action="transcript", slug=slug))]
    if t.get("hasDubbedStreams"):
        menu.append((ku.localize(32125), "RunPlugin(%s)" % url_for(action="dubbed", slug=slug)))
    numbers = {name: n.get("id") for name, n in zip(speakers, t["speakers"].get("nodes") or [])} \
        if isinstance(t.get("speakers"), dict) else {}
    for name in speakers[:2]:
        menu.append((filled(32120, name), "Container.Update(%s)" % url_for(action="speaker", name=name, id=numbers.get(name))))
    if api.signed_in and t.get("id"):
        for name, add, remove in (("saved", 32150, 32151), ("liked", 32152, 32153)):
            menu.append((ku.localize(remove if mine == name else add), "RunPlugin(%s)" % url_for(
                action="mark", what=name, id=t["id"], on=0 if mine == name else 1)))
    li.addContextMenuItems(menu)
    return li


def add_talks(api, talks, mine=""):
    for t in talks:
        if t.get("slug"):
            xbmcplugin.addDirectoryItem(HANDLE, url_for(action="play", slug=t["slug"]), talk_item(t, api, mine), False)


# -- routes -------------------------------------------------------------------

def root(api):
    # The account: its lists, or the question to sign in (nothing needs it)
    li = xbmcgui.ListItem(ku.localize(32142), offscreen=True)
    li.setArt({"icon": "DefaultUser.png", "thumb": "DefaultUser.png"})
    li.getVideoInfoTag().setPlot(ku.localize(32143))
    li.setProperty("IsPlayable", "false")
    xbmcplugin.addDirectoryItem(HANDLE, url_for(action="my" if api.signed_in else "sign_in"), li, api.signed_in)
    # ted.com's curated home-page rows ("Editor's Picks", the dubbed
    # "Multilingual TED Talks" ...): listed by name, as the site names them.
    try:
        for index, (name, _talks) in enumerate(api.ribbons()):
            folder(name, url_for(action="ribbon", index=index, name=name), "DefaultFavourites.png")
    except Exception as exc:  # noqa: BLE001  the menu works without them
        ku.log("home rows: %r" % (exc,))
    folder(ku.localize(32101), url_for(action="newest"), "DefaultRecentlyAddedEpisodes.png", ku.localize(32111))
    folder(ku.localize(32154), url_for(action="popular"), "DefaultMusicTop100.png", ku.localize(32155))
    folder(ku.localize(32156), url_for(action="surprise"), "DefaultAddonsUpdates.png", ku.localize(32157))
    folder(ku.localize(32102), url_for(action="topics"), "DefaultGenre.png", ku.localize(32112))
    folder(ku.localize(32103), url_for(action="playlists"), "DefaultPlaylist.png", ku.localize(32113))
    folder(ku.localize(32133), url_for(action="series"), "DefaultTVShows.png", ku.localize(32136))
    folder(ku.localize(32104), url_for(action="speakers"), "DefaultActor.png", ku.localize(32114))
    folder(ku.localize(32134), url_for(action="podcasts"), "DefaultMusicSongs.png", ku.localize(32137))
    # Search is an action, not a folder: it asks for words, then opens the
    # results folder (whose URL carries them, so Back does not ask again).
    li = xbmcgui.ListItem(ku.localize(32105), offscreen=True)
    li.setArt({"icon": "DefaultAddonsSearch.png", "thumb": "DefaultAddonsSearch.png"})
    li.setProperty("IsPlayable", "false")
    xbmcplugin.addDirectoryItem(HANDLE, url_for(action="search_prompt"), li, False)
    end("files")


def sign_in(api):
    """TED's email and password. True when signed in."""
    email = (xbmcgui.Dialog().input(ku.localize(32158)) or "").strip()
    password = ku.input_text(ku.localize(32159), hidden=True) if email else None
    if not password:
        return False
    try:
        api.login(email, password)
    except BadLogin as exc:
        # TED's own words, and what to do for an account made with Google,
        # Apple or Facebook, which has no password yet
        ku.ok_dialog("%s[CR]%s" % (exc, ku.localize(32160)))
        return False
    except (ApiError, ValueError, requests.RequestException) as exc:
        ku.log_error("sign-in: %s" % type(exc).__name__)
        ku.ok_dialog(ku.localize(32122))
        return False
    save_login(api)
    ku.notify(ku.localize(32161))
    return True


def sign_out(api):
    if not api.signed_in:
        ku.notify(ku.localize(32163))
        return
    api.logout()
    save_login(api)
    ku.notify(ku.localize(32162))
    xbmc.executebuiltin("Container.Refresh")


def my(api):
    """The account's lists, as ted.com has them."""
    for number, action, icon in ((32144, "saved", "DefaultFavourites.png"), (32145, "liked", "DefaultFavourites.png"),
                                 (32146, "my_playlists", "DefaultPlaylist.png"), (32147, "history", "DefaultInProgressShows.png"),
                                 (32148, "recommended", "DefaultRecentlyAddedEpisodes.png"), (32149, "learning", "DefaultGenre.png")):
        folder(ku.localize(number), url_for(action=action), icon)
    end("files", cache=False)


def my_talks(api, action, after=None, topic=None):
    talks, cursor = {"saved": api.saved, "liked": api.likes}[action](after) if action != "history" else api.history(after, topic)
    if not talks and not after:
        ku.notify(ku.localize(32121))
    add_talks(api, talks, mine=action)
    if cursor:
        next_page(action=action, after=cursor, topic=topic)
    end("videos", cache=False)


def recommended(api):
    talks = api.recommended()
    if not talks:
        ku.notify(ku.localize(32164))
    add_talks(api, talks)
    end("videos", cache=False)


def my_playlists(api):
    mine, teds = api.playlists_of_mine()
    for p in mine:
        cover = (p.get("coverTalks") or [None])[0]
        picture = image(cover) if cover else ""
        folder("%s (%d)" % (p.get("title") or p["id"], p.get("talkCount") or 0),
               url_for(action="my_playlist", id=p["id"], token=(p.get("shareMetadata") or {}).get("token")), "DefaultPlaylist.png",
               p.get("description") or "", {"thumb": picture, "fanart": picture} if picture else None)
    add_playlists(teds)
    if not mine and not teds:
        ku.notify(ku.localize(32121))
    end("files", cache=False)


def learning(api):
    """TED's Learning Hub: the key takeaways saved, and the topics of the
    talks watched with how many on each."""
    folder(ku.localize(32165), url_for(action="takeaways"), "DefaultFavourites.png")
    for name, slug, count in api.watched_topics():
        folder("%s (%d)" % (name[:1].upper() + name[1:], count), url_for(action="history", topic=slug), "DefaultGenre.png")
    end("files", cache=False)


def takeaways(api, after=None):
    """Saved key takeaways; each plays its talk."""
    found, cursor = api.takeaways(after)
    if not found and not after:
        ku.notify(ku.localize(32121))
    for head, body, t in found:
        li = talk_item(t, api)
        li.setLabel(head)
        tag = li.getVideoInfoTag()
        tag.setTitle(head)
        tag.setPlot("%s\n\n[B]%s[/B]" % (body, t.get("title") or ""))
        xbmcplugin.addDirectoryItem(HANDLE, url_for(action="play", slug=t["slug"]), li, False)
    if cursor:
        next_page(action="takeaways", after=cursor)
    end("videos", cache=False)


def mark(api, what, number, on):
    (api.set_saved if what == "saved" else api.set_liked)(number, on)
    ku.notify(ku.localize({("saved", True): 32166, ("saved", False): 32167,
                           ("liked", True): 32168, ("liked", False): 32169}[(what, on)]))
    if not on:
        xbmc.executebuiltin("Container.Refresh")


def popular(api, page=1):
    talks, more = api.popular(page)
    add_talks(api, talks)
    if more:
        next_page(action="popular", page=page + 1)
    end("videos")


def ribbon(api, index, name):
    add_talks(api, api.ribbon_talks(index, name))
    end("videos", cache=False)


def related(api, slug):
    talks = api.related(slug)
    if not talks:
        ku.notify(ku.localize(32121))
    add_talks(api, talks)
    end("videos")


def choose_dub(api, slug):
    """Pick one of a talk's dubbed versions, then play it."""
    langs = sorted(dubbed_streams(api.player(slug)), key=language_name)
    if not langs:
        ku.notify(ku.localize(32121))
        return
    pick = xbmcgui.Dialog().select(ku.localize(32125), [language_name(c) for c in langs])
    if pick >= 0:
        xbmc.executebuiltin("PlayMedia(%s)" % url_for(action="play", slug=slug, lang=langs[pick]))


def newest(api, after=None):
    talks, cursor = api.newest(after)
    add_talks(api, talks)
    if cursor:
        next_page(action="newest", after=cursor)
    end("videos")


def topics(api):
    for name, slug in api.topics():
        folder(name[:1].upper() + name[1:], url_for(action="topic", slug=slug, name=name), "DefaultGenre.png")
    end("files")


def topic(api, slug, after=None):
    talks, cursor = api.topic_talks(slug, after)
    if not after:
        try:
            _lists, _cursor, count = api.topic_playlists(slug, first=1)
            if count:
                folder("%s (%d)" % (ku.localize(32103), count), url_for(action="topic_playlists", slug=slug), "DefaultPlaylist.png")
        except Exception as exc:  # noqa: BLE001  the talks are there without them
            ku.log("playlists of a topic: %r" % (exc,))
    add_talks(api, talks)
    if cursor:
        next_page(action="topic", slug=slug, after=cursor)
    end("videos")


def playlists(api, after=None):
    items, cursor = api.playlists(after)
    add_playlists(items)
    if cursor:
        next_page(action="playlists", after=cursor)
    end("files")


def topic_playlists(api, slug, after=None):
    items, cursor, _count = api.topic_playlists(slug, after)
    add_playlists(items)
    if cursor:
        next_page(action="topic_playlists", slug=slug, after=cursor)
    end("files")


def series(api, name=None):
    """TED's original series; one with more seasons opens on those."""
    found = api.series()
    if name:
        add_playlists(next((seasons for n, seasons in found if n == name), []), seasons=True)
        end("files")
        return
    for title, seasons in found:
        if len(seasons) == 1:
            add_playlists([dict(seasons[0], title=title)])
            continue
        picture = image(seasons[-1])
        folder("%s (%d)" % (title, sum(p["videos"]["totalCount"] for p in seasons)), url_for(action="series", name=title),
               "DefaultTVShows.png", seasons[0].get("description") or "", {"thumb": picture, "fanart": picture} if picture else None)
    end("files")


def podcasts(api):
    for s in api.podcasts():
        label = "%s  [COLOR gray](%s)[/COLOR]" % (s["title"], ku.localize(32139)) if s["ended"] else s["title"]
        folder(label, url_for(action="podcast", slug=s["slug"]), "DefaultMusicSongs.png", s["description"],
               {"thumb": s["image"], "poster": s["image"]} if s["image"] else None)
    end("files")


def podcast(api, slug, page=1):
    """A podcast's episodes: sound only, played from where the feed has them."""
    show, episodes, more = api.episodes(slug, page)
    for e in episodes:
        li = xbmcgui.ListItem(e["title"], offscreen=True)
        li.setArt({"thumb": e["image"], "icon": e["image"] or "DefaultMusicSongs.png", "poster": e["image"]})
        li.setMimeType("audio/mpeg")
        li.setContentLookup(False)
        tag = li.getVideoInfoTag()
        tag.setMediaType("video")
        tag.setTitle(e["title"])
        tag.setTvShowTitle(show["title"])
        tag.setPlot(e["description"])
        if e["duration"]:
            tag.setDuration(e["duration"])
        if e["date"]:
            tag.setPremiered(e["date"])
            tag.setYear(int(e["date"][:4]))
        li.setProperty("IsPlayable", "true")
        xbmcplugin.addDirectoryItem(HANDLE, e["url"], li, False)
    if more:
        next_page(action="podcast", slug=slug, page=page + 1)
    end("videos")


def transcript(api, slug):
    """A talk's key takeaways and transcript, to read: in Kodi's language when
    TED has it."""
    mine = (xbmc.getLanguage(xbmc.ISO_639_1) or "en").lower()
    title, takeaways, lines = api.transcript(slug, mine)
    if not takeaways and not lines:
        ku.notify(ku.localize(32140))
        return
    text = []
    if takeaways:
        text.append("[B]%s[/B]" % ku.localize(32141))
        text += ["[B]%s[/B]\n%s" % point for point in takeaways]
    if lines:
        text.append("[B]%s[/B]" % ku.localize(32135))
        text += ["[COLOR gray]%d:%02d[/COLOR]  %s" % (at // 60000, at // 1000 % 60, words) for at, words in lines]
    xbmcgui.Dialog().textviewer(title, "\n\n".join(text))


def playlist(api, slug):
    add_talks(api, api.playlist_talks(slug))
    end("videos")


def speakers(api, page=1):
    people, more = api.speakers(page)
    for p in people:
        name = p.get("fullName") or p.get("slug")
        avatar = p.get("avatar") or ""
        folder(name, url_for(action="speaker", name=name, id=p.get("id")), avatar or "DefaultActor.png", p.get("description") or "",
               {"poster": avatar} if avatar else None)
    if more:
        next_page(action="speakers", page=page + 1)
    end("files")


def speaker(api, name, number=None):
    talks = api.speaker_talks(name, number)
    if not talks:
        ku.notify(ku.localize(32121))
    add_talks(api, talks)
    end("videos")


def search_prompt():
    text = ku.input_text(ku.localize(32105))
    if text and text.strip():
        xbmc.executebuiltin("Container.Update(%s)" % url_for(action="search", q=text.strip()))


def search(api, query=None, page=1):
    if not query:  # an old "Search" folder from a favourite or a skin shortcut
        search_prompt()
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    ku.log("search %r page %d" % (query, page), xbmc.LOGDEBUG)
    talks, more = api.search(query, page)
    if not talks and page == 1:
        ku.notify(ku.localize(32121))
    add_talks(api, talks)
    if more:
        next_page(action="search", q=query, page=page + 1)
    end("videos", cache=False)


def play(api, slug, lang=None):
    """TED's HLS master (every subtitle language is a track in it) through
    InputStream Adaptive; the MP4 when that is off or there is no HLS. A
    dubbed version when one is asked for, or (setting) when TED has one in
    Kodi's language."""
    player = api.player(slug)
    hls, mp4 = pick_streams(player)
    # Settings > Test connection's play (lib/selftest.py sets the Home-window
    # property around it): the original language, never the question which
    # dubbed version (a dialog nobody is there to answer), and never a hand-
    # off to the YouTube add-on (the test plays a talk TED streams itself).
    # Nothing else needs gating: no account, no service, nothing reported to
    # TED, and a few seconds leave no Kodi resume point or watched mark.
    test = bool(xbmcgui.Window(10000).getProperty(selftest.PLAY_PROPERTY))
    dubs = {} if test else dubbed_streams(player)
    if test:
        lang = None
    prefer = ku.get_setting_bool("prefer_dubbed")
    if not lang and dubs and prefer:
        # Kodi's language when TED dubbed the talk into it, else the
        # original: either way, no question.
        mine = (xbmc.getLanguage(xbmc.ISO_639_1) or "").lower()
        lang = mine if mine in dubs and mine != (player.get("nativeLanguage") or "en") else None
    elif not lang and dubs and ku.get_setting_bool("ask_dubbed", True):
        # A talk TED has dubbed: which language? The original first. Each
        # language is its own stream (its audio is the only track in it), so
        # this cannot be switched later in Kodi's audio menu.
        native = player.get("nativeLanguage") or "en"
        codes = [native] + sorted((c for c in dubs if c != native), key=language_name)
        pick = xbmcgui.Dialog().select(ku.localize(32125), [filled(32131, language_name(native))] +
                                       [language_name(c) for c in codes[1:]])
        if pick < 0:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
            return
        lang = codes[pick] if pick > 0 else None
    if lang and lang in dubs:
        hls, mp4 = dubs[lang], ""
        ku.log("dubbed: %s" % lang)
    use_isa = ku.get_setting_bool("use_isa", True) and hls
    url = hls if use_isa else (mp4 or hls)
    if not url:
        # A talk TED has only on YouTube so far (new talks, until TED's own
        # copy is ready): through the YouTube add-on when it is installed.
        ext = player.get("external") or {}
        if test:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
            return
        if (ext.get("service") or "").lower() != "youtube" or not ext.get("code"):
            raise ApiError("no stream for %s" % slug)
        if not xbmc.getCondVisibility("System.HasAddon(plugin.video.youtube)"):
            xbmcgui.Dialog().notification(ku.ADDON_NAME, ku.localize(32132), xbmcgui.NOTIFICATION_INFO, 6000)
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
            return
        ku.log("play %s: on YouTube only, %s" % (slug, ext["code"]))
        li = xbmcgui.ListItem(player.get("title") or "", offscreen=True,
                              path="plugin://plugin.video.youtube/play/?video_id=%s" % ext["code"])
        li.setArt({"thumb": player.get("thumb") or "", "fanart": player.get("thumb") or ""})
        xbmcplugin.setResolvedUrl(HANDLE, True, li)
        return
    li = xbmcgui.ListItem(player.get("title") or "", path=url, offscreen=True)
    li.setArt({"thumb": player.get("thumb") or "", "fanart": player.get("thumb") or ""})
    tag = li.getVideoInfoTag()
    tag.setTitle(player.get("title") or "")
    tag.setPlot(player.get("description") or "")
    li.setContentLookup(False)
    if use_isa:
        li.setMimeType("application/vnd.apple.mpegurl")
        li.setProperty("inputstream", "inputstream.adaptive")
        li.setProperty("inputstream.adaptive.manifest_type", "hls")  # ignored on ISA 21+
    else:
        li.setMimeType("video/mp4" if url == mp4 else "application/vnd.apple.mpegurl")
    ku.log("play %s: %s" % (slug, url.split("?")[0]))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)
    if api.signed_in and not test and player.get("talk") and ku.get_setting_bool("history", True):
        try:                                   # after the play has its address: it never waits for this
            api.watched(player["talk"])
        except (ApiError, ValueError, requests.RequestException) as exc:
            ku.log("watch history: %s" % (exc if isinstance(exc, ApiError) else type(exc).__name__))


def test_connection():
    """Settings > Test connection: checks what the add-on needs and shows a
    report without private data."""
    name = ku.localize(32007)
    # Cancelling the question is a No as well (yesno returns False)
    with_playback = xbmcgui.Dialog().yesno(name, ku.localize(32009))
    progress = xbmcgui.DialogProgress()
    progress.create(name)
    steps, monitor = [], xbmc.Monitor()

    def stopped():
        return monitor.abortRequested() or progress.iscanceled()

    def on_step(step):
        steps.append(step)
        progress.update(min(95, len(steps) * 20), step)
        return not stopped()

    try:
        failed, report = selftest.run(on_step, with_playback, stopped)
    finally:
        progress.close()
    if monitor.abortRequested():            # Kodi is quitting: no report window
        return
    ku.log("test, %d failed:\n%s" % (failed, report))
    xbmcgui.Dialog().textviewer(name, report, usemono=True)


DIALOGS = ("dubbed", "transcript", "mark", "sign_in", "sign_out")     # run, not opened as a folder


def router(paramstring):
    params = dict(urllib.parse.parse_qsl(paramstring))
    action = params.get("action")
    if action == "test_connection":
        # A dialog, not a folder or a play: none of the directory or
        # resolve calls below.
        try:
            test_connection()
        except Exception as exc:  # noqa: BLE001
            ku.log_error("test_connection failed: %r" % (exc,))
        return
    api = get_api()
    try:
        page = int(params.get("page") or 1)
        if action is None:
            root(api)
        elif action == "sign_in":
            if sign_in(api):
                xbmc.executebuiltin("Container.Refresh")
        elif action == "sign_out":
            sign_out(api)
        elif action == "my":
            my(api)
        elif action in ("saved", "liked", "history"):
            my_talks(api, action, params.get("after"), params.get("topic"))
        elif action == "recommended":
            recommended(api)
        elif action == "my_playlists":
            my_playlists(api)
        elif action == "my_playlist":
            add_talks(api, api.user_playlist(params["id"], params.get("token")))
            end("videos", cache=False)
        elif action == "learning":
            learning(api)
        elif action == "takeaways":
            takeaways(api, params.get("after"))
        elif action == "mark":
            mark(api, params["what"], params["id"], params.get("on") == "1")
        elif action == "popular":
            popular(api, page)
        elif action == "surprise":
            add_talks(api, api.surprise())
            end("videos", cache=False)
        elif action == "ribbon":
            ribbon(api, int(params.get("index") or 0), params.get("name", ""))
        elif action == "related":
            related(api, params["slug"])
        elif action == "dubbed":
            choose_dub(api, params["slug"])
        elif action == "newest":
            newest(api, params.get("after"))
        elif action == "topics":
            topics(api)
        elif action == "topic":
            topic(api, params["slug"], params.get("after"))
        elif action == "playlists":
            playlists(api, params.get("after"))
        elif action == "playlist":
            playlist(api, params["slug"])
        elif action == "speakers":
            speakers(api, page)
        elif action == "speaker":
            speaker(api, params["name"], params.get("id"))
        elif action == "topic_playlists":
            topic_playlists(api, params["slug"], params.get("after"))
        elif action == "series":
            series(api, params.get("name"))
        elif action == "podcasts":
            podcasts(api)
        elif action == "podcast":
            podcast(api, params["slug"], page)
        elif action == "transcript":
            transcript(api, params["slug"])
        elif action == "search_prompt":
            search_prompt()
        elif action == "search":
            search(api, params.get("q"), page)
        elif action == "play":
            play(api, params["slug"], params.get("lang"))
        if api.signed_in:
            save_login(api)                    # TED renews its cookies now and then
    except NotSignedIn:
        # Signed out at TED meanwhile, or a favourite of a list of the account
        api.forget()
        save_login(api)
        if action not in DIALOGS:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        ku.notify(ku.localize(32163))
        if sign_in(api) and action not in DIALOGS:
            xbmc.executebuiltin("Container.Update(%s?%s)" % (BASE, paramstring))
    except Exception as exc:  # noqa: BLE001  surface, don't crash Kodi
        ku.log_error("%s failed: %r" % (action, exc))
        ku.notify(ku.localize(32122), icon=xbmcgui.NOTIFICATION_ERROR)
        if action == "play":
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem(offscreen=True))
        elif action in DIALOGS:
            pass
        elif action not in ("search", "search_prompt") or params.get("q"):
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


if __name__ == "__main__":
    router(sys.argv[2][1:] if len(sys.argv) > 2 else "")
