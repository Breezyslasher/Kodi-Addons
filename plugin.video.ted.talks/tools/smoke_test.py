#!/usr/bin/env python3
"""Drive the add-on's own router against the live TED API, without Kodi.

Stubs the xbmc* modules, then walks what a user would: the root menu,
Newest talks (play one, next page), Topics (one topic, its talks), Playlists
(one playlist), Speakers (a page, a speaker's talks), Search -- checking each
step returns entries, that talks carry images, and that a play resolves to
TED's HLS master, which answers #EXTM3U, lists subtitle tracks, and whose
first variant lists segments that download. Runs on GitHub's runners
(endpoint-checks.yml: on every change to the add-on and daily). Exits
non-zero on any failure.
"""

import os
import re
import subprocess
import sys
import tempfile
import urllib.parse

import requests

from harness import (ADDON, BUILTINS, ENDLIST, LOG, RESULT, SETTINGS, SUBS, Dialog, check_play, default,
                     failures, q, run, step, verdict, with_images, xbmc)

# The account's tests have their own file, and run meanwhile
other = subprocess.Popen([sys.executable, "-B", os.path.join(ADDON, "tools", "account_test.py")],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

root = step("root menu", "")
newest = step("Newest talks", "action=newest")
talks = [(u, li) for u, li, f in newest if not f]
print("      %d of %d with images" % (with_images(newest), len(talks)))
if talks:
    check_play("  play " + talks[0][1].label[:28], q(talks[0][0]))
    menu = [label for label, _cmd in getattr(talks[0][1], "menu", [])]
    print("      context menu: %s" % menu)
nxt = [u for u, li, f in newest if f]
if nxt:
    step("  next page", q(nxt[0]))
else:
    print("FAIL  Newest talks has no next page")
    failures.append("newest next page")

topics = step("Topics", "action=topics")
if len(topics) < 100:
    print("FAIL  only %d topics" % len(topics))
    failures.append("topics count")
sci = [(u, li) for u, li, f in topics if li.label.lower() == "science"] or [(u, li) for u, li, f in topics[:1]]
if sci:
    tt = step("  " + sci[0][1].label, q(sci[0][0]))
    tp = [(u, li) for u, li, f in tt if not f]
    if tp:
        check_play("    play " + tp[0][1].label[:26], q(tp[0][0]))

pls = step("Playlists", "action=playlists")
if pls:
    step("  " + pls[0][1].label[:30], q(pls[0][0]))

spk = step("Speakers", "action=speakers")
more = [u for u, li, f in spk if "page=" in u]
if more:
    step("  speakers page 2", q(more[0]))
# a speaker with talks: the first one TED lists (a fixed name can leave TED)
named = [(u, li) for u, li, f in spk if f and "page=" not in u]
if named:
    step("  talks by %s" % named[0][1].label[:20], q(named[0][0]))

# A speaker with more talks than a search for the name finds first: by number
import lib.api as tedapi  # noqa: E402

verdict(named and "id=" in named[0][0], "speakers carry their number")
robinson = tedapi.Ted().speaker_talks("Nobody Called This", "69")
verdict(len(robinson) > 1, "a speaker's talks by number", "%d" % len(robinson))

# Topic playlists, series, podcasts, transcript
if sci:
    lists = [(u, li) for u, li, f in run(q(sci[0][0])).get("items") or [] if "topic_playlists" in u]
    verdict(lists, "a topic has its playlists", lists[0][1].label if lists else "")
    if lists:
        found = step("  topic playlists", q(lists[0][0]))
        verdict(with_images([(u, li, False) for u, li, _f in found]) > 20 and any("after=" in u for u, _l, _f in found),
                "  with pictures and a next page")
shows = step("Series", "action=series")
verdict(len(shows) > 10, "TED's series", "%d" % len(shows))
many = [u for u, li, f in shows if "action=series" in u]
verdict(many, "  one has more seasons")
if many:
    seasons = step("  its seasons", q(many[0]))
    if seasons:
        step("    a season", q(seasons[0][0]))
casts = step("Podcasts", "action=podcasts")
verdict(len(casts) > 20, "TED's podcasts", "%d" % len(casts))
if casts:
    eps = step("  " + casts[0][1].label[:24], q(casts[0][0]))
    sounds = [(u, li) for u, li, f in eps if not f]
    verdict(len(sounds) == tedapi.EPISODES and len(eps) == len(sounds) + 1, "  a page and a next page")
    again = [u for u, li, f in run(q(eps[-1][0])).get("items") or [] if not f] if eps else []
    verdict(again and not set(again) & {u for u, _li in sounds}, "  page 2 has other episodes")
    if sounds:
        # As Kodi asks for it: Acast refuses Python's own name (403)
        r = requests.get(sounds[0][0], stream=True, timeout=20, headers={"User-Agent": "Kodi/22.0 (X11; Linux x86_64) Version/22.0"})
        verdict(r.ok and r.headers.get("content-type", "").startswith("audio/"), "  an episode plays", r.headers.get("content-type"))
for u, li, f in casts:                         # one that has ended, and is short: read to its end
    if "zigzag" in u or "jar-jar" in u:
        verdict(run(q(u)).get("items"), "  " + li.label[:30])
        break
READ = []
Dialog.textviewer = lambda self, heading, text, **k: READ.append((heading, text))
TALK = "sir_ken_robinson_do_schools_kill_creativity"
run("action=transcript&slug=" + TALK)
verdict(READ and "Key takeaways" in READ[-1][1] and "How are you?" in READ[-1][1] and "0:02" in READ[-1][1], "transcript and takeaways",
        "%d characters" % len(READ[-1][1]) if READ else "")
spoken = xbmc.getLanguage
xbmc.getLanguage = lambda *a: "de"
run("action=transcript&slug=" + TALK)
verdict("Guten Morgen" in READ[-1][1], "  in Kodi's language")
xbmc.getLanguage = lambda *a: "xx"
run("action=transcript&slug=" + TALK)
verdict("How are you?" in READ[-1][1], "  else in the talk's own")
xbmc.getLanguage = spoken
verdict(tedapi.clean({"a": ["x\ud83d", 1]}) == {"a": ["x?", 1]}, "half an emoji is taken out")
blank = default.ku.localize
default.ku.localize = lambda n: ""
verdict(len(run("action=newest").get("items") or []) > 20 and not [l for l in LOG[-5:] if "failed" in l], "lists open while Kodi has no texts yet")
default.ku.localize = blank
verdict(tedapi.seconds("1:02:03") == 3723 and tedapi.seconds("90") == 90 and tedapi.seconds("x") == 0, "episode lengths")
verdict(tedapi.plain("<p>One &amp; two</p><p>Three<br>four</p><hr><p>Hosted on Acast.</p>") == "One & two\nThree\nfour", "episode texts")

# Browse: each filter asks, and comes back to the folder with its answer
state = "action=browse"
Dialog.select = lambda self, heading, options, *a, **k: next(
    i for i, o in enumerate(options) if o.split(" (")[0] in ("Science", "German", "Up to 6 minutes", "Most popular"))
counts = []
for n in range(4):
    rows = step("Browse %d" % n, state)
    counts.append(int(re.search(r"\((\d+)\)", rows[0][1].label).group(1)))
    BUILTINS[:] = []
    run(q(rows[n + 1][0]))
    state = q(BUILTINS[0][len("Container.Update("):-len(",replace)")])
rows = step("Browse, all chosen", state)
verdict(counts[0] > counts[1] > counts[2] > counts[3] > 50 and "length=6" in state and "subtitles=german" in state, "  each filter leaves fewer", str(counts))
short = step("  Show the talks", q(rows[0][0]))
verdict(len(short) == 25 and "topic=science" in short[-1][0], "  a page, and the next one keeps the filters")
Dialog.select = lambda self, *a, **k: 0

# Everything: TEDx talks, marked when they are on YouTube
step("All videos", "action=everything")
deep = step("  deep in it", "action=everything&after=5000")
tube = [u for u, li, f in deep if "YouTube" in li.label and not f]
verdict(len(tube) > 10, "  YouTube ones are marked", "%d" % len(tube))
if tube:
    check_play("  one of them", q(tube[0]))

# Search finds playlists and speakers too
for name, action in (("playlists", "search_playlists"), ("speakers", "search_speakers")):
    way = [u for u, _li, f in run("action=search&q=brain").get("items") or [] if f and action in u]
    verdict(way, "search leads to " + name)
    found = step("  " + name, q(way[0])) if way else []
    if found:
        step("    open one", q(found[0][0]))
READ_MORE = []
Dialog.textviewer = lambda self, heading, text, **k: READ_MORE.append(text)
run("action=transcript&slug=sir_ken_robinson_do_schools_kill_creativity")
verdict("Reading list" in str(READ_MORE), "the speaker's reading list, under the transcript")

# Popular and surprise
top = step("Most popular", "action=popular")
verdict(len(top) == 25 and "ken_robinson" in top[0][0], "  the most viewed first, and a next page")
two = [[u for u, _l, _f in run("action=surprise").get("items") or []] for _ in range(2)]
verdict(len(two[0]) > 5 and two[0] != two[1], "Surprise me differs each time")

# The Search entry asks for words, then opens the results folder.
search_entry = [u for u, li, f in root if "action=search_prompt" in u]
Dialog.input = lambda self, *a, **k: "climate change"
BUILTINS[:] = []
run(q(search_entry[0]) if search_entry else "action=search_prompt")
upd = [b for b in BUILTINS if b.startswith("Container.Update(")]
if not (search_entry and upd and "q=climate" in upd[0]):
    print("FAIL  Search entry did not open results: %r %r" % (search_entry, BUILTINS))
    failures.append("search prompt")
else:
    step("Search 'climate change' (typed)", q(upd[0][len("Container.Update("):-1]))
found = step("Search 'space'", "action=search&q=space")
print("      %d of %d search results with images" % (with_images(found), len([1 for _u, _l, f in found if not f])))
if with_images(found) == 0:
    print("FAIL  search results have no images")
    failures.append("search images")

# ted.com's home rows (Editor's Picks, the dubbed Multilingual talks)
rows = [(u, li) for u, li, f in root if "action=ribbon" in u]
print("%s  home rows                          %s" % ("OK  " if rows else "FAIL", [li.label for _u, li in rows]))
if not rows:
    failures.append("home rows")
dubbed_slug = None
for u, li in rows:
    items = step("  " + li.label[:32], q(u))
    if "multilingual" in li.label.lower() and items:
        dubbed_slug = urllib.parse.parse_qs(q(items[0][0])).get("slug", [None])[0]

# More like this, from a talk's context menu
if talks:
    slug = urllib.parse.parse_qs(q(talks[0][0]))["slug"][0]
    step("More like this", "action=related&slug=" + slug)

# A dubbed version: choose a language, then play what that chose
if dubbed_slug:
    BUILTINS[:] = []
    run("action=dubbed&slug=" + dubbed_slug)
    chosen = [b for b in BUILTINS if b.startswith("PlayMedia(")]
    if chosen:
        target = chosen[0][len("PlayMedia("):-1]
        print("      chose %s" % urllib.parse.parse_qs(q(target)).get("lang"))
        check_play("  play dubbed " + dubbed_slug[:22], q(target))
        res = RESULT.get("li")
        if res is not None and "/%s/manifest" % urllib.parse.parse_qs(q(target))["lang"][0] not in res.path:
            print("FAIL  the dubbed play did not use the dubbed stream: %s" % res.path)
            failures.append("dubbed stream")
    else:
        print("FAIL  choosing a dubbed version played nothing (%s)" % LOG[-2:])
        failures.append("dubbed choose")
else:
    print("FAIL  no dubbed talk found in the Multilingual row")
    failures.append("dubbed talk")

# Selecting a dubbed talk asks which language: the original first; a pick
# of the second entry plays a dubbed stream.
if dubbed_slug:
    Dialog.select = lambda self, heading, options, *a, **k: (LOG.append("SELECT %s" % options[:3]), 1)[1]
    res = run("action=play&slug=" + dubbed_slug)
    li = res.get("li")
    asked = [l for l in LOG if l.startswith("SELECT")][-1:]
    ok = bool(res.get("resolved")) and li is not None and re.search(r"/[a-z-]+/manifest\.m3u8", li.path or "")
    print("%s  select a dubbed talk -> asks     %s -> %s" % ("OK  " if ok else "FAIL", asked[0][:90] if asked else "no question",
                                                               (li.path if li is not None else "")[-45:]))
    if not ok:
        failures.append("dubbed ask")
    # "Play talks dubbed into Kodi's language": never asks. English Kodi ->
    # the original; French Kodi -> the French dub.
    SETTINGS["prefer_dubbed"] = "true"
    for kodi_lang, want in (("en", "original"), ("fr", "/fr/manifest")):
        xbmc.getLanguage = lambda *a, _l=kodi_lang: _l
        n = len([l for l in LOG if l.startswith("SELECT")])
        res = run("action=play&slug=" + dubbed_slug)
        li = res.get("li")
        path = li.path if li is not None else ""
        asked = len([l for l in LOG if l.startswith("SELECT")]) > n
        right = (not re.search(r"/[a-z]{2}(-[a-z]+)?/manifest", path)) if want == "original" else want in path
        ok = bool(res.get("resolved")) and not asked and right
        print("%s  prefer dubbed, Kodi '%s' -> %-9s %s" % ("OK  " if ok else "FAIL", kodi_lang, want if ok else "asked" if asked else "wrong", path[-45:]))
        if not ok:
            failures.append("prefer dubbed " + kodi_lang)
    xbmc.getLanguage = lambda *a: "en"
    SETTINGS.pop("prefer_dubbed", None)
    Dialog.select = lambda self, heading, options, *a, **k: 0

# Audio-only talks (TED "Podcast (audio only)"). TED no longer serves a
# separate MP3, so these play through their normal HLS stream like any talk.
AUDIO_ONLY = "sir_ken_robinson_sir_ken_robinson_still_wants_an_education_revolution"
try:
    import lib.api as _api
    _api.Ted().player(AUDIO_ONLY)
    audio_talk = True
except Exception:  # noqa: BLE001  the sample talk left TED: not the add-on's fault
    audio_talk = False
if audio_talk:
    check_play("audio-only talk plays (HLS)", "action=play&slug=" + AUDIO_ONLY)
else:
    print("NOTE  the sample audio-only talk is gone from TED; replace AUDIO_ONLY in tools/smoke_test.py")

import lib.api as api_mod  # noqa: E402
# Talks from the home rows and from search are completed: speaker photos,
# recorded date, dubbed flag (as the API's own lists have them).
for label, talks_of in (("home row", lambda: api_mod.Ted().ribbon_talks(0, "")),
                        ("search", lambda: api_mod.Ted().search("space")[0])):
    t = (talks_of() or [{}])[0]
    nodes = (t.get("speakers") or {}).get("nodes") if isinstance(t.get("speakers"), dict) else None
    ok = bool(nodes) and bool(t.get("recordedOn")) and "hasDubbedStreams" in t and any(n.get("photoUrl") for n in nodes)
    print("%s  %-34s %s recorded=%s photo=%s dubbed-flag=%s" % ("OK  " if ok else "FAIL", label + " talks completed", t.get("slug", "")[:30],
                                                             t.get("recordedOn"), bool(nodes and nodes[0].get("photoUrl")), t.get("hasDubbedStreams")))
    if not ok:
        failures.append(label + " completed")

# Talks carry speaker photos and the extra facts
api = default.get_api()
t = api.newest()[0][0]
print("      first talk: type=%r recorded=%r views=%r speakers=%s" % (
    (t.get("type") or {}).get("name"), t.get("recordedOn"), t.get("viewedCount"),
    [(n.get("firstname"), bool(n.get("photoUrl"))) for n in (t.get("speakers") or {}).get("nodes") or []]))

# The add-on relies on Kodi's script.module.certifi, required at 2026.11.20
# (the first with graphql.ted.com's root, Sectigo R46; 2023.5.7 lacks it):
# the API must verify with exactly that certificate list.
KODI_CERTIFI = re.search(r'script.module.certifi" version="([^"]+)"',
                         open(os.path.join(ADDON, "addon.xml"), encoding="utf-8").read()).group(1)
pinned = tempfile.mkdtemp(prefix="certifi-kodi-")
subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", pinned, "certifi==" + KODI_CERTIFI],
               check=False)
