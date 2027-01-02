#!/usr/bin/env python3
"""Signing in with a code or a QR code, keeping it alive, kids profiles and the Home rows.

The addon's real TubiAuth, TubiApi and scraper, with Kodi and Tubi stood in
for. The stand-in Tubi answers in the shapes read from its web client and,
for the code itself, from a live answer (2027-01-02).

    python3 -I tools/test_signin.py
"""
import base64
import json
import os
import sys
import tempfile
import time
import types

ADDON = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE = tempfile.mkdtemp()
SETTINGS, SAID, BUILTINS, CALLS, failures = {}, [], [], [], []
# how: 0 email and password, 1 device code, 2 QR code
ANSWER = {'select': [], 'input': '', 'how': 1, 'again': False}
TUBI = {}


def check(what, got, want):
    print('  %s %s' % ('ok  ' if got == want else 'FAIL', what)
          + ('' if got == want else ' : %r, wanted %r' % (got, want)))
    if got != want:
        failures.append(what)


def module(name, **names):
    sys.modules[name] = types.ModuleType(name)
    sys.modules[name].__dict__.update(names)
    return sys.modules[name]


class Addon(object):
    def __init__(self, id=None):
        pass

    def getAddonInfo(self, key):
        return {'name': 'TubiTV', 'profile': PROFILE}.get(key, '')

    def getSetting(self, key):
        return SETTINGS.get(key, '')

    def setSetting(self, key, value):
        SETTINGS[key] = value


class Dialog(object):
    def ok(self, title, text):
        SAID.append(text)

    def notification(self, title, text, *a, **k):
        SAID.append(text)

    def select(self, title, names, preselect=0):
        SAID.append(names)
        return ANSWER['select'].pop(0) if ANSWER['select'] else -1

    def input(self, title, **kwargs):
        SAID.append(title)
        answer = ANSWER['input'].get(title, '') if isinstance(ANSWER['input'], dict) else ANSWER['input']
        return answer.pop(0) if isinstance(answer, list) else answer

    def contextmenu(self, names):
        return ANSWER['how']

    def yesno(self, title, text):
        SAID.append(text)
        again, ANSWER['again'] = ANSWER['again'], False
        return again


class Progress(object):
    shown = []

    def create(self, title, text):
        Progress.shown.append(text)

    def update(self, percent, text=''):
        pass

    def iscanceled(self):
        return False

    def close(self):
        pass


class Monitor(object):
    def waitForAbort(self, seconds):
        CLOCK[0] += seconds
        return False


CLOCK = [1000.0]
time.monotonic = lambda: CLOCK[0]       # a code is waited on for ten minutes


class Control(object):
    def __init__(self, *args, **kwargs):
        self.args, self.label = args, None

    def setLabel(self, label):
        self.label = label


class WindowDialog(object):
    opened, press = [], None

    def addControls(self, controls):
        self.controls = controls

    def show(self):
        picture = [c.args[4] for c in self.controls if str(c.args[4]).endswith('.png') and 'login-' in c.args[4]]
        WindowDialog.opened.append((self, picture[0], os.path.exists(picture[0])))
        if WindowDialog.press:
            self.onAction(types.SimpleNamespace(getId=lambda: WindowDialog.press))

    def close(self):
        pass


module('xbmc', LOGDEBUG=0, LOGINFO=1, LOGWARNING=2, LOGERROR=3, log=lambda *a, **k: None, Monitor=Monitor,
       executebuiltin=BUILTINS.append, VideoStreamDetail=object)
module('xbmcgui', Dialog=Dialog, DialogProgress=Progress, INPUT_NUMERIC=1, ALPHANUM_HIDE_INPUT=2,
       WindowDialog=WindowDialog, ControlImage=Control, ControlLabel=Control)
module('xbmcaddon', Addon=Addon)
module('xbmcplugin')
module('xbmcvfs', translatePath=lambda p: p, exists=os.path.exists, mkdirs=lambda p: os.makedirs(p, exist_ok=True))
module('t1mlib', t1mAddon=type('t1mAddon', (object,), {}))


