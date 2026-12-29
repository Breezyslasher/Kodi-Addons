# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""Talks to Netflix with the login of the Netflix add-on (plugin.video.netflix)

The code of that add-on is used inside of this process, its files are only read: the cookies and the
keys that Netflix may renew here are kept in memory, so nothing of the other add-on changes."""
import base64
import json
import os
import sys
import uuid
from types import SimpleNamespace

import xbmc
import xbmcaddon
import xbmcvfs

from .startid import StartId, client_url

GAMES_ADDON = 'plugin.program.netflixgames'
NETFLIX_ADDON = 'plugin.video.netflix'
GAME_GATEWAY = 'https://sgw.prod.cloud.netflix.com/graphql'
OP_CREATE_BEACON = '09bf77f9-7b7f-4dc5-972f-c79427fe1136'
OP_DISCOVERY = '1e6dbafa-4004-4d75-873b-2cd584dac4df'
OP_ACHIEVEMENTS = 'fe84cea6-f91f-4b8f-95ba-178db528a6f5'
OP_CLOSE_BEACON = '24160cc5-f215-479e-9933-9a454d2a2075'
GAMES_PER_REQUEST = 10
GAMES_PAGE_ROWS = 12  # As the website
START_ATTEMPTS = 2  # As the website does with an error that can be retried


def log(message, level=xbmc.LOGDEBUG):
    xbmc.log(f'[plugin.program.netflixgames] {message}', level)


class BridgeError(Exception):
    """A failure to be told to the user: 'code' chooses the message, 'detail' is for the log"""

    def __init__(self, code, detail=''):
        super().__init__(f'{code} {detail}'.strip())
        self.code, self.detail = code, detail


class Bridge:
    """The Netflix session of the other add-on"""

    def __init__(self):
        self.connect()
        if not self.session.is_logged_in():
            raise BridgeError('not_logged_in')

    def connect(self):
        """Load the code of the other add-on, with the saved login or without one"""
        try:
            addon = xbmcaddon.Addon(NETFLIX_ADDON)
        except RuntimeError as exc:
            raise BridgeError('no_addon') from exc
        path = xbmcvfs.translatePath(addon.getAddonInfo('path'))
        if path not in sys.path:
            sys.path.insert(0, path)
        profile = xbmcvfs.translatePath(xbmcaddon.Addon(GAMES_ADDON).getAddonInfo('profile'))
        self.start_id = StartId(os.path.join(profile, 'start_id.json'), self._download,
                                lambda message: log(message, xbmc.LOGINFO))
        self.client = ''  # Address of the game client in the last page read
        real_addon = xbmcaddon.Addon
        # The other add-on asks for "its own" add-on, without the id
        xbmcaddon.Addon = lambda id=NETFLIX_ADDON: real_addon(id)  # pylint: disable=redefined-builtin
        try:
            self._load()
        except (ImportError, AttributeError) as exc:
            raise BridgeError('changed_addon', repr(exc)) from exc

    def _load(self):
        # pylint: disable=import-outside-toplevel,import-error
        from resources.lib.globals import G
        G.init_globals([f'plugin://{NETFLIX_ADDON}/', '0', ''])
        from resources.lib import common
        from resources.lib.utils import cookies
        from resources.lib.services.nfsession.session.path_requests import SessionPathRequests

        def nothing(*_args, **_kwargs):
            return None
        # Read only: this process never saves, renews or signs out the login of the other add-on
        cookies.save = cookies.delete = nothing
        common.save_file_def = common.purge_credentials = nothing
        G.LOCAL_DB.set_value = G.LOCAL_DB.set_values = G.LOCAL_DB.delete_key = nothing

        bridge = self

        class ReadOnlySession(SessionPathRequests):
            """The session without what changes the saved login"""
            auth_url = None  # Replaces a property that saves it
            msl_handler = SimpleNamespace(clear_user_id_tokens=nothing)

            def website_extract_session_data(self, content, **_kwargs):
                if is_signed_out(content):
                    raise BridgeError('not_logged_in', 'the website shows nobody signed in')
                bridge.client = client_url(content) or bridge.client
                return {'auth_url': None}

            def try_refresh_session_data(self, raise_exception=False):  # pylint: disable=unused-argument
                return False

        self.common = common
        self.session = ReadOnlySession()

    @staticmethod
    def _download(url, max_size):
        """A public file of the website, without the login"""
        import requests  # pylint: disable=import-outside-toplevel
        with requests.get(url, timeout=20, stream=True, headers={'User-Agent': 'Mozilla/5.0'}) as response:
            response.raise_for_status()
            data = b''
            for chunk in response.iter_content(65536):
                data += chunk
                if len(data) > max_size:
                    raise ValueError('the file is too big')
        return data.decode('utf-8', 'replace')

    def _look_for_new_client(self):
        """Read the page of the website again to find the game client it uses now"""
        page = self.session.get_safe('browse')
        if is_signed_out(page):
            raise BridgeError('not_logged_in', 'the website shows nobody signed in')
        self.client = client_url(page)
        self.start_id.follow(self.client)

    # The list of the games

    def cloud_games(self):
        """The games that are played over the network: [{'id', 'title', 'image'}]

        The games page of the website first, then what only the home page has. One of them is enough."""
        # pylint: disable=import-outside-toplevel,import-error,protected-access,broad-except
        from resources.lib.services.nfsession.directorybuilder import dir_path_requests as dpr
        requests = dpr.DirectoryPathRequests(self.session)
        games, skipped, failure = {}, {}, None
        for source in (self._games_page_rows, self._home_games_row):
            count = len(games)
            try:
                for row_id, connection in source(dpr, requests):
                    self._add_row(dpr, requests, row_id, connection, games, skipped)
            except Exception as exc:
                failure = exc
                log(f'{source.__name__} failed: {type(exc).__name__} {exc}', xbmc.LOGWARNING)
            log(f'{source.__name__}: {len(games) - count} games more', xbmc.LOGINFO)
        self.start_id.follow(self.client)  # The home page names it, so a new client is known before a game is started
        log(f'{len(games)} cloud games, other cards: {skipped}', xbmc.LOGINFO)
        if not games and failure:
            raise failure
        # The games played lately come first, as they are the only ones with a time in their card
        result = sorted(games.values(), key=lambda game: not game.get('played'))
        try:
            self._add_players(result)
        except Exception as exc:
            log(f'no numbers of players: {type(exc).__name__} {exc}', xbmc.LOGWARNING)
        return result

    def _add_players(self, games):
        """How many people can play each game, Netflix refuses to tell it for all of them at once"""
        details = {}
        for start in range(0, len(games), GAMES_PER_REQUEST):
            ids = [game['id'] for game in games[start:start + GAMES_PER_REQUEST]]
            answer = self.session.post_graphql('GetCrossGameDiscoveryGames', {'gameIds': ids},
                                               OP_DISCOVERY, 'https://www.netflix.com/games')
            details.update({item.get('gameId'): item for item in (answer.get('data') or {}).get('games') or [] if item})
        for game in games:
            item = details.get(game['id']) or {}
            features = (item.get('gameByPlatform') or {}).get('features') or {}
            game['players'] = [features.get('minimumPlayers'), features.get('maximumPlayers')]
            game['restricted'] = bool(item.get('isRestricted'))

    def game_details(self, game_id):
        """What the website tells about a game, a plain dictionary (see details_of_game)"""
        # pylint: disable=import-outside-toplevel,import-error
        from resources.lib.utils import graphql_params
        variables = detail_variables(graphql_params, game_id)
        answer = self.session.post_graphql('DetailModal', variables, graphql_params.OP_DETAIL_MODAL,
                                           f'https://www.netflix.com/games/{game_id}')
        entity = next(iter((answer.get('data') or {}).get('unifiedEntities') or []), None)
        if not entity:
            raise BridgeError('refused', 'no details in the answer')
        return details_of_game(entity)

    def achievements(self, game_id):
        """The achievements of a game: [(title, description, date or empty)], the hidden ones are left out"""
        answer = self.session.post_graphql('GetGameAchievements', {'gameId': int(game_id)}, OP_ACHIEVEMENTS,
                                           f'https://www.netflix.com/games/{game_id}')
        return achievements_of_game((answer.get('data') or {}).get('ngpAchievementsWithGameId') or [])

    @staticmethod
    def _games_page_rows(dpr, requests):
        """The rows of netflix.com/games, with the options the website sends for this page"""
        variables = games_page_variables(dpr.graphql_params)
        data = requests._post_graphql('GetBrowsePage', variables, dpr.GRAPHQL_OP_GET_BROWSE_PAGE)
        for edge in dpr._iter_graphql_edges((data.get('page') or {}).get('sections')):
            section = (edge or {}).get('node') or {}
            if section.get('entities'):
                yield section.get('_id') or section.get('id'), section['entities']

    @staticmethod
    def _home_games_row(_dpr, requests):
        """The row of the games of the home page"""
        data = requests._browser_home_graphql_data()
        for section_id, section, connection in requests._iter_home_sections(data):
            if requests._is_games_row(data, connection):
                row_id = section.get('_id') or section.get('id') or section_id
                yield row_id, requests._row_first_page(row_id, connection)
                if connection.get('totalCount') and connection['totalCount'] > 4:
                    return  # The main row, an earlier one can hold only the games played lately

    @staticmethod
    def _add_row(dpr, requests, row_id, connection, games, skipped):
        """Add the games of all the pages of a row"""
        while True:
            for edge in dpr._iter_graphql_edges(connection):
                node = (edge or {}).get('node') or {}
                game = game_of_node(node)
                if game:
                    known = games.setdefault(game['id'], game)
                    known['image'] = known['image'] or game['image']  # A banner comes without the picture
                    known['played'] = known['played'] or game['played']
                else:
                    kind = str(node.get('__typename'))
                    skipped[kind] = skipped.get(kind, 0) + 1
            info = connection.get('pageInfo') or {}
            cursor = info.get('endCursor')
            if not (info.get('hasNextPage') and cursor):
                return
            answer = requests._post_graphql(
                'CarouselPage', dpr._carousel_graphql_variables(row_id, cursor), dpr.GRAPHQL_OP_CAROUSEL_PAGE)
            connection = (answer.get('node') or {}).get('entities') or {}
            if (connection.get('pageInfo') or {}).get('endCursor') == cursor:
                return

    # Playing

    def start_game(self, game_id):
        """Ask Netflix for a game server, returns (id of the session, answer of Netflix)"""
        # pylint: disable=import-outside-toplevel,import-error
        from resources.lib.common.exceptions import MSLError
        from resources.lib.services.nfsession.msl import msl_requests
        from resources.lib.services.nfsession.msl.msl_utils import MSL_AUTH_NETFLIXID, MSL_DATA_FILENAME
        from resources.lib.utils.esn import get_esn, get_website_esn
        esn = get_esn() or get_website_esn()
        if not esn:
            raise BridgeError('no_esn')
        msl_requests.get_esn = lambda: esn
        try:
            keys = json.loads(self.common.load_file_def(MSL_DATA_FILENAME))
        except Exception:  # pylint: disable=broad-except
            keys = None  # Nothing was played yet
        msl = msl_requests.MSLRequests(keys, self.session)
        try:
            if not msl.crypto.mastertoken or msl.crypto.is_current_mastertoken_expired() or msl.crypto.bound_esn != esn:
                msl.perform_key_handshake()
                fresh_keys = True
            else:
                fresh_keys = False
            jar = self.session.session.cookies
            session_id = str(uuid.uuid4())
            query_ids, searched = self.start_id.to_try(), False
            query = {'extensions': {'persistedQuery': {'version': 102, 'id': query_ids[0]}},
                     'variables': start_variables(game_id, session_id)}
            attempt, tried = 1, set()
            while True:
                body = msl.msl_request(query, esn, {'auth_scheme': MSL_AUTH_NETFLIXID})
                # As the browser does: the identity travels inside of the MSL message
                self.session.session.cookies = type(jar)()
                try:
                    response = self.session.session.post(GAME_GATEWAY, data=body, timeout=20, headers={
                        'Host': 'sgw.prod.cloud.netflix.com', 'Content-Type': 'application/json',
                        'Content-Encoding': 'msl_v1', 'Accept': '*/*', 'Origin': 'https://www.netflix.com',
                        'Referer': 'https://www.netflix.com/'})
                finally:
                    self.session.session.cookies = jar
                messages = split_messages(response.text)
                if messages and 'errordata' in messages[0]:
                    error = base64.b64decode(messages[0]['errordata']).decode('utf-8', 'replace')
                    if fresh_keys:
                        raise BridgeError('refused', error[:300])
                    msl.perform_key_handshake()
                    fresh_keys = True
                    continue
                chunks = [part for part in messages if 'payload' in part]
                if chunks:
                    answer = msl_requests._decrypt_chunks(chunks, msl.crypto)  # pylint: disable=protected-access
                else:
                    answer = messages[0] if messages and isinstance(messages[0], dict) else {}
                    if not answer.get('errors'):
                        raise BridgeError('refused', f'HTTP {response.status_code} {response.text[:300]}')
                if is_query_unknown(answer):
                    refused = query['extensions']['persistedQuery']['id']
                    log(f'Netflix does not take the id {refused}: {str(answer.get("errors"))[:300]}', xbmc.LOGWARNING)
                    tried.add(refused)
                    self.start_id.refused(refused)
                    if not searched and not [item for item in query_ids if item not in tried]:
                        searched = True
                        self._look_for_new_client()
                        query_ids = self.start_id.to_try()
                    left = [item for item in query_ids if item not in tried]
                    if not left:
                        raise BridgeError('new_client', str(answer.get('errors'))[:300])
                    query['extensions']['persistedQuery']['id'] = left[0]
                    continue
                game = check_start_answer(answer, last=attempt >= START_ATTEMPTS)
                if game:
                    game['clientId'] = esn
                    return session_id, game
                attempt += 1
        except MSLError as exc:
            raise BridgeError('refused', str(exc)[:300]) from exc

    def check_channel(self):
        """Send a request to start a game with an id that does not exist: Netflix answers over the same encrypted
        channel that it does not know it, and no game starts. Raises when anything else happens"""
        real = self.start_id
        self.start_id = NoStartId()
        try:
            self.start_game(1)
        except BridgeError as exc:
            if exc.code != 'new_client':
                raise
        finally:
            self.start_id = real

    def check_start_id(self):
        """Whether the id found in the game client that the website uses now is the one in use"""
        self._look_for_new_client()
        if not self.client:
            raise BridgeError('new_client', 'the home page names no game client')
        if not self.start_id.found or self.start_id.client != self.client:
            raise BridgeError('new_client', 'no id found in the game client')
        return self.client.rsplit('/', 1)[-1].split('-')[1]

    def open_beacon(self, game_id, session_id, token):
        """The code a phone scans to become the controller: {'id', 'code', 'qrCodeUrl', 'validUntil'}"""
        answer = self.session.post_graphql(
            'CreateGameControllerBeacon',
            beacon_variables(game_id, session_id, token),
            OP_CREATE_BEACON, f'https://www.netflix.com/play-game/{game_id}')
        beacon = (answer.get('data') or {}).get('ngpCreateBeacon') or {}
        if not beacon.get('qrCodeUrl'):
            raise BridgeError('no_phone', 'no beacon in the answer')
        return beacon

    def close_beacon(self, beacon_id):
        self.session.post_graphql('CloseGameControllerBeacon', {'beaconId': beacon_id}, OP_CLOSE_BEACON)


def game_of_node(node):
    """A cloud game from a card of the website, None for the games of the phones and anything else"""
    entity = node.get('unifiedEntity') or {}
    kind = str(node.get('__typename') or '')
    if entity.get('__typename') != 'Game' or not entity.get('gameId') or 'Mobile' in kind:
        return None
    if 'Cloud' not in kind and 'ContinueGameplay' not in kind:
        return None
    artwork = node.get('contextualArtwork') or {}
    image = ((artwork.get('artworkHighRes') or {}).get('url') or (artwork.get('artwork') or {}).get('url') or '')
    return {'id': int(entity['gameId']), 'title': str(node.get('displayString') or entity['gameId']), 'image': image,
            'played': 'ContinueGameplay' in kind}


# The variables of the requests, tools/check_endpoints.py sends the same ones

def start_variables(game_id, session_id):
    return {'startGameInput': {'gameId': str(game_id), 'gameplaySessionId': session_id}}


def beacon_variables(game_id, session_id, token):
    return {'gameId': int(game_id), 'gameplaySessionId': session_id, 'cloudGameToken': token,
            'notificationConfig': [], 'connectionTriggerReason': 'GAME_LAUNCH'}


def games_page_variables(graphql_params):
    return {**graphql_params.browse_page_variables('games', GAMES_PAGE_ROWS), 'options': games_page_options()}


def detail_variables(graphql_params, game_id):
    return {**graphql_params.detail_modal_variables(0), 'unifiedEntityId': f'Game:{game_id}'}


def games_page_options():
    """What this add-on can show, as the website tells it for the games page (getGamesBrowseCapabilities)

    Without canHandlePlayingCloudGames Netflix sends only the games of the phones."""
    def treatment(actions=None):
        result = {'base': {'canHandleEntityKinds': ['GAME']}}
        if actions:
            result['capabilitiesByButton'] = {'pinotHawkins': {'base': {'canHandleActions': actions}}}
        return result

    def section(**treatments_of):
        return {'base': {'capabilitiesBySectionTreatment': {
            name: {'base': {'maxTotalEntities': total, 'capabilitiesByEntityTreatment': treatments}}
            for name, (total, treatments) in treatments_of.items()}}}

    return {'pageCapabilities': {'base': {
        'canHandlePlayingCloudGames': True, 'maxTotalSections': GAMES_PAGE_ROWS, 'viewportWidthInBoxshots': 5,
        'capabilitiesBySection': {
            'pinotSingleItem': section(pinotBillboard=(1, {
                'pinotCloudAppIconBillboard': treatment(['START_GAME', 'NAVIGATE_TO_DISPLAY_PAGE'])})),
            'pinotCarousel': section(
                pinotStandard=(75, {
                    'pinotStandardCloudAppIcon': treatment(), 'pinotStandardMobileAppIcon': treatment()}),
                pinotStandardContinueEngaging=(75, {'pinotStandardContinueGameplay': {}}))}}}}


def _names(value, *keys):
    """The texts of a list or of a connection of the website, by the first key that each one has"""
    if isinstance(value, dict):
        value = [(edge or {}).get('node') for edge in value.get('edges') or []]
    names = []
    for item in value or []:
        name = item if isinstance(item, str) else next((item[key] for key in keys if (item or {}).get(key)), None)
        if name:
            names.append(str(name))
    return list(dict.fromkeys(names))


def details_of_game(entity):
    """The parts of the detail of the website that are shown"""
    features = entity.get('features') or {}
    synopsis = entity.get('contextualSynopsis') or {}
    advisory = entity.get('contentAdvisory') or {}
    return {
        'title': entity.get('title') or '',
        'synopsis': synopsis.get('text') or (entity.get('taglineMessage') or {}).get('tagline') or '',
        'genres': _names(entity.get('genreTags'), 'displayName', 'name') or _names(entity.get('tags'), 'displayName'),
        'rating': advisory.get('certificationValue') or advisory.get('i18nRating') or '',
        'year': entity.get('releaseYear') or '',
        'developer': (entity.get('developer') or {}).get('name') or '',
        'duration': ((entity.get('contentMetadata') or {}).get('duration') or {}).get('label') or '',
        'players': [features.get('minimumPlayers'), features.get('maximumPlayers')],
        'controllers': str(features.get('controllerInfo') or ''),
        'languages': _names(entity.get('supportedLanguages'), 'displayName', 'name'),
        'trailers': _names(entity.get('supplementalVideosList'), 'videoId')
    }


def achievements_of_game(items):
    result = []
    for item in items:
        status, definition = (item or {}).get('status') or {}, (item or {}).get('definition') or {}
        unlocked = status.get('__typename') == 'NGPAchievement_Unlocked'
        if status.get('isHidden') or not definition.get('title'):
            continue
        result.append((str(definition['title']),
                       str(definition.get('unlockedDescription' if unlocked else 'lockedDescription') or ''),
                       str(status.get('unlockedAtDateText') or 'x') if unlocked else ''))
    return sorted(result, key=lambda item: not item[2])


def split_messages(text):
    try:
        return json.loads('[' + text.replace('}{', '},{') + ']')
    except ValueError:
        return []


def is_signed_out(page):
    """Whether Netflix does not accept the saved login any more: it answers with the page of a visitor"""
    return b'"membershipStatus":"ANONYMOUS"' in (page if isinstance(page, bytes) else str(page or '').encode())


def sign_in():
    """Ask the login with the dialogs of the Netflix add-on, its service signs in and saves it there

    Returns whether somebody is signed in now. Nothing about the login is kept in this add-on"""
    bridge = object.__new__(Bridge)
    bridge.connect()
    # pylint: disable=import-outside-toplevel,import-error
    from resources.lib.common.exceptions import BackendNotReady, MissingCredentialsError
    from resources.lib.utils.api_requests import login
    monitor = xbmc.Monitor()
    for attempt in range(6):
        try:
            return bool(login())
        except MissingCredentialsError:
            return False  # Canceled
        except BackendNotReady as exc:
            # Its service starts right after the add-on is installed
            if attempt == 5 or monitor.waitForAbort(2):
                raise BridgeError('not_ready', str(exc)) from exc
    return False


class NoStartId:
    """Stands for StartId in a test: one id that Netflix does not know, and nothing to look for"""
    client = found = ''

    def __init__(self):
        self.ids = [str(uuid.uuid4())]

    def to_try(self):
        return self.ids

    def follow(self, _url):
        pass

    def refused(self, _query_id):
        pass


def is_query_unknown(answer):
    """Whether Netflix refused the request itself: errors, and nothing about the game"""
    return bool(answer.get('errors')) and not (answer.get('data') or {}).get('cg_startGame')


def check_start_answer(answer, last=True):
    """The data of the game, None when it has to be asked again"""
    game = (answer.get('data') or {}).get('cg_startGame') or {}
    kind = game.get('__typename') or ''
    if kind == 'CGStartGameSuccess' and game.get('gameAppliances'):
        return game
    if kind == 'CGStartGameRetriableError' and not last:
        return None
    detail = f"{kind} {game.get('code') or ''} {game.get('description') or ''} {answer.get('errors') or ''}".strip()
    if 'UNSUPPORTED_DEVICE' in detail:
        raise BridgeError('unsupported', detail)
    for name, code in (('Maturity', 'maturity'), ('Maintenance', 'maintenance'), ('ConcurrentStream', 'streams'),
                       ('SteeringCapacity', 'busy'), ('NeedsMFA', 'mfa'), ('Moderation', 'moderation')):
        if name in kind:
            raise BridgeError(code, detail)
    raise BridgeError('refused', detail)


def addon_folder():
    """The folder of this add-on as the programs outside of Kodi see it"""
    return os.path.realpath(xbmcvfs.translatePath(
        xbmcaddon.Addon(GAMES_ADDON).getAddonInfo('path')))