pinned_pem = os.path.join(pinned, "certifi", "cacert.pem")
if os.path.exists(pinned_pem):
    try:
        s = requests.Session()
        s.verify = pinned_pem
        talks_pinned, _ = api_mod.Ted(session=s).newest()
        print("%s  API with certifi %-17s %d talks" % ("OK  " if talks_pinned else "FAIL", KODI_CERTIFI, len(talks_pinned)))
        if not talks_pinned:
            failures.append("certifi " + KODI_CERTIFI)
    except Exception as exc:  # noqa: BLE001
        print("FAIL  API with certifi %-17s %r" % (KODI_CERTIFI, exc))
        failures.append("certifi " + KODI_CERTIFI)
else:
    print("FAIL  could not install certifi %s to test with" % KODI_CERTIFI)
    failures.append("certifi install")

print("      variant playlists: (has ENDLIST, has PLAYLIST-TYPE, type) %s" % ENDLIST)

if not any(SUBS):
    print("FAIL  no played talk had subtitle tracks (%s)" % SUBS)
    failures.append("subtitles")
else:
    print("OK    subtitle tracks in the HLS masters played: %s" % SUBS)

print("\naccount_test.py:")
print(other.communicate()[0])
if other.returncode:
    failures.append("account_test.py")
print("\nlog tail:")
for line in LOG[-8:]:
    print("  " + line[:200])
if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("All steps passed")