class Lost(Exception):
    pass


class Response(object):
    def __init__(self, status, body):
        self.status_code, self.body, self.cookies, self.content = status, body, {'connect.sid': 'sid'}, b'{}'

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Lost('HTTP %d' % self.status_code)


def tubi(method):
    def call(url, params=None, data=None, json=None, headers=None, timeout=None):
        path = '/' + url.split('/', 3)[3]
        body = globals()['json'].loads(data.decode()) if data else json
        CALLS.append((method, path, body, (headers or {}).get('Authorization')))
        answer = TUBI.get(path)
        if answer is None:
            raise Lost('unreachable: %s' % path)
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        return Response(*answer)
    return call


module('requests', exceptions=types.SimpleNamespace(RequestException=Lost),
       **{m: tubi(m) for m in ('get', 'post', 'patch', 'delete')})
sys.path.insert(0, ADDON)
sys.argv = ['plugin://plugin.video.tubitv/', '7', '']
from resources.lib import scraper, signin, tubi_api, tubi_auth             # noqa: E402

SESSION = os.path.join(PROFILE, 'session.json')
GENERATE, STATUS = '/user_device/code/generate', '/user_device/code/status'
REFRESH, LOGIN = '/user_device/login/refresh', '/api/v2/user/login'
SETTINGS_URL, PIN = '/user/settings', '/accounts/kids/pin/validate'
KID = {'user_id': 9, 'tubi_id': 'kid-1', 'parent_tubi_id': 'me-1', 'first_name': 'Robin',
       'parental_rating_v2': 0,
       'access_token': 'KID', 'refresh_token': 'KID-R', 'expires_in': 86400}
USER = {'user_id': 42, 'tubi_id': 'me-1', 'name': 'Alex', 'access_token': 'ME', 'refresh_token': 'ME-R',
        'expires_in': 86400, 'kids': [KID, {'tubi_id': 'kid-2', 'parent_tubi_id': 'me-1', 'name': 'No token'}]}


def fresh(**tubi_answers):
    """A new start: nobody signed in, nothing cached but a device token."""
    ANSWER.update(select=[], input='', how=1, again=False)
    SETTINGS.clear(), TUBI.clear(), TUBI.update(tubi_answers.get('tubi', {}))
    for seen in (SAID, BUILTINS, CALLS, Progress.shown, WindowDialog.opened):
        del seen[:]
    with open(SESSION, 'w') as fh:
        json.dump({'device_id': 'dev', 'anonymous': {'access_token': 'DEVICE', 'expires_at': time.time() + 9e4}}, fh)
    return start()


def start():
    """What every invocation does: read the cache and fill in the headers."""
    me = object.__new__(scraper.myAddon)
    me.addon, me.addonName, me.addonIcon, me.addonFanart = Addon(), 'TubiTV', '', ''
    me.localLang = lambda n: {30062: 'go to %s, code %s', 30021: 'failed: %s', 30071: 'profile %s', 30101: 'mail to %s', 30083: '%s (%s)', 30086: 'ages %s', 30093: 'made %s',
                              30098: 'delete %s?', 30099: 'gone %s', 30078: '%s left'}.get(n, str(n))
    me.note = me.debug = me.log = lambda *a, **k: None
    me.auth, me.error, headers = tubi_auth.TubiAuth(me.addon), None, {}
    try:
        me.auth.apply(headers)
    except tubi_auth.TubiAuthError as err:
        me.error = str(err)
    me.bearer = headers.get('Authorization')
    me.api = tubi_api.TubiApi(headers, 'dev', userId=me.auth.userId, kids=me.auth.kid is not None)
    return me


def age(**fields):
    """Change the cached account, e.g. to one whose token has run out."""
    with open(SESSION) as fh:
        cache = json.load(fh)
    cache['user'].update(fields)
    cache.pop('failure', None)
    with open(SESSION, 'w') as fh:
        json.dump(cache, fh)


CODE = {GENERATE: (200, {'activation_code': 'AB12CD', 'activation_token': 'tok'})}


