# -*- coding: utf-8 -*-
# Tubi account authentication
#
# Tubi retired the old ``POST https://tubitv.com/oz/auth/login/`` form post, so
# the addon can no longer trade a username/password for a ``connect.sid``
# cookie in one call. The current web client signs in like this:
#
#   1. POST /device/anonymous/signing_key  -> {"id": ..., "key": ...}
#      The request carries a PKCE style challenge, base64url(sha256(verifier)).
#   2. POST /device/anonymous/token        -> anonymous device token
#      The query string is signed TUBI-HMAC-SHA256 (an AWS SigV4 lookalike)
#      with the key handed out in step 1.
#   3. POST /api/v2/user/login             -> user access/refresh token
#      Authorization: Bearer <anonymous access token from step 2>.
#   4. POST https://tubitv.com/oz/user     -> Set-Cookie: connect.sid
#      Registers the tokens with the web frontend, which is what the /oz
#      content endpoints used by the scraper authenticate against.
#
# Or, with nothing typed in Kodi, the way Tubi's TV apps do it:
#
#   1. POST /user_device/code/generate     -> a short code and its token
#   2. the viewer enters the code at tubitv.com/activate, signed in there
#      however they like - Google, an emailed code, a password
#   3. POST /user_device/code/status       -> pending, then the same answer a
#      password login gives
#
# There is no password to sign in with again afterwards, so that session is
# kept alive with its refresh token (POST /user_device/login/refresh).
#
# Tokens are cached in the addon profile so a browse or a playback does not
# repeat the whole handshake on every plugin invocation.
#
import base64
import hashlib
import hmac
import json
import os
import time
import uuid

import requests
import xbmc
import xbmcvfs

ACCOUNT_API = 'https://account.production-public.tubi.io'
WEB_API = 'https://tubitv.com'

PLATFORM = 'web'
ALGORITHM = 'TUBI-HMAC-SHA256'
SIGNED_HEADERS = 'content-type'
SIGNING_KEY_VERSION = '1.0.0'

# Refresh a token this many seconds before the server side expiry.
EXPIRY_MARGIN = 300
# Do not hammer the login endpoint when the credentials are simply wrong.
RETRY_AFTER_FAILURE = 900
# How long a token is trusted when Tubi does not say and it cannot be read.
DEFAULT_LIFE = 3600
# The account service's kids profiles
KIDS = '/accounts/kids'
# The account service's emailed sign-in links
MAGIC_LINK = '/device/magic_link'
# Where the viewer enters a sign-in code
ACTIVATE_URL = 'tubitv.com/activate'
TIMEOUT = 15


class TubiAuthError(Exception):
    """Raised when Tubi refuses the credentials or the handshake fails.

    ``fresh`` is False when the error is replayed from the failure cache
    rather than raised by an actual sign-in attempt, so the caller can keep
    quiet instead of nagging on every single directory listing. ``reached``
    is False when Tubi could not be reached at all, and ``status`` is the
    HTTP status it refused with: unlike the message, both are safe to show,
    which is what Test connection reports.
    """

    def __init__(self, message, fresh=True, status=None, reached=True, expired=False):
        super(TubiAuthError, self).__init__(message)
        self.fresh = fresh
        self.status = status
        self.reached = reached
        self.expired = expired          # a sign-in code that ran out


