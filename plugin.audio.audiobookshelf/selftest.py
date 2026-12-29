"""The test of the connection (Settings > Server > Test connection): does the
add-on work here, with the server and login in its settings?

It uses the add-on's own server functions and changes nothing on the server
(no progress, no playback session, no downloads). Only an expired saved
session is renewed and kept, as the add-on does when it opens. The report
holds counts, HTTP codes and the type names of errors only: no server
address, library names, titles, user names or tokens. The full errors go to
Kodi's log. No dialogs here."""

import platform
import time

import requests
import xbmc
import xbmcaddon

from library_service import AudioBookShelfLibraryService, redact
from login_service import AudioBookShelfService

ADDON_ID = 'plugin.audio.audiobookshelf'


class Canceled(Exception):
    pass


class Problem(Exception):
    """A known failure: its text is shown in the report, so it must hold no
    private data."""


class Report:
    def __init__(self, on_step):
        self.lines, self.failed, self.on_step = [], 0, on_step

    def note(self, text):
        self.lines.append(text)

    def step(self, name, function):
        """function returns (result, short text). Returns the result, or None when it failed"""
        if not self.on_step(name):
            raise Canceled
        start = time.monotonic()
        try:
            result, text = function()
        except Canceled:
            raise
        except Exception as exc:  # every failure is a line of the report
            # The full error goes to the log only (it can hold the address); tokens in URLs are hidden
            xbmc.log(f'[{ADDON_ID}] test, {name}: {type(exc).__name__} {redact(str(exc))}', xbmc.LOGWARNING)
            self.failed += 1
            self.lines.append(f'[COLOR red]FAIL[/COLOR]  {name}: {reason(exc)}')
            return None
        spent = time.monotonic() - start
        self.lines.append(f'[COLOR limegreen]OK[/COLOR]  {name}: {text} ({spent:.1f} s)')
        return result


def reason(exc):
    """What the report says about a failure: never the message of an
    unknown error (a URL with a token, the address)."""
    if isinstance(exc, Problem):
        return str(exc)
    response = getattr(exc, 'response', None)
    if response is not None and getattr(response, 'status_code', None):
        return f'{type(exc).__name__} {response.status_code}'
    return type(exc).__name__


def version_of(addon_id):
    try:
        return xbmcaddon.Addon(addon_id).getAddonInfo('version')
    except RuntimeError:
        return 'not installed'


def run(on_step, server_url='', settings=None, tokens=None, save_tokens=None, token_seconds=3300):
    """Returns (number of failures, text). on_step(name) shows the progress;
    it returns False to stop.

    server_url: the address from settings, as the add-on builds it (empty:
    none set). settings(id) reads a setting. tokens: the saved session
    (the add-on's token cache); save_tokens(cache) keeps a renewed one."""
    settings = settings or (lambda _id: '')
    report = Report(on_step)
    report.note(f'Audiobookshelf for Kodi {version_of(ADDON_ID)}')
    report.note(f'Kodi {xbmc.getInfoLabel("System.BuildVersion")}, {platform.system()} {platform.machine()}')
    report.note('')
    try:
        if report.step('Server', lambda: check_server(server_url)):
            service = report.step('Login', lambda: check_login(server_url, settings, tokens or {}, save_tokens,
                                                                  token_seconds))
            if service:
                libraries = report.step('Libraries', lambda: check_libraries(service))
                if libraries:
                    found = report.step('Items', lambda: check_items(service, libraries))
                    if found:
                        library, items = found
                        detail = report.step('Details', lambda: check_details(service, library, items))
                        if detail:
                            report.step('Stream address', lambda: check_stream(service, *detail))
    except Canceled:
        report.note('Canceled')
    report.note('')
    report.note(f'{report.failed} failed, the log of Kodi has the details' if report.failed else 'No problem found')
    return report.failed, '\n'.join(report.lines)


def check_server(url):
    """The server in settings answers (never another one: no guessing)."""
    if not url:
        raise Problem('no server set (Settings > Server: address)')
    service = AudioBookShelfService(url)
    service.ping()
    try:
        version = (service.server_status() or {}).get('serverVersion')
    except (requests.RequestException, ValueError):
        version = None
    return True, f'answers, Audiobookshelf {version}' if version else 'answers'