def linked(**more):
    me = fresh(tubi=dict(CODE, **{STATUS: (200, USER)}))
    me.doFunction('link')
    TUBI.update(more)
    del CALLS[:], SAID[:], BUILTINS[:]
    return start()


print('signing in with a code')
me = fresh(tubi=dict(CODE, **{STATUS: [(200, {'status': 'pending'}), (503, {}), (200, USER)]}))
me.doFunction('link')
check('the code and where to enter it are shown', Progress.shown, ['go to tubitv.com/activate, code AB12CD'])
check('a hiccup at Tubi does not end the wait', len([c for c in CALLS if c[1] == STATUS]), 3)
check('asked with the device and the token', CALLS[-1][2],
      {'device_id': 'dev', 'platform': 'web', 'activation_token': 'tok'})
check('it says so and redraws', (SAID, BUILTINS), (['30063'], ['Container.Refresh']))
me = start()
check('the next start is that account, with no email or password',
      (me.bearer, me.api.userId, me.error), ('Bearer ME', 42, None))

print('\na code that is not used')
me = fresh(tubi=dict(CODE, **{STATUS: [(200, {'status': 'pending'}), (200, {'status': 'expired'})]}))
me.doFunction('link')
check('says it ran out and offers another', SAID, ['30064'])
check('and nobody is signed in', (start().bearer, start().auth.signedIn), ('Bearer DEVICE', False))
me = fresh(tubi={GENERATE: (429, {'message': 'slow down'})})
me.doFunction('link')
check('no code to be had: says why', SAID, ['failed: slow down'])

TUBI.update(CODE, **{STATUS: (200, {'status': 'pending'})})
ANSWER['again'] = True
del SAID[:], CALLS[:]
me.doFunction('link')
check('never entered: it stops by itself, and another can be had',
      (SAID, len([c for c in CALLS if c[1] == GENERATE])), (['30064', '30064'], 2))

print('\nscanning a QR code')
me = fresh(tubi=dict(CODE, **{STATUS: [(200, {'status': 'pending'}), (200, USER)]}))
ANSWER['how'] = 2
me.doFunction('link')
window, picture, there = WindowDialog.opened[0]
check('the picture is there while it shows, and gone after', (there, os.path.exists(picture)), (True, False))
check('the address is the one Tubi\'s TV app uses', signin.scanUrl('AB12CD'),
      'https://tubitv.com/activate?code=AB12CD&option=qr')
check('the card is title, picture and time left, with no address or code to read',
      [str(c.args[4]) for c in window.controls if 'login-' in str(c.args[4]) or str(c.args[4]).startswith('300')
       or 'AB12CD' in str(c.args) or 'tubitv.com' in str(c.args)], ['30076', picture])
check('and it signs in', start().bearer, 'Bearer ME')
me = fresh(tubi=dict(CODE, **{STATUS: (200, USER)}))
ANSWER['how'], WindowDialog.press = 2, 92
me.doFunction('link')
WindowDialog.press = None
check('Back gives up', ([c[1] for c in CALLS], SAID, start().auth.signedIn), ([GENERATE], [], False))

print('\na link by email')
LINK = '/device/magic_link'
WAITING = (404, {'code': 'LINK_NOT_FOUND', 'message': 'magic link not found'})
SENT = {LINK: (200, {'uid': 'uid-1'})}
me = fresh(tubi=dict(SENT, **{LINK + '/uid-1': [WAITING, (503, {}), (200, USER)]}))
ANSWER.update(how=3, input={'30016': ' me@example.test '})
me.doFunction('link')
check('asked for with the address and the device', [c[2] for c in CALLS if c[1] == LINK],
      [{'email': 'me@example.test', 'device_id': 'dev', 'platform': 'web'}])
check('the address is shown, in case it is mistyped', Progress.shown[-1], 'mail to me@example.test')
check('not opened yet, or a hiccup, is waiting', len([c for c in CALLS if c[1] == LINK + '/uid-1']), 3)
check('opened: signed in, and the address is not kept',
      (SAID, start().bearer, 'example.test' in open(SESSION).read()), (['30016', '30063'], 'Bearer ME', False))