class TubiAuth(object):

    def __init__(self, addon):
        self.addon = addon
        self.addonName = addon.getAddonInfo('name')
        self.profile = xbmcvfs.translatePath(addon.getAddonInfo('profile'))
        self.cacheFile = os.path.join(self.profile, 'session.json')
        self.cache = self._readCache()

    # ------------------------------------------------------------------ cache

    def _readCache(self):
        try:
            with open(self.cacheFile, 'r') as fh:
                cache = json.load(fh)
            if isinstance(cache, dict):
                return cache
        except Exception:
            pass
        return {}

    def _writeCache(self):
        try:
            if not xbmcvfs.exists(self.profile):
                xbmcvfs.mkdirs(self.profile)
            with open(self.cacheFile, 'w') as fh:
                json.dump(self.cache, fh)
        except Exception as err:
            self.log('unable to store the session cache : %s' % err)

    def log(self, txt, level=None):
        xbmc.log(msg='%s : %s' % (self.addonName, txt),
                 level=xbmc.LOGDEBUG if level is None else level)

    def clear(self):
        """Forget every cached token, keeping the device id."""
        self.cache = {'device_id': self.deviceId}
        self._writeCache()

    def signOut(self):
        """Tell Tubi the device is signing out, then forget it locally.

        Best effort on Tubi's side: a sign-out the server never hears about
        still has to leave the addon signed out, so the local tokens go
        whatever happens. Mirrors what the site does - the account service
        first, then the web session and its profile entry.
        """
        session = self.cache.get('user') or {}
        token = session.get('access_token')
        cookies = '; '.join(['deviceId=%s' % self.deviceId,
                             'connect.sid=%s' % session.get('connect_sid', '')])
        told = 0
        if token:
            told += self._quietly('device', self._post,
                                  ''.join([ACCOUNT_API, '/user_device/logout']),
                                  json.dumps({'platform': PLATFORM, 'device_id': self.deviceId},
                                             separators=(',', ':')),
                                  headers={'Authorization': ''.join(['Bearer ', token])})
        if session.get('tubi_id'):
            told += self._quietly('profile', requests.delete,
                                  ''.join([WEB_API, '/oz/user/list/', session['tubi_id']]),
                                  headers={'Cookie': cookies}, timeout=TIMEOUT)
        if session.get('connect_sid'):
            told += self._quietly('session', self._post,
                                  ''.join([WEB_API, '/oz/user/logout']),
                                  json.dumps({'intentional': True}, separators=(',', ':')),
                                  headers={'Cookie': cookies})
        # Which credentials were signed out of, remembered before they go.
        # Sign out is an action button inside the settings dialog, and that
        # dialog keeps its own copy of every field and writes it back when it
        # closes - so emptying the settings from in here is undone moments
        # later and the addon signs straight back in. Recording the
        # fingerprint in the session cache, which the dialog cannot touch, is
        # what actually holds. Editing either field changes the fingerprint
        # and lifts the block by itself.
        username = self.addon.getSetting('login_name')
        password = self.addon.getSetting('login_pass')
        fingerprint = self._fingerprint(username, password) if username and password else None

        self.clear()
        if fingerprint is not None:
            self.cache['signed_out'] = fingerprint
            self._writeCache()
        forgotten = self.forgetCredentials()
        self.log('signed out, %d of 3 told to Tubi, credentials %s' % (
            told, 'cleared' if forgotten else 'were not set'), level=xbmc.LOGINFO)

    def forgetCredentials(self):
        """Empty the stored email and password. True if there were any."""
        had = False
        for key in ('login_name', 'login_pass'):
            try:
                if self.addon.getSetting(key):
                    had = True
                self.addon.setSetting(key, '')
            except Exception as err:
                self.log('could not clear %s : %s' % (key, err), level=xbmc.LOGWARNING)
        return had

    def _quietly(self, step, call, *args, **kwargs):
        """Run one sign-out step. Returns 1 when Tubi heard it, 0 otherwise."""
        try:
            call(*args, **kwargs)
            return 1
        except Exception as err:
            self.log('sign-out step "%s" failed, carrying on : %s' % (step, err),
                     level=xbmc.LOGWARNING)
            return 0

    # ----------------------------------------------------------------- device

    @property
    def deviceId(self):
        deviceId = self.cache.get('device_id')
        if not deviceId:
            deviceId = str(uuid.uuid4())
            self.cache['device_id'] = deviceId
            self._writeCache()
        return deviceId

    # ---------------------------------------------------------------- signing

    @staticmethod
    def _codeVerifier():
        return base64.b16encode(os.urandom(16)).decode('ascii').lower()

    @staticmethod
    def _codeChallenge(verifier):
        digest = hashlib.sha256(verifier.encode('utf-8')).digest()
        return base64.urlsafe_b64encode(digest).decode('ascii')

    @staticmethod
    def _sign(payload, path, key):
        """Sign a request body the way the Tubi web client does.

        Returns the exact body that has to go on the wire - the signature
        covers the serialised text, so it may not be re-encoded afterwards -
        together with the signature query parameters.
        """
        body = json.dumps(payload, separators=(',', ':'))
        canonical = '\n'.join(['POST',
                               path,
                               '',
                               'content-type:application/json',
                               '',
                               SIGNED_HEADERS,
                               hashlib.sha256(body.encode('utf-8')).hexdigest()])
        stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
        stringToSign = '\n'.join([ALGORITHM,
                                  stamp,
                                  hashlib.sha256(canonical.encode('utf-8')).hexdigest()])

        signingKey = b'TUBI' + base64.b64decode(key)
        signingKey = hmac.new(signingKey, stamp.split('T')[0].encode('utf-8'), hashlib.sha256).digest()
        signingKey = hmac.new(signingKey, b'tubi_request', hashlib.sha256).digest()
        signature = hmac.new(signingKey, stringToSign.encode('utf-8'), hashlib.sha256).hexdigest()

        params = {'X-Tubi-Algorithm': ALGORITHM,
                  'X-Tubi-Date': stamp,
                  'X-Tubi-Expires': 30,
                  'X-Tubi-SignedHeaders': SIGNED_HEADERS,
                  'X-Tubi-Signature': signature}
        return body, params

    @staticmethod
    def _post(url, body, params=None, headers=None):
        postHeaders = {'Content-Type': 'application/json',
                       'Accept': 'application/json',
                       'Origin': WEB_API,
                       'Referer': ''.join([WEB_API, '/login'])}
        if headers is not None:
            postHeaders.update(headers)
        try:
            return requests.post(url, params=params, data=body.encode('utf-8'),
                                 headers=postHeaders, timeout=TIMEOUT)
        except requests.exceptions.RequestException as err:
            # A refused or timed-out connection is a failure to sign in like
            # any other, and has to arrive as one. Every caller here, and
            # apply() above them, handles TubiAuthError and nothing else - so
            # an unwrapped ConnectionError escapes all the way out of
            # default.py's import and kills the addon outright, which is what
            # an offline or firewalled Kodi used to do on every single
            # invocation. tubi_api wraps all four of its verbs the same way.
            raise TubiAuthError('could not reach Tubi : %s' % err, reached=False)

    @staticmethod
    def _bearer(token):
        return {'Authorization': ''.join(['Bearer ', token or ''])}

    @staticmethod
    def _errorMessage(response, fallback):
        try:
            body = response.json()
            return body.get('message') or body.get('code') or fallback
        except Exception:
            return fallback

    # ------------------------------------------------------- anonymous device

    def anonymousToken(self):
        """A signed device token. Every account call needs one as its bearer."""
        cached = self.cache.get('anonymous') or {}
        if cached.get('access_token') and cached.get('expires_at', 0) > time.time() + EXPIRY_MARGIN:
            return cached['access_token']

        deviceId = self.deviceId
        verifier = self._codeVerifier()
        payload = {'challenge': self._codeChallenge(verifier),
                   'version': SIGNING_KEY_VERSION,
                   'platform': PLATFORM,
                   'device_id': deviceId}
        response = self._post(''.join([ACCOUNT_API, '/device/anonymous/signing_key']),
                              json.dumps(payload, separators=(',', ':')))
        if response.status_code != 200:
            raise TubiAuthError(self._errorMessage(response, 'signing key request failed (%s)' % response.status_code),
                                status=response.status_code)
        signingKey = response.json()

        # The key order below is part of the signature - it has to match the
        # body that is actually posted.
        payload = {'verifier': verifier,
                   'id': signingKey['id'],
                   'platform': PLATFORM,
                   'device_id': deviceId}
        body, params = self._sign(payload, '/device/anonymous/token', signingKey['key'])
        response = self._post(''.join([ACCOUNT_API, '/device/anonymous/token']), body, params=params)
        if response.status_code != 200:
            raise TubiAuthError(self._errorMessage(response, 'device token request failed (%s)' % response.status_code),
                                status=response.status_code)

        token = response.json()
        self.cache['anonymous'] = {'access_token': token['access_token'],
                                   'refresh_token': token.get('refresh_token'),
                                   'expires_at': time.time() + int(token.get('expires_in', 0))}
        self._writeCache()
        return token['access_token']

    # ------------------------------------------------------------------ login

    def _login(self, username, password):
        payload = {'type': 'email',
                   'platform': PLATFORM,
                   'device_id': self.deviceId,
                   'credentials': {'email': username, 'password': password}}
        headers = {'Authorization': ''.join(['Bearer ', self.anonymousToken()])}
        response = self._post(''.join([ACCOUNT_API, '/api/v2/user/login']),
                              json.dumps(payload, separators=(',', ':')), headers=headers)
        if response.status_code != 200:
            raise TubiAuthError(self._errorMessage(response, 'login failed (%s)' % response.status_code),
                                status=response.status_code)
        return response.json()

    def _webSession(self, user):
        """Hand the tokens to the frontend and collect the connect.sid cookie."""
        payload = {'authType': 'EMAIL',
                   'userId': user.get('user_id'),
                   'name': user.get('name'),
                   'first_name': user.get('first_name'),
                   'email': user.get('email'),
                   'accessToken': user.get('access_token'),
                   'refreshToken': user.get('refresh_token'),
                   'expiresIn': user.get('expires_in'),
                   'hasPassword': user.get('has_password'),
                   'hasAge': user.get('has_age'),
                   'avatarUrl': user.get('avatar_url'),
                   'tubiId': user.get('tubi_id'),
                   'kids': user.get('kids', []),
                   'isMultipleAccountsEnabled': True}
        headers = {'Cookie': ''.join(['deviceId=', self.deviceId])}
        response = self._post(''.join([WEB_API, '/oz/user']),
                              json.dumps(payload, separators=(',', ':')), headers=headers)
        if response.status_code not in (200, 201, 204):
            raise TubiAuthError(self._errorMessage(response, 'session handover failed (%s)' % response.status_code),
                                status=response.status_code)
        return response.cookies.get('connect.sid')

    def signIn(self, username, password):
        """Sign in and cache the result. Returns the cached session."""
        user = self._login(username, password)
        session = self._stored(user)
        session['connect_sid'] = self._webSession(user)
        session['credentials'] = self._fingerprint(username, password)
        self.cache['user'] = session
        self.cache.pop('failure', None)
        self._writeCache()
        self.log('signed in as %s' % session.get('name'), level=xbmc.LOGINFO)
        return session

    @classmethod
    def _stored(cls, user, kid=False):
        """What is kept of Tubi's answer to a sign-in, kids profiles included.

        Each kid comes in the same shape, with tokens of its own.
        """
        session = {'user_id': user.get('user_id'),
                   'name': user.get('name') or user.get('first_name'),
                   'tubi_id': user.get('tubi_id'),
                   'access_token': user.get('access_token'),
                   'refresh_token': user.get('refresh_token'),
                   'expires_at': cls._expiry(user)}
        if kid:
            session['rating'] = user.get('parental_rating_v2')
        else:
            session['kids'] = [cls._stored(each, kid=True) for each in user.get('kids') or []
                               if each.get('tubi_id')]
        return session

    @staticmethod
    def _expiry(answer):
        """When a token runs out: what Tubi says, else what the token says."""
        try:
            return time.time() + int(answer['expires_in'])
        except (KeyError, TypeError, ValueError):
            pass
        try:
            claims = answer['access_token'].split('.')[1]
            claims += '=' * (-len(claims) % 4)
            return float(json.loads(base64.urlsafe_b64decode(claims))['exp'])
        except Exception:
            return time.time() + DEFAULT_LIFE

    # ---------------------------------------------------------- sign-in code

    def startLink(self):
        """Ask for a sign-in code. Returns (code to show, token to poll with)."""
        response = self._post(''.join([ACCOUNT_API, '/user_device/code/generate']),
                              json.dumps({'device_id': self.deviceId, 'platform': PLATFORM}))
        if response.status_code != 200:
            raise TubiAuthError(self._errorMessage(response, 'no sign-in code (%s)' % response.status_code),
                                status=response.status_code)
        answer = response.json()
        return answer['activation_code'], answer['activation_token']

    def checkLink(self, token):
        """Whether the code was entered: the new session, or None while it waits.

        Raises once the code has expired. A hiccup on Tubi's side counts as
        still waiting - the viewer may be typing the code in right now.
        """
        response = self._post(''.join([ACCOUNT_API, '/user_device/code/status']),
                              json.dumps({'device_id': self.deviceId, 'platform': PLATFORM,
                                          'activation_token': token}))
        if response.status_code >= 500 or response.status_code == 429:
            return None
        if response.status_code != 200:
            raise TubiAuthError(self._errorMessage(response, 'code refused (%s)' % response.status_code),
                                status=response.status_code)
        answer = response.json()
        if answer.get('access_token') and answer.get('user_id'):
            return self._keep(answer, 'a code')
        if str(answer.get('status')).lower() == 'expired':
            raise TubiAuthError('the code expired', expired=True)
        return None

    def startEmailLink(self, email):
        """Have Tubi email a sign-in link. Returns the id to ask about it with.

        Tubi answers the same for an address it does not know, or that is none.
        """
        return self._account('post', MAGIC_LINK, {'email': email, 'device_id': self.deviceId,
                                                  'platform': PLATFORM},
                             session=self._device())['uid']

    def _device(self):
        """The device's own session, for what is asked before anyone signs in."""
        return {'access_token': self.anonymousToken()}

    def checkEmailLink(self, uid):
        """Whether the emailed link was opened: the new session, or None.

        Tubi knows nothing of a link until then (404 LINK_NOT_FOUND), so no
        answer but a signed-in account ends the wait.
        """
        try:
            answer = self._account('get', '/'.join([MAGIC_LINK, uid]), session=self._device())
        except TubiAuthError as err:
            if err.status != 404:
                # Not the error itself, which can hold the link's id
                self.log('asking about the emailed link failed (%s)' % err.status, level=xbmc.LOGWARNING)
            return None
        if answer.get('access_token') and answer.get('user_id'):
            return self._keep(answer, 'an emailed link')
        return None

    def signInOnce(self, username, password):
        """Sign in with an email and password that are not kept."""
        return self._keep(self._login(username, password), 'a password')

    def _keep(self, answer, how):
        """Take up a sign-in with nothing stored to repeat it, only to renew it."""
        session = self._stored(answer)
        session['linked'] = True
        # Whatever email and password the settings hold now are not what
        # signed this in; only changing them means wanting them instead.
        session['credentials'] = self._settingsFingerprint()
        self.cache['user'] = session
        self.cache.pop('profile', None)
        self.cache.pop('failure', None)
        self._writeCache()
        self.log('signed in with %s' % how, level=xbmc.LOGINFO)
        return session

    def _settingsFingerprint(self):
        username = self.addon.getSetting('login_name')
        password = self.addon.getSetting('login_pass')
        return self._fingerprint(username, password) if username and password else None

    def _linkStands(self, user):
        """Whether a code sign-in is still the one wanted.

        It gives way only to an email and password entered since - not to the
        pair that was there already, nor to one signed out of, which the
        settings dialog is known to write back.
        """
        now = self._settingsFingerprint()
        return bool(user.get('linked')) and now in (None, user.get('credentials'),
                                                    self.cache.get('signed_out'))

    def _renew(self, session):
        """Keep a session alive with its refresh token; returns it.

        For the sessions no password can mint again: a code sign-in, and a
        kids profile. Refused outright, a code sign-in is over and is
        forgotten; anything else keeps the session and is retried later.
        """
        if session.get('expires_at', 0) > time.time() + EXPIRY_MARGIN:
            return session
        key = 'renew:%s' % session.get('tubi_id')
        failure = self.cache.get('failure') or {}
        if failure.get('credentials') == key and failure.get('at', 0) > time.time() - RETRY_AFTER_FAILURE:
            raise TubiAuthError(failure.get('message', 'could not renew the sign-in'), fresh=False)
        try:
            response = self._post(''.join([ACCOUNT_API, '/user_device/login/refresh']),
                                  json.dumps({'platform': PLATFORM, 'device_id': self.deviceId}),
                                  headers=self._bearer(session.get('refresh_token')))
            if response.status_code in (401, 403) and session.get('linked'):
                self.cache.pop('user', None)
                self.cache.pop('profile', None)
                self._writeCache()
                raise TubiAuthError('the sign-in has ended, please sign in again',
                                    status=response.status_code)
            if response.status_code != 200:
                raise TubiAuthError(self._errorMessage(response, 'renewal failed (%s)' % response.status_code),
                                    status=response.status_code)
            answer = response.json()
            if not answer.get('access_token'):
                raise TubiAuthError('renewal failed, no token in the answer')
        except TubiAuthError as err:
            if 'user' in self.cache:
                self.cache['failure'] = {'credentials': key, 'at': time.time(), 'message': str(err)}
                self._writeCache()
            raise
        session['access_token'] = answer['access_token']
        session['refresh_token'] = answer.get('refresh_token') or session.get('refresh_token')
        session['expires_at'] = self._expiry(answer)
        self.cache.pop('failure', None)
        self._writeCache()
        return session

    # -------------------------------------------------------------- profiles

    @property
    def kid(self):
        """The kids profile in use, or None on the account's own."""
        wanted = self.cache.get('profile')
        for kid in (self.cache.get('user') or {}).get('kids') or []:
            if wanted and kid.get('tubi_id') == wanted:
                return kid
        return None

    @property
    def active(self):
        """The session in use: the chosen kids profile's, else the account's."""
        return self.kid or self.cache.get('user') or {}

    def _account(self, method, path, payload=None, session=None):
        """One call to the account service, as the account unless told otherwise."""
        session = session or self._accountSession() or {}
        try:
            response = getattr(requests, method)(''.join([ACCOUNT_API, path]), json=payload,
                                                 headers=self._bearer(session.get('access_token')),
                                                 timeout=TIMEOUT)
        except requests.exceptions.RequestException as err:
            raise TubiAuthError('could not reach Tubi : %s' % err, reached=False)
        if not 200 <= response.status_code < 300:
            raise TubiAuthError(self._errorMessage(response, 'refused (%s)' % response.status_code),
                                status=response.status_code)
        try:
            return response.json() or {}
        except ValueError:
            return {}

    def profiles(self):
        """The account's own session and its kids', as they are now.

        Tubi's list may come without tokens, so the ones a kid signed in with
        are carried over. A kid without any can be managed but not switched
        to. The one in use stays listed whatever Tubi says: dropping it would
        let whoever is watching out of it with no PIN asked.
        """
        user = self._accountSession()
        if user is None:
            raise TubiAuthError('not signed in')
        known = dict((kid['tubi_id'], kid) for kid in user.get('kids') or [])
        try:
            answers = self._account('get', KIDS).get('kids') or []
        except TubiAuthError as err:
            # Switching needs no more than what is already known
            self.log('could not list the profiles : %s' % err, level=xbmc.LOGWARNING)
            return [user] + list(known.values())
        kids = []
        for answer in answers:
            if not answer.get('tubi_id'):
                continue
            kid, old = self._stored(answer, kid=True), known.get(answer['tubi_id']) or {}
            if not kid['access_token']:
                for key in ('access_token', 'refresh_token', 'expires_at', 'user_id'):
                    kid[key] = kid[key] if key == 'user_id' and kid[key] else old.get(key)
            kids.append(kid)
        active = self.kid
        if active is not None and active['tubi_id'] not in [kid['tubi_id'] for kid in kids]:
            kids.append(active)
        user['kids'] = kids
        self._writeCache()
        return [user] + kids

    def accountHas(self):
        """(a password, a PIN) - which of the two the account has."""
        settings = self._account('get', '/user/settings')
        return bool(settings.get('has_password')), bool(settings.get('has_pin'))

    def addKid(self, name, rating, pin=None):
        """Create a kids profile; with a PIN, that becomes the account's."""
        payload = {'name': name, 'parental_rating_v2': rating}
        if pin:
            payload['pin'] = pin
        kid = self._stored(self._account('post', KIDS, payload), kid=True)
        if kid['tubi_id']:
            self.cache['user'].setdefault('kids', []).append(kid)
            self._writeCache()
        return kid

    def renameKid(self, tubiId, name):
        self._account('patch', KIDS, {'tubi_id': tubiId, 'name': name})

    def rateKid(self, tubiId, rating, password):
        self._account('patch', KIDS, {'tubi_id': tubiId, 'parental_rating_v2': rating, 'password': password})

    def setPin(self, pin, password):
        """Set the PIN that leaving any of the account's kids profiles takes."""
        self._account('post', ''.join([KIDS, '/pin']), {'pin': pin, 'password': password})

    def deleteKid(self, tubiId, password):
        """Delete a kids profile, for good. Nothing else can be deleted here."""
        if tubiId not in [kid['tubi_id'] for kid in (self.cache.get('user') or {}).get('kids') or []]:
            raise TubiAuthError('no such kids profile')
        self._account('delete', KIDS, {'tubi_id': tubiId, 'password': password, 'reasons': []})
        user = self.cache['user']
        user['kids'] = [kid for kid in user.get('kids') or [] if kid['tubi_id'] != tubiId]
        if self.cache.get('profile') == tubiId:
            self.cache.pop('profile')
        self._writeCache()

    def switchProfile(self, tubiId):
        """Use a kids profile, or with None the account's own."""
        if tubiId is None:
            self.cache.pop('profile', None)
        else:
            self.cache['profile'] = tubiId
        self.cache.pop('failure', None)
        self._writeCache()

    def needsPin(self):
        """Whether leaving the kids profile in use takes the account's PIN."""
        if self.kid is None:
            return False
        settings = self._account('get', '/user/settings', session=self._renew(self.kid))
        return bool((settings.get('parent') or {}).get('has_pin') or settings.get('has_pin'))

    def checkPin(self, pin):
        """Whether this is the account's PIN. Tubi decides; it is never kept."""
        try:
            self._account('post', ''.join([KIDS, '/pin/validate']), {'pin': pin}, session=self.active)
        except TubiAuthError as err:
            if err.status in (400, 401, 403):
                return False
            raise
        return True

    @staticmethod
    def _fingerprint(username, password):
        # Only ever store a digest, never the credentials themselves. Used to
        # notice that the settings changed and the cached session is stale.
        digest = hashlib.sha256(':'.join([username, password]).encode('utf-8'))
        return digest.hexdigest()

    # -------------------------------------------------------------- addon use

    def session(self):
        """The session in use, signing in again or renewing it when needed.

        ``None`` is returned when nobody is signed in - Tubi is free to
        browse, so an anonymous run is a perfectly normal outcome.
        """
        session = self._accountSession()
        if session is not None and self.kid is not None:
            return self._renew(self.kid)
        return session

    def _accountSession(self):
        """The account's own session, however it was signed in."""
        user = self.cache.get('user') or {}
        if self._linkStands(user):
            return self._renew(user)
        username = self.addon.getSetting('login_name')
        password = self.addon.getSetting('login_pass')
        if not username or not password:
            return None

        fingerprint = self._fingerprint(username, password)
        # Signed out of exactly these credentials. The settings dialog may
        # have put them back after sign out cleared them; this did not come
        # from the dialog, so it stands until they are actually changed.
        if self.cache.get('signed_out') == fingerprint:
            # Every invocation while in this state, so debug rather than info
            self.log('signed out of these credentials, staying anonymous')
            return None
        session = self.cache.get('user') or {}
        if session.get('credentials') != fingerprint:
            # The settings now hold different credentials from the ones this
            # session was minted for. Dropping it from the local variable is
            # not enough: bearer() reads the cache directly, so if the new
            # credentials then fail to sign in, every content call would go
            # on being signed as the previous account - the old token is
            # still live and still inside its expiry.
            if session:
                self.cache.pop('user', None)
                self.cache.pop('profile', None)
                self._writeCache()
                self.log('credentials changed, forgetting the previous session',
                         level=xbmc.LOGINFO)
            session = {}
        if session.get('connect_sid') and session.get('expires_at', 0) > time.time() + EXPIRY_MARGIN:
            return session

        failure = self.cache.get('failure') or {}
        if failure.get('credentials') == fingerprint and failure.get('at', 0) > time.time() - RETRY_AFTER_FAILURE:
            raise TubiAuthError(failure.get('message', 'login failed'), fresh=False)

        try:
            return self.signIn(username, password)
        except TubiAuthError as err:
            self.cache['failure'] = {'credentials': fingerprint,
                                     'at': time.time(),
                                     'message': str(err)}
            self._writeCache()
            raise
        except Exception as err:
            raise TubiAuthError(str(err))

    def retryNow(self):
        """Forget a recent sign-in failure, so the next session() really tries.

        A failure is remembered for RETRY_AFTER_FAILURE so that browsing does
        not hammer the login, and replayed meanwhile without asking Tubi. Test
        connection has to report on now - a network that has come back, or a
        password just corrected - not on a replay, so it calls this first.
        """
        if self.cache.pop('failure', None) is not None:
            self._writeCache()

    @property
    def accountToken(self):
        """The signed in user's token while it is live, otherwise None.

        Narrower than signedIn, which is true of any cached session: one past
        its expiry that failed to renew is still cached, while bearer() has
        already fallen back to the device token.
        """
        session = self.active
        if session.get('access_token') and session.get('expires_at', 0) > time.time() + EXPIRY_MARGIN:
            return session['access_token']
        return None

    def bearer(self):
        """The token the content API authenticates with.

        The signed in user token when there is a live one, otherwise the
        anonymous device token - Tubi serves its free catalogue to either.
        """
        return self.accountToken or self.anonymousToken()

    @property
    def signedIn(self):
        return bool(self.active.get('access_token'))

    @property
    def userId(self):
        """The signed in account id, which Tubi uses to personalise the guide."""
        return self.active.get('user_id')

    def apply(self, headers):
        """Fill in the headers the content API expects.

        Signing in is best effort: when it fails, the anonymous device token
        still gets browsing working, so the headers are filled in as far as
        they can be before the failure is reported.
        """
        error = None
        session = None
        try:
            session = self.session()
        except TubiAuthError as err:
            error = err

        cookies = [''.join(['deviceId=', self.deviceId])]
        if session and session.get('connect_sid'):
            cookies.append(''.join(['connect.sid=', session['connect_sid']]))
        headers['Cookie'] = ''.join(['; '.join(cookies), ';'])
        headers['Origin'] = WEB_API
        headers['Referer'] = ''.join([WEB_API, '/'])

        try:
            headers['Authorization'] = ''.join(['Bearer ', self.bearer()])
        except TubiAuthError as err:
            if error is None:
                error = err

        if error is not None:
            raise error
        return headers
