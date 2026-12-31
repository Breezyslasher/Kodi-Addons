#!/usr/bin/env python3
"""What the addon hands Kodi for a title, outside Kodi.

Runs myAddon.getAddonVideo() on the real scraper with Kodi stood in for, and
checks the item it resolves: which player Kodi will use, and which DRM
properties go with it. Issue #198: a clear stream goes through
inputstream.adaptive unless "Play unencrypted titles with InputStream
Adaptive" is turned off, and an encrypted one always does.

    python3 -I tools/test_playback.py
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON = os.path.dirname(HERE)

SETTINGS = {}
RESOLVED = []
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
xbmc.getInfoLabel = lambda label: ''
xbmc.VideoStreamDetail = object


class Window(object):
    def __init__(self, wid=0):
        pass

    def getProperty(self, key):
        return ''

    def setProperty(self, key, value):
        pass

    def clearProperty(self, key):
        pass


class ListItem(object):
    def __init__(self, label='', path='', offscreen=False):
        self.path, self.props, self.mime, self.lookup, self.subs = path, {}, None, None, None

    def setProperty(self, key, value):
        self.props[key] = value

    def setMimeType(self, mime):
        self.mime = mime

    def setContentLookup(self, lookup):
        self.lookup = lookup

    def setSubtitles(self, subs):
        self.subs = subs


xbmcgui = types.ModuleType('xbmcgui')
xbmcgui.Window, xbmcgui.ListItem = Window, ListItem
xbmcgui.Dialog = lambda: types.SimpleNamespace(notification=lambda *a, **k: None)
xbmcgui.NOTIFICATION_WARNING = 'warning'

xbmcaddon = types.ModuleType('xbmcaddon')


class Addon(object):
    def __init__(self, id=None):
        self.id = id

    def getAddonInfo(self, key):
        # Kodi 22's inputstream.adaptive, as on the PC and the S26
        return {'version': '22.3.24'}.get(key, '')

    def getSetting(self, key):
        return SETTINGS.get(key, '')


xbmcaddon.Addon = Addon
xbmcplugin = types.ModuleType('xbmcplugin')
xbmcplugin.setResolvedUrl = lambda handle, ok, item: RESOLVED.append((ok, item))
xbmcvfs = types.ModuleType('xbmcvfs')
xbmcvfs.translatePath = lambda p: p
t1mlib = types.ModuleType('t1mlib')
t1mlib.t1mAddon = type('t1mAddon', (object,), {})
requests = types.ModuleType('requests')
for name, module in (('xbmc', xbmc), ('xbmcgui', xbmcgui), ('xbmcaddon', xbmcaddon),
                     ('xbmcplugin', xbmcplugin), ('xbmcvfs', xbmcvfs), ('t1mlib', t1mlib),
                     ('requests', requests)):
    sys.modules[name] = module
sys.path.insert(0, ADDON)
sys.argv = ['plugin://plugin.video.tubitv/', '7', '?mode=GV&url=1']

from resources.lib import scraper                                 # noqa: E402

# Coraline as Tubi serves it: clear hlsv6 720p and hlsv3 480p
CLEAR = {'id': '667315', 'title': 'Coraline', 'video_resources': [
    {'type': 'hlsv6', 'resolution': 'RESOLUTION_720P', 'codec': 'VIDEO_CODEC_H264',
     'manifest': {'url': 'https://cdn.test/coraline.m3u8'}},
    {'type': 'hlsv3', 'resolution': 'RESOLUTION_480P', 'codec': 'VIDEO_CODEC_H264',
     'manifest': {'url': 'https://cdn.test/coraline-480.m3u8'}}],
    'subtitles': [{'url': 'https://subs.test/coraline.srt'}]}
# The Maze Runner as Tubi serves it: only encrypted
ENCRYPTED = {'id': '656638', 'title': 'The Maze Runner', 'video_resources': [
    {'type': 'hlsv6_widevine_nonclearlead', 'resolution': 'RESOLUTION_576P',
     'codec': 'VIDEO_CODEC_H264', 'manifest': {'url': 'https://cdn.test/maze.m3u8'},
     'license_server': {'url': 'https://licence.test/widevine'}}]}


def play(content, **settings):
    """Resolve a title the way Kodi asks for it; returns the item handed back."""
    SETTINGS.clear()
    SETTINGS.update(settings)
    del RESOLVED[:]
    me = object.__new__(scraper.myAddon)
    me.addon = Addon()
    me.addonName = 'TubiTV'
    me.resolve = lambda url: content
    me.debug = me.note = me.log = lambda *a, **k: None
    me.localLang = lambda sid: ''
    me.getAddonVideo('1')
    check('one item resolved', len(RESOLVED), 1)
    return RESOLVED[0][1]


def drm(item):
    return sorted(k for k in item.props if 'drm' in k or 'license' in k)


print('a clear title, setting not touched (the default)')
item = play(CLEAR)
check('plays the clear 720p', item.path, 'https://cdn.test/coraline.m3u8')
check('through inputstream.adaptive', item.props.get('inputstream'), 'inputstream.adaptive')
check('as HLS, with no content lookup', (item.mime, item.lookup), ('application/x-mpegURL', False))
check('with no DRM properties', drm(item), [])
check('subtitles still attached', item.subs, ['https://subs.test/coraline.srt'])

print('\na clear title, setting on')
item = play(CLEAR, isa_clear='true')
check('through inputstream.adaptive', item.props.get('inputstream'), 'inputstream.adaptive')

print('\na clear title, setting off')
item = play(CLEAR, isa_clear='false')
check('Kodi\'s own player, as before', item.props.get('inputstream'), None)
check('no mime type or lookup set, as before', (item.mime, item.lookup), (None, None))
check('subtitles still attached', item.subs, ['https://subs.test/coraline.srt'])

print('\nan encrypted title, setting off')
item = play(ENCRYPTED, isa_clear='false')
check('still through inputstream.adaptive: it cannot play otherwise',
      item.props.get('inputstream'), 'inputstream.adaptive')
check('with its DRM properties', bool(drm(item)), True)

print('\nan encrypted title, the default')
item = play(ENCRYPTED)
check('through inputstream.adaptive', item.props.get('inputstream'), 'inputstream.adaptive')
check('with its DRM properties', bool(drm(item)), True)

print('\n%d failed' % len(failures) if failures else '\nall ok')
sys.exit(1 if failures else 0)
