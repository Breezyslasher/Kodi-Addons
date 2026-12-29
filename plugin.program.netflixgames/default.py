# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""Netflix Games: the list of the cloud games of Netflix, and playing them"""
import json
import os
import sys
import time
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon('plugin.program.netflixgames')
sys.path.insert(0, os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo('path')), 'lib'))

from nfgames.bridge import Bridge, BridgeError, NETFLIX_ADDON, sign_in  # noqa: E402
from nfgames import incore, launcher, selftest  # noqa: E402

BASE_URL = 'plugin://plugin.program.netflixgames/'
LIST_FILE = os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo('profile')), 'games.json')
LIST_SECONDS = 12 * 3600
LIST_FORMAT = 3  # Changes with what is saved for a game
RUNNING = 'netflixgames.running'
ERRORS = {'no_addon': 30020, 'changed_addon': 30021, 'not_logged_in': 30022, 'no_esn': 30023, 'unsupported': 30024,
          'maturity': 30025, 'maintenance': 30026, 'streams': 30027, 'busy': 30028, 'mfa': 30029, 'refused': 30030,
          'moderation': 30030, 'connection': 30033, 'player': 30034, 'network': 30035, 'no_core': 30036,
          'new_client': 30037, 'not_ready': 30038}
GAME_TEXTS = {'scan': 30041, 'no_phone': 30043, 'still_there': 30044, 'keys': 30049, 'keys_phone': 30050, 'type': 30051,
              'reconnecting': 30052, 'reconnected': 30053}


def text(number):
    return ADDON.getLocalizedString(number)


def show_error(error):
    if error.code == 'canceled':
        return
    launcher.log(f'{error.code}: {error.detail}', xbmc.LOGERROR)
    xbmcgui.Dialog().ok(ADDON.getAddonInfo('name'), text(ERRORS.get(error.code, 30030)))


def with_login(function):
    """Run function(bridge), when nobody is signed in offer to do it and run it again"""
    for attempt in range(2):
        try:
            return function(Bridge())
        except BridgeError as error:
            if attempt or error.code not in ('not_logged_in', 'no_addon'):
                raise
            if not (get_netflix_addon() if error.code == 'no_addon' else ask_login()):
                raise BridgeError('canceled') from error
    return None


def ask_login():
    if not xbmcgui.Dialog().yesno(ADDON.getAddonInfo('name'), text(30090), yeslabel=text(30091)):
        return False
    return sign_in()


def get_netflix_addon():
    """Kodi installs the Netflix add-on with this one, but it can be disabled or removed later"""
    if not xbmcgui.Dialog().yesno(ADDON.getAddonInfo('name'), text(30092), yeslabel=text(30093)):
        return False
    disabled = xbmc.getCondVisibility(f'System.HasAddon({NETFLIX_ADDON})')
    xbmc.executebuiltin(f'EnableAddon({NETFLIX_ADDON})' if disabled else f'InstallAddon({NETFLIX_ADDON})', True)
    monitor = xbmc.Monitor()
    for _second in range(60):
        if xbmc.getCondVisibility(f'System.AddonIsEnabled({NETFLIX_ADDON})'):
            break
        if monitor.waitForAbort(1):
            return False
    else:
        return False
    try:
        Bridge()
    except BridgeError as error:
        return error.code == 'not_logged_in' and ask_login()
    return True


def as_bridge_error(exc):
    """Any failure of the code of the Netflix add-on as a message that can be shown"""
    name = type(exc).__name__
    code = {'NotLoggedInError': 'not_logged_in', 'NotConnected': 'network', 'MissingCookiesError': 'not_logged_in',
            'ConnectionError': 'network', 'ReadTimeout': 'network', 'ConnectTimeout': 'network',
            'WebsiteParsingError': 'not_logged_in', 'AttributeError': 'changed_addon', 'TypeError': 'changed_addon'}.get(name, 'refused')
    return BridgeError(code, f'{name}: {exc}')


def players_text(players):
    """'1 player', '2-8 players' or nothing when it is not known"""
    least, most = (players or [None, None])[:2]
    if not most:
        return ''
    if most == 1:
        return text(30060)
    return text(30061).format(f'{least}-{most}' if least and least != most else most)