me = fresh(tubi=dict(SENT, **{LINK + '/uid-1': WAITING}))
ANSWER.update(how=3, input={'30016': 'me@example.test'}, again=True)
me.doFunction('link')
check('never opened: it stops by itself, and another can be had',
      (SAID, len([c for c in CALLS if c[1] == LINK]), start().auth.signedIn), (['30016', '30102', '30102'], 2, False))
me = fresh(tubi={LINK: (429, {'message': 'slow down'})})
ANSWER.update(how=3, input={'30016': 'me@example.test'})
me.doFunction('link')
check('no link to be had: says why', SAID[1:], ['failed: slow down'])
me = fresh(tubi=SENT)
ANSWER.update(how=3, input='')
me.doFunction('link')
check('no address: nothing is sent', (SAID, CALLS), (['30016'], []))

print('\nemail and password, from the menu')
me = fresh(tubi={LOGIN: (200, USER)})
ANSWER.update(how=0, input={'30016': ' me@example.test ', '30017': 'secret'})
me.doFunction('link')
check('signs in with them', CALLS[-1][2]['credentials'], {'email': 'me@example.test', 'password': 'secret'})
check('and keeps neither', (SETTINGS, 'secret' in open(SESSION).read(), 'example.test' in open(SESSION).read()),
      ({}, False, False))
check('the next start is that account', start().bearer, 'Bearer ME')
me = fresh(tubi={LOGIN: (403, {'message': 'Invalid credentials'})})
ANSWER.update(how=0, input={'30016': 'me@example.test', '30017': 'wrong'})
me.doFunction('link')
check('refused: says why', SAID[-1], 'failed: Invalid credentials')
me = fresh()
ANSWER['how'] = -1
me.doFunction('link')
check('backing out of the menu does nothing', (SAID, CALLS), ([], []))

print('\nkeeping it alive')
me = linked(**{REFRESH: (200, {'access_token': 'ME2', 'expires_in': 86400})})
age(expires_at=time.time() - 5)
check('a run-out token is renewed', start().bearer, 'Bearer ME2')
check('with the refresh token', CALLS[0], ('post', REFRESH, {'platform': 'web', 'device_id': 'dev'}, 'Bearer ME-R'))
del CALLS[:]
start()
check('and not again until it runs out', CALLS, [])
claims = base64.urlsafe_b64encode(json.dumps({'exp': time.time() + 5000}).encode()).decode().rstrip('=')
TUBI[REFRESH] = (200, {'access_token': 'h.%s.s' % claims})
age(expires_at=0)
me = start()
check('with no lifetime given, the token\'s own is used', 4900 < me.auth.active['expires_at'] - time.time() < 5100, True)
TUBI.pop(REFRESH)
age(expires_at=0)
me = start()
check('network down: still browsing, as the device', (me.bearer, bool(me.error)), ('Bearer DEVICE', True))
del CALLS[:]
start()
check('not retried on every listing', CALLS, [])
TUBI[REFRESH] = (200, {'access_token': 'ME3', 'expires_in': 86400})
age(expires_at=0)
check('and signed in again once it is back', start().bearer, 'Bearer ME3')
TUBI[REFRESH] = (403, {})
age(expires_at=0)
me = start()
check('refused: says to sign in again, once', 'please sign in again' in me.error, True)
check('then is simply signed out', (start().error, start().auth.signedIn), (None, False))

print('\na code beside an email and password')
SETTINGS.update(login_name='old@example.test', login_pass='old')
TUBI.update(CODE, **{STATUS: (200, USER)})
start().doFunction('link')
me = start()
check('the pair already there is not tried, nor takes over', (me.bearer, me.error), ('Bearer ME', None))
SETTINGS['login_pass'] = 'new'
TUBI[LOGIN] = (200, dict(USER, access_token='TYPED', kids=[]))
TUBI['/oz/user'] = (200, {})
check('a pair entered since does', start().bearer, 'Bearer TYPED')

