#!/usr/bin/env python3
"""Settings -> Test connection, outside Kodi.

Runs selftest.run() end to end on the addon's real TubiAuth and TubiApi:
only Kodi and the network are stood in for. Every request goes to route()
below, which answers in the shapes tubi_api reads - these model the addon's
reading code, not Tubi, which the endpoint check covers live.

    python3 -I tools/test_selftest.py
"""
import json
import os
import re
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)

PROFILE = tempfile.mkdtemp()
SETTINGS = {}
failures = []


def check(what, got, want):
    if got == want:
        print('  ok   %s' % what)
    else:
        print('  FAIL %s : %r, wanted %r' % (what, got, want))
        failures.append(what)


xbmc = types.ModuleType('xbmc')
xbmc.LOGDEBUG, xbmc.LOGINFO, xbmc.LOGWARNING, xbmc.LOGERROR = 0, 1, 2, 3
xbmc.log = lambda msg='', level=0: None
xbmc.getCondVisibility = lambda cond: False
xbmc.getInfoLabel = lambda label: '21.2'
xbmcvfs = types.ModuleType('xbmcvfs')
xbmcvfs.translatePath = lambda path: path
xbmcvfs.exists = os.path.exists
xbmcvfs.mkdirs = lambda path: os.makedirs(path, exist_ok=True)
xbmcaddon = types.ModuleType('xbmcaddon')


class Addon(object):
    def __init__(self, id=None):
        pass

    def getAddonInfo(self, key):
        return {'name': 'TubiTV', 'profile': PROFILE, 'version': '0'}.get(key, '')

    def getSetting(self, key):
        return SETTINGS.get(key, '')

    def setSetting(self, key, value):
        SETTINGS[key] = value


xbmcaddon.Addon = Addon
for name, module in (('xbmc', xbmc), ('xbmcvfs', xbmcvfs), ('xbmcaddon', xbmcaddon)):
    sys.modules[name] = module
sys.path.insert(0, ADDON)

import requests                                                   # noqa: E402
from resources.lib import selftest, tubi_api                      # noqa: E402
from resources.lib.tubi_auth import TubiAuth                      # noqa: E402

FIXTURES = [
    ('/api/v1/browse_list', {'containers': [{'id': 'featured', 'title': 'Featured'}]}),
    ('/api/v7/containers/', {'container': {'children': ['1', '2'], 'cursor': None},
                             'contents': {'1': {'id': '1', 'type': 'v', 'title': 'Some Film'},
                                          '2': {'id': '2', 'type': 's', 'title': 'Some Show'}}}),
    ('/api/v8/homescreen', {'containers': [{'id': 'r1', 'title': 'Row', 'children': ['1']}],
                            'group_cursor': None}),
    ('/api/v3/content', {'id': '1', 'title': 'Some Film', 'video_resources': [
        {'type': 'hlsv6', 'manifest': {'url': 'https://cdn.test/film.m3u8'}}]}),
    ('/api/v2/epg', {'containers': [{'name': 'News', 'contents': ['c1']}],
                     'contents': {'c1': {'id': 'c1', 'title': 'Channel', 'video_resources': [
                         {'type': 'hlsv3', 'manifest': {'url': 'https://cdn.test/live.m3u8'}}]}}}),
    ('/content/epg/programming', {'rows': [{'content_id': 'c1', 'programs': [{'title': 't'}]}]}),
    ('/api/v2/queues', {'queues': [{'id': 'q1', 'content_id': '1'}, {'id': 'q2', 'content_id': '7'}]}),
    ('/api/v2/view_history', {'items': [{'id': 'h1', 'content_id': '1'}]}),
    # What the account thinks of the title: the report must not repeat it.
    ('/user/preferences/rate/title/', {'status': 'liked'}),
]
REFUSE = {}          # url fragment -> HTTP status to answer with instead
SEEN = []            # (url, Authorization) of every GET
POSTS = []


def response(status=200, body=None, text=None):
    r = requests.Response()
    r.status_code, r.url, r.encoding = status, 'https://test/', 'utf-8'
    r._content = (text if text is not None else json.dumps(body or {})).encode('utf-8')
    return r


def route(url, params=None, headers=None, timeout=None, **kwargs):
    SEEN.append((url, (headers or {}).get('Authorization')))
    for fragment, status in REFUSE.items():
        if fragment in url:
            return response(status, {'code': 'refused'})
    if url.endswith('.m3u8'):
        return response(text='#EXTM3U\n#EXT-X-VERSION:3\n')
    for fragment, body in FIXTURES:
        if fragment in url:
            return response(body=body)
    raise AssertionError('no fixture for %s' % url)


def offline(url, *args, **kwargs):
    POSTS.append(url)
    raise requests.exceptions.ConnectionError('network is down')


requests.get = route
requests.post = offline

FUTURE = time.time() + 86400
CREDENTIALS = ('me@example.com', 'the-password')
FINGERPRINT = TubiAuth._fingerprint(*CREDENTIALS)


def scenario(signedIn, user=None, failure=None):
    """Settings and session.json as a Kodi that has run the addon before.

    The device token is cached and live, so nothing needs the network
    unless a test means it to.
    """
    SETTINGS.clear()
    if signedIn:
        SETTINGS['login_name'], SETTINGS['login_pass'] = CREDENTIALS
    cache = {'device_id': 'dev-123',
             'anonymous': {'access_token': 'DEVICE', 'expires_at': FUTURE}}
    if user is not None:
        cache['user'] = user
    if failure is not None:
        cache['failure'] = failure
    with open(os.path.join(PROFILE, 'session.json'), 'w') as fh:
        json.dump(cache, fh)
    del SEEN[:], POSTS[:]
    REFUSE.clear()


