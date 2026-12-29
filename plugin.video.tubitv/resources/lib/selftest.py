# -*- coding: utf-8 -*-
"""The test of the connection: does the addon work here, with these settings?

Settings -> Test connection runs it. It drives the addon's own TubiAuth and
TubiApi, the same calls the listings and playback make, and changes nothing:
no My List, no ratings, no progress reports. The report holds counts, HTTP
codes and the names of exception types only - no titles, account names or
addresses - so it can be pasted into a bug report. The full errors go to the
Kodi log. No dialogs in here, so it can run from a script too.

Signed in, it also reads what only an account has - My List, Continue
Watching and a title's rating - which the daily endpoint check cannot, as it
runs with no account. The addon reads the first two on every listing and
only logs a failure, so a broken one would otherwise go unnoticed: no resume
points, and "Add to My List" on everything. A call that answers but in a
shape the addon no longer reads still passes here (an empty list looks the
same); what this catches is an endpoint that moved or a token Tubi refuses.
Nothing that changes the account is tried: adding to or removing from My
List, rating, reporting progress, Continue Watching removals and sign-out are
left to real use.
"""
import os
import platform
import time

import requests
import xbmc
import xbmcaddon
import xbmcvfs

from resources.lib import tubi_api
from resources.lib.tubi_api import TubiApi
from resources.lib.tubi_auth import TubiAuth, TubiAuthError

ADDON_ID = 'plugin.video.tubitv'
TIMEOUT = 20
# How many category items to ask about before deciding none has a stream
CANDIDATES = 8
# The letter a content payload marks a series with (see scraper.SERIES)
SERIES_TYPE = 's'


class Canceled(Exception):
    pass


class Problem(Exception):
    """A failure found by the test itself. Its text is short and holds no private data"""


def _reason(exc):
    """What the report may say about a failure: the type and an HTTP status

    Never the message: TubiApiError's carries the request url, device id and
    all, and a sign-in error's can carry what Tubi said about the account.
    """
    if isinstance(exc, Problem):
        return str(exc)
    name = type(exc).__name__
    if isinstance(exc, TubiAuthError) and not exc.reached:
        return '%s, could not reach Tubi' % name
    status = getattr(exc, 'status', None)
    if status is None:
        response = getattr(exc, 'response', None)
        if isinstance(response, requests.Response):
            status = response.status_code
    if status is not None:
        return '%s, HTTP %d' % (name, status)
    cause = getattr(exc, 'cause', None)
    return '%s, %s' % (name, cause) if cause else name


class Report(object):
    """The lines of the result"""

    def __init__(self, on_step):
        self.lines, self.failed, self.on_step = [], 0, on_step

    def note(self, text):
        self.lines.append(text)

    def skip(self, name, why):
        self.lines.append('[COLOR gray]SKIP[/COLOR]  %s: %s' % (name, why))

    def step(self, name, function):
        """function returns (result, short text). Returns the result, or None when it failed"""
        if not self.on_step(name):
            raise Canceled
        start = time.monotonic()
        try:
            result, text = function()
        except Canceled:
            raise
        except Exception as exc:
            # The full error goes to the log only: it can hold private data
            xbmc.log('[%s] test, %s: %s %s' % (ADDON_ID, name, type(exc).__name__, exc), xbmc.LOGWARNING)
            self.failed += 1
            self.lines.append('[COLOR red]FAIL[/COLOR]  %s: %s' % (name, _reason(exc)))
            return None
        spent = time.monotonic() - start
        self.lines.append('[COLOR limegreen]OK[/COLOR]  %s: %s (%.1f s)' % (name, text, spent))
        return result


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo('version')
    except RuntimeError:
        return 'not installed'


def widevine_note():
    """Whether a Widevine CDM is where inputstream.helper puts it"""
    if xbmc.getCondVisibility('System.Platform.Android'):
        return 'Widevine: needed for encrypted titles, Android has it built in'
    folder = xbmcvfs.translatePath('special://home/cdm')
    try:
        found = any('widevine' in name.lower() for name in os.listdir(folder))
    except OSError:
        found = False
    return 'Widevine: needed for encrypted titles only, %s' % ('CDM found' if found else 'no CDM found')


