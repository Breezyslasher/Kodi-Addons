# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""The test of the connection: does everything that a game needs work here?

The report holds no names, ids of the account or tokens, so it can be pasted in a bug report. The details of a
failure go to the log of Kodi. A game is started only when the user wants it."""
import platform
import subprocess
import time

import xbmc
import xbmcaddon

from . import incore, launcher
from .bridge import Bridge, log

GAME_SECONDS = 40  # The first picture takes a few seconds, Netflix can be slow to find a server


class Report:
    """The lines of the result"""

    def __init__(self, on_step):
        self.lines, self.failed, self.on_step = [], 0, on_step

    def note(self, text):
        self.lines.append(text)

    def step(self, name, function):
        """Run a part of the test, returns its result or None when it failed"""
        if not self.on_step(name):
            raise KeyboardInterrupt
        start = time.monotonic()
        try:
            result, text = function()
        except Exception as exc:  # pylint: disable=broad-except
            code = getattr(exc, 'code', '') or type(exc).__name__
            log(f'test of the connection, {name}: {type(exc).__name__} {exc}', xbmc.LOGWARNING)
            self.failed += 1
            self.lines.append(f'[COLOR red]FAIL[/COLOR]  {name}: {code}')
            return None
        spent = time.monotonic() - start
        self.lines.append(f'[COLOR limegreen]OK[/COLOR]  {name}: {text}' + (f' ({spent:.1f} s)' if spent > 0.5 else ''))
        return result


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo('version')
    except RuntimeError:
        return ''


def check_core():
    folder = incore.core_folder()
    if not folder:
        raise RuntimeError(f'no game core for {platform.machine()}')
    helper = incore.prepare_helper(folder)
    done = subprocess.run([helper, '--check'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=15, check=True)
    if b'ready' not in done.stdout:
        raise RuntimeError('the helper does not answer')
    return helper, incore.MACHINES[platform.machine().lower()]


def check_game(bridge, helper, game, is_canceled):
    """Start a game without showing it: the video has to arrive, then the game is stopped"""
    _session_id, answer = bridge.start_game(game['id'])
    session = incore.Session()
    player = None
    try:
        player = launcher.Game(helper, {**launcher.connection_data(answer, True), 'socket': session.socket,
                                        'seconds': GAME_SECONDS})
        monitor = xbmc.Monitor()
        while not (player.playing.is_set() or player.ended.is_set() or is_canceled() or monitor.waitForAbort(0.1)):
            pass
        if player.playing.is_set():
            monitor.waitForAbort(3)  # Long enough to see that the connection holds
        if player.ended.is_set():
            raise RuntimeError(f'the game ended: {player.reason} {player.detail}')
        if not player.playing.is_set():
            raise KeyboardInterrupt
    finally:
        if player:
            player.close()
        session.remove()
    return True, f'{game["title"]}, video arrives'


def run(on_step, is_canceled, with_game):
    """Returns (number of failures, text). on_step(name) tells the progress and returns False to stop"""
    report = Report(on_step)
    report.note(f'Netflix Games {version_of("plugin.program.netflixgames")}, Netflix '
                f'{version_of("plugin.video.netflix") or "not installed"}')
    report.note(f'Kodi {xbmc.getInfoLabel("System.BuildVersion")}, {platform.system()} {platform.machine()}')
    report.note(f'Libretro {version_of("game.libretro") or "not installed"}, joystick support '
                f'{version_of("peripheral.joystick") or "not installed (no mouse and gamepad in games)"}')
    report.note('')
    try:
        helper = report.step('Player', check_core)
        bridge = report.step('Netflix login', lambda: (Bridge(), 'signed in'))
        if bridge:
            games = report.step('List of games', lambda: _list_of_games(bridge)) or []
            if games:
                report.step('About a game', lambda: _description(bridge, games[0]))
                report.step('Achievements', lambda: (bridge.achievements(games[0]['id']), 'Netflix answers'))
            report.step('Id to start games', lambda: (True, f'game client {bridge.check_start_id()}'))
            report.step('Encrypted connection', lambda: (True, bridge.check_channel() or 'Netflix answers'))
            if with_game and helper and games:
                report.step('Start of a game', lambda: check_game(bridge, helper, _test_game(games), is_canceled))
            elif not with_game:
                report.note('--  Start of a game: not tested')
    except KeyboardInterrupt:
        report.note('Canceled')
    report.note('')
    report.note(f'{report.failed} failed, the log of Kodi has the details' if report.failed else 'No problem found')
    return report.failed, '\n'.join(report.lines)


def _description(bridge, game):
    if not bridge.game_details(game['id'])['synopsis']:
        raise RuntimeError('no description in the answer')
    return True, 'description arrives'  # Not its name: it can be the game played last


def _list_of_games(bridge):
    games = bridge.cloud_games()
    if not games:
        raise RuntimeError('no games')
    known = sum(1 for game in games if (game.get('players') or [None, None])[1])
    return games, f'{len(games)} games, {known} with the number of players'


def _test_game(games):
    """The daily trivia starts fast and needs no phone, else the first game"""
    return next((game for game in games if game['id'] == 82135600), games[0])
