# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""Starts a game: the helper connects to the game server, the game core shows it in the game player of Kodi"""
import json
import subprocess
import threading

import xbmc

from . import incore
from .bridge import log
from .qrcodegen import QrCode

# 'Keyboard' in the languages of the website, in small letters
KEYBOARD_WORDS = ('keyboard', 'tastatur', 'clavier', 'teclado', 'teclat', 'tastiera', 'toetsenbord', 'tangentbord',
                  'näppäimistö', 'klawiatur', 'klávesnic', 'billentyűzet', 'tastatură', 'klavye', 'πληκτρολόγιο',
                  'клавиатур', 'клавіатур', 'tipkovnic', 'papan kekunci', 'papan ketik', 'bàn phím', 'แป้นพิมพ์',
                  'คีย์บอร์ด', 'キーボード', '키보드', '键盘', '鍵盤', 'لوحة المفاتيح', 'מקלדת', 'कीबोर्ड')


class Game:
    """The helper of a game that is played"""

    def __init__(self, helper, data):
        self.shown = threading.Event()
        self.ended = threading.Event()
        self.wants_phone = threading.Event()
        self.wants_menu = threading.Event()
        self.wants_code = threading.Event()
        self.wants_text = threading.Event()
        self.connection = []  # 'reconnecting' and 'reconnected', in order
        self.playing = threading.Event()
        self.phone_joined = threading.Event()
        self.idle = threading.Event()
        self.reason, self.detail = 'player', 'the player ended without a reason'
        self.lock = threading.Lock()
        self.process = subprocess.Popen(  # pylint: disable=consider-using-with
            [helper], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        # The tokens go through the pipe, they are never on the disk or in the list of the processes
        self.send(**data)
        threading.Thread(target=self.listen, daemon=True).start()

    def send(self, **data):
        try:
            with self.lock:
                self.process.stdin.write((json.dumps(data) + '\n').encode())
                self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # The player has ended

    def listen(self):
        for line in self.process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            name = event.pop('event', '')
            if name == 'log':
                log(f'player: {event.get("text")}')
                continue
            log(f'player: {name} {event or ""}', xbmc.LOGINFO)
            if name == 'window':
                self.shown.set()
            elif name == 'phone':
                self.wants_phone.set()
            elif name == 'phones' and event.get('count'):
                self.phone_joined.set()
            elif name == 'menu':
                self.wants_menu.set()
            elif name == 'code':
                self.wants_code.set()
            elif name == 'type':
                self.wants_text.set()
            elif name in ('reconnecting', 'reconnected'):
                self.connection.append(name)
            elif name == 'playing':
                self.playing.set()
            elif name == 'idle':
                self.idle.set()
            elif name == 'ended':
                self.reason, self.detail = event.get('reason'), event.get('detail')
        self.process.wait()
        self.ended.set()

    def close(self):
        """End the game whatever happened, the game server is told by the player"""
        if not self.ended.is_set():
            self.send(cmd='stop')
            if not self.ended.wait(6):
                self.process.terminate()
        try:
            self.process.stdin.close()
        except OSError:
            pass


class PhoneCode:
    """The QR code that makes a phone the controller, asked to Netflix when it is needed"""

    def __init__(self, bridge, game_id, session_id, token):
        self.bridge, self.game_id, self.session_id, self.token = bridge, game_id, session_id, token
        self.beacons = []

    def show(self, game):
        """Show a new code, returns whether there is one"""
        rows = []
        try:
            beacon = self.bridge.open_beacon(self.game_id, self.session_id, self.token)
            self.beacons.append(beacon.get('id'))
            code = QrCode.encode_text(beacon['qrCodeUrl'], QrCode.Ecc.MEDIUM)
            size = range(code.get_size())
            rows = [''.join('1' if code.get_module(x, y) else '0' for x in size) for y in size]
        except Exception as exc:  # pylint: disable=broad-except
            log(f'no code for the phone: {type(exc).__name__} {exc}', xbmc.LOGWARNING)
        game.send(cmd='qr', rows=rows)
        return bool(rows)

    def close(self):
        for beacon_id in filter(None, self.beacons):
            try:
                self.bridge.close_beacon(beacon_id)
            except Exception as exc:  # pylint: disable=broad-except
                log(f'code of the phone not closed: {type(exc).__name__}')


def needs_code(features, keys):
    """Whether the code of the phones is shown without being asked: as on the website, a game with the
    'custom' mode shows its own code and the others only need it when nothing else can control them"""
    return features.get('mode') == 'standard' and not keys


def takes_keys(bridge, game_id, features):
    """Whether a keyboard and a mouse can play the game

    The start of a game does not always tell it (Tetris names only the phones), the page about the game does"""
    inputs = features.get('supportedInput') or []
    if not inputs or 'KEYBOARD_AND_MOUSE' in inputs or 'TV_REMOTE' in inputs:
        return True
    try:
        return says_keyboard(bridge.game_details(game_id)['controllers'])
    except Exception as exc:  # pylint: disable=broad-except
        log(f'the controllers of the game are not known: {type(exc).__name__} {exc}', xbmc.LOGWARNING)
        return False


def says_keyboard(text):
    """The text is in the language of the profile"""
    return any(word in text.casefold() for word in KEYBOARD_WORDS)


def connection_data(answer, keys):
    """What the player needs to connect to the game, from the answer of Netflix. keys: see takes_keys"""
    features = answer.get('controllerFeatures') or {}
    # The token of the phones is given to the game only when they can control it, as the website does
    phones = features.get('mode') == 'custom' and takes_phones(features)
    # A game of the 'custom' mode is made for the phones. The others are not known to refuse a gamepad or a keyboard
    return {'clientId': answer['clientId'], 'features': features, 'pad': not keys,
            'keys': keys or features.get('mode') != 'custom',
            'servers': [{'url': item['hostInfo']['url'], 'token': item['gameStartToken'],
                         'join': item.get('gameJoinToken') or '',
                         'beacon': (item.get('beaconToken') if phones else '') or ''}
                        for item in answer['gameAppliances']]}


def takes_phones(features):
    inputs = features.get('supportedInput') or []
    return not inputs or 'CONTROLLER' in inputs


def play(bridge, folder, game_id, title, texts, progress, seconds=0):
    """Plays a game until its end, returns (reason, detail). folder: where the game core is"""
    session_id, answer = bridge.start_game(game_id)
    if progress.iscanceled():
        return 'stopped', 'canceled'
    features = answer.get('controllerFeatures') or {}
    keys = takes_keys(bridge, game_id, features)
    log(f'game {game_id}: {features}, keyboard {keys}', xbmc.LOGINFO)
    phone = PhoneCode(bridge, game_id, session_id, answer['gameAppliances'][0].get('beaconToken'))
    session = incore.Session()
    game = None
    try:
        game = Game(incore.prepare_helper(folder), {**connection_data(answer, keys), 'socket': session.socket,
                                                    'seconds': seconds})
        if needs_code(features, keys):
            game.wants_phone.set()
        incore.watch(game, session, phone, title, texts, progress, takes_phones(features))
    finally:
        if game:
            game.close()
        phone.close()
        session.remove()
    return game.reason, game.detail
