"""The account's side of the add-on, with a stand-in for TED's sign-in and
account API: no real account in tests. Run by smoke_test.py, or alone."""
import json
import os
import re
import sys

import requests

from harness import BUILTINS, LOG, PROFILE, RESULT, SETTINGS, Dialog, Window, default, failures, q, run, step, verdict
from lib import account

TALK = "sir_ken_robinson_do_schools_kill_creativity"

# The account, with a stand-in for TED's sign-in and account API (no real
# account in tests); the talks themselves come from TED.

ACCOUNT = {"in": True, "saved": ["66"], "liked": [("1", "Talk"), ("9", "Playlist")], "seen": ["66"], "sent": [], "trouble": False}
LOGIN = os.path.join(PROFILE, "login.json")
real_post, real_get = requests.Session.post, requests.Session.get


class Answer(object):
    ok = True

    def __init__(self, body, code=200):
        self.status_code, self.body = code, body

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("%d" % self.status_code)


def account_answer(text):
    page = {"pageInfo": {"hasNextPage": False}}
    if ACCOUNT["trouble"]:
        return {"data": {"viewer": None}, "errors": [{"message": "Subgraph errors redacted"}]}
    if not ACCOUNT["in"]:
        return {"data": {"viewer": None}}
    if text.startswith("mutation"):
        ACCOUNT["sent"].append(text)
        return {"data": {"x": {"errors": ["no"] if "refuse" in text else None}}}
    if "entry:" in text:
        number = re.search(r'itemId: "(\d+)"', text).group(1)
        there = number in (ACCOUNT["saved"] if "yourListItem" in text else [n for n, _t in ACCOUNT["liked"]])
        return {"data": {"viewer": {"id": "u"}, "entry": {"id": "entry-" + number} if there else None}}
    if "userPlaylist(" in text:
        return {"data": {"userPlaylist": {"talks": [{"id": "66", "slug": "s", "title": "Mine"}]}}}
    return {"data": {"viewer": dict({"id": "u", "name": {"full": "N"}}, **{
        "savedTalks": dict(page, nodes=[{"itemId": n} for n in ACCOUNT["saved"]]),
        "favorites": dict(page, nodes=[{"favoriteableEntity": {"text": json.dumps({"headline": "Point", "body": "Why"}), "talkstarTalkId": 66}}]
                          if "TalkTakeaway" in text else [{"favoriteable": {"id": n, "type": t}} for n, t in ACCOUNT["liked"]]),
        "watchedVideos": dict(page, edges=[{"node": {"id": "66", "slug": TALK, "title": "T"}}]),
        "watchedVideosByTopic": dict(page, edges=[{"node": {"id": "66", "slug": TALK, "title": "T"}}]),
        "d0": {"totalVideoCount": 1}, "d1": {"totalVideoCount": 2}, "d2": {"totalVideoCount": 7},
        "watchedTopics": {"topics": [{"topic": {"name": "art", "slug": "art"}, "count": 1}, {"topic": {"name": "science", "slug": "science"}, "count": 3}]},
        "userPlaylists": [{"id": "5", "title": "Mine", "talkCount": 1, "coverTalks": [], "containsTalk": True},
                          {"id": "6", "title": "Two", "talkCount": 0, "coverTalks": [], "containsTalk": False}] if "containsTalk" in text
        else [{"id": "5", "title": "Mine", "talkCount": 1, "coverTalks": []}], "savedUserPlaylists": [],
        "savedPlaylists": [{"id": "847", "slug": "ted_intersections", "title": "TED's", "videos": {"totalCount": 5}}]})}}


def fake_post(self, url, **kw):
    if url == account.AUTH + "/session.json":
        if kw["data"]["user[password]"] != "right" or kw["data"]["authenticity_token"] != "tok":
            return Answer({"error": "The password is incorrect."}, 401)
        self.cookies.set("_ted", "COOKIE", domain=".ted.com", path="/", secure=True)
        self.cookies.set("other", "x", domain="example.org", path="/")
        ACCOUNT["in"] = True
        return Answer({"id": 1})
    if url == account.ACCOUNT_GQL:
        if not any(c.name == "_ted" for c in self.cookies):
            return Answer({"data": {"viewer": None}})
        return Answer(account_answer(kw["json"]["query"]))
    return real_post(self, url, **kw)


