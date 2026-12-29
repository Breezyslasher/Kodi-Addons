#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Checks that Netflix still takes the requests of this add-on, without an account and without Kodi.

Netflix takes only requests that it has registered, by their id. Without a login it still tells apart
 - an id that it does not know any more ("PersistedQueryNotFound"),
 - variables that the request does not take any more ("INVALID_VARIABLES"),
 - a good request of somebody who is not signed in: this is what a healthy check gets.
Nobody is signed in, so no game can start. The ids and the variables are those of the add-on itself.

The add-on follows a new id by itself (lib/nfgames/startid.py and the Netflix add-on), but only when the variables stay
the same: a failure here says that the built-in ids need a look. Runs daily and on every change of the add-on
(endpoint-checks.yml). Exits non-zero on any failure."""
import os
import sys
import types
import uuid

import requests

ADDON = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NETFLIX = os.path.join(os.path.dirname(ADDON), 'plugin.video.netflix')
WEB = 'https://web.prod.cloud.netflix.com/graphql'
# The game client the built-in id comes from
CLIENT = ('https://assets.nflxext.com/en_us/ffe/player/html/gamingclient/'
          'client-1.0.178-1796255536438-8993cca.js')
OXENFREE, FIFA = 81569946, 82050895
HEADERS = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 '
                         'Safari/537.36', 'Origin': 'https://www.netflix.com', 'Referer': 'https://www.netflix.com/'}
failures = []


def stub_kodi():
    """The modules of Kodi and of the Netflix add-on that are imported but not used here"""
    for name, values in {'xbmc': {'LOGDEBUG': 0, 'LOGINFO': 1, 'LOGWARNING': 2, 'log': lambda *_args: None},
                         'xbmcaddon': {}, 'xbmcvfs': {}, 'resources': {'__path__': [os.path.join(NETFLIX, 'resources')]},
                         'resources.lib': {'__path__': [os.path.join(NETFLIX, 'resources', 'lib')]},
                         'resources.lib.utils': {'__path__': [os.path.join(NETFLIX, 'resources', 'lib', 'utils')]},
                         'resources.lib.database': {'__path__': []},
                         'resources.lib.database.db_utils': {'TABLE_SESSION': 'session'},
                         'resources.lib.globals': {'G': None},
                         'resources.lib.utils.logging': {'LOG': None}}.items():
        module = types.ModuleType(name)
        module.__dict__.update(values)
        sys.modules[name] = module


def report(name, problem=''):
    print(f'{"FAIL" if problem else "ok  "} {name}{": " + problem if problem else ""}')
    if problem:
        failures.append(name)


def ask(name, url, query_id, variables):
    """Send a request like the add-on, returns the answer when Netflix knows it"""
    try:
        response = requests.post(url, timeout=20, headers=HEADERS, json={
            'variables': variables, 'extensions': {'persistedQuery': {'version': 102, 'id': query_id}}})
        answer = response.json()
    except (requests.RequestException, ValueError) as exc:
        report(name, f'no answer ({type(exc).__name__})')
        return {}
    problem = ''
    known = isinstance(answer.get('data'), dict)
    for error in answer.get('errors') or []:
        extensions = error.get('extensions') or {}
        kind = extensions.get('errorDetail') or extensions.get('errorType') or ''
        if 'PersistedQueryNotFound' in str(error.get('message')):
            problem = f'Netflix does not know the id {query_id} any more'
        elif extensions.get('errorType') in ('UNAUTHENTICATED', 'PERMISSION_DENIED'):
            known = True
        elif not known:
            problem = f'{kind} {str(error.get("message"))[:200]}'
        if problem:
            break
    if not problem and not known:
        problem = f'HTTP {response.status_code}, neither an answer nor a refusal'
    report(name, problem)
    return answer.get('data') or {}


def main():
    stub_kodi()
    sys.path.insert(0, os.path.join(ADDON, 'lib'))
    # pylint: disable=import-outside-toplevel,import-error
    from nfgames import bridge, startid
    from resources.lib.utils import graphql_params as params
    session_id = str(uuid.uuid4())

    ask('start a game', bridge.GAME_GATEWAY, startid.BUILT_IN, bridge.start_variables(OXENFREE, session_id))
    ask('code for a phone', WEB, bridge.OP_CREATE_BEACON, bridge.beacon_variables(FIFA, session_id, 'none'))
    ask('close the code', WEB, bridge.OP_CLOSE_BEACON, {'beaconId': 'none'})
    ask('games page', WEB, params.OP_GET_BROWSE_PAGE, bridge.games_page_variables(params))
    ask('more games of a row', WEB, params.OP_CAROUSEL_PAGE, params.page_query_variables(
        rowId='none', carouselAfterCursor=None, carouselPageSize=18, carouselVersion='1'))
    ask('about a game', WEB, params.OP_DETAIL_MODAL, bridge.detail_variables(params, OXENFREE))
    ask('achievements', WEB, bridge.OP_ACHIEVEMENTS, {'gameId': OXENFREE})

    games = ask('players of the games', WEB, bridge.OP_DISCOVERY, {'gameIds': [OXENFREE, FIFA]}).get('games') or []
    # This part is public
    features = [((game or {}).get('gameByPlatform') or {}).get('features') or {} for game in games]
    report('  numbers of players', '' if len(features) == 2 and all(item.get('maximumPlayers') for item in features)
           else 'they are not in the answer')

    # Only a note: the website removes old files, the add-on reads the address of the current one from the home page
    try:
        response = requests.get(CLIENT, timeout=20, headers=HEADERS)
        if response.status_code == 200:
            report('id in the game client', '' if startid.start_id(response.text) == startid.BUILT_IN
                   else 'the search of the id does not find the built-in one')
        else:
            print(f'note the game client of the built-in id is gone (HTTP {response.status_code}), there is a newer one')
    except requests.RequestException as exc:
        print(f'note the game client could not be downloaded ({type(exc).__name__})')

    print(f'\n{len(failures)} failed: {", ".join(failures)}' if failures else '\nAll good')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