def saved_games():
    try:
        with open(LIST_FILE, encoding='utf-8') as file:
            data = json.load(file)
        return data['games'], data.get('format') == LIST_FORMAT and time.time() - data['time'] < LIST_SECONDS
    except (OSError, ValueError, KeyError, TypeError):
        return [], False


def load_games(refresh=False):
    games, fresh = saved_games()
    if games and fresh and not refresh:
        return games
    try:
        new_games = with_login(lambda bridge: bridge.cloud_games())
    except Exception as exc:  # pylint: disable=broad-except
        error = exc if isinstance(exc, BridgeError) else as_bridge_error(exc)
        if not games:
            raise error from exc
        launcher.log(f'the saved list is shown: {error}', xbmc.LOGWARNING)
        return games
    if new_games:
        os.makedirs(os.path.dirname(LIST_FILE), exist_ok=True)
        with open(LIST_FILE, 'w', encoding='utf-8') as file:
            json.dump({'format': LIST_FORMAT, 'time': time.time(), 'games': new_games}, file)
    return new_games or games


def list_games(handle, refresh):
    try:
        games = load_games(refresh)
    except BridgeError as error:
        # First the end of the list: Kodi waits for it
        xbmcplugin.endOfDirectory(handle, succeeded=False)
        show_error(error)
        return
    fanart = os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo('path')), 'resources', 'media', 'fanart.jpg')
    refresh_url = BASE_URL + '?' + urlencode({'refresh': 1})
    for game in games:
        item = xbmcgui.ListItem(game['title'], players_text(game.get('players')), offscreen=True)
        item.setArt({'thumb': game['image'], 'icon': game['image'], 'landscape': game['image'], 'fanart': fanart})
        info_url = BASE_URL + '?' + urlencode({'info': game['id']})
        trailer_url = BASE_URL + '?' + urlencode({'trailers': game['id']})
        item.addContextMenuItems([(text(30062), f'RunPlugin({info_url})'),
                                  (text(30072), f'RunPlugin({trailer_url})'), (text(30010), f'Container.Update({refresh_url},replace)')])
        url = BASE_URL + '?' + urlencode({'play': game['id'], 'title': game['title']})
        xbmcplugin.addDirectoryItem(handle, url, item, isFolder=False)
    xbmcplugin.setContent(handle, 'games')
    xbmcplugin.endOfDirectory(handle, succeeded=bool(games), updateListing=bool(refresh), cacheToDisc=False)
    if not games:
        xbmcgui.Dialog().ok(ADDON.getAddonInfo('name'), text(30011))


def play_trailer(game_id):
    """The trailers of a game are normal videos, the Netflix add-on plays them"""
    try:
        details = with_login(lambda bridge: bridge.game_details(game_id))
    except Exception as exc:  # pylint: disable=broad-except
        show_error(exc if isinstance(exc, BridgeError) else as_bridge_error(exc))
        return
    trailers = details['trailers']
    choice = 0 if trailers else -1
    if len(trailers) > 1:
        choice = xbmcgui.Dialog().select(details['title'], [f'{text(30073)} {number + 1}' for number in range(len(trailers))])
    elif not trailers:
        xbmcgui.Dialog().notification(ADDON.getAddonInfo('name'), text(30074), sound=False)
    if choice >= 0:
        xbmc.executebuiltin(f'PlayMedia(plugin://plugin.video.netflix/play/supplemental/{trailers[choice]}/)')