def fake_get(self, url, **kw):
    if url.startswith(account.AUTH):
        ACCOUNT["sent"].append(url)
        return Answer({"authenticity_token": "tok"})
    return real_get(self, url, **kw)


requests.Session.post, requests.Session.get = fake_post, fake_get
typed = []
Dialog.input = lambda self, *a, **k: typed.pop(0) if typed else ""
Dialog.ok = lambda self, heading, text: LOG.append("OK %s" % text)
first = [(u, f) for u, li, f in run("").get("items") or [] if li.label == "My TED"]
verdict(first and "sign_in" in first[0][0] and not first[0][1], "signed out: My TED asks to sign in")
verdict(not any("mark" in c for _l, c in run("action=popular")["items"][0][1].menu), "  and talks have no account menu")
typed[:] = ["a@example.com", "wrong"]
run("action=sign_in")
verdict("password is incorrect" in str(LOG[-3:]) and not os.path.exists(LOGIN), "a wrong password: TED's words, nothing kept")
typed[:] = ["a@example.com", "right"]
BUILTINS[:] = []
run("action=sign_in")
kept = open(LOGIN).read() if os.path.exists(LOGIN) else ""
verdict("COOKIE" in kept and "right" not in kept and "a@example.com" not in kept and "example.org" not in kept and BUILTINS == ["Container.Refresh"],
        "signed in: only TED's cookie is kept")
verdict("right" not in str(LOG).replace("copyright", "") and "COOKIE" not in str(LOG), "  and nothing of it is in the log")
verdict(any("action=my" in u and f for u, _li, f in run("")["items"]), "  My TED is a folder now")
verdict(len(step("My TED", "action=my")) == 6, "  with six lists")
saved_talks = step("  Saved talks", "action=saved")
verdict(saved_talks and "66" in str(saved_talks[0][1].menu) and "on=0" in str(saved_talks[0][1].menu), "  can be taken out there")
verdict(len(step("  Likes", "action=liked")) == 1, "  likes: the talks only")
step("  Watch history", "action=history")
step("  Recommended for you", "action=recommended")
verdict(not any(TALK in u for u, _l, _f in RESULT["items"]), "  without the watched ones")
step("  My playlists", "action=my_playlists")
step("    one of mine", "action=my_playlist&id=5")
hub = step("  Learning Hub", "action=learning")
verdict([li.label for _u, li, _f in hub][1:] == ["Last 7 days (1)", "Last 30 days (2)", "This year (7)", "Science (3)", "Art (1)"],
        "  its periods, and topics with the most watched first")
period = step("    a period", q(hub[1][0]))
verdict(len(period) == 2 and "since=20" in period[0][0], "    its topics keep the period")
step("    a topic", q(period[0][0]))
verdict(step("    Saved takeaways", "action=takeaways")[0][1].label == "Point", "  a takeaway by its headline")
for query, want in (("what=saved&id=2&on=1", "saveVideoToYourList"), ("what=saved&id=66&on=0", 'removeYourListItem(id: "entry-66")'),
                    ("what=liked&id=2&on=1", "likeItem"), ("what=liked&id=1&on=0", 'unlikeItem(id: "entry-1")'), ("what=saved&id=66&on=1", None)):
    ACCOUNT["sent"][:] = []
    run("action=mark&" + query)
    verdict(want in ACCOUNT["sent"][0] if want else not ACCOUNT["sent"], "  mark %s" % query, str(ACCOUNT["sent"])[:60])
for setting, test, want in ((None, "", 1), ("false", "", 0), (None, "1", 0)):
    ACCOUNT["sent"][:] = []
    SETTINGS["history"] = setting or "true"
    Window.props = {default.selftest.PLAY_PROPERTY: test}
    ok = run("action=play&slug=" + TALK).get("resolved")
    verdict(ok and len(ACCOUNT["sent"]) == want, "a play -> %d in the history" % want, "setting %s, test play %r" % (setting, test))