def run(on_step, addon, headers):
    """Returns (number of failures, text). on_step(name) shows the progress, it returns False to stop

    headers are the addon's base request headers, without any sign-in in them.
    """
    report = Report(on_step)
    report.note('%s %s' % (ADDON_ID, version_of(ADDON_ID)))
    report.note('Kodi %s, %s %s' % (xbmc.getInfoLabel('System.BuildVersion'), platform.system(), platform.machine()))
    report.note('InputStream Adaptive %s' % version_of('inputstream.adaptive'))
    report.note(widevine_note())
    report.note('')
    allowHdcp = addon.getSetting('allow_hdcp') == 'true'
    try:
        auth = TubiAuth(addon)
        report.step('Login', lambda: check_login(auth))
        headers = report.step('Access token', lambda: check_token(auth, dict(headers)))
        if headers:
            api = TubiApi(headers, auth.deviceId, userId=auth.userId,
                          kids=addon.getSetting('kids_mode') == 'true')
            # Only an account has these. Gone by the token actually sent, not
            # by signedIn: a cached session that expired and failed to renew
            # leaves signedIn true while the device token went out instead.
            signedIn = bool(auth.accountToken)
            if signedIn:
                report.step('My List', lambda: check_my_list(api))
                report.step('Continue Watching', lambda: check_history(api))
            else:
                report.skip('My List, Continue Watching, Rating', 'not signed in')
            report.step('Home', lambda: check_home(api))
            categories = report.step('Categories', lambda: check_categories(api))
            items = content = None
            if categories:
                items = report.step('Category contents', lambda: check_container(api, categories))
            if items:
                content = report.step('Title details', lambda: check_title(api, items))
            if signedIn:
                if content:
                    report.step('Rating', lambda: check_rating(api, content))
                else:
                    report.skip('Rating', 'no title to ask about')
            if content:
                report.step('Stream address', lambda: check_stream(content, allowHdcp))
            channels = report.step('Live TV channels', lambda: check_channels(api))
            if channels:
                report.step('Live stream address', lambda: check_live_stream(channels))
                report.step('TV guide', lambda: check_guide(api, channels))
    except Canceled:
        report.note('Canceled')
    report.note('')
    report.note('%d failed, the log of Kodi has the details' % report.failed if report.failed else 'No problem found')
    return report.failed, '\n'.join(report.lines)


def check_login(auth):
    """The saved sign-in, as the addon uses it on every start. Without one Tubi is anonymous

    A failure in the last few minutes would be replayed without asking Tubi,
    so it is forgotten first: this reports on now. A session still inside
    its expiry is not checked with Tubi here; My List, an account's own
    call, is what shows whether its token still works.
    """
    auth.retryNow()
    before = (auth.cache.get('user') or {}).get('access_token')
    session = auth.session()
    if session is None:
        return None, 'not signed in, anonymous'
    if before and session.get('access_token') == before:
        return session, 'signed in, saved session'
    return session, 'signed in just now'


def check_token(auth, headers):
    """The bearer every content call needs. A failed sign-in still leaves the device token"""
    try:
        auth.apply(headers)
    except TubiAuthError:
        if not headers.get('Authorization'):
            raise
    if not headers.get('Authorization', '').startswith('Bearer '):
        raise Problem('no bearer token')
    return headers, 'account token' if auth.accountToken else 'device token'


def check_my_list(api):
    """My List, read the way every listing reads it to offer Add or Remove"""
    entries = api.queue()
    return entries, '%d saved' % len(entries)


def check_history(api):
    """Continue Watching, read the way every listing reads it for resume points"""
    entries = api.history()
    return entries, '%d in progress' % len(entries)


def check_rating(api, content):
    """The rating of the title found above, the call liking or disliking makes first

    Which way the account rated it is the account's business, so the report
    says only that Tubi answered.
    """
    api.rating(str(content['id']), isSeries=False)
    return True, 'answered'


def check_home(api):
    """The Home rows, both of the calls the Tubi site makes; personalised when signed in"""
    rows = api.homescreenAll()
    if not rows:
        raise Problem('no rows')
    return rows, '%d rows' % len(rows)


def check_categories(api):
    categories = [c for c in api.browseList() if c.get('id')]
    if not categories:
        raise Problem('no categories')
    return categories, '%d categories' % len(categories)


def check_container(api, categories):
    items, _ = api.container(str(categories[0]['id']))
    if not items:
        raise Problem('the category is empty')
    return items, '%d titles' % len(items)


def check_title(api, items):
    """The first film of the category that Tubi serves with streams"""
    films = [i for i in items if i.get('id') and str(i.get('type')) != SERIES_TYPE][:CANDIDATES]
    if not films:
        raise Problem('no film in the category')
    for film in films:
        try:
            content = api.content(str(film['id']))
        except tubi_api.TubiApiError as exc:
            xbmc.log('[%s] test, a title failed: %s' % (ADDON_ID, exc), xbmc.LOGDEBUG)
            continue
        if content.get('video_resources'):
            return content, '%d streams offered' % len(content['video_resources'])
    raise Problem('none of %d titles has streams' % len(films))


def check_manifest(url):
    """One GET of an HLS manifest. Nothing is played, no licence is asked for"""
    response = requests.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    if not response.text.lstrip().startswith('#EXTM3U'):
        raise Problem('not an HLS manifest')
    return 'HLS manifest, %d' % response.status_code


def check_stream(content, allowHdcp):
    manifest, licenseUrl = tubi_api.pickResource(content, allowHdcp=allowHdcp)
    if not manifest:
        raise Problem('no playable stream')
    return True, '%s, %s' % (check_manifest(manifest), 'encrypted (Widevine)' if licenseUrl else 'not encrypted')


def check_channels(api):
    channels, _ = api.liveChannels()
    playable = [c for c in channels if tubi_api.pickResource(c)[0]]
    if not playable:
        raise Problem('no live channel with a stream')
    return playable, '%d channels, %d with a stream' % (len(channels), len(playable))


def check_live_stream(channels):
    return True, check_manifest(tubi_api.pickResource(channels[0])[0])


def check_guide(api, channels):
    ids = [c.get('id') for c in channels[:3] if c.get('id')]
    rows = api.liveProgramming(ids)
    programmes = sum(len(row.get('programs') or []) for row in rows)
    if not programmes:
        raise Problem('no programmes')
    return True, '%d programmes for %d channels' % (programmes, len(ids))
