# -*- coding: utf-8 -*-
# GNU General Public License v3.0 (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Settings > Test connection: does the add-on work here, with this sign-in?

Uses the add-on's own classes (RedBullTV, Account). It changes nothing: no My
List change, no progress saved, no new sign-in, and nothing is played (a
stream's playlist is read once). The report holds counts, HTTP codes and
error types only, no titles, names, e-mail, tokens or addresses; the full
errors go to Kodi's log. No dialogs here.
"""

from __future__ import absolute_import, division, unicode_literals

import platform
import time

import xbmc
import xbmcaddon

ADDON_ID = 'plugin.video.redbull.tv'
MAIN_LIST = 'discover'
LIVE = 'linear-borb'                     # World of Red Bull, the main 24/7 channel


class Canceled(Exception):
    pass


class Problem(RuntimeError):
    """A failure with a short, fixed reason that is safe to show."""


class Report(object):

    def __init__(self, on_step):
        self.lines, self.failed, self.on_step = [], 0, on_step

    def note(self, text):
        self.lines.append(text)

    def step(self, name, function):
        """function returns (result, short text). Returns the result, or None when it failed."""
        if not self.on_step(name):
            raise Canceled
        start = time.monotonic()
        try:
            result, text = function()
        except Canceled:
            raise
        except Exception as exc:  # pylint: disable=broad-except
            # The full error goes to the log only: it can hold private data
            xbmc.log('[{id}] test, {name}: {type} {exc}'.format(id=ADDON_ID, name=name, type=type(exc).__name__,
                                                              exc=exc), xbmc.LOGWARNING)
            self.failed += 1
            # A Problem's reason is a fixed text; anything else shows its type only
            reason = str(exc) if isinstance(exc, Problem) else type(exc).__name__
            self.lines.append('[COLOR red]FAIL[/COLOR]  {name}: {reason}'.format(name=name, reason=reason))
            return None
        spent = time.monotonic() - start
        self.lines.append('[COLOR limegreen]OK[/COLOR]  {name}: {text} ({spent:.1f} s)'.format(
            name=name, text=text, spent=spent))
        return result


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo('version')
    except RuntimeError:
        return 'not installed'


def run(on_step, redbull, profile):
    """redbull: the add-on's RedBullTV; profile: its profile folder (the saved sign-in).
    Returns (number of failures, text). on_step(name) shows the progress, it returns False to stop."""
    report = Report(on_step)
    report.note('Red Bull TV {version}'.format(version=version_of(ADDON_ID)))
    report.note('Kodi {kodi}, {system} {machine}'.format(kodi=xbmc.getInfoLabel('System.BuildVersion'),
                                                       system=platform.system(), machine=platform.machine()))
    report.note('InputStream Adaptive {isa}, Widevine: not needed (clear HLS)'.format(
        isa=version_of('inputstream.adaptive')))
    report.note('IPTV Manager {iptv}'.format(iptv=version_of('service.iptv.manager')))
    report.note('')
    canceled = False
    try:
        report.step('Login', lambda: check_login(profile))
        if report.step('Red Bull session', lambda: check_session(redbull)):
            rows = report.step('Main list', lambda: check_main_list(redbull))
            if rows:
                item = report.step('Titles in a row', lambda: check_row(redbull, rows))
                if item:
                    if report.step('Details', lambda: check_details(redbull, item)):
                        report.step('Stream address', lambda: check_stream(redbull, play_uid(item)))
            report.step('Live TV channels', lambda: check_channels(redbull))
            report.step('Live stream address', lambda: check_stream(redbull, LIVE))
            report.step('TV guide', lambda: check_guide(redbull))
    except Canceled:
        report.note('Canceled')
        canceled = True
    report.note('')
    if report.failed:
        report.note('{n} failed, the log of Kodi has the details'.format(n=report.failed))
    elif not canceled:
        report.note('No problem found')
    return report.failed, '\n'.join(report.lines)


# ---------------------------------------------------------------- steps

def check_login(profile):
    from account import Account, SignInError
    account = Account(profile)
    if not account.signed_in():
        return True, 'not signed in, anonymous'
    try:
        # Read-only: My List's ids, with the saved tokens (renewed when due, as for any other page)
        account.my_list_ids()
    except SignInError:
        if not account.signed_in():          # Red Bull refused the refresh token: the add-on signed out
            raise Problem('Red Bull refuses the saved sign-in, sign in again')
        raise Problem('My List does not answer with the saved sign-in')
    return True, 'signed in, My List answers'


def check_session(redbull):
    if not redbull.token:
        raise Problem('no session token')
    return True, 'session token received'


def check_main_list(redbull):
    content = redbull.get_content(redbull.get_product_url(MAIN_LIST))
    rows = [c for c in content.get('collections') or [] if c.get('id')]
    if not rows:
        raise Problem('Discover has no rows')
    return rows, '{n} rows in Discover'.format(n=len(rows))


def play_uid(item):
    """What the add-on plays for a list item (as generate_list_item decides): a
    film's page plays its film, a playable item itself."""
    uid = item.get('id') or ''
    base = uid[5:] if uid.startswith('page:') else uid
    kind = base.split(':')[2] if base.count(':') >= 3 else ''
    if kind == 'films':
        return base
    return uid if item.get('playable') or item.get('action') == 'play' else None


def check_row(redbull, rows):
    """The first of the first rows that has something to play."""
    for row in rows[:5]:
        items = redbull.get_content(redbull.get_collection_url(row['id'])).get('items') or []
        playable = [i for i in items if play_uid(i)]
        if playable:
            return playable[0], '{n} titles, {p} to play'.format(n=len(items), p=len(playable))
    raise Problem('nothing to play in the first rows')


def check_details(redbull, item):
    page = redbull.get_content(redbull.get_product_url(item['id']))
    if not (page.get('title') or page.get('label')):
        raise Problem('no details in the answer')
    return True, 'details arrive'          # Not the title


def check_stream(redbull, uid):
    """One GET of the playlist the add-on hands to Kodi; nothing is played."""
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    try:
        response = urlopen(Request(redbull.get_play_url(uid)), timeout=20)
    except HTTPError as exc:
        raise Problem('HTTP {code}'.format(code=exc.code))
    head = response.read(200).decode('utf-8', 'replace').lstrip()
    if not head.startswith('#EXTM3U'):
        raise Problem('the answer is not an HLS playlist')
    return True, 'HLS manifest, {code}'.format(code=response.getcode())


def check_channels(redbull):
    channels = redbull.get_live_channels()
    if not channels:
        raise Problem('no channels')
    return True, '{n} channels'.format(n=len(channels))


def check_guide(redbull):
    guide = redbull.get_iptv_epg()
    programmes = sum(len(p) for p in guide.values())
    if not programmes:
        raise Problem('no programmes')
    return True, '{c} channels, {p} programmes'.format(c=len(guide), p=programmes)