print('\nkids profiles')
KIDS = '/accounts/kids'
LISTED = [{'tubi_id': 'kid-1', 'name': 'Robin', 'parental_rating_v2': 0},
          {'tubi_id': 'kid-2', 'name': 'New one', 'parental_rating_v2': 5}]
ME = {'has_password': True, 'has_pin': True}


def pick(*lines, **answers):
    """Open the profiles screen and pick these lines in turn."""
    del SAID[:], CALLS[:]
    ANSWER.update(dict({'select': list(lines), 'input': '', 'how': -1, 'again': False}, **answers))
    start().doFunction('profile')


def sent(method, path=KIDS):
    return [(body, auth) for m, p, body, auth in CALLS if (m, p) == (method, path)]


# Tubi answers the same address for the account and for the kid
me = linked(**{KIDS: (200, {'kids': LISTED}), SETTINGS_URL: (200, dict(ME, parent=ME)), PIN: [(403, {}), (200, {})]})
pick()
check('everybody Tubi lists, then what can be done', SAID[0],
      ['[B]Alex[/B]', 'Robin (4-6)', 'New one (10-12)', '30080', '30081', '30082'])
pick(2)
check('one this sign-in has no tokens for says so', (SAID[1], start().bearer), ('30066', 'Bearer ME'))
pick(1)
me = start()
check('the kid\'s own token, id and kids catalogue', (me.bearer, me.api.userId, me.api.kidsMode), ('Bearer KID', 9, 'true'))
pick(0, input='1111')
check('leaving with a wrong PIN is refused', ('30068' in SAID, start().bearer), (True, 'Bearer KID'))
check('the PIN is checked by Tubi, as the kid', sent('post', PIN), [({'pin': '1111'}, 'Bearer KID')])
TUBI[PIN] = (403, {})
pick(3, 0, input='1111')
check('nor can the account be changed from there without it',
      [c[:2] for c in CALLS if c[0] != 'get' and c[1] != PIN], [])
TUBI[PIN] = (200, {})
TUBI[KIDS] = (200, {'kids': []})
pick()
check('a kid in use stays one even if Tubi lists nobody', start().bearer, 'Bearer KID')
TUBI[KIDS] = (500, {})
pick(0, input='2222')
check('the right PIN lets out, and without Tubi\'s list', (start().bearer, start().api.kidsMode), ('Bearer ME', 'false'))
TUBI[KIDS] = (200, {'kids': LISTED})
pick(1)
TUBI.pop(SETTINGS_URL)
pick(0)
check('PIN unknown because Tubi is unreachable: stays a kid', start().bearer, 'Bearer KID')
start().doFunction('logout')
check('and signing out is no way round it', start().bearer, 'Bearer KID')
TUBI[SETTINGS_URL] = (200, {'parent': {'has_pin': False}})
start().doFunction('logout')
check('an account with no PIN is not asked', start().auth.signedIn, False)
pick()
check('signed out: says to sign in', SAID, ['30072'])

print('\nadding, changing and deleting them')
NEW = dict(KID, tubi_id='kid-9', first_name='Sam', access_token='SAM', parental_rating_v2=1)


def family(**more):
    return linked(**dict({KIDS: (200, {'kids': LISTED}), SETTINGS_URL: (200, dict(ME))}, **more))


me = family(**{SETTINGS_URL: (200, {'has_password': True, 'has_pin': False})})
TUBI[KIDS] = [(200, {'kids': []}), (200, NEW), (200, {'kids': [dict(NEW, access_token=None)]})]
pick(1, 2, 1, again=True, input={'30084': ' Sam ', '30088': ['12', '1234']})
check('added, with the PIN once it is four digits', (sent('post'), '30089' in SAID),
      ([({'name': 'Sam', 'parental_rating_v2': 1, 'pin': '1234'}, 'Bearer ME')], True))
check('and can be switched to at once', start().bearer, 'Bearer SAM')
family()
pick(3, 0, input={'30084': 'Kim'})
check('an account with a PIN is not offered another', sent('post'), [({'name': 'Kim', 'parental_rating_v2': 4}, 'Bearer ME')])
pick(3, input='')
check('no name: nothing happens', sent('post'), [])
TUBI[KIDS] = [(200, {'kids': LISTED}), (409, {'message': 'name taken'})]
pick(3, 0, input={'30084': 'Robin'})
check('refused: says why', 'failed: name taken' in SAID, True)

