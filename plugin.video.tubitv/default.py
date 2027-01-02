# -*- coding: utf-8 -*-
# KodiAddon
#
import re
import sys
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import iptv, selftest
from resources.lib.scraper import myAddon
from resources.lib.tubi_api import TubiApi
from resources.lib.tubi_auth import TubiAuth, TubiAuthError

ADDON_ID = 'plugin.video.tubitv'
LIVE_PATH = ''.join(['plugin://', ADDON_ID, '/?mode=LV&url=%s'])
# The three Tubi has been seen serving. Order matches the setting's values.
LANGUAGES = ['en-US', 'es-MX', 'fr-CA']

__settings__ = xbmcaddon.Addon(ADDON_ID)


def test_connection():
    """Settings -> Test connection: checks the addon here, shows a report without private data"""
    name = __settings__.getLocalizedString(30057)
    with_playback = bool(xbmcgui.Dialog().yesno(name, __settings__.getLocalizedString(30059)))
    progress = xbmcgui.DialogProgress()
    progress.create(name)
    steps = []

    def on_step(step):
        steps.append(step)
        progress.update(min(95, len(steps) * 10), step)
        return not progress.iscanceled()

    # The test signs in by itself, so it gets the headers without the sign-in
    headers = dict(ma.defaultHeaders)
    headers.pop('Authorization', None)
    headers.pop('Cookie', None)
    try:
        failed, report = selftest.run(on_step, __settings__, headers, with_playback)
    finally:
        progress.close()
    xbmc.log('[%s] test, %d failed:\n%s' % (ADDON_ID, failed, report), xbmc.LOGINFO)
    xbmcgui.Dialog().textviewer(name, report, usemono=True)


# Start of Module
addonName = re.search(r'plugin\://plugin\.video\.(.+?)/', str(sys.argv[0])).group(1)
ma = myAddon(addonName)

# Tubi is free to browse, so a missing or rejected sign-in is not fatal - the
# addon carries on with the anonymous device token and only the account
# features and the sign-in gated titles are lost.
ma.auth = TubiAuth(__settings__)
try:
    ma.auth.apply(ma.defaultHeaders)
except TubiAuthError as err:
    xbmc.log(msg='%s : sign-in failed : %s' % (ADDON_ID, err), level=xbmc.LOGWARNING)
    if err.fresh:
        xbmcgui.Dialog().notification(__settings__.getAddonInfo('name'),
                                      __settings__.getLocalizedString(30021) % err,
                                      xbmcgui.NOTIFICATION_WARNING)

# Tubi localises its categories and descriptions off the Accept-Language it
# is asked with - nothing else about a request changes.
ma.defaultHeaders['Accept-Language'] = LANGUAGES[int(__settings__.getSetting('language') or 0)]

ma.api = TubiApi(ma.defaultHeaders, ma.auth.deviceId, userId=ma.auth.userId,
                 kids=ma.auth.kid is not None or __settings__.getSetting('kids_mode') == 'true')

# Kodi hands back a query with the '=' trimmed off any empty value, e.g.
# "?mode=GM&url", which t1mlib splits on '=' and chokes on. Put it back.
if len(sys.argv) > 2 and sys.argv[2].startswith('?'):
    args = [arg if '=' in arg else ''.join([arg, '=']) for arg in sys.argv[2][1:].split('&') if arg]
    sys.argv[2] = ''.join(['?', '&'.join(args)])

# IPTV Manager calls /iptv/channels and /iptv/epg and wants the answer on the
# socket it names, not a Kodi directory listing.
query = urllib.parse.parse_qs(sys.argv[2][1:]) if len(sys.argv) > 2 else {}
port = (query.get('port') or [None])[0]
# Test connection plays through the ordinary resolve, marked so that the play
# leaves nothing for the service (see scraper.rememberPlaying)
ma.selftest = query.get('selftest') == ['1']
if query.get('mode') == ['DF'] and query.get('url') == ['test']:
    # From the settings: a script run, nothing to list or resolve
    test_connection()
elif not iptv.handle(sys.argv[0], port, ma.api, LIVE_PATH, log=ma.log):
    ma.processAddonEvent()
