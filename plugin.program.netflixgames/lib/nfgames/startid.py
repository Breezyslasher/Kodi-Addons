# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""The id of the request that starts a game

Netflix takes it only as the id of a query it knows. The id is in the code of the game client of the website, the
pages of the website name the file. It is read again when the website uses another file, the built-in id stays as
the last resort."""
import json
import os
import re

BUILT_IN = 'e5488246-f89b-41e4-953a-9a70cf9665ee'  # Game client 1.0.178
MAX_SIZE = 8 * 1024 * 1024
# Only the server of the website files is trusted, the page writes the address with \x2F
_CLIENT_RE = re.compile(r'"cloudgaming\.asset\.client":"(https:(?://|\\x2F\\x2F|\\u002F\\u002F)assets\.nflxext\.com(?:/|\\x2F|\\u002F)'
                        r'(?:[\w./-]|\\x2F|\\u002F)+?\.js)"')
_UUID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
_ID_RE = re.compile(r'persistedQuery:\{version:102,id:"(' + _UUID + ')"')
# The request that is sent with the variables of the start of a game
_START_RE = re.compile(r'getStartGameMutationVariables\([^)]*\).{0,300}?' + _ID_RE.pattern, re.S)


def client_url(page):
    """The address of the game client that a page of the website uses, empty when it names none"""
    text = page.decode('utf-8', 'replace') if isinstance(page, bytes) else str(page or '')
    match = _CLIENT_RE.search(text)
    return match.group(1).replace('\\x2F', '/').replace('\\u002F', '/') if match else ''


def start_id(script):
    """The id in the code of the game client, empty when it is not found"""
    ids = set(_START_RE.findall(script))
    if len(ids) != 1 and 'cg_startGame' in script:
        # The functions have other names: the client has two requests, the other one joins the game of a friend
        ids = {match.group(1) for match in _ID_RE.finditer(script)
               if 'joinGameInput' not in script[max(0, match.start() - 600):match.start()]}
    return ids.pop() if len(ids) == 1 else ''


class StartId:
    """Remembers the id of the last game client seen"""

    def __init__(self, file_path, download, log):
        self.file_path, self.download, self.log = file_path, download, log
        try:
            with open(file_path, encoding='utf-8') as file:
                saved = json.load(file)
            self.client, self.found = str(saved['client']), str(saved['id'])
        except (OSError, ValueError, KeyError, TypeError):
            self.client, self.found = '', ''

    def to_try(self):
        """The ids to send, in order"""
        return list(dict.fromkeys(filter(None, (self.found, BUILT_IN))))

    def follow(self, url):
        """Read the id of the client at this address, unless it is the one already known"""
        if not url or url == self.client:
            return
        try:
            found = start_id(self.download(url, MAX_SIZE))
        except Exception as exc:  # pylint: disable=broad-except
            self.log(f'the game client could not be read: {type(exc).__name__} {exc}')
            return
        name = url.rsplit('/', 1)[-1]
        if not found:
            self.log(f'no id to start a game in {name}, {self.to_try()[0]} stays in use')
            return
        self.log(f'the id to start a game in {name} is {found}' + ('' if found == BUILT_IN else ' (new)'))
        self.client, self.found = url, found
        self._save()

    def refused(self, query_id):
        """Netflix does not take this id: do not send it first the next time"""
        if query_id == self.found:
            self.found = ''
            self._save()

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.file_path), exist_ok=True)
            with open(self.file_path, 'w', encoding='utf-8') as file:
                json.dump({'client': self.client, 'id': self.found}, file)
        except OSError as exc:
            self.log(f'the id is not saved: {exc}')