def check_login(url, settings, tokens, save_tokens, token_seconds):
    """The login the add-on would use, in its order: API key, the saved
    session, a renewed session, user and password. /api/me proves the
    server accepts it (it only reads)."""
    api_key = (settings('api_key') or '').strip()
    how, now = '', time.time()
    if api_key:
        token, how = api_key, 'API key'
    elif tokens.get('access_token') and tokens.get('url') == url and tokens.get('expires', 0) > now:
        token, how = tokens['access_token'], 'saved session'
    else:
        login, token = AudioBookShelfService(url), None
        if tokens.get('refresh_token') and tokens.get('url') == url:
            try:
                answer = login.refresh(tokens['refresh_token'])
                how = 'session renewed'
            except (requests.RequestException, ValueError) as exc:
                xbmc.log(f'[{ADDON_ID}] test, renewing the session: {type(exc).__name__}', xbmc.LOGWARNING)
                answer = None
        else:
            answer = None
        if not answer:
            username, password = settings('username'), settings('password')
            if not username or not password:
                raise Problem('no login set (Settings > Server: user and password, or API key)')
            answer = login.login(username, password)
            how = 'user and password'
        token = answer['accessToken']
        if save_tokens:
            # Kept as the add-on keeps it, so its next start needs no new login
            save_tokens({'access_token': token, 'refresh_token': answer.get('refreshToken'), 'url': url,
                         'expires': now + token_seconds})
    service = AudioBookShelfLibraryService(url, token)
    progress = service.prefetch_progress()
    return service, f'signed in ({how}), {len(progress)} progress entries'


def check_libraries(service):
    libraries = (service.get_all_libraries() or {}).get('libraries') or []
    if not libraries:
        raise Problem('no libraries for this user')
    books = sum(1 for lib in libraries if lib.get('mediaType') == 'book')
    podcasts = sum(1 for lib in libraries if lib.get('mediaType') == 'podcast')
    return libraries, f'{len(libraries)} libraries ({books} books, {podcasts} podcasts)'


def check_items(service, libraries):
    """The items of the first library that has some (an empty library is
    no failure, all of them empty is)."""
    empty = 0
    for library in libraries:
        data = service.get_library_items(library['id'], limit=10, page=0, minified=1) or {}
        items = data.get('results') or []
        if items:
            note = f', {empty} empty libraries' if empty else ''
            return (library, items), f'{len(items)} of {data.get("total") or len(items)} items{note}'
        empty += 1
    raise Problem('every library is empty')


def check_details(service, library, items):
    """The details of one item: a book's audio files and chapters, or a
    podcast's episodes. Picks one that has audio (a podcast episode
    downloaded to the server)."""
    is_podcast = library.get('mediaType') == 'podcast'
    for entry in items:
        item = service.get_library_item_by_id(entry['id'], expanded=1) or {}
        media = item.get('media') or {}
        if is_podcast:
            episodes = media.get('episodes') or []
            playable = [ep for ep in episodes if (ep.get('audioFile') or {}).get('ino')]
            if playable:
                return (entry['id'], playable[0]['id']), f'podcast, {len(episodes)} episodes, {len(playable)} on the server'
        else:
            files = media.get('audioFiles') or []
            if files or media.get('tracks'):
                chapters = media.get('chapters') or []
                return (entry['id'], None), f'book, {len(files)} audio files, {len(chapters)} chapters'
    raise Problem('no item with audio on the server')


def check_stream(service, item_id, episode_id):
    """The address the add-on plays and its first bytes. Not played: no
    playback session, no progress."""
    url = service.get_file_url(item_id, episode_id=episode_id)
    response = requests.get(url, headers={'Range': 'bytes=0-4095'}, stream=True, timeout=(5, 30))
    try:
        response.raise_for_status()
        head = next(response.iter_content(4096), b'')
        kind = response.headers.get('Content-Type', '').split(';')[0].strip()
    finally:
        response.close()
    if not head:
        raise Problem(f'the file is empty, HTTP {response.status_code}')
    if not (kind.startswith('audio/') or kind.startswith('video/') or kind == 'application/octet-stream'):
        raise Problem(f'not audio ({kind or "no type"}), HTTP {response.status_code}')
    return True, f'{kind}, {response.status_code}'