family()
pick(4, 0, how=0, input={'30084': 'Bob'})
check('renamed', sent('patch'), [({'tubi_id': 'kid-1', 'name': 'Bob'}, 'Bearer ME')])
pick(4, 0, 2, how=1, input={'30091': 'secret'})
check('ages changed, with the password', sent('patch'),
      [({'tubi_id': 'kid-1', 'parental_rating_v2': 1, 'password': 'secret'}, 'Bearer ME')])
pick(5, input={'30088': '4321', '30091': 'secret'})
check('PIN set, with the password', sent('post', KIDS + '/pin'), [({'pin': '4321', 'password': 'secret'}, 'Bearer ME')])
check('which is not kept', 'secret' in open(SESSION).read() or 'secret' in str(SETTINGS), False)

pick(4, 0, how=2, input={'30091': 'secret'})
check('delete: nothing without a yes', (SAID[2], sent('delete')), ('delete Robin?', []))
pick(4, 0, how=2, again=True)
check('nor without the password', sent('delete'), [])
TUBI[KIDS] = [(200, {'kids': LISTED}), (403, {})]
pick(4, 0, how=2, again=True, input={'30091': 'wrong'})
check('a wrong password: says so, and it is still there', ('30087' in SAID, len(start().auth.active['kids'])), (True, 2))
TUBI[KIDS] = [(200, {'kids': LISTED}), (200, {}), (200, {'kids': LISTED[1:]})]
pick(4, 0, how=2, again=True, input={'30091': 'secret'})
check('deleted: that profile, by its id', sent('delete'),
      [({'tubi_id': 'kid-1', 'password': 'secret', 'reasons': []}, 'Bearer ME')])
check('and gone from here', [k['tubi_id'] for k in start().auth.active['kids']], ['kid-2'])
for other in ('me-1', None, ''):
    del CALLS[:]
    try:
        start().auth.deleteKid(other, 'secret')
    except tubi_auth.TubiAuthError:
        pass
    check('never anything but a kids profile (%r)' % (other,), CALLS, [])
family(**{SETTINGS_URL: (200, {'has_password': False, 'has_pin': True})})
pick(4, 0, how=2, again=True)
check('an account with no password is sent to Tubi\'s site', ('30090' in SAID, sent('delete')), (True, []))

print('\nHome')
ROWS = {'/api/v8/homescreen': (200, {'containers': [{'id': 'featured', 'title': 'Featured', 'children': ['1']}]})}


def home(me):
    me.addMenuItem = lambda name, mode, ilist, url, *a, **k: ilist + [(mode, url)]
    return me.getAddonSearch('home', [])


me = linked(**dict(ROWS, **{'/api/v1/reminders': (200, {'reminders': [{'content_id': 5, 'content_type': 'movie'}]}),
                            '/api/v1/leaving_soon': (200, {'content_ids': [{'content_id': 6, 'content_type': 'series'}]})}))
check('both rows follow Tubi\'s own', home(me), [('GS', 'featured'), ('SE', 'reminders'), ('SE', 'leaving')])
me.addContent = lambda content, ilist, inList=False: ilist + [content['id']]
me.api.contents = lambda ids: [{'id': i} for i in ids]
check('and open to their titles', (me.getAddonSearch('reminders', []), me.getAddonSearch('leaving', [])), (['5'], ['6']))
TUBI['/api/v1/reminders'] = (200, {'reminders': []})
TUBI['/api/v1/leaving_soon'] = (500, {})
check('empty or failing, they stay out and Home stands', home(start()), [('GS', 'featured')])
me = fresh(tubi=ROWS)
del CALLS[:]
check('signed out, Home is as it was', (home(me), [c[1] for c in CALLS]), ([('GS', 'featured')], ['/api/v8/homescreen']))

print('\n%d failed' % len(failures) if failures else '\nall ok')
sys.exit(1 if failures else 0)