def show_details(game_id):
    """The description of a game and its achievements in a window with text"""
    achievements = []
    try:
        bridge = with_login(lambda bridge: bridge)
        xbmc.executebuiltin('ActivateWindow(busydialognocancel)')
        details = bridge.game_details(game_id)
        try:
            achievements = bridge.achievements(game_id)
        except Exception as exc:  # pylint: disable=broad-except
            launcher.log(f'no achievements: {type(exc).__name__} {exc}', xbmc.LOGWARNING)
    except Exception as exc:  # pylint: disable=broad-except
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
        show_error(exc if isinstance(exc, BridgeError) else as_bridge_error(exc))
        return
    xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
    lines = [details['synopsis'], ''] if details['synopsis'] else []
    for number, value in ((30063, players_text(details['players'])), (30064, details['controllers']),
                          (30065, ', '.join(details['genres'])), (30066, details['rating']), (30067, details['duration']),
                          (30068, details['developer']), (30069, details['year']),
                          (30070, ', '.join(details['languages']))):
        if value:
            lines.append(f'[B]{text(number)}:[/B] {value}')
    if achievements:
        lines += ['', f'[B]{text(30071)} ({sum(1 for item in achievements if item[2])}/{len(achievements)})[/B]']
        for title, description, date in achievements:
            mark = f'[COLOR limegreen]{title}[/COLOR]' if date else title
            lines.append(f'{mark}: {description}' + (f' ({date})' if date and date != 'x' else ''))
    xbmcgui.Dialog().textviewer(details['title'], '\n'.join(lines))


def play_game(game_id, title, seconds=0):
    home = xbmcgui.Window(10000)
    if home.getProperty(RUNNING):
        return
    home.setProperty(RUNNING, '1')
    progress = xbmcgui.DialogProgress()
    try:
        incore.remove_keymap()
        folder = incore.core_folder()
        if not folder:
            raise BridgeError('no_core')
        bridge = with_login(lambda bridge: bridge)  # It can ask the login: before the dialog of the progress
        progress.create(ADDON.getAddonInfo('name'), text(30012).format(title))
        if xbmc.getCondVisibility('Player.Playing'):
            xbmc.Player().pause()
        xbmc.executebuiltin('InhibitScreensaver(true)')
        texts = {name: text(number) for name, number in GAME_TEXTS.items()}
        reason, detail = launcher.play(bridge, folder, game_id, title, texts, progress, seconds)
        launcher.log(f'the game ended: {reason} {detail}', xbmc.LOGINFO)
        if reason in ERRORS:
            raise BridgeError(reason, detail)
        if reason == 'idle':
            xbmcgui.Dialog().notification(ADDON.getAddonInfo('name'), text(30013))
    except Exception as exc:  # pylint: disable=broad-except
        progress.close()
        show_error(exc if isinstance(exc, BridgeError) else as_bridge_error(exc))
    finally:
        progress.close()
        xbmc.executebuiltin('InhibitScreensaver(false)')
        home.clearProperty(RUNNING)


def test_connection():
    """Checks everything a game needs and shows a report without private data"""
    home, name = xbmcgui.Window(10000), text(30080)
    if home.getProperty(RUNNING):
        return
    with_game = xbmcgui.Dialog().yesnocustom(name, text(30081), customlabel=text(30084), nolabel=text(30083),
                                             yeslabel=text(30082))
    if with_game not in (0, 1):
        return  # Canceled
    home.setProperty(RUNNING, '1')
    progress = xbmcgui.DialogProgress()
    progress.create(name)
    steps = []

    def on_step(step):
        steps.append(step)
        progress.update(min(95, len(steps) * 12), step)
        return not progress.iscanceled()
    try:
        failed, report = selftest.run(on_step, progress.iscanceled, with_game == 1)
    finally:
        progress.close()
        home.clearProperty(RUNNING)
    launcher.log(f'test of the connection, {failed} failed:\n{report}', xbmc.LOGINFO)
    xbmcgui.Dialog().textviewer(name, report, usemono=True)


def main():
    params = dict(parse_qsl(sys.argv[2][1:] if len(sys.argv) > 2 else ''))
    if params.get('play', '').isdigit():
        handle = int(sys.argv[1]) if len(sys.argv) > 1 else -1
        if handle >= 0:
            # Opened as a folder (a favourite, another add-on): Kodi must not wait for a list during the game
            xbmcplugin.endOfDirectory(handle, succeeded=False)
        seconds = params.get('seconds', '0')
        play_game(int(params['play']), params.get('title') or 'Netflix', int(seconds) if seconds.isdigit() else 0)
    elif params.get('info', '').isdigit():
        show_details(int(params['info']))
    elif 'test' in params:
        test_connection()
    elif params.get('trailers', '').isdigit():
        play_trailer(int(params['trailers']))
    else:
        list_games(int(sys.argv[1]), 'refresh' in params)


if __name__ == '__main__':
    main()