Window.props = {}
# The account's own changes to lists
CALLS = (("playlist_add&id=2", 1, "updateUserPlaylistTalkMemberships(playlistIds: [\"5\", \"6\"], talkId: \"2\")"),
         ("playlist_remove&list=5&id=66", 0, 'removeUserPlaylistTalk(playlistId: "5", talkId: "66")'),
         ("mark&what=playlist&id=847&on=1", 0, 'toggleSavedPlaylist(playlistId: "847", shouldSaveForLater: true)'),
         ("mark&what=playlist&id=847&on=0", 0, 'toggleSavedPlaylist(playlistId: "847", shouldSaveForLater: false)'),
         ("takeaway&slug=" + TALK, 0, 'type: "TalkTakeaway"}, shouldFavorite: true'))
for query, pick, want in CALLS:
    ACCOUNT["sent"][:] = []
    Dialog.select = lambda self, heading, options, *a, _p=pick, **k: _p
    run("action=" + query)
    verdict(len(ACCOUNT["sent"]) == 1 and want in ACCOUNT["sent"][0], "  " + query[:30], str(ACCOUNT["sent"])[:90])
for query, answer, want in (("playlist_new", "Brains \"n\" more", 'createUserPlaylist(title: "Brains \\"n\\" more")'),
                            ("playlist_rename&id=5&name=Mine", "Yours", 'updateUserPlaylist(id: "5", title: "Yours")'),
                            ("playlist_rename&id=5&name=Mine", "", None), ("playlist_new", "", None)):
    ACCOUNT["sent"][:] = []
    typed[:] = [answer]
    run("action=" + query)
    verdict((len(ACCOUNT["sent"]) == 1 and want in ACCOUNT["sent"][0]) if want else not ACCOUNT["sent"], "  %s %r" % (query[:20], answer),
            str(ACCOUNT["sent"])[:90])
ACCOUNT["sent"][:] = []
Dialog.select = lambda self, heading, options, *a, **k: 0
typed[:] = ["With it"]
run("action=playlist_add&id=2")
verdict('talkIds: ["2"]' in str(ACCOUNT["sent"]), "  a talk into a new playlist")
for query, want in (("playlist_delete&id=5&name=Mine", 'deleteUserPlaylist(id: "5")'), ("clear_saved", "clearSavedTalks")):
    for yes in (False, True):
        ACCOUNT["sent"][:] = []
        Dialog.yesno = lambda self, *a, _y=yes, **k: _y
        run("action=" + query)
        verdict(want in str(ACCOUNT["sent"]) if yes else not ACCOUNT["sent"], "  %s: %s" % (query[:15], "yes" if yes else "no"))
mine = run("action=my_playlists")["items"]
verdict("playlist_delete" in str(mine[1][1].menu) and "on=0" in str(mine[2][1].menu) and "playlist_delete" not in str(mine[2][1].menu),
        "  only my own playlists can be deleted")
verdict("playlist_remove" in str(run(q(mine[1][0]))["items"][0][1].menu), "  and have their talks taken out")
verdict("on=1" in str(run("action=playlists")["items"][0][1].menu), "  TED's can be saved")
ACCOUNT["trouble"] = True
run("action=saved")
verdict(os.path.exists(LOGIN), "trouble at TED does not sign out")
verdict(run("action=play&slug=" + TALK).get("resolved"), "  nor stop a talk")
ACCOUNT.update(trouble=False)
ACCOUNT["in"] = False
run("action=saved")
verdict(not os.path.exists(LOGIN) and RESULT.get("ok") is False, "a sign-in TED ended: asks again")
typed[:] = ["a@example.com", "right"]
run("action=sign_in")
ACCOUNT["sent"][:] = []
run("action=sign_out")
verdict(not os.path.exists(LOGIN) and ACCOUNT["sent"] == [account.AUTH + "/session/logout"], "signing out ends it at TED too")
requests.Session.post, requests.Session.get = real_post, real_get

if failures:
    print("FAILED: %s" % ", ".join(failures))
    sys.exit(1)
