# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""Plays a game inside of Kodi: this add-on is also a game client of Kodi (netflixgames_libretro.so)"""
import filecmp
import os
import platform
import shutil
import tempfile
import time

import xbmc
import xbmcgui
import xbmcvfs

from .bridge import addon_folder, log

ADDON_ID = 'plugin.program.netflixgames'
CORE_FILE = 'netflixgames_libretro.so'
MACHINES = {'x86_64': 'x64', 'amd64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}
SENDER = 'netflixgames'
KEYMAP = 'special://profile/keymaps/zz_netflixgames.xml'
MENU = 'OSD'  # The action of Kodi that opens its own game menu
KEYBOARD = {'up': 'up', 'down': 'down', 'left': 'left', 'right': 'right', 'return': 'select', 'enter': 'select',
            'space': 'space', 'escape': 'escape', 'backspace': MENU, 'browser_back': MENU, 'f10': MENU, 'menu': MENU,
            'f8': 'type', 'f9': 'code',
            **{name: str(number) for number, name in enumerate(
                ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine'))}}
REMOTE = {'up': 'up', 'down': 'down', 'left': 'left', 'right': 'right', 'select': 'select', 'enter': 'select',
          'back': MENU, 'menu': MENU, 'contentsmenu': MENU, 'rootmenu': MENU, 'title': MENU,
          'info': 'code', 'red': 'code', 'green': 'type', 'yellow': 'escape', 'play': 'space', 'pause': 'space'}
# Kodi opens its menu when the mouse moves over a game, that would keep the mouse away from the game
MOUSE = ('mousemove', 'leftclick', 'rightclick', 'middleclick', 'doubleclick', 'mousedrag')
# The game core cannot see the wheel: Kodi presses and releases it between two of its frames
WHEEL = ('wheelup', 'wheeldown')


def core_folder():
    """The folder of the core when this machine can use it, None otherwise"""
    folder = addon_folder()
    machine = MACHINES.get(platform.machine().lower())
    if not machine or not os.path.isdir(os.path.join(folder, 'resources', machine)):
        log(f'no game core for {platform.machine()}', xbmc.LOGINFO)
        return None
    return folder


def prepare_helper(folder):
    """Put the files of this machine in place, returns the path of the helper"""
    source = os.path.join(folder, 'resources', MACHINES[platform.machine().lower()])
    core = os.path.join(folder, CORE_FILE)
    if not os.path.exists(core) or not filecmp.cmp(os.path.join(source, CORE_FILE), core, shallow=False):
        shutil.copyfile(os.path.join(source, CORE_FILE), core + '.new')
        os.replace(core + '.new', core)
    helper = os.path.join(source, 'nfhelper')
    if not os.access(helper, os.X_OK):
        os.chmod(helper, 0o755)  # A zip does not keep it
    return helper


class Keymap:
    """While a game is played its keys go to this add-on: a window over the game would pause it"""

    def __enter__(self):
        def section(kind, keys):
            lines = ''.join(
                f'<{key}>{name if name == MENU else f"NotifyAll({SENDER},{name})"}</{key}>'
                for key, name in keys.items())
            return f'<{kind}>{lines}</{kind}>'
        folder = xbmcvfs.translatePath('special://profile/keymaps/')
        os.makedirs(folder, exist_ok=True)
        with open(xbmcvfs.translatePath(KEYMAP), 'w', encoding='utf-8') as file:
            mouse = ''.join(f'<{name}>noop</{name}>' for name in MOUSE)
            mouse += ''.join(f'<{name}>NotifyAll({SENDER},{name})</{name}>' for name in WHEEL)
            file.write('<keymap><FullscreenGame>' + section('keyboard', KEYBOARD) + section('remote', REMOTE) +
                       f'<mouse>{mouse}</mouse></FullscreenGame></keymap>')
        self.loaded = False
        return self

    def load(self):
        """Called until it is done: Kodi ignores the action while a dialog is open or fading out"""
        if not self.loaded and xbmc.getCondVisibility('Window.IsActive(fullscreengame)') and not dialog_shown():
            xbmc.executebuiltin('Action(reloadkeymaps)')
            self.loaded = True

    def __exit__(self, *_args):
        remove_keymap(wait=5)


def dialog_shown():
    return xbmc.getCondVisibility('System.HasActiveModalDialog | System.HasVisibleModalDialog')


def remove_keymap(wait=0):
    """Give the keys back to Kodi, also those of a game that ended with a crash of Kodi"""
    path = xbmcvfs.translatePath(KEYMAP)
    if os.path.exists(path):
        os.remove(path)
        monitor = xbmc.Monitor()
        limit = time.monotonic() + wait
        while dialog_shown() and time.monotonic() < limit and not monitor.waitForAbort(0.1):
            pass
        xbmc.executebuiltin('Action(reloadkeymaps)')


class Keys(xbmc.Monitor):
    """Receives the keys of the keymap"""

    def __init__(self, on_key):
        super().__init__()
        self.on_key = on_key

    def onNotification(self, sender, method, _data):  # pylint: disable=invalid-name
        if sender == SENDER:
            self.on_key(method.rpartition('.')[2])


class Session:
    """The folder with the socket and the file that Kodi plays"""

    def __init__(self):
        self.folder = tempfile.mkdtemp(prefix='nfg')  # Only this user can open it
        self.socket = os.path.join(self.folder, 's')
        self.file = os.path.join(self.folder, 'game.nfgame')
        with open(self.file, 'w', encoding='utf-8') as file:
            file.write(self.socket)

    def remove(self):
        shutil.rmtree(self.folder, ignore_errors=True)


def watch(game, session, phone, title, texts, progress, with_phone):
    """Opens the game player and serves the game until its end"""
    name = 'Netflix Games'
    has_code = False

    def on_key(key):
        if key == 'code':
            game.wants_code.set()
        elif key == 'type':
            game.wants_text.set()
        else:
            game.send(cmd='key', name=key)

    keys = Keys(on_key)
    player = xbmc.Player()
    limit = time.monotonic() + 15
    while not game.shown.is_set() and not game.ended.is_set() and time.monotonic() < limit:
        keys.waitForAbort(0.05)
    if game.ended.is_set():
        return
    progress.close()
    with Keymap() as keymap:
        item = xbmcgui.ListItem(title, offscreen=True)
        item.setProperty('gameclient', ADDON_ID)
        player.play(session.file, item)
        while not game.ended.is_set() and not keys.waitForAbort(0.05):
            keymap.load()
            if game.playing.is_set():
                game.playing.clear()
                xbmcgui.Dialog().notification(name, texts['keys_phone' if with_phone else 'keys'], time=7000, sound=False)
            if game.wants_code.is_set():
                game.wants_code.clear()
                if has_code:
                    has_code = False
                    game.send(cmd='qr', rows=[])
                elif with_phone:
                    game.wants_phone.set()
            if game.wants_phone.is_set():
                game.wants_phone.clear()
                has_code = phone.show(game)
                xbmcgui.Dialog().notification(name, texts['scan'] if has_code else texts['no_phone'], sound=False)
            if game.phone_joined.is_set():
                game.phone_joined.clear()
                has_code = False
            if game.idle.is_set():
                game.idle.clear()
                xbmcgui.Dialog().notification(name, texts['still_there'], time=15000)
            while game.connection:
                state = game.connection.pop(0)
                xbmcgui.Dialog().notification(name, texts[state], time=10000 if state == 'reconnecting' else 3000)
            if game.wants_text.is_set():
                game.wants_text.clear()
                typed = xbmcgui.Dialog().input(texts['type'])
                if typed:
                    game.send(cmd='type', text=typed)
            if game.wants_menu.is_set():
                game.wants_menu.clear()
                xbmc.executebuiltin(f'Action({MENU})')
        # The core asks Kodi to close, this is for a version of Kodi that ignores it
        for _attempt in range(20):
            if not player.isPlaying():
                break
            keys.waitForAbort(0.1)
        else:
            player.stop()