def run():
    failed, text = selftest.run(lambda step: True, Addon(), {'Accept-Language': 'en-US'})
    lines = [re.sub(r'\[/?COLOR[^\]]*\]', '', line) for line in text.split('\n')]
    return failed, lines, text


def line(lines, name):
    """The report's line for a step, without its timing."""
    for entry in lines:
        if re.match(r'(OK|FAIL|SKIP)\s+%s:' % re.escape(name), entry):
            return re.sub(r' \(\d+\.\d s\)$', '', entry)
    return None


def tokens(fragment):
    return sorted(set(auth for url, auth in SEEN if fragment in url))


ACCOUNT = {'credentials': FINGERPRINT, 'connect_sid': 'sid', 'access_token': 'ACCOUNT',
           'expires_at': FUTURE, 'user_id': 42}

# ----------------------------------------------------------------- signed in
print('signed in, with a saved session')
scenario(True, user=dict(ACCOUNT))
failed, lines, text = run()
check('nothing failed', failed, 0)
check('login says the session was saved, not checked here',
      line(lines, 'Login'), 'OK  Login: signed in, saved session')
check('the account token was sent', line(lines, 'Access token'), 'OK  Access token: account token')
check('My List', line(lines, 'My List'), 'OK  My List: 2 saved')
check('Continue Watching', line(lines, 'Continue Watching'), 'OK  Continue Watching: 1 in progress')
check('Home', line(lines, 'Home'), 'OK  Home: 1 rows')
check('Rating', line(lines, 'Rating'), 'OK  Rating: answered')
for fragment in ('/api/v2/queues', '/api/v2/view_history', '/user/preferences/rate/title/'):
    check('%s asked with the account token' % fragment, tokens(fragment), ['Bearer ACCOUNT'])
check('nothing was posted', POSTS, [])
for private in ('liked', 'Some Film', 'dev-123', 'ACCOUNT', 'me@example.com', 'cdn.test'):
    check('the report does not hold %r' % private, private in text, False)

# ----------------------------------------------------------------- anonymous
print('\nnot signed in')
scenario(False)
failed, lines, text = run()
check('nothing failed', failed, 0)
check('anonymous', line(lines, 'Login'), 'OK  Login: not signed in, anonymous')
check('the device token was sent', line(lines, 'Access token'), 'OK  Access token: device token')
check('the account steps are skipped, and say so',
      line(lines, 'My List, Continue Watching, Rating'),
      'SKIP  My List, Continue Watching, Rating: not signed in')
check('and never asked', [u for u, _ in SEEN if 'queues' in u or 'view_history' in u or 'rate/' in u], [])
check('Home is checked signed out too', line(lines, 'Home'), 'OK  Home: 1 rows')

# ------------------------------------------------------- Tubi refuses the list
print('\nsigned in, My List refused')
scenario(True, user=dict(ACCOUNT))
REFUSE['/api/v2/queues'] = 401
failed, lines, text = run()
check('one failure', failed, 1)
check('with its HTTP code, which was lost before',
      line(lines, 'My List'), 'FAIL  My List: TubiApiError, HTTP 401')
check('the rest still runs', line(lines, 'Continue Watching'), 'OK  Continue Watching: 1 in progress')
check('and the address stays out of the report', 'production-public' in text, False)

# ---------------------------------------- a failure cached, the network down
print('\na sign-in that failed a minute ago, and Tubi unreachable now')
scenario(True, failure={'credentials': FINGERPRINT, 'at': time.time() - 60,
                        'message': 'login failed (401)'})
failed, lines, text = run()
check('the sign-in is really tried, not replayed', len(POSTS) > 0, True)
check('and the report says why it failed',
      line(lines, 'Login'), 'FAIL  Login: TubiAuthError, could not reach Tubi')
check('the device token still goes out', line(lines, 'Access token'), 'OK  Access token: device token')
check('so the account steps are skipped, not failed',
      line(lines, 'My List, Continue Watching, Rating'),
      'SKIP  My List, Continue Watching, Rating: not signed in')

# --------------------------------------- a session that expired, renewal fails
print('\na saved session past its expiry that cannot be renewed')
scenario(True, user=dict(ACCOUNT, expires_at=time.time() - 60))
failed, lines, text = run()
check('the renewal fails', line(lines, 'Login'), 'FAIL  Login: TubiAuthError, could not reach Tubi')
check('the stale session is still cached, so signedIn alone would say yes',
      TubiAuth(Addon()).signedIn, True)
check('but the token sent is the device\'s, and the report says so',
      line(lines, 'Access token'), 'OK  Access token: device token')
check('and the account steps are not tried with it',
      line(lines, 'My List, Continue Watching, Rating'),
      'SKIP  My List, Continue Watching, Rating: not signed in')

# ---------------------------------------------------------------- the reasons
print('\nwhat a failure reads as')


def unreachable(*args, **kwargs):
    raise requests.exceptions.ConnectionError('network is down')


requests.get = unreachable
try:
    tubi_api.TubiApi({}, 'dev').get('https://unreachable.test/', [])
except tubi_api.TubiApiError as err:
    check('a connection error', selftest._reason(err), 'TubiApiError, ConnectionError')
requests.get = lambda *a, **k: response(text='<html>not json</html>')
try:
    tubi_api.TubiApi({}, 'dev').get('https://unreachable.test/', [])
except tubi_api.TubiApiError as err:
    check('an answer that is not JSON', selftest._reason(err).startswith('TubiApiError, '), True)
requests.get = route

print('\n%d failed' % len(failures) if failures else '\nall ok')
sys.exit(1 if failures else 0)
