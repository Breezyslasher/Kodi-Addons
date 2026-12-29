# -*- coding: utf-8 -*-
"""
    Copyright (C) 2017 Sebastian Golasch (plugin.video.netflix)
    Copyright (C) 2020 Stefano Gottardo (original implementation module)
    Builds and executes PATH requests for the directories

    SPDX-License-Identifier: MIT
    See LICENSES/MIT.md for more information.
"""
from typing import TYPE_CHECKING
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from types import SimpleNamespace
import base64
import itertools
import json
import re
import time
import uuid
from urllib.parse import urlencode, urljoin

import requests
import requests.exceptions as req_exceptions

from resources.lib import common
from resources.lib.utils import website
from resources.lib.utils import graphql_params
from resources.lib.utils.data_types import (VideoListSorted, SubgenreList, SeasonList, EpisodeList, LoCo, VideoList,
                                            CustomVideoList, LoLoMoCategory, VideoListSupplemental,
                                            VideosList)
from resources.lib.common.exceptions import (InvalidVideoListTypeError, InvalidVideoId, MetadataNotAvailable,
                                             WebsiteParsingError, APIError, InvalidProfilesError)
from resources.lib.database.db_utils import TABLE_SESSION
from resources.lib.utils.api_paths import (VIDEO_LIST_PARTIAL_PATHS, RANGE_PLACEHOLDER, VIDEO_LIST_BASIC_PARTIAL_PATHS,
                                           SEASONS_PARTIAL_PATHS, EPISODES_PARTIAL_PATHS, ART_PARTIAL_PATHS,
                                           ART_SIZE_FHD, ART_SIZE_POSTER, TRAILER_PARTIAL_PATHS,
                                           SUPPLEMENTAL_TYPE_TRAILERS, build_paths, PATH_REQUEST_SIZE_MAX)
from resources.lib.common import cache_utils
from resources.lib.globals import G
from resources.lib.services.nfsession.session.endpoints import ENDPOINTS
from resources.lib.utils.logging import LOG

GRAPHQL_URL = 'https://web.prod.cloud.netflix.com/graphql'
GRAPHQL_OP_SEASONS = graphql_params.OP_SEASONS
GRAPHQL_OP_EPISODES = graphql_params.OP_EPISODES
GRAPHQL_OP_SEARCH = graphql_params.OP_SEARCH
GRAPHQL_OP_SEARCH_ENTITY = graphql_params.OP_SEARCH_ENTITY
# The website reaches the audio description collections through this search,
# the ids come back with them so they are never hardcoded
AUDIO_DESCRIPTION_SEARCH_TERM = 'audio'
GRAPHQL_OP_CAROUSEL_PAGE = graphql_params.OP_CAROUSEL_PAGE
GRAPHQL_OP_FETCH_MORE_SECTIONS = graphql_params.OP_FETCH_MORE_SECTIONS
GRAPHQL_OP_PROFILES_SUMMARY = graphql_params.OP_PROFILES_SUMMARY
GRAPHQL_OP_DETAIL_MODAL = graphql_params.OP_DETAIL_MODAL
GRAPHQL_OP_DETAIL_MODAL_TRAILERS = graphql_params.OP_DETAIL_MODAL_TRAILERS
GRAPHQL_OP_DETAIL_MODAL_SIMILARS = graphql_params.OP_DETAIL_MODAL_SIMILARS
GRAPHQL_OP_GET_BROWSE_PAGE = graphql_params.OP_GET_BROWSE_PAGE
GRAPHQL_OP_GENRE_SUBGENRES = graphql_params.OP_GENRE_SUBGENRES
# The names the website gives to the Top Picks row (the second one from the lekma fork)
# Titles asked at time by the GraphQL list of titles by id (VideoDetailsModalSimilars)
VIDEOS_BY_ID_BATCH = 25
TOP_PICKS_SECTION_LABELS = ('top picks', "we think you'll love these")
# The next pages of a row are asked 18 cards at time, like the website does
CAROUSEL_GRAPHQL_PAGE_SIZE = 18
# A whole row is read for Kodi, it is asked in bigger pages (the page size the website uses for a gallery);
# if Netflix refuses it, the website page size is used
CAROUSEL_GRAPHQL_LARGE_PAGE_SIZE = 48
NETFLIX_TITLE_URL = 'https://www.netflix.com/title/{}'
TITLE_PAGE_GRAPHQL_RE = re.compile(r"netflix\.reactContext\.models\.graphql\s*=\s*JSON\.parse\('(.*?)'\);", re.DOTALL)
TITLE_PAGE_JSONLD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.DOTALL)
LOCO_ROOT_ID_RE = re.compile(r'NES_[A-Za-z0-9_]+_p_\d+')
LOCO_ROOT_CANDIDATE_RE = re.compile(r'NES_[A-Za-z0-9_]+')
# The real root ids carry a long hexadecimal body (NES_03F852654ADDE75...), the page
# also names things like NES_CHANGE_PLAN_LINK that are worth no request at all
LOCO_ROOT_PLAUSIBLE_RE = re.compile(r'NES_[0-9A-F]{16,}')
LOCO_ROW_RANGE = {'from': 0, 'to': 50}
# The home page has no LoCo root anymore, do not pay for the lookup at every home open
LOCO_ROOT_RETRY_INTERVAL_SECS = 1800
LOCO_PAGE_RANGE = {'from': 0, 'to': 20}
# The browse page is asked again right after a request falls back to it, do not
# pay twice for the same page inside one listing
BROWSE_PAGE_CACHE_SECS = 30
LOCO_REFERENCE_FIELDS = [
    'availability', 'episodeCount', 'inRemindMeList', 'queue', 'summary',
    'title', 'synopsis', 'runtime', 'seasonCount', 'bookmarkPosition',
    'creditsOffset', 'watched', 'delivery', 'trackIds', 'userRating',
    'maturity', 'releaseYear'
]
LOCO_CATEGORY_CONTEXTS = {
    'comingSoon': ('newThisWeek', 'popularTitles', 'mostWatched', 'trendingNow'),
    'recommendations': ('similars', 'becauseYouAdded', 'becauseYouLiked', 'watchAgain', 'bigRow',
                        'topTen', 'trendingNow', 'popularTitles')
}
SORTED_LIST_CONTEXT_FALLBACKS = {
    ('genres', '1592210'): 'newThisWeek'
}
BROWSER_LOCO_ROW_KEYS = [0, 1, 2, 3, 'continueWatching']
BROWSER_LOCO_OTHER_ROW_KEYS = [1, 2, 3, 'continueWatching']
BROWSER_LOCO_SUMMARY_FIELDS = [
    'availability', 'bbSupplementalMessage', 'bbSupplementalMessageIcon',
    'maturity', 'mostWatchedData', 'summary'
]
BROWSER_LOCO_CURRENT_FIELDS = ['hasAudioDescription', 'summary']
BROWSER_LOCO_CONTINUE_FIELDS = ['bookmarkPosition', 'runtime', 'summary', 'title']
BROWSER_LOCO_REFERENCE_FIELDS = ['availability', 'episodeCount', 'inRemindMeList', 'queue', 'summary']
BROWSER_LOCO_METADATA_FIELDS = BROWSER_LOCO_REFERENCE_FIELDS + [
    'title', 'synopsis', 'runtime', 'seasonCount', 'bookmarkPosition',
    'creditsOffset', 'watched', 'delivery', 'trackIds', 'userRating',
    'maturity', 'releaseYear', 'promoVideo'
]
BROWSER_LOCO_PERSON_FIELDS = ['genres', 'tags', 'creators', 'directors', 'cast']
BROWSER_GENRE_SUBGENRE_FIELDS = ['id', 'name', 'unifiedEntityId']
BROWSER_LOCO_DIRECT_RANGE = {'from': 0, 'to': PATH_REQUEST_SIZE_MAX}
BROWSER_LOCO_HOME_ROW_RANGE = {'from': 4, 'to': 50}
BROWSER_LOCO_HOME_VISIBLE_RANGE = {'from': 0, 'to': 8}
BROWSER_LOCO_CONTINUE_LAZY_RANGE = {'from': 8, 'to': 100}
BROWSER_MYLIST_RANGE = {'from': 0, 'to': 48}
BROWSER_MYLIST_PAGE_SIZE = 48
BROWSER_MYLIST_MAX_PAGES = 12
BROWSER_MYLIST_FIELDS = [
    'availability', 'episodeCount', 'inRemindMeList', 'itemSummary',
    'queue', 'summary'
]
SEARCH_GRAPHQL_PAGE_SIZE = 48
SEARCH_TITLE_PAGE_METADATA_LIMIT = SEARCH_GRAPHQL_PAGE_SIZE
SEARCH_TITLE_PAGE_METADATA_WORKERS = 12
METADATA_REFERENCE_KEYS = {
    'cast': ('people', ('cast', 'actors', 'actor', 'starring', 'starringActors')),
    'directors': ('people', ('directors', 'director')),
    'creators': ('people', ('creators', 'creator', 'writers', 'writer')),
    'genres': ('genres', ('genres', 'genre', 'tags'))
}


class _ActiveProfileLinkParser(HTMLParser):
    """Find the profile switch link without exposing its token in logs."""

    def __init__(self, active_profile_guid):
        super().__init__(convert_charrefs=True)
        self.active_profile_guid = str(active_profile_guid or '').lower()
        self.href = None

    def handle_starttag(self, tag, attrs):
        if self.href or tag != 'a' or not self.active_profile_guid:
            return
        attributes = dict(attrs)
        href = attributes.get('href') or ''
        classes = (attributes.get('class') or '').split()
        if self.active_profile_guid in href.lower() and (
                'profile-link' in classes or '/switchprofile' in href.lower()):
            self.href = href


def _value(value):
    return {'value': value}


def _has_reference_entries(item, source):
    refs = item.get(source, {}) if isinstance(item, dict) else {}
    if not isinstance(refs, dict):
        return False
    return any(common.is_numeric(key) for key in refs)


def _metadata_names_from_value(value):
    if not value:
        return []
    if isinstance(value, str):
        return [name.strip() for name in value.split(',') if name.strip()]
    if isinstance(value, list):
        names = []
        for item in value:
            names.extend(_metadata_names_from_value(item))
        return names
    if not isinstance(value, dict):
        return []
    for key in ('name', 'fullName', 'displayName', 'title'):
        name = value.get(key)
        if isinstance(name, str) and name.strip():
            return [name.strip()]
        if isinstance(name, dict):
            nested_names = _metadata_names_from_value(name.get('value') or name)
            if nested_names:
                return nested_names
    for key in ('value', 'person', 'node'):
        nested_names = _metadata_names_from_value(value.get(key))
        if nested_names:
            return nested_names
    if 'edges' in value:
        return _metadata_names_from_value(value.get('edges'))
    if all(common.is_numeric(key) for key in value):
        names = []
        for item in value.values():
            names.extend(_metadata_names_from_value(item))
        return names
    return []


def _metadata_names(metadata, keys):
    names = []
    for key in keys:
        names.extend(_metadata_names_from_value(metadata.get(key)))
    unique_names = []
    seen = set()
    for name in names:
        normalized = name.strip()
        if not normalized or normalized.lower() in seen:
            continue
        seen.add(normalized.lower())
        unique_names.append(normalized)
    return unique_names


def _graphql_person_names(connection):
    return [{'name': name} for name in _metadata_names_from_value(connection)]


def _graphql_art(value):
    if isinstance(value, dict) and value.get('url'):
        return [{'url': value['url'], 'w': value.get('width') or 0, 'h': value.get('height') or 0}]
    return []


def detail_entity_to_metadata(entity):
    """Turn a title of the GraphQL detail (DetailModal) into the shape of a /metadata video

    Everything the lists read is there (title, plot, year, runtime, maturity, cast, genres,
    landscape art); the detail has no portrait poster and no credits offsets"""
    if not isinstance(entity, dict) or not entity.get('videoId'):
        return {}
    synopsis = entity.get('contextualSynopsis') or {}
    synopsis = synopsis.get('text') if isinstance(synopsis, dict) else str(synopsis or '')
    year = entity.get('releaseYear') or entity.get('latestYear') or 0
    advisory = entity.get('contentAdvisory') or {}
    genres = [{'name': name} for name in _metadata_names_from_value(entity.get('genreTags'))]
    genres.extend({'name': tag.get('displayName')} for tag in entity.get('moodTags') or []
                  if isinstance(tag, dict) and tag.get('displayName') and tag.get('isDisplayable', True))
    typename = entity.get('__typename')
    metadata = {
        'id': entity['videoId'],
        'title': entity.get('title') or '',
        'type': {'Show': 'show', 'Episode': 'episode', 'Season': 'season'}.get(typename, 'movie'),
        'synopsis': synopsis or '',
        'regularSynopsis': synopsis or '',
        'year': year,
        'releaseYear': year,
        'runtime': entity.get('runtimeSec') or entity.get('displayRuntimeSec') or 0,
        'cast': _graphql_person_names(entity.get('cast')),
        'directors': _graphql_person_names(entity.get('directors')),
        'creators': (_graphql_person_names(entity.get('creators')) +
                     _graphql_person_names(entity.get('writers'))),
        'genres': genres,
        'maturity': {'rating': {'value': advisory.get('certificationValue') or '',
                                'maturityDescription': advisory.get('maturityDescription') or '',
                                'maturityLevel': advisory.get('maturityLevel'),
                                'board': advisory.get('boardName') or ''}},
        'storyart': _graphql_art(entity.get('storyArt')),
        'artwork': _graphql_art(entity.get('boxartHighRes') or entity.get('boxart')),
        'bookmark': {'offset': (entity.get('bookmark') or {}).get('position') or 0},
        'isInPlaylist': entity.get('isInPlaylist'),
        # The trailers and the teasers of the title (played with the "trailers" list of the website)
        'supplementalVideoIds': [edge['node']['videoId'] for edge in
                                 (entity.get('supplementalVideosList') or {}).get('edges') or []
                                 if ((edge or {}).get('node') or {}).get('videoId')],
        '_source': 'graphql'
    }
    return metadata


def graphql_detail_payload(video_id):
    return {
        'operationName': 'DetailModal',
        'variables': graphql_params.detail_modal_variables(int(video_id)),
        'extensions': {'persistedQuery': {
            'id': graphql_params.resolve_operation_id('DetailModal', GRAPHQL_OP_DETAIL_MODAL),
            'version': 102}}
    }


def _metadata_has_reference_names(metadata):
    if not isinstance(metadata, dict):
        return False
    for _source, (_target, keys) in METADATA_REFERENCE_KEYS.items():
        if _metadata_names(metadata, keys):
            return True
    return False


def _metadata_has_trailer(metadata):
    return bool(_metadata_trailer_id(metadata) or _metadata_trailer_url(metadata))


def _metadata_year(metadata):
    if not isinstance(metadata, dict):
        return 0
    value = (metadata.get('year') or metadata.get('releaseYear') or
             metadata.get('dateCreated') or metadata.get('datePublished'))
    if isinstance(value, int):
        return value
    match = re.search(r'\b(18|19|20|21)\d{2}\b', str(value or ''))
    return int(match.group(0)) if match else 0


def _title_page_jsonld_data(content):
    from html import unescape
    html_text = content.decode('utf-8', 'replace') if isinstance(content, bytes) else str(content)
    for match in TITLE_PAGE_JSONLD_RE.finditer(html_text):
        try:
            jsonld_data = json.loads(unescape(match.group(1)))
        except (TypeError, ValueError) as exc:
            LOG.debug('Unable to parse title page JSON-LD ({})', type(exc).__name__)
            continue
        candidates = jsonld_data if isinstance(jsonld_data, list) else [jsonld_data]
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            if candidate.get('@type') in ('Movie', 'TVSeries') or candidate.get('actors') or candidate.get('creators'):
                return candidate
    return {}


def _metadata_from_title_page(video_id):
    try:
        response = requests.get(
            NETFLIX_TITLE_URL.format(video_id),
            headers={
                'Accept': 'text/html,application/xhtml+xml,application/xml',
                'User-Agent': common.get_user_agent(enable_android_mediaflag_fix=True)
            },
            timeout=8)
        response.raise_for_status()
    except req_exceptions.RequestException as exc:
        LOG.debug('Title page metadata fallback failed for {} ({})', video_id, type(exc).__name__)
        return {}
    return _title_page_jsonld_data(response.content)


def metadata_with_title_page_fallback(video_id, metadata_video=None):
    """Return metadata enriched with public title page JSON-LD fields."""
    metadata_video = dict(metadata_video or {})
    if (_metadata_has_reference_names(metadata_video) and
            _metadata_has_trailer(metadata_video) and
            _metadata_year(metadata_video) and
            (metadata_video.get('synopsis') or metadata_video.get('regularSynopsis'))):
        return metadata_video
    title_page_metadata = _metadata_from_title_page(video_id)
    return _merge_title_page_metadata(metadata_video, title_page_metadata)


def _merge_title_page_metadata(metadata_video, title_page_metadata):
    metadata_video = dict(metadata_video or {})
    if not title_page_metadata:
        return metadata_video
    for key in ('actors', 'directors', 'creators', 'genre', 'trailer'):
        if key in title_page_metadata and key not in metadata_video:
            metadata_video[key] = title_page_metadata[key]
    description = title_page_metadata.get('description')
    if description and not (metadata_video.get('synopsis') or metadata_video.get('regularSynopsis')):
        metadata_video['synopsis'] = description
        metadata_video['regularSynopsis'] = description
    if not _metadata_year(metadata_video):
        title_page_year = _metadata_year(title_page_metadata)
        if title_page_year:
            metadata_video['year'] = title_page_year
    return metadata_video


def _search_title_page_metadata(video_id):
    try:
        response = requests.get(
            NETFLIX_TITLE_URL.format(video_id),
            headers={
                'Accept': 'text/html,application/xhtml+xml,application/xml',
                'User-Agent': common.get_user_agent(enable_android_mediaflag_fix=True)
            },
            timeout=(2, 4))
        response.raise_for_status()
    except req_exceptions.RequestException as exc:
        LOG.debug('Search title page metadata skipped for {} ({})', video_id, type(exc).__name__)
        return {}
    return _title_page_jsonld_data(response.content)


def _metadata_trailer_id(metadata_video):
    promo_video = metadata_video.get('promoVideo')
    if isinstance(promo_video, dict):
        promo_value = promo_video.get('value') if isinstance(promo_video.get('value'), dict) else promo_video
        trailer_id = promo_value.get('id') or promo_value.get('videoId')
        if trailer_id:
            return trailer_id
    trailer_id = metadata_video.get('merchedVideoId') or metadata_video.get('promoVideoId')
    return trailer_id


def _metadata_trailer_url(metadata_video):
    trailer = metadata_video.get('trailer')
    if isinstance(trailer, dict):
        trailer_url = trailer.get('contentUrl') or trailer.get('url')
        if trailer_url:
            return trailer_url
    return metadata_video.get('trailerUrl') or metadata_video.get('previewUrl')


def _add_metadata_trailer(item, metadata_video):
    if item.get('promoVideo') or item.get('trailerUrl'):
        return
    trailer_id = _metadata_trailer_id(metadata_video)
    if trailer_id:
        item['promoVideo'] = _value({'id': trailer_id})
        return
    trailer_url = _metadata_trailer_url(metadata_video)
    if trailer_url:
        item['trailerUrl'] = _value(trailer_url)


def _reference_id(prefix, name, index):
    safe_name = re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_').lower()
    return f'{prefix}_{index}_{safe_name}' if safe_name else f'{prefix}_{index}'


def _add_metadata_references(path_response, item, source, target, names):
    if not names or _has_reference_entries(item, source):
        return
    target_data = path_response.setdefault(target, {})
    refs = item.setdefault(source, {})
    for index, name in enumerate(names[:10]):
        ref_id = _reference_id(f'metadata_{source}', name, index)
        target_data.setdefault(ref_id, {'name': _value(name)})
        refs[str(index)] = {'$type': 'ref', 'value': [target, ref_id]}


def normalize_metadata_references(path_response, video_id, metadata_video, item=None):
    """Copy metadata people/genre fields into the JSON graph reference shape."""
    if not isinstance(metadata_video, dict):
        return
    item = item or path_response.get('videos', {}).get(str(video_id))
    if not isinstance(item, dict):
        return
    for source, (target, keys) in METADATA_REFERENCE_KEYS.items():
        _add_metadata_references(path_response, item, source, target, _metadata_names(metadata_video, keys))
    _add_metadata_trailer(item, metadata_video)


def _summary(video_id, title, video_type, number=None, length=None):
    data = {'id': int(video_id), 'type': video_type, 'name': title}
    if number is not None:
        data['season' if video_type == 'season' else 'episode'] = number
        data['shortName'] = str(number)
    if length is not None:
        data['length'] = length
    return _value(data)


def _graphql_headers():
    headers = {
        'Accept': '*/*',
        'Content-Type': 'application/json',
        'Origin': 'https://www.netflix.com',
        'Referer': 'https://www.netflix.com/browse',
        'x-netflix.nq.stack': 'prod',
        'x-netflix.request.client.user.guid': G.LOCAL_DB.get_active_profile_guid()
    }
    for header, key in (
            ('X-Netflix.browserVersion', 'browser_info_version'),
            ('X-Netflix.osName', 'browser_info_os_name'),
            ('X-Netflix.osVersion', 'browser_info_os_version'),
            ('X-Netflix.uiVersion', 'ui_version')):
        value = G.LOCAL_DB.get_value(key, '', table=('session', ['Name', 'Value']))
        if value:
            headers[header] = value
    headers.update(website.get_api_headers())
    return headers


def _season_node_to_item(node, index):
    season_id = str(node['videoId'])
    title = node.get('title') or f'Season {index + 1}'
    episodes = node.get('episodes', {}).get('totalCount')
    return season_id, {
        'summary': _summary(season_id, title, 'season', index + 1, episodes),
        'title': _value(title),
        'availability': _value({'isPlayable': True})
    }


def _episode_node_to_item(node, season_number, metadata=None):
    episode_id = str(node['videoId'])
    metadata = metadata or {}
    synopsis = metadata.get('synopsis') or (node.get('contextualSynopsis') or {}).get('text') or ''
    runtime = metadata.get('runtime') or node.get('runtimeSec') or node.get('displayRuntimeSec') or 0
    # The episode query is fresh, the metadata may come from the cache: its resume point is the fallback
    bookmark = node.get('bookmark') or metadata.get('bookmark') or {}
    # The episode selector of the website names it 'position' now
    bookmark_position = (bookmark.get('position') or bookmark.get('offset') or
                         bookmark.get('bookmarkPosition') or 0)
    credits_offset = metadata.get('creditsOffset') or metadata.get('watchedToEndOffset') or 0
    watched_threshold = credits_offset - (runtime / 3000 * 50) if credits_offset else runtime * 0.9
    graph_playcount = 1 if 0 < watched_threshold <= bookmark_position else 0
    artwork = node.get('artwork') or {}
    image_url = ''
    if isinstance(artwork, dict):
        image_url = artwork.get('url') or (artwork.get('image') or {}).get('url') or ''
    summary = _summary(episode_id, node.get('title') or '', 'episode', node.get('number'))
    if season_number is not None:
        summary['value']['season'] = season_number
    return episode_id, {
        'summary': summary,
        'title': _value(node.get('title') or ''),
        'synopsis': _value(synopsis),
        'regularSynopsis': _value(synopsis),
        'runtime': _value(runtime),
        'availability': _value({'isPlayable': bool(node.get('isPlayable', True))}),
        'bookmarkPosition': _value(bookmark_position),
        'creditsOffset': _value(metadata.get('creditsOffset', 0)),
        'watchedToEndOffset': _value(metadata.get('watchedToEndOffset', 0)),
        'watched': _value(bool(bookmark.get('watchedDate'))),
        '_graphql_playcount': _value(graph_playcount),
        'interestingMoment': {'_1920x1080': {'jpg': {'value': {'url': image_url}}}},
        'season': _value(season_number)
    }


def _search_graphql_artwork_params(high_res=False):
    dimension = {'width': 665, 'height': 375} if high_res else {'width': 342, 'height': 192}
    return {
        'artworkType': 'SDP',
        'dimension': dimension,
        'features': {'enableLockBadgeChecks': True, 'fallbackStrategy': 'STILL'}
    }


def _search_graphql_game_artwork_params(artwork_type, top_content_type_badge, high_res=False):
    dimension = {'width': 665, 'height': 375} if high_res else {'width': 342, 'height': 192}
    return {
        'artworkType': artwork_type,
        'dimension': dimension,
        'features': {'fallbackStrategy': 'STILL', 'topContentTypeBadge': top_content_type_badge}
    }


def _search_graphql_options():
    return graphql_params.search_options(str(uuid.uuid4()))


def _search_graphql_variables(search_term, end_cursor=None):
    variables = graphql_params.page_query_variables(
        imageParamsForStandardBoxart=_search_graphql_artwork_params(),
        imageParamsForCloudGameBoxart=_search_graphql_game_artwork_params(
            'GAME_CLOUD_BOXART_HORIZONTAL_INCOMPATIBLE', True),
        imageParamsForMobileGameBoxart=_search_graphql_game_artwork_params(
            'GAME_ICON_BOXART_HORIZONTAL_CARD', True),
        imageParamsForStandardBoxartHighRes=graphql_params.POSTER_ARTWORK_PARAMS,
        imageParamsForCloudGameBoxartHighRes=_search_graphql_game_artwork_params(
            'GAME_CLOUD_BOXART_HORIZONTAL_INCOMPATIBLE', True, high_res=True),
        carouselPageSize=13,
        carouselAfterCursor=None,
        carouselVersion=None,
        pageSize=SEARCH_GRAPHQL_PAGE_SIZE,
        options=_search_graphql_options(),
        searchTerm=search_term,
        endCursor=end_cursor)
    return variables


def graphql_advisory_maturity(advisory):
    """The contentAdvisory of GraphQL in the shape the lists read (maturity / value / rating / value)"""
    advisory = advisory or {}
    return {'rating': {'value': advisory.get('certificationValue') or '',
                       'maturityDescription': advisory.get('maturityDescription') or '',
                       'maturityLevel': advisory.get('maturityLevel'),
                       'board': advisory.get('boardName') or ''}}


def _similar_node_to_item(node):
    """Turn a video of the suggestions of the website into an item of a list"""
    video_id = str(node.get('videoId') or '')
    if not video_id:
        return None
    video_type = 'show' if node.get('__typename') == 'Show' else 'movie'
    title = node.get('title') or video_id
    synopsis = (node.get('contextualSynopsis') or {}).get('text') or ''
    item = {
        'summary': _summary(video_id, title, video_type),
        'title': _value(title),
        'synopsis': _value(synopsis),
        'regularSynopsis': _value(synopsis),
        'availability': _value({'isPlayable': bool(node.get('isPlayable', True))}),
        'queue': _value({'inQueue': False}),
        'inRemindMeList': _value(False),
        'bookmarkPosition': _value((node.get('bookmark') or {}).get('position', 0) or 0),
        'creditsOffset': _value(0),
        'watchedToEndOffset': _value(0),
        'watched': _value(False),
        'runtime': _value(node.get('runtimeSec') or node.get('displayRuntimeSec') or 0),
        'releaseYear': _value(node.get('latestYear', 0) or 0),
        'maturity': _value(graphql_advisory_maturity(node.get('contentAdvisory'))),
        'trackIds': _value({}),
        'requestId': _value('')
    }
    boxart = node.get('boxart') or {}
    if boxart.get('url'):
        _set_browser_boxart(item, {
            'id': int(video_id),
            'title': title,
            'boxArt': {'url': boxart['url'],
                       'width': boxart.get('width'),
                       'height': boxart.get('height')}
        })
    return video_id, item


def _search_entity_graphql_variables(entity_id, display_string, query_string, end_cursor=None):
    variables = _search_graphql_variables(query_string, end_cursor)
    del variables['searchTerm']
    variables['entityId'] = entity_id
    variables['entityDisplayString'] = display_string
    variables['queryString'] = query_string
    return variables


def _merge_search_metadata_video(base_video, metadata_video):
    merged = dict(base_video)
    metadata_video = metadata_video or {}
    title = metadata_video.get('title') or merged.get('title', {}).get('value')
    if title:
        merged['title'] = _value(title)
        summary = merged.get('summary', {}).get('value', {})
        if isinstance(summary, dict):
            summary['name'] = title
            merged['summary'] = _value(summary)
    synopsis = metadata_video.get('synopsis') or metadata_video.get('regularSynopsis')
    if synopsis:
        merged['synopsis'] = _value(synopsis)
        merged['regularSynopsis'] = _value(synopsis)
    runtime = metadata_video.get('runtime')
    if runtime:
        merged['runtime'] = _value(runtime)
    release_year = _metadata_year(metadata_video)
    if release_year:
        merged['releaseYear'] = _value(release_year)
    seasons = metadata_video.get('seasons') or []
    if seasons:
        merged['seasonCount'] = _value(len(seasons))
        episode_count = sum(len(season.get('episodes') or []) for season in seasons)
        if episode_count:
            merged['episodeCount'] = _value(episode_count)
    poster_url = _metadata_image_url(metadata_video, ('boxart', 'boxArt'), portrait=True)
    if poster_url:
        boxarts = dict(merged.get('boxarts') or {})
        boxarts[ART_SIZE_POSTER] = {
            'jpg': {'value': {'url': poster_url}}
        }
        merged['boxarts'] = boxarts
    landscape_url = _metadata_image_url(
        metadata_video, ('artwork', 'storyart', 'storyArt', 'stills'), portrait=False)
    if landscape_url:
        interesting_moments = dict(merged.get('interestingMoment') or {})
        interesting_moments[ART_SIZE_FHD] = {
            'jpg': {'value': {'url': landscape_url}}
        }
        merged['interestingMoment'] = interesting_moments
    return merged


def _metadata_video_to_item(video_id, metadata_video):
    title = metadata_video.get('title') or str(video_id)
    video_type = str(metadata_video.get('type') or metadata_video.get('videoType') or '').lower()
    if video_type not in ('movie', 'show'):
        video_type = 'show' if metadata_video.get('seasons') else 'movie'
    base_video = {
        'summary': _summary(str(video_id), title, video_type),
        'title': _value(title),
        'availability': _value({'isPlayable': True}),
        'queue': _value({'inQueue': False}),
        'inRemindMeList': _value(False),
        'bookmarkPosition': _value(0),
        'creditsOffset': _value(0),
        'watchedToEndOffset': _value(0),
        'watched': _value(False),
        'runtime': _value(0),
        'releaseYear': _value(0),
        'maturity': _value({}),
        'trackIds': _value({}),
        'requestId': _value('')
    }
    return _merge_search_metadata_video(base_video, metadata_video)


def _metadata_image_url(metadata, keys, portrait):
    candidates = []

    def _collect(value):
        if isinstance(value, str):
            if value.startswith('http'):
                candidates.append((value, 0, 0))
            return
        if isinstance(value, list):
            for item in value:
                _collect(item)
            return
        if not isinstance(value, dict):
            return
        url = value.get('url')
        if isinstance(url, str) and url.startswith('http'):
            width = value.get('w') or value.get('width') or 0
            height = value.get('h') or value.get('height') or 0
            candidates.append((url, width, height))
        else:
            for nested_value in value.values():
                _collect(nested_value)

    for key in keys:
        _collect(metadata.get(key) if isinstance(metadata, dict) else None)
    if not candidates:
        return ''
    matching = [
        candidate for candidate in candidates
        if candidate[1] and candidate[2] and
        ((candidate[2] > candidate[1]) if portrait else (candidate[1] > candidate[2]))
    ]
    if matching:
        return max(matching, key=lambda candidate: candidate[1] * candidate[2])[0]
    unknown_size = [candidate for candidate in candidates if not candidate[1] or not candidate[2]]
    return unknown_size[0][0] if unknown_size else ''


def _search_graphql_node_to_item(node):
    entity = node.get('unifiedEntity') or {}
    entity_type = entity.get('__typename')
    if entity_type not in ('Movie', 'Show'):
        return None
    video_id = str(entity.get('videoId') or '')
    if not video_id:
        return None
    video_type = 'movie' if entity_type == 'Movie' else 'show'
    title = node.get('displayString') or str(video_id)
    # The cards of the rows carry these on the entity, the search ones may not: then the
    # title is assumed playable as before
    availability = {'isPlayable': entity.get('isPlayable') is not False}
    if entity.get('unplayableCauses'):
        availability['unplayableCause'] = entity['unplayableCauses']
    item = {
        'summary': _summary(video_id, title, video_type),
        'title': _value(title),
        'availability': _value(availability),
        'queue': _value({'inQueue': bool(entity.get('isInPlaylist'))}),
        'inRemindMeList': _value(bool(entity.get('isInRemindMeList'))),
        'bookmarkPosition': _value(0),
        'creditsOffset': _value(0),
        'watchedToEndOffset': _value(0),
        'watched': _value(False),
        # A title not yet released has them empty
        'runtime': _value(entity.get('runtimeSec') or 0),
        'releaseYear': _value(entity.get('releaseYear') or 0),
        'maturity': _value(entity.get('contentAdvisory') or {}),
        'trackIds': _value({}),
        'requestId': _value('')
    }
    poster_art = (node.get('contextualArtwork') or {}).get('artworkHighRes') or {}
    poster_url = poster_art.get('url')
    # Asked as the box art (BOXSHOT). The rows name its key 'boxshot|...', the search a bare id: only
    # a key naming another kind of image is refused
    poster_kind = str(poster_art.get('key') or '').split('|', 1)[0].lower()
    if poster_url and poster_kind not in NOT_POSTER_ARTWORK_KINDS:
        item.setdefault('boxarts', {})[ART_SIZE_POSTER] = {'jpg': {'value': {'url': poster_url}}}
    artwork = (node.get('contextualArtwork') or {}).get('artwork') or {}
    if artwork.get('url'):
        _set_browser_boxart(item, {
            'id': int(video_id),
            'title': title,
            'boxArt': {
                'url': artwork['url'],
                'width': artwork.get('width') or artwork.get('w'),
                'height': artwork.get('height') or artwork.get('h')
            }
        })
    return video_id, item


def _row_episode_node_to_item(node):
    """An episode in a row of titles (e.g. "WWE: Live & Upcoming"), None for the other kinds"""
    entity = node.get('unifiedEntity') or {}
    show_id = (entity.get('parentShow') or {}).get('videoId')
    if entity.get('__typename') != 'Episode' or not show_id:
        return None
    # The rest of the entity is the same of a movie
    item_data = _search_graphql_node_to_item({**node, 'unifiedEntity': {**entity, '__typename': 'Movie'}})
    if not item_data:
        return None
    video_id, item = item_data
    item['summary']['value']['type'] = 'episode'
    item['bookmarkPosition'] = _value((entity.get('bookmark') or {}).get('position') or 0)
    item['tvshow'] = {'id': str(show_id)}
    tagline = (entity.get('taglineMessage') or {}).get('tagline')
    if tagline and entity.get('eventWindow'):  # e.g. "Started at 7 PM ET" of a live event
        item['dpSupplementalMessage'] = _value(tagline)
        item['bookmarkPosition'] = _value(0)
    return video_id, item


def _season_id_of_episode(show, episode_id, node):
    """The id of the season of an episode, from the metadata of its show"""
    seasons = show.get('seasons') or []
    for season in seasons:
        if any(str(episode.get('id')) == episode_id for episode in season.get('episodes') or []):
            return season['id']
    if node.get('isPlayable') is False:
        # An episode not yet on air can be missing from the seasons: the current one is enough, it cannot be played
        return (common.get_path_safe(['parentShow', 'currentEpisode', 'parentSeason', 'videoId'], node) or
                (seasons[-1]['id'] if seasons else None))
    return None


NOT_POSTER_ARTWORK_KINDS = ('sdp', 'still', 'segment_still', 'merch_still', 'story_art', 'storyart', 'billboard', 'interesting_moment',
                            'eclipse_billboard', 'eclipse_billboard_redux', 'logo')


def _carousel_graphql_variables(row_id, end_cursor, page_size=None):
    # The website asks the next page of a row by the cache id (_id) of its section
    return graphql_params.page_query_variables(
        rowId=row_id,
        carouselAfterCursor=end_cursor,
        carouselPageSize=page_size or CAROUSEL_GRAPHQL_PAGE_SIZE,
        carouselVersion='1')


def _graphql_cache_node(graphql_data, typename, video_id):
    video_id = str(video_id)
    direct_key = f'{typename}:{{"videoId":{video_id}}}'
    node = graphql_data.get(direct_key)
    if isinstance(node, dict):
        return node
    key_prefix = f'{typename}:'
    for key, candidate in graphql_data.items():
        if not isinstance(candidate, dict):
            continue
        if key.startswith(key_prefix) and str(candidate.get('videoId')) == video_id:
            return candidate
    return None


def _log_carousel_sections(graphql_data):
    """Log the sections of the page and the kind of their entities"""
    for key, section in graphql_data.items():
        if not isinstance(section, dict) or section.get('__typename') != 'PinotCarouselSection':
            continue
        connection = _graphql_ref_node(graphql_data, section.get('entities'))
        types = []
        for edge in _iter_graphql_edges(connection if isinstance(connection, dict) else {}):
            edge_data = _graphql_ref_node(graphql_data, edge)
            node = _graphql_ref_node(graphql_data, (edge_data or {}).get('node'))
            if isinstance(node, dict):
                types.append(node.get('__typename'))
        entities = section.get('entities') if isinstance(section.get('entities'), dict) else {}
        page_info = entities.get('pageInfo') or {}
        LOG.debug('SECTION diagnostics: [{}] totalCount={} edges={} types={} hasNextPage={} endCursor={}',
                  section.get('displayString'), entities.get('totalCount'), len(types),
                  sorted(set(types)), page_info.get('hasNextPage'), page_info.get('endCursor'))


FETCH_MORE_SECTIONS_PAGE_SIZE = 8
FETCH_MORE_SECTIONS_MAX_PAGES = 12
# The rows of a category page are kept this long, opening a row asks no page again
CATEGORY_PAGE_CACHE_SECS = 600
# The home rows are kept less, Continue Watching changes as soon as something is played
HOME_PAGE_CACHE_SECS = 120


def _fetch_more_sections_variables(page_id, after_cursor):
    return graphql_params.page_query_variables(
        pageId=page_id,
        sectionsAfterCursor=after_cursor,
        sectionCount=FETCH_MORE_SECTIONS_PAGE_SIZE,
        carouselPageSize=13,
        enableTheming=False)


SECTION_ID_TOKEN_RE = re.compile(rb'eyJ[A-Za-z0-9+/_-]+=*')


def _home_section_key(section_id):
    """Return the stable part of a section id, the rest changes at every page load

    A section has two ids: 'id' is the base64 of {"pageId", "sectionId", "idx"}, the cache id
    '_id' wraps that same token in a binary envelope with the name of the type. Both give back
    the sectionId, so the rows of the page and the ones loaded later get the same key."""
    token = str(section_id or '')
    padded = token + '=' * (-len(token) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded) if ('-' in token or '_' in token) else base64.b64decode(padded)
    except (ValueError, TypeError):
        return token
    candidates = [raw]
    if not raw.startswith(b'{'):
        # The cache id: the base64 of the plain id sits inside the envelope
        candidates = []
        for match in SECTION_ID_TOKEN_RE.finditer(raw):
            inner = match.group(0)
            try:
                candidates.append(base64.b64decode(inner + b'=' * (-len(inner) % 4)))
            except (ValueError, TypeError):
                continue
    for candidate in candidates:
        try:
            decoded = json.loads(candidate.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(decoded, dict) and decoded.get('sectionId'):
            return str(decoded['sectionId'])
    return token


def _carousel_sections_of_connection(connection):
    """Yield (id, section, entities) of the rows with titles of a sections connection of a response"""
    for edge in _iter_graphql_edges(connection):
        section = (edge or {}).get('node') or {}
        if section.get('__typename') != 'PinotCarouselSection':
            continue
        if not str(section.get('displayString') or '').strip():
            continue
        entities = section.get('entities') or {}
        if not any(True for _entity_edge in _iter_graphql_edges(entities)):
            continue
        yield str(section.get('_id') or section.get('id') or ''), section, entities


# The names of the row of the new titles in New & Popular, other languages take its first row
NEW_TITLES_ROW_LABELS = ('new on netflix', 'new releases', 'new this week', 'just added')


def _first_entity_typename(graphql_data, connection):
    for edge in _iter_graphql_edges(connection):
        edge_data = _graphql_ref_node(graphql_data, edge) or edge
        node = _graphql_ref_node(graphql_data, (edge_data or {}).get('node')) or {}
        return node.get('__typename') if isinstance(node, dict) else None
    return None


def _row_video_list(videos, section):
    """A list of the titles of a row, with the track id of the row the website sends with its actions"""
    video_list = CustomVideoList({'videos': videos})
    track_id = (section.get('loggingData') or {}).get('trackId')
    if track_id:
        video_list.component_summary = {'trackIds': {'trackId': track_id}}
    return video_list


def _sort_videos(videos, sort_type):
    """Sort a list of titles the way the sort setting asks: az, za, yr (newest first), su (as given)"""
    if sort_type not in ('az', 'za', 'yr'):
        return videos

    def _title(item):
        return str(common.get_path_safe(['title', 'value'], item[1], False, '') or '').casefold()

    if sort_type == 'yr':
        ordered = sorted(videos.items(), key=lambda item: common.get_path_safe(
            ['releaseYear', 'value'], item[1], False, 0) or 0, reverse=True)
    else:
        ordered = sorted(videos.items(), key=_title, reverse=sort_type == 'za')
    return OrderedDict(ordered)


def _home_carousel_sections(graphql_data):
    """Return the home page rows in page order as (section_id, section, connection) tuples"""
    sections = []
    for key, section in graphql_data.items():
        if not isinstance(section, dict) or section.get('__typename') != 'PinotCarouselSection':
            continue
        if not str(section.get('displayString') or '').strip():
            continue
        connection = _graphql_ref_node(graphql_data, section.get('entities'))
        if not isinstance(connection, dict):
            continue
        if not any(True for _edge in _iter_graphql_edges(connection)):
            continue
        sections.append((str(section.get('_id') or section.get('id') or key), section, connection))
    return sections


def _home_sections_page_info(graphql_data):
    """Return (page id, cursor, has next page) of the home page sections connection"""
    for value in graphql_data.values():
        if not isinstance(value, dict):
            continue
        page_id = value.get('id')
        if not page_id or not str(page_id).startswith('PS_'):
            continue
        for key, field in value.items():
            if key != 'sections' and not key.startswith('sections('):
                continue
            connection = _graphql_ref_node(graphql_data, field)
            if not isinstance(connection, dict):
                continue
            page_info = _graphql_ref_node(graphql_data, connection.get('pageInfo')) or {}
            if page_info.get('endCursor'):
                return str(page_id), page_info['endCursor'], bool(page_info.get('hasNextPage'))
    return None, None, False


def _empty_loco_response():
    return {'locos': {'root': {'componentSummary': _value({'length': 0})}}, 'lists': {}}


def _ensure_loco_response(path_response, description):
    """Netflix no longer returns some lists, provide an empty structure to not break the caller"""
    if isinstance(path_response, dict) and 'locos' in path_response:
        return path_response
    LOG.warn('No rows returned for {}, using an empty list', description)
    return {'locos': {'root': {'componentSummary': _value({'length': 0})}}, 'lists': {}}


def _graphql_ref_node(graphql_data, node_or_ref):
    if not isinstance(node_or_ref, dict):
        return None
    ref = node_or_ref.get('__ref')
    if ref:
        return graphql_data.get(ref)
    return node_or_ref


def _iter_graphql_edges(value):
    if isinstance(value, dict) and '__ref' in value:
        return []
    edges = value.get('edges') if isinstance(value, dict) else value
    if isinstance(edges, dict):
        return edges.values()
    if isinstance(edges, list):
        return edges
    return []


def _first_artwork_url(value):
    if isinstance(value, dict):
        url = value.get('url')
        if isinstance(url, str) and url.startswith('http'):
            return url
        for nested in value.values():
            nested_url = _first_artwork_url(nested)
            if nested_url:
                return nested_url
    elif isinstance(value, list):
        for nested in value:
            nested_url = _first_artwork_url(nested)
            if nested_url:
                return nested_url
    return ''


def _supplemental_artwork_url(node):
    for key, value in node.items():
        if not any(name in key.lower() for name in ('artwork', 'boxart', 'storyart', 'still')):
            continue
        image_url = _first_artwork_url(value)
        if image_url:
            return image_url
    return ''


def _supplemental_node_to_item(node):
    video_id = str(node.get('videoId') or node.get('id') or '')
    # DetailModalTrailers is authoritative for collection playability. Do not
    # turn an explicitly unplayable (or incomplete) card into a playable Kodi
    # item merely because it has a video id.
    if not video_id or node.get('isPlayable') is not True:
        return None
    title = node.get('title') or node.get('displayName') or video_id
    item = {
        'summary': _summary(video_id, title, 'movie'),
        'title': _value(title),
        'availability': _value({'isPlayable': True}),
        'queue': _value({'inQueue': False}),
        'inRemindMeList': _value(False),
        'bookmarkPosition': _value(0),
        'creditsOffset': _value(0),
        'watchedToEndOffset': _value(0),
        'watched': _value(False),
        'runtime': _value(node.get('displayRuntimeSec') or node.get('runtimeSec') or node.get('runtime') or 0),
        'trackIds': _value({'trackId': video_id}),
        'requestId': _value('')
    }
    synopsis = node.get('synopsis') or node.get('contextualSynopsis') or ''
    if isinstance(synopsis, dict):
        synopsis = synopsis.get('text') or synopsis.get('value') or ''
    if synopsis:
        item['synopsis'] = _value(synopsis)
        item['regularSynopsis'] = _value(synopsis)
    image_url = _supplemental_artwork_url(node)
    if image_url:
        _set_browser_boxart(item, {'id': int(video_id), 'title': title, 'boxArt': {'url': image_url}})
    return video_id, item


def _supplemental_videos_from_graphql_cache(graphql_data, video_id):
    if not isinstance(graphql_data, dict):
        return OrderedDict()
    title_node = (_graphql_cache_node(graphql_data, 'Show', video_id) or
                  _graphql_cache_node(graphql_data, 'Movie', video_id))
    if not isinstance(title_node, dict):
        return OrderedDict()
    supplemental_list = title_node.get('supplementalVideosList') or {}
    supplemental_list = _graphql_ref_node(graphql_data, supplemental_list) or supplemental_list
    videos = OrderedDict()
    for edge in _iter_graphql_edges(supplemental_list):
        edge_node = edge.get('node') if isinstance(edge, dict) else edge
        supplemental_node = _graphql_ref_node(graphql_data, edge_node)
        if not isinstance(supplemental_node, dict):
            continue
        item = _supplemental_node_to_item(supplemental_node)
        if item:
            videos[item[0]] = item[1]
    return videos


def _title_page_graphql_data(content, react_context):
    graphql_data = common.get_path_safe(['models', 'graphql', 'data'], react_context, False, {})
    if isinstance(graphql_data, dict) and graphql_data:
        return graphql_data
    html = content.decode('utf-8', 'replace') if isinstance(content, bytes) else str(content)
    match = TITLE_PAGE_GRAPHQL_RE.search(html)
    if not match:
        LOG.debug('PAGE diagnostics: no graphql cache, len {} markers {}', len(html),
                  {k: html.count(k) for k in ('Pinot', 'PinotCarouselSection', 'models.graphql',
                                              'reactContext', 'falcorCache', 'JSON.parse')})
        return {}
    try:
        graphql_cache = json.loads(website.decode_javascript_string(match.group(1)))
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        LOG.warn('Unable to parse title page GraphQL cache ({})', type(exc).__name__)
        return {}
    graphql_data = graphql_cache.get('data') if isinstance(graphql_cache, dict) else None
    if isinstance(graphql_data, dict):
        types = {}
        for key in graphql_data:
            name = key.split(':')[0]
            types[name] = types.get(name, 0) + 1
        LOG.debug('PAGE diagnostics: graphql cache entries {} types {}', len(graphql_data),
                  sorted(types.items(), key=lambda item: -item[1])[:8])
    return graphql_data if isinstance(graphql_data, dict) else {}


def _normalize_browser_list_lengths(path_response):
    for list_data in path_response.get('lists', {}).values():
        if not isinstance(list_data, dict):
            continue
        length = list_data.get('componentSummary', {}).get('value', {}).get('length')
        if not isinstance(length, int):
            continue
        for key in list(list_data.keys()):
            if common.is_numeric(key) and int(key) >= length:
                del list_data[key]


def _browser_sorted_list_paths(base_path):
    """The paths the website asks for a sorted list of a genre

    The previous request asks a set of fields that the server now refuses with a 404,
    the website asks the item summary and a short list of reference fields instead.
    """
    range_path = list(base_path) + [RANGE_PLACEHOLDER]
    return [
        range_path + ['itemSummary'],
        range_path + ['reference', BROWSER_LOCO_REFERENCE_FIELDS],
        list(base_path) + ['requestId'],
        list(base_path[:-1]) + [['id', 'listId', 'requestId', 'trackIds']]
    ]


def _normalize_browser_sorted_fields(path_response, base_path):
    """Move the item summaries of a sorted list onto the videos, the way the rows do"""
    container = path_response
    for key in base_path:
        if not isinstance(container, dict):
            return
        container = container.get(str(key), {})
    if not isinstance(container, dict):
        return
    videos = path_response.setdefault('videos', {})
    for item in container.values():
        if not isinstance(item, dict):
            continue
        item_summary = item.get('itemSummary', {})
        item_summary = item_summary.get('value', {}) if isinstance(item_summary, dict) else {}
        if not item_summary:
            continue
        ref = item.get('reference', {})
        ref_value = ref.get('value') if isinstance(ref, dict) else ref
        if isinstance(ref_value, dict) and 'value' in ref_value:
            ref_value = ref_value['value']
        if not (isinstance(ref_value, list) and len(ref_value) >= 2 and ref_value[0] == 'videos'):
            continue
        video = videos.setdefault(str(ref_value[1]), {})
        if isinstance(video, dict):
            video.setdefault('itemSummary', _value(item_summary))
    _normalize_browser_video_fields(path_response)


def _browser_reference_paths(reference_path, include_metadata=False):
    fields = BROWSER_LOCO_METADATA_FIELDS if include_metadata else BROWSER_LOCO_REFERENCE_FIELDS
    paths = [reference_path + [fields]]
    if include_metadata:
        paths.append(reference_path + [BROWSER_LOCO_PERSON_FIELDS, {'from': 0, 'to': 10}, ['id', 'name']])
    return paths


def _boxart_dimensions(boxart):
    try:
        width = int(boxart.get('width') or boxart.get('w') or 0)
        height = int(boxart.get('height') or boxart.get('h') or 0)
    except (TypeError, ValueError):
        return 0, 0
    return width, height


def _set_browser_boxart(video, item_summary):
    boxart = item_summary.get('boxArt') or {}
    image_url = boxart.get('url')
    width, height = _boxart_dimensions(boxart)
    is_portrait = bool(width and height and height > width)
    item_summary_value = dict(item_summary)
    if image_url and not is_portrait:
        item_summary_value.pop('boxArt', None)
    video['itemSummary'] = _value(item_summary_value)
    if not image_url:
        return
    art_value = {'url': image_url}
    if is_portrait:
        video.setdefault('boxarts', {})
        video['boxarts'].setdefault(ART_SIZE_POSTER, {'jpg': {'value': art_value}})
    else:
        video.setdefault('interestingMoment', {})
        video['interestingMoment'].setdefault(ART_SIZE_FHD, {'jpg': {'value': art_value}})


def _browser_item_summary_score(item_summary):
    synopses = item_summary.get('synopses') or {}
    synopsis = (synopses.get('regularSynopsis') or synopses.get('shortSynopsis') or
                synopses.get('narrative'))
    return bool(synopsis), len(synopsis or ''), len(item_summary)


def _item_summary_availability(item_summary):
    """Read whether a title can be played out of the summary the website returns

    The summary of a list carries it under availability, the entities of the
    GraphQL queries carry it at the top level instead. Only when neither says
    anything is the title assumed playable, so that a title of a list that
    answers with fewer fields stays reachable."""
    availability = item_summary.get('availability')
    if isinstance(availability, dict) and 'isPlayable' in availability:
        return availability
    if 'isPlayable' in item_summary:
        return {'isPlayable': bool(item_summary['isPlayable']),
                'unplayableCause': item_summary.get('unplayableCauses')}
    if isinstance(availability, dict):
        return availability
    return {'isPlayable': True}


def _normalize_browser_video_fields(path_response):
    _normalize_browser_list_lengths(path_response)
    item_summaries = {}
    for list_data in path_response.get('lists', {}).values():
        if not isinstance(list_data, dict):
            continue
        for item in list_data.values():
            if not isinstance(item, dict):
                continue
            item_summary = item.get('itemSummary', {}).get('value', {})
            ref = item.get('reference', {})
            ref_value = ref.get('value') if isinstance(ref, dict) else ref
            if isinstance(ref_value, dict) and 'value' in ref_value:
                ref_value = ref_value['value']
            if isinstance(ref_value, list) and len(ref_value) >= 2 and ref_value[0] == 'videos':
                video_id = str(ref_value[1])
                current_summary = item_summaries.get(video_id, {})
                if _browser_item_summary_score(item_summary) > _browser_item_summary_score(current_summary):
                    item_summaries[video_id] = item_summary
    for video_id, video in path_response.get('videos', {}).items():
        if not isinstance(video, dict):
            continue
        item_summary = item_summaries.get(str(video_id), {})
        if not item_summary:
            item_summary = video.get('itemSummary', {}).get('value', {})
        if item_summary:
            video.setdefault('itemSummary', _value(item_summary))
            _set_browser_boxart(video, item_summary)
        current = video.get('current', {})
        if isinstance(current, dict):
            for key in BROWSER_LOCO_CONTINUE_FIELDS:
                if key in current and key not in video:
                    video[key] = current[key]
        summary = video.get('summary', {}).get('value', {})
        if not isinstance(summary, dict):
            summary = {}
        title_data = video.get('title')
        title_value = title_data.get('value') if isinstance(title_data, dict) else title_data
        if not title_value:
            nested_title = summary.get('title')
            if isinstance(nested_title, dict):
                title_value = nested_title.get('value')
            elif nested_title:
                title_value = nested_title
            else:
                title_value = (item_summary.get('title') or item_summary.get('name') or
                               item_summary.get('displayName') or summary.get('name') or str(video_id))
            video['title'] = _value(title_value)
        if title_value and isinstance(summary, dict):
            summary.setdefault('name', title_value)
        synopses = item_summary.get('synopses') or {}
        synopsis = synopses.get('regularSynopsis') or synopses.get('shortSynopsis') or synopses.get('narrative')
        if synopsis:
            video.setdefault('synopsis', _value(synopsis))
            video.setdefault('regularSynopsis', _value(synopsis))
        video.setdefault('availability', _value(_item_summary_availability(item_summary)))
        video.setdefault('queue', _value({'inQueue': False}))
        video.setdefault('inRemindMeList', _value(False))
        video.setdefault('bookmarkPosition', _value(0))
        video.setdefault('creditsOffset', _value(0))
        video.setdefault('watchedToEndOffset', _value(0))
        video.setdefault('watched', _value(False))
        video.setdefault('runtime', _value(summary.get('runtime', item_summary.get('runtime', item_summary.get('infoDensityRuntime', 0)))))
        video.setdefault('releaseYear', _value(item_summary.get('releaseYear', 0)))
        video.setdefault('seasonCount', _value(item_summary.get('seasonCount', 0)))
        video.setdefault('episodeCount', _value(item_summary.get('episodeCount', 0)))
        video.setdefault('maturity', _value(item_summary.get('maturity', {})))
        video.setdefault('trackIds', _value({}))
        video.setdefault('requestId', _value(item_summary.get('requestId', '')))


def _browser_mylist_is_full_page(mylist_data, page_from, page_to):
    """True when the last requested page came back full, so another page may follow"""
    for index in range(page_from, page_to + 1):
        entry = mylist_data.get(str(index))
        if isinstance(entry, dict) and entry.get('$type') == 'ref':
            continue
        return False
    return True


def _browser_list_video_ids(path_response, list_id):
    video_ids = []
    list_data = path_response.get('lists', {}).get(str(list_id), {})
    for key, item in list_data.items():
        if not common.is_numeric(key) or not isinstance(item, dict):
            continue
        ref = item.get('reference', {})
        ref_value = ref.get('value') if isinstance(ref, dict) else ref
        if isinstance(ref_value, dict) and 'value' in ref_value:
            ref_value = ref_value['value']
        video_id = None
        if isinstance(ref_value, list) and len(ref_value) >= 2 and ref_value[0] == 'videos':
            video_id = ref_value[1]
        if video_id is None:
            video_id = item.get('itemSummary', {}).get('value', {}).get('videoId')
        if video_id is not None and str(video_id) not in video_ids:
            video_ids.append(str(video_id))
    return video_ids

if TYPE_CHECKING:  # This variable/imports are used only by the editor, so not at runtime
    from resources.lib.services.nfsession.nfsession_ops import NFSessionOperations


class DirectoryPathRequests:
    """Builds and executes PATH requests for the directories"""

    def __init__(self, nfsession: 'NFSessionOperations'):
        self.nfsession = nfsession
        # The contexts whose sorted list the server refuses with the previous fields,
        # once one is refused the next lists of the same context go straight to the
        # fields the website asks instead of paying for a request that fails
        self.refused_sorted_fields = set()
        # True once the server refuses the reference fields of a LoLoMo list, the
        # lists all live in the same LoLoMo so the next ones go straight to the
        # browser-shaped request instead of paying for a request that fails and,
        # worse, makes the session look expired
        self.refused_video_list_fields = False
        self._browse_page_cache = None

    @cache_utils.cache_output(cache_utils.CACHE_MYLIST, fixed_identifier='my_list_items', ignore_self_class=True)
    # Same identifier the add and remove of my list keep updated, see _update_mylist_cache
    @cache_utils.cache_output(cache_utils.CACHE_MYLIST, fixed_identifier='my_list_items',
                              ignore_self_class=True)
    def req_mylist_items(self):
        """Return the 'my list' video list as videoid items"""
        LOG.debug('Requesting "my list" video list as videoid items')
        try:
            video_list = self._browser_mylist_video_list()
            if video_list:
                return [common.VideoId.from_videolist_item(video)
                        for video in video_list.videos.values()]
        except InvalidVideoListTypeError:
            return []
        except req_exceptions.HTTPError as exc:
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('My List marker lookup disabled because pathEvaluator returned 404')
        return []

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, fixed_identifier='loco_list', ignore_self_class=True)
    def req_loco_list_root(self):
        """Retrieve root LoCo list"""
        # It is used to following cases:
        # - To get items for the main menu
        #      (when 'loco_known'==True and loco_contexts is set, see MAIN_MENU_ITEMS in globals.py)
        # - To get list items for menus that have multiple contexts set to 'loco_contexts' like 'recommendations' menu
        LOG.debug('Requesting LoCo root lists')
        unavailable_since = getattr(self, '_loco_root_unavailable_since', 0)
        if unavailable_since:
            elapsed = time.monotonic() - unavailable_since
            if elapsed < LOCO_ROOT_RETRY_INTERVAL_SECS:
                LOG.debug('LOCO ROOT: unavailable {}s ago, using the built-in menu labels', int(elapsed))
                return LoCo(_empty_loco_response())
        # The root is addressed by its id now: the summary of the bare 'loco' still
        # answers and carries it, and the rows are then asked of 'locos' like every
        # other row of the site
        try:
            path_response = self._req_loco_root_by_id()
            if path_response:
                self._loco_root_unavailable_since = 0
                return LoCo(path_response)
        except (req_exceptions.RequestException, KeyError, TypeError, ValueError) as exc:
            LOG.info('LOCO ROOT: the root id lookup failed ({}), trying the browse page',
                     type(exc).__name__)
        # The website asks for the rows of a known root id, the bare 'loco' root is the previous one
        try:
            path_response = self._req_current_loco_root_data()
            if path_response.get('lists'):
                LOG.info('LOCO ROOT: the current root serves {} lists', len(path_response['lists']))
                self._loco_root_unavailable_since = 0
                return LoCo(path_response)
            LOG.info('LOCO ROOT: the current root serves no lists, trying the previous root')
        except (InvalidVideoListTypeError, req_exceptions.RequestException) as exc:
            LOG.info('LOCO ROOT: current root lookup failed ({}), trying the previous root',
                     type(exc).__name__)
        paths = ([['loco', 'componentSummary'],
                  ['loco', {'from': 0, 'to': 50}, 'componentSummary'],
                  # Titles of first 4 videos in each video list (needed only to show titles in the plot description)
                  ['loco', {'from': 0, 'to': 50}, {'from': 0, 'to': 3}, 'reference', ['title', 'summary']]] +
                 # Art for the first video of each context list (needed only to add art to the menu item)
                 build_paths(['loco', {'from': 0, 'to': 50}, 0, 'reference'], ART_PARTIAL_PATHS))
        call_args = {'paths': paths}
        try:
            path_response = self.nfsession.path_request(**call_args)
        except req_exceptions.HTTPError as exc:
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('The LoCo root is not available, the main menu will use the built-in labels')
            self._loco_root_unavailable_since = time.monotonic()
            return LoCo(_empty_loco_response())
        path_response.setdefault('lists', {})
        self._loco_root_unavailable_since = 0
        return LoCo(_ensure_loco_response(path_response, 'the LoCo root menu'))

    def _req_loco_root_by_id(self):
        """Ask the summary of the root for its id, then ask that root for its rows"""
        LOG.info('LOCO ROOT: asking the bare root for its id')
        try:
            summary_response = self.nfsession.path_request([['loco', 'componentSummary']])
        except req_exceptions.HTTPError as exc:
            LOG.info('LOCO ROOT: the summary of the bare root returned status code {}',
                     getattr(exc.response, 'status_code', None))
            return None
        root_id = common.get_path_safe(['loco', 'componentSummary', 'value', 'id'],
                                       summary_response, False, None)
        if not root_id:
            LOG.info('LOCO ROOT: the summary of the root carries no id')
            return None
        paths = [
            ['locos', root_id, LOCO_ROW_RANGE, 'componentSummary'],
            # The titles of the first videos of a row are the plot of its menu item
            ['locos', root_id, LOCO_ROW_RANGE, {'from': 0, 'to': 3}, 'reference',
             ['title', 'summary']]
        ]
        path_response = self.nfsession.path_request(paths)
        if not path_response.get('lists'):
            LOG.info('LOCO ROOT: the root {} serves no lists', root_id)
            return None
        LOG.info('LOCO ROOT: the root {} serves {} lists', root_id, len(path_response['lists']))
        return path_response

    @cache_utils.cache_output(cache_utils.CACHE_GENRES, identify_from_kwarg_name='genre_id', ignore_self_class=True)
    def req_loco_list_genre(self, genre_id):
        """Retrieve LoCo for the given genre"""
        LOG.debug('Requesting LoCo for genre {}', genre_id)
        return self._req_browser_genre_loco(genre_id)

    def get_loco_list_id_by_context(self, context):
        """Return the dynamic video list ID for a LoCo context"""
        try:
            return next(iter(self.req_loco_list_root().lists_by_context([context], True)))[0]
        except StopIteration as exc:
            raise InvalidVideoListTypeError(f'No lists with context {context} available') from exc

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, fixed_identifier='profiles_raw_data',
                              ttl=300, ignore_self_class=True)
    def req_profiles_info(self, update_database=True):
        """Retrieve raw data of the profiles (and save it to the database)"""
        # The website reads the profiles with its summary query, the previous request is the fallback
        try:
            return self._req_profiles_info_graphql(update_database)
        except (APIError, InvalidProfilesError, KeyError, TypeError, ValueError,
                req_exceptions.RequestException) as exc:
            LOG.warn('PROFILES: the GraphQL summary failed ({}), asking the previous way', type(exc).__name__)
        paths = ([['profilesList', 'summary'],
                  ['profilesList', 'current', 'summary'],
                  ['profilesList', {'to': 5}, 'summary'],
                  ['profilesList', {'to': 5}, 'avatar', 'images', 'byWidth', 320]])
        try:
            path_response = self.nfsession.path_request(paths)
        except req_exceptions.HTTPError as exc:
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('Falling back to the GraphQL profiles summary after pathEvaluator {}',
                     getattr(exc.response, 'status_code', None))
            return self._req_profiles_info_graphql(update_database)
        if update_database:
            from resources.lib.utils.website import parse_profiles
            parse_profiles(path_response)
        return path_response

    def _req_profiles_info_graphql(self, update_database=True):
        """Read the profiles with the summary query the website uses"""
        data = self._post_graphql('useProfilesSummaryQuery',
                                  {'profileIconSize': 'SQUARE_320'},
                                  GRAPHQL_OP_PROFILES_SUMMARY)
        response = {'data': data}
        if update_database:
            from resources.lib.utils.website import parse_profiles_summary
            parse_profiles_summary(response)
        return response

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_append_from_kwarg_name='perpetual_range_start',
                              ignore_self_class=True)
    def req_seasons(self, videoid, perpetual_range_start):
        """Retrieve the seasons of a tv show"""
        if videoid.mediatype != common.VideoId.SHOW:
            raise InvalidVideoId(f'Cannot request season list for {videoid}')
        LOG.debug('Requesting the seasons list for show {}', videoid)
        call_args = {
            'paths': (build_paths(['videos', videoid.tvshowid], SEASONS_PARTIAL_PATHS) +
                      build_paths(['videos', videoid.tvshowid], ART_PARTIAL_PATHS) +
                      [['videos', videoid.tvshowid, 'componentSummary']]),
            'length_params': ['stdlist_wid', ['videos', videoid.tvshowid, 'seasonList']],
            'perpetual_range_start': perpetual_range_start
        }
        # The website asks the season selector, the path request is the previous way
        try:
            return self._req_seasons_graphql(videoid)
        except (KeyError, TypeError, ValueError, IndexError, APIError,
                req_exceptions.RequestException) as exc:
            LOG.warn('Season selector failed for show {} ({}), trying the previous request',
                     videoid.tvshowid, type(exc).__name__)
        path_response = self.nfsession.perpetual_path_request(**call_args)
        return SeasonList(videoid, path_response)

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_from_kwarg_name='videoid',
                              identify_append_from_kwarg_name='perpetual_range_start', ignore_self_class=True)
    def req_episodes(self, videoid, perpetual_range_start=None):
        """Retrieve the episodes of a season"""
        if videoid.mediatype != common.VideoId.SEASON:
            raise InvalidVideoId(f'Cannot request episode list for {videoid}')
        LOG.debug('Requesting episode list for {}', videoid)
        paths = ([['seasons', videoid.seasonid, 'summary']] +
                 [['seasons', videoid.seasonid, 'componentSummary']] +
                 build_paths(['seasons', videoid.seasonid, 'episodes', RANGE_PLACEHOLDER], EPISODES_PARTIAL_PATHS) +
                 build_paths(['videos', videoid.tvshowid], ART_PARTIAL_PATHS + [[['title', 'delivery']]]))
        call_args = {
            'paths': paths,
            'length_params': ['stdlist_wid', ['seasons', videoid.seasonid, 'episodes']],
            'perpetual_range_start': perpetual_range_start
        }
        # The website asks the episode selector, the path request is the previous way
        try:
            return self._req_episodes_graphql(videoid)
        except (KeyError, TypeError, ValueError, IndexError, APIError,
                req_exceptions.RequestException) as exc:
            LOG.warn('Episode selector failed for season {} ({}), trying the previous request',
                     videoid.seasonid, type(exc).__name__)
        path_response = self.nfsession.perpetual_path_request(**call_args)
        return EpisodeList(videoid, path_response)

    def _post_graphql(self, operation_name, variables, operation_id):
        candidates = graphql_params.operation_ids_to_try(operation_name, operation_id)
        for index, candidate in enumerate(candidates):
            payload = {
                'operationName': operation_name,
                'variables': variables,
                'extensions': {'persistedQuery': {'id': candidate, 'version': 102}}
            }
            response = self.nfsession.session.post(
                GRAPHQL_URL,
                json=payload,
                headers=_graphql_headers(),
                timeout=8)
            response.raise_for_status()
            decoded = response.json() if response.content else {}
            if index + 1 < len(candidates) and graphql_params.is_query_refused(decoded):
                # The query of the id read from the website asks other variables: the built-in id
                graphql_params.mark_refused(operation_name, candidate)
                continue
            break
        data = decoded.get('data')
        if not isinstance(data, dict):
            # A refused query (unknown id, missing variable) answers errors and no data,
            # the callers fall back to the previous request on APIError
            errors = decoded.get('errors') or [{}]
            raise APIError(f"{operation_name}: {errors[0].get('message') or 'no data'}")
        return data

    def _req_seasons_graphql(self, videoid):
        data = self._post_graphql(
            'PreviewModalEpisodeSelector',
            {'showId': int(videoid.tvshowid), 'seasonCount': 50},
            GRAPHQL_OP_SEASONS)
        show_data = data['videos'][0]
        edges = show_data['seasons']['edges']
        seasons = OrderedDict(
            _season_node_to_item(edge.get('node') or edge, index)
            for index, edge in enumerate(edges))
        show_title = self._metadata_show_title(videoid) or show_data.get('title') or str(videoid.tvshowid)
        tvshow = {
            'title': _value(show_title),
            'delivery': _value({}),
            'seasonList': {'summary': _value({'length': len(seasons)})}
        }
        return SimpleNamespace(
            perpetual_range_selector=None,
            data={'videos': {videoid.tvshowid: tvshow}, 'seasons': seasons},
            videoid=videoid,
            artitem=tvshow,
            tvshow=tvshow,
            seasons=seasons)

    def _metadata_show_title(self, videoid):
        title = self.graphql_video_metadata(videoid.tvshowid).get('title')
        if title:
            return title
        try:
            metadata_data = self.nfsession.get_safe(
                endpoint='metadata',
                params={'movieid': videoid.tvshowid, '_': int(time.time() * 1000)})
            return metadata_data['video'].get('title') or ''
        except (MetadataNotAvailable, KeyError, TypeError, req_exceptions.RequestException):
            return ''

    def _metadata_episodes_by_id(self, videoid):
        """The metadata of the episodes of a season: the show of the player metadata of the website
        (GraphQL, kept in the metadata cache), /metadata only when it is not available"""
        try:
            show_metadata = self.nfsession._metadata(  # pylint: disable=protected-access
                video_id=common.VideoId(tvshowid=videoid.tvshowid))
        except (MetadataNotAvailable, APIError, KeyError, TypeError, ValueError,
                req_exceptions.RequestException):
            return {}
        episodes = {}
        for season in show_metadata.get('seasons', []):
            if str(season.get('id')) != videoid.seasonid:
                continue
            for episode in season.get('episodes', []):
                episodes[str(episode.get('id'))] = episode
            break
        return episodes


    def _req_episodes_graphql(self, videoid):
        # The website asks 50 episodes at time; a longer season (daily shows, anime) goes on with the
        # cursor of the page, before it was cut at 50 (found by aimranov27 in the lekma fork)
        variables = {
            'seasonId': int(videoid.seasonid),
            'count': 50,
            'opaqueImageFormat': 'JPG',
            'provideCanonicalEntityView': True,
            'artworkContext': {},
            'includeEntitlementLock': False
        }
        data = self._post_graphql('PreviewModalEpisodeSelectorSeasonEpisodes', variables, GRAPHQL_OP_EPISODES)
        season_data = data['videos'][0]
        season_number = season_data.get('number')
        edges = list(season_data['episodes']['edges'])
        page_info = season_data['episodes'].get('pageInfo') or {}
        for _page in range(40):
            if not page_info.get('hasNextPage') or not page_info.get('endCursor'):
                break
            data = self._post_graphql('PreviewModalEpisodeSelectorSeasonEpisodes',
                                      dict(variables, cursor=page_info['endCursor']), GRAPHQL_OP_EPISODES)
            connection = data['videos'][0]['episodes']
            if not connection.get('edges'):
                break
            edges.extend(connection['edges'])
            page_info = connection.get('pageInfo') or {}
        if len(edges) > 50:
            LOG.info('EPISODES: {} episodes in the season {}', len(edges), videoid.seasonid)
        metadata_by_id = self._metadata_episodes_by_id(videoid)
        episodes = OrderedDict(
            _episode_node_to_item(edge.get('node') or edge, season_number,
                                  metadata_by_id.get(str((edge.get('node') or edge).get('videoId'))))
            for edge in edges)
        show_title = self._metadata_show_title(videoid) or str(videoid.tvshowid)
        tvshow = {
            'title': _value(show_title),
            'delivery': _value({})
        }
        season = {
            'summary': _summary(videoid.seasonid, season_data.get('title') or '', 'season', season_number, len(episodes)),
            'title': _value(season_data.get('title') or '')
        }
        path_response = {'videos': {videoid.tvshowid: tvshow}, 'seasons': {videoid.seasonid: season},
                         'episodes': episodes}
        for episode_id, episode in episodes.items():
            normalize_metadata_references(path_response, episode_id, metadata_by_id.get(str(episode_id)), episode)
        return SimpleNamespace(
            perpetual_range_selector=None,
            data=path_response,
            videoid=videoid,
            tvshow=tvshow,
            season=season,
            episodes=episodes)

    def _browse_html_and_auth_url(self):
        cached = self._browse_page_cache
        if cached and time.monotonic() - cached[0] < BROWSE_PAGE_CACHE_SECS:
            self.nfsession.auth_url = cached[2]
            return cached[1], cached[2]
        browse_html = self.nfsession.get_safe('browse')
        api_data = self.nfsession.website_extract_session_data(browse_html)
        self.nfsession.auth_url = api_data['auth_url']
        browse_text = browse_html.decode('utf-8', 'replace') if isinstance(browse_html, bytes) else browse_html
        self._browse_page_cache = (time.monotonic(), browse_text, api_data['auth_url'])
        return browse_text, api_data['auth_url']

    def _get_current_loco_root_id(self):
        browse_html, auth_url = self._browse_html_and_auth_url()
        match = LOCO_ROOT_ID_RE.search(browse_html)
        if match:
            return match.group(0), auth_url
        LOG.info('LOCO ROOT: no root id in the browse page ({} bytes), probing the candidates',
                 len(browse_html))
        root_id = self._probe_current_loco_root_id(self._loco_root_candidates(browse_html), auth_url)
        if not root_id:
            raise InvalidVideoListTypeError('No current LoCo root id found in browse page')
        return root_id, auth_url

    def _loco_root_candidates(self, browse_html):
        seen = set()
        for match in LOCO_ROOT_CANDIDATE_RE.finditer(browse_html):
            candidate = match.group(0)
            if candidate in seen:
                continue
            seen.add(candidate)
            if not LOCO_ROOT_PLAUSIBLE_RE.match(candidate):
                # Names like NES_CHANGE_PLAN_LINK are not roots, probing them only
                # spends a request and makes the session look expired
                continue
            yield candidate

    def _probe_current_loco_root_id(self, candidates, auth_url):
        for candidate in candidates:
            try:
                path_response = self._post_current_loco_paths(
                    [['locos', candidate, 'componentSummary']], auth_url)
            except req_exceptions.RequestException:
                continue
            root_data = path_response.get('locos', {}).get(candidate)
            if isinstance(root_data, dict) and root_data.get('componentSummary', {}).get('value'):
                LOG.warn('Using probed current LoCo root candidate from browse page')
                return candidate
        return None

    def _current_loco_paths(self, root_id):
        return ([
            ['locos', root_id, 'componentSummary'],
            ['locos', root_id, LOCO_ROW_RANGE, 'componentSummary'],
            ['locos', root_id, LOCO_ROW_RANGE, 'page', 0, LOCO_PAGE_RANGE, 'itemSummary'],
            ['locos', root_id, LOCO_ROW_RANGE, 'page', 0, LOCO_PAGE_RANGE, 'reference', LOCO_REFERENCE_FIELDS]
        ] + build_paths(
            ['locos', root_id, LOCO_ROW_RANGE, 'page', 0, LOCO_PAGE_RANGE, 'reference'],
            ART_PARTIAL_PATHS))

    def _post_current_loco_paths(self, paths, auth_url):
        self.nfsession.auth_url = auth_url
        return self._post_browser_path_evaluator(paths, 'https://www.netflix.com/browse')

    def _post_browser_path_evaluator_with_fallback(self, paths, fallback_paths, referer, description):
        try:
            return self._post_browser_path_evaluator(paths, referer)
        except req_exceptions.HTTPError as exc:
            status_code = getattr(exc.response, 'status_code', None)
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('{} metadata fields request returned {}; retrying light fields',
                     description, status_code)
            return self._post_browser_path_evaluator(fallback_paths, referer)

    def _post_browser_path_evaluator(self, paths, referer):
        api_url = G.LOCAL_DB.get_value(
            'api_endpoint_url',
            'https://www.netflix.com/nq/website/memberapi/release',
            table=TABLE_SESSION)
        form_data = [('path', json.dumps(path, separators=(',', ':'))) for path in paths]
        form_data.append(('authURL', self.nfsession.auth_url))
        response = self.nfsession.session.post(
            f'{api_url}/pathEvaluator',
            params={
                'webp': 'false',
                'drmSystem': 'widevine',
                'isVolatileBillboardsEnabled': 'true',
                'isTop10Supported': 'true',
                'hasVideoMerchInBob': 'false',
                'hasVideoMerchInJaw': 'false',
                'falcor_server': '0.1.0',
                'withSize': 'true',
                'materialize': 'true',
                'original_path': '/shakti/mre/pathEvaluator'
            },
            data=urlencode(form_data),
            headers={
                'Accept': '*/*',
                'Content-Type': 'application/x-www-form-urlencoded',
                'Origin': 'https://www.netflix.com',
                'Referer': referer,
                'sec-fetch-dest': 'empty',
                'sec-fetch-mode': 'cors',
                'sec-fetch-site': 'same-origin',
                'x-netflix.nq.stack': 'prod',
                'x-netflix.request.client.context': 'www.netflix.com',
                'x-netflix.request.client.user.guid': G.LOCAL_DB.get_active_profile_guid()
            },
            timeout=8)
        response.raise_for_status()
        path_response = response.json()['jsonGraph']
        _normalize_browser_video_fields(path_response)
        return path_response

    def _browser_loco_paths(self, root_path, include_genre_paths=False, include_full_rows=False,
                            include_metadata=False):
        paths = [
            root_path + [['componentSummary', 'debugRequest']],
            root_path + [BROWSER_LOCO_ROW_KEYS, 'componentSummary'],
            root_path + ['meta', ['responseExpiration', 'statusCode']],
            root_path + [0, 0, 'itemSummary'],
            root_path + [0, 0, 'reference', BROWSER_LOCO_SUMMARY_FIELDS],
            root_path + [0, 0, 'reference', 'current', BROWSER_LOCO_CURRENT_FIELDS],
            root_path + [0, 'page', 0, LOCO_PAGE_RANGE, 'itemSummary'],
            root_path + [BROWSER_LOCO_OTHER_ROW_KEYS, 'page', 0, LOCO_PAGE_RANGE, 'itemSummary'],
            root_path + ['continueWatching', 'page', 0, LOCO_PAGE_RANGE, 'reference', 'current',
                         BROWSER_LOCO_CONTINUE_FIELDS]
        ]
        paths.extend(_browser_reference_paths(
            root_path + [BROWSER_LOCO_ROW_KEYS, 'page', 0, LOCO_PAGE_RANGE, 'reference']))
        if include_full_rows:
            paths.append(root_path + [BROWSER_LOCO_ROW_KEYS, BROWSER_LOCO_DIRECT_RANGE, 'itemSummary'])
            paths.extend(_browser_reference_paths(
                root_path + [BROWSER_LOCO_ROW_KEYS, BROWSER_LOCO_DIRECT_RANGE, 'reference'],
                include_metadata=include_metadata))
        if include_genre_paths:
            paths.insert(0, root_path[:-1] + [['name', 'trackIds']])
        return paths

    def _browser_video_list_paths(self, list_id, include_metadata=False):
        paths = [
            ['lists', list_id, ['componentSummary', 'debugRequest']],
            ['lists', list_id, 'page', 0, LOCO_PAGE_RANGE, 'itemSummary']
        ]
        paths.extend(_browser_reference_paths(['lists', list_id, 'page', 0, LOCO_PAGE_RANGE, 'reference'],
                                              include_metadata=include_metadata))
        return paths

    def _browser_video_list_full_paths(self, list_id, include_metadata=False):
        paths = [
            ['lists', list_id, ['componentSummary', 'debugRequest']],
            ['lists', list_id, BROWSER_LOCO_DIRECT_RANGE, 'itemSummary']
        ]
        paths.extend(_browser_reference_paths(['lists', list_id, BROWSER_LOCO_DIRECT_RANGE, 'reference'],
                                              include_metadata=include_metadata))
        return paths

    def _req_browser_lolomo_category(self, category_name):
        self._browse_html_and_auth_url()
        path_response = self._post_browser_path_evaluator(
            self._browser_loco_paths(['lolomoByCategory', category_name]),
            'https://www.netflix.com/latest')
        return LoLoMoCategory(_ensure_loco_response(path_response, f'category {category_name}'))

    def _req_browser_genre_loco(self, genre_id):
        self._browse_html_and_auth_url()
        referer = f'https://www.netflix.com/browse/genre/{genre_id}'
        path_response = self._post_browser_path_evaluator(
            self._browser_loco_paths(['genres', int(genre_id), 'rw'], include_genre_paths=True),
            referer)
        self._append_browser_genre_other_rows(path_response, genre_id, referer)
        return LoCo(_ensure_loco_response(path_response, f'genre {genre_id}'))

    def _append_browser_genre_other_rows(self, path_response, genre_id, referer):
        """Ask the rows of a genre page after the fourth, the website asks them apart"""
        # The reference is a list, ['locos', '<id>'], and get_path_safe cannot
        # index a list: it turns every step of the path into a string
        rw_reference = common.get_path_safe(['genres', str(genre_id), 'rw', 'value'],
                                            path_response, False, None)
        if not isinstance(rw_reference, list) or len(rw_reference) < 2:
            LOG.warn('The genre {} does not carry the reference of its rows', genre_id)
            return
        root_id = rw_reference[1]
        length = common.get_path_safe(
            ['locos', root_id, 'componentSummary', 'value', 'length'], path_response, False, 0) or 0
        first_other_row = len(BROWSER_LOCO_ROW_KEYS) - 1
        if length <= first_other_row:
            return
        row_range = {'from': first_other_row, 'to': min(length - 1, LOCO_ROW_RANGE['to'])}
        root_path = ['locos', root_id]
        paths = [
            root_path + [row_range, 'componentSummary'],
            root_path + [row_range, 'page', 0, LOCO_PAGE_RANGE, 'itemSummary'],
            *_browser_reference_paths(root_path + [row_range, 'page', 0, LOCO_PAGE_RANGE,
                                                   'reference'])
        ]
        try:
            other_rows = self._post_browser_path_evaluator(paths, referer)
        except req_exceptions.RequestException as exc:
            LOG.warn('The other rows of the genre {} are not available ({})',
                     genre_id, type(exc).__name__)
            return
        common.merge_dicts(other_rows, path_response)
        LOG.info('GENRE ROWS: the genre {} exposes {} rows', genre_id, length)

    def _browser_video_list_by_id(self, list_id):
        self._browse_html_and_auth_url()
        referer = 'https://www.netflix.com/browse'
        path_response = self._post_browser_path_evaluator_with_fallback(
            self._browser_video_list_paths(str(list_id), include_metadata=True),
            self._browser_video_list_paths(str(list_id)),
            referer,
            f'Browser list {list_id}')
        self._append_browser_list_other_items(path_response, str(list_id), referer)
        return VideoList(path_response, str(list_id))

    def _append_browser_list_other_items(self, path_response, list_id, referer):
        """Ask the items of a list after the first page, the website asks only the first"""
        length = common.get_path_safe(
            ['lists', list_id, 'componentSummary', 'value', 'length'], path_response, False, 0) or 0
        first_other_item = LOCO_PAGE_RANGE['to'] + 1
        if length <= first_other_item:
            return
        item_range = {'from': first_other_item,
                      'to': min(length - 1, PATH_REQUEST_SIZE_MAX)}
        base_path = ['lists', list_id, 'page', 0, item_range]
        paths = [base_path + ['itemSummary'],
                 *_browser_reference_paths(base_path + ['reference'])]
        try:
            other_items = self._post_browser_path_evaluator(paths, referer)
        except req_exceptions.RequestException as exc:
            LOG.warn('The other items of the list {} are not available ({})',
                     list_id, type(exc).__name__)
            return
        common.merge_dicts(other_items, path_response)
        LOG.info('LIST ITEMS: the list {} holds {} items, asked up to {}',
                 list_id, length, item_range['to'])

    def _browser_mylist_loco_response(self, root_id, auth_url, row_range):
        return self._post_current_loco_paths([
            ['locos', root_id, 'componentSummary'],
            ['locos', root_id, row_range, 'componentSummary']
        ], auth_url)

    def _loco_row_key_for_list(self, root_response, root_id, list_id):
        root_data = root_response.get('locos', {}).get(root_id, {})
        for row_key, row_data in root_data.items():
            if row_key == 'componentSummary' or not isinstance(row_data, dict):
                continue
            row_ref = row_data.get('value')
            if isinstance(row_ref, list) and len(row_ref) > 1 and str(row_ref[1]) == str(list_id):
                return int(row_key) if str(row_key).isdigit() else row_key
        return None

    def _browser_mylist_list_info(self, root_id, auth_url):
        for row_range in (BROWSER_LOCO_HOME_VISIBLE_RANGE, BROWSER_LOCO_HOME_ROW_RANGE, LOCO_ROW_RANGE):
            try:
                root_response = self._browser_mylist_loco_response(root_id, auth_url, row_range)
            except req_exceptions.HTTPError as exc:
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                LOG.warn('My List queue lookup range {} returned {}; trying another range',
                         row_range, getattr(exc.response, 'status_code', None))
                continue
            list_id, _video_list = LoCo(root_response).find_by_context('queue')
            if list_id:
                return str(list_id), self._loco_row_key_for_list(root_response, root_id, list_id)
        raise InvalidVideoListTypeError('No current LoCo My List queue available')

    def _browser_mylist_loco_row_paths(self, root_id, row_key, use_direct_range, include_metadata=False):
        item_range = BROWSER_LOCO_DIRECT_RANGE if use_direct_range else LOCO_PAGE_RANGE
        row_path = ['locos', root_id, row_key]
        if use_direct_range:
            return [
                row_path + ['componentSummary'],
                row_path + [item_range, 'itemSummary'],
                *_browser_reference_paths(row_path + [item_range, 'reference'],
                                          include_metadata=include_metadata)
            ]
        return [
            row_path + ['componentSummary'],
            row_path + ['page', 0, item_range, 'itemSummary'],
            *_browser_reference_paths(row_path + ['page', 0, item_range, 'reference'],
                                      include_metadata=include_metadata)
        ]

    def _browser_mylist_loco_video_list(self, root_id, row_key, list_id, auth_url):
        for use_direct_range in (True, False):
            metadata_paths = self._browser_mylist_loco_row_paths(root_id, row_key, use_direct_range,
                                                                 include_metadata=True)
            light_paths = self._browser_mylist_loco_row_paths(root_id, row_key, use_direct_range)
            try:
                try:
                    path_response = self._post_current_loco_paths(metadata_paths, auth_url)
                except req_exceptions.HTTPError as exc:
                    status_code = getattr(exc.response, 'status_code', None)
                    if not graphql_params.is_old_api_unavailable(exc):
                        raise
                    LOG.warn('My List LoCo metadata fields request returned {}; retrying light fields',
                             status_code)
                    path_response = self._post_current_loco_paths(light_paths, auth_url)
                if str(list_id) in path_response.get('lists', {}):
                    return VideoList(path_response, str(list_id))
            except req_exceptions.HTTPError as exc:
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                LOG.warn('My List LoCo row content request returned {}; trying fallback path',
                         getattr(exc.response, 'status_code', None))
        raise InvalidVideoListTypeError('No current LoCo My List content available')

    def _browser_mylist_direct_video_list(self, list_id, auth_url):
        for paths, fallback_paths in (
                (self._browser_video_list_full_paths(str(list_id), include_metadata=True),
                 self._browser_video_list_full_paths(str(list_id))),
                (self._browser_video_list_paths(str(list_id), include_metadata=True),
                 self._browser_video_list_paths(str(list_id)))):
            try:
                try:
                    path_response = self._post_current_loco_paths(paths, auth_url)
                except req_exceptions.HTTPError as exc:
                    status_code = getattr(exc.response, 'status_code', None)
                    if not graphql_params.is_old_api_unavailable(exc):
                        raise
                    LOG.warn('My List direct metadata fields request returned {}; retrying light fields',
                             status_code)
                    path_response = self._post_current_loco_paths(fallback_paths, auth_url)
                return VideoList(path_response, str(list_id))
            except req_exceptions.HTTPError as exc:
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                LOG.warn('My List direct list content request returned {}; trying fallback path',
                         getattr(exc.response, 'status_code', None))
        raise InvalidVideoListTypeError('No current direct My List content available')

    def _browser_mylist_page(self, page_range, with_summary=False):
        paths = [['mylist', page_range, BROWSER_MYLIST_FIELDS]]
        if with_summary:
            paths.insert(0, ['mylist', ['id', 'listId', 'name', 'requestId', 'trackIds']])
        return self._post_browser_path_evaluator(paths, 'https://www.netflix.com/browse/my-list')

    def _browser_mylist_video_list(self):
        try:
            return self._graphql_mylist_video_list()
        except (InvalidVideoListTypeError, APIError, WebsiteParsingError, KeyError, TypeError, ValueError,
                req_exceptions.RequestException) as exc:
            LOG.warn('MY LIST: the My List row of the home page is not available ({}), '
                     'asking the previous way', type(exc).__name__)
        return self._pathevaluator_mylist_video_list()

    def _graphql_mylist_video_list(self):
        """My List as the website shows it, the My List row of the home page with all its pages"""
        graphql_data, sections = self._rows_source(None)
        for section_id, section, connection in sections:
            if self._home_row_menu_id(graphql_data, section, connection) != 'myList':
                continue
            videos = self._section_videos(graphql_data, section_id, section, connection)
            for video in videos.values():
                video['queue'] = _value({'inQueue': True})
            LOG.info('MY LIST: {} of {} titles from the My List row', len(videos),
                     connection.get('totalCount') or len(videos))
            return _row_video_list(videos, section)
        # An empty My List has no row on the home page
        raise InvalidVideoListTypeError('The home page has no My List row')

    def _graphql_mylist_of_sync_profile(self):
        """My List of the profile chosen for the library sync: the profile is activated (as the
        website does when the profile is chosen), My List is read, the current profile comes back"""
        sync_guid = G.SHARED_DB.get_value('sync_mylist_profile_guid', G.LOCAL_DB.get_guid_owner_profile())
        current_guid = G.LOCAL_DB.get_active_profile_guid()
        if sync_guid != current_guid:
            self.nfsession.activate_profile(sync_guid)
        try:
            self.forget_home_rows()
            return self._graphql_mylist_video_list()
        finally:
            if sync_guid != current_guid:
                self.nfsession.activate_profile(current_guid)
                self.forget_home_rows()

    def _pathevaluator_mylist_video_list(self):
        self._browse_html_and_auth_url()
        path_response = self._browser_mylist_page(BROWSER_MYLIST_RANGE, with_summary=True)
        mylist_data = path_response.get('mylist')
        if not isinstance(mylist_data, dict):
            raise InvalidVideoListTypeError('No browser My List data available')
        # The website pages My List and stops as soon as a page comes back short
        page_from, page_to = BROWSER_MYLIST_RANGE['from'], BROWSER_MYLIST_RANGE['to']
        for _page in range(BROWSER_MYLIST_MAX_PAGES - 1):
            if not _browser_mylist_is_full_page(mylist_data, page_from, page_to):
                break
            page_from, page_to = page_to + 1, page_to + BROWSER_MYLIST_PAGE_SIZE
            page_range = {'from': page_from, 'to': page_to}
            try:
                page_response = self._browser_mylist_page(page_range)
            except req_exceptions.HTTPError as exc:
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                LOG.warn('My List page {} returned {}; using the items collected so far',
                         page_range, getattr(exc.response, 'status_code', None))
                break
            page_data = page_response.get('mylist')
            if not isinstance(page_data, dict):
                break
            mylist_data.update(page_data)
            path_response.setdefault('videos', {}).update(page_response.get('videos', {}))
        path_response['lists'] = {'mylist': mylist_data}
        _normalize_browser_video_fields(path_response)
        video_list = VideoList(path_response, 'mylist')
        for video in video_list.videos.values():
            video.setdefault('queue', _value({}))
            video['queue'].setdefault('value', {})['inQueue'] = True
        return video_list

    def _enrich_browser_video_list_metadata(self, path_response, list_id):
        videos = path_response.get('videos', {})
        for video_id in _browser_list_video_ids(path_response, list_id):
            video_key = next((key for key in videos if str(key) == video_id), None)
            if video_key is None:
                continue
            video = videos.get(video_key)
            if not isinstance(video, dict):
                continue
            fallback_art = common.get_path_safe(
                ['itemSummary', 'value', 'boxArt', 'url'], video)
            poster_art = common.get_path_safe(
                ['boxarts', ART_SIZE_POSTER, 'jpg', 'value', 'url'], video)
            synopsis = (video.get('synopsis', {}).get('value') or
                        video.get('regularSynopsis', {}).get('value'))
            if synopsis and poster_art and poster_art != fallback_art:
                continue
            try:
                metadata_video = self.nfsession._metadata(  # pylint: disable=protected-access
                    video_id=common.VideoId(videoid=video_id))
            except (MetadataNotAvailable, KeyError, TypeError, req_exceptions.RequestException):
                LOG.warn('LoLoMo metadata enrichment skipped for video {}', video_id)
                continue
            videos[video_key] = _merge_search_metadata_video(video, metadata_video)

    def _browser_lolomo_video_list_by_id(self, category_name, list_id):
        self._browse_html_and_auth_url()
        path_response = self._post_browser_path_evaluator(
            self._browser_loco_paths(['lolomoByCategory', category_name], include_full_rows=True),
            'https://www.netflix.com/latest')
        if str(list_id) not in path_response.get('lists', {}):
            raise InvalidVideoListTypeError(f'No LoLoMo category list with id {list_id}')
        return VideoList(path_response, str(list_id))

    def _browser_genre_video_list_by_id(self, genre_id, list_id):
        self._browse_html_and_auth_url()
        path_response = self._post_browser_path_evaluator_with_fallback(
            self._browser_loco_paths(['genres', int(genre_id), 'rw'], include_genre_paths=True,
                                     include_full_rows=True, include_metadata=True),
            self._browser_loco_paths(['genres', int(genre_id), 'rw'], include_genre_paths=True,
                                     include_full_rows=True),
            f'https://www.netflix.com/browse/genre/{genre_id}',
            f'Genre {genre_id}')
        if str(list_id) not in path_response.get('lists', {}):
            raise InvalidVideoListTypeError(f'No genre list with id {list_id}')
        return VideoList(path_response, str(list_id))

    def _browser_continue_watching_loco_response(self, root_id, auth_url, row_range):
        return self._post_current_loco_paths([
            ['locos', root_id, row_range, 'componentSummary'],
            ['locos', root_id, row_range, 'page', 0, LOCO_PAGE_RANGE, 'itemSummary'],
            *_browser_reference_paths(['locos', root_id, row_range, 'page', 0, LOCO_PAGE_RANGE, 'reference'])
        ], auth_url)

    def _continue_watching_list_id(self, root_response):
        candidates = []
        for candidate_id, list_data in root_response.get('lists', {}).items():
            summary = list_data.get('componentSummary', {}).get('value', {})
            if summary.get('context') != 'continueWatching':
                continue
            length = summary.get('length') or 0
            materialized_items = sum(1 for key, value in list_data.items()
                                     if str(key).isdigit() and isinstance(value, dict))
            candidates.append((length, materialized_items, candidate_id))
        return max(candidates)[2] if candidates else None

    def _browser_continue_watching_direct_response(self, list_id):
        return self._post_browser_path_evaluator([
            ['lists', list_id, ['componentSummary', 'debugRequest']],
            ['lists', list_id, BROWSER_LOCO_DIRECT_RANGE, 'itemSummary'],
            *_browser_reference_paths(['lists', list_id, BROWSER_LOCO_DIRECT_RANGE, 'reference']),
            ['lists', list_id, BROWSER_LOCO_DIRECT_RANGE, 'reference', 'current',
             BROWSER_LOCO_CONTINUE_FIELDS]
        ], 'https://www.netflix.com/browse')

    def _browser_continue_watching_list(self):
        try:
            return self._browser_continue_watching_graphql_list()
        except (InvalidVideoListTypeError, APIError, WebsiteParsingError, KeyError, TypeError,
                ValueError, req_exceptions.RequestException) as exc:
            LOG.warn('GraphQL Continue Watching lookup failed ({}); using genre fallback',
                     type(exc).__name__)
            return self._browser_continue_watching_genre_fallback()

    def _browser_continue_watching_graphql_list(self):
        graphql_data, section, connection = self._browser_graphql_carousel_section(
            self._continue_watching_graphql_section)
        connection = self._row_first_page(section.get('_id') or section['id'], connection)
        videos = OrderedDict()
        self._append_continue_watching_graphql_edges(
            videos, graphql_data, _iter_graphql_edges(connection))
        page_info = connection.get('pageInfo') or {}
        while page_info.get('hasNextPage') and page_info.get('endCursor'):
            data = self._post_graphql(
                'CarouselPage',
                _carousel_graphql_variables(section.get('_id') or section['id'], page_info['endCursor']),
                GRAPHQL_OP_CAROUSEL_PAGE)
            next_section = data.get('node') or {}
            next_connection = next_section.get('entities') or {}
            previous_count = len(videos)
            self._append_continue_watching_graphql_edges(
                videos, {}, _iter_graphql_edges(next_connection))
            page_info = next_connection.get('pageInfo') or {}
            if len(videos) == previous_count:
                break
        if not videos:
            raise InvalidVideoListTypeError('No GraphQL Continue Watching videos available')
        return _row_video_list(videos, section)

    def _browser_top_picks_list(self):
        """Return the personalized Top Picks carousel from the active home page."""
        try:
            graphql_data, section, connection = self._browser_graphql_carousel_section(
                self._top_picks_graphql_section)
        except InvalidVideoListTypeError:
            # The place of the row changes, it can be in the rows that the website loads on scroll
            graphql_data, sections = self._rows_source(None)
            section, connection = next(
                ((item[1], item[2]) for item in sections
                 if self._home_row_menu_id(graphql_data, item[1], item[2]) == 'chosenForYou'), (None, None))
            if section is None:
                raise
            LOG.debug('GraphQL Top Picks found in the rows loaded on scroll')
        connection = self._row_first_page(section.get('_id') or section.get('id'), connection)
        videos = OrderedDict()
        self._append_standard_graphql_edges(
            videos, graphql_data, _iter_graphql_edges(connection))
        if not videos:
            raise InvalidVideoListTypeError('No GraphQL Top Picks videos available')
        LOG.debug('GraphQL Top Picks returned {} personalized videos', len(videos))
        return _row_video_list(videos, section)

    def _browser_home_graphql_data(self):
        """Return the GraphQL cache of the home page of the active profile"""
        LOG.debug('HOME ROWS: requesting the browse page')
        browse_html = self.nfsession.get_safe('browse')
        LOG.debug('HOME ROWS: browse page received ({} bytes), parsing', len(browse_html or b''))
        graphql_data = self._browser_graphql_data(browse_html)
        sections = _home_carousel_sections(graphql_data)
        LOG.info('HOME ROWS: {} cache entries, {} carousel sections', len(graphql_data), len(sections))
        if sections:
            return graphql_data
        LOG.info('HOME ROWS: no sections on the browse page, trying the active profile page')
        try:
            browse_html = self._active_profile_browse_html(browse_html)
        except InvalidVideoListTypeError:
            return graphql_data
        graphql_data = self._browser_graphql_data(browse_html)
        LOG.info('HOME ROWS: active profile page has {} cache entries, {} carousel sections',
                 len(graphql_data), len(_home_carousel_sections(graphql_data)))
        return graphql_data

    def _iter_home_sections(self, graphql_data):
        """Yield the home page rows, the ones in the page then the ones loaded on scroll

        A row is yielded once: the same section can be both in the page cache and in a later page"""
        seen = set()
        for item in self._iter_home_sections_raw(graphql_data):
            key = _home_section_key(item[0])
            if key in seen:
                continue
            seen.add(key)
            yield item

    def _iter_home_sections_raw(self, graphql_data):
        yield from _home_carousel_sections(graphql_data)
        page_id, cursor, has_next_page = _home_sections_page_info(graphql_data)
        if not page_id:
            LOG.info('HOME ROWS: the page has no sections cursor, only the page rows are available')
            return
        yield from self._iter_more_sections(page_id, cursor, has_next_page, 'HOME ROWS')

    def _iter_more_sections(self, page_id, cursor, has_next_page, log_label):
        """Yield the rows of a page loaded on scroll (FetchMoreSections), after the first ones"""
        for _page in range(FETCH_MORE_SECTIONS_MAX_PAGES):
            if not (has_next_page and cursor):
                return
            try:
                data = self._post_graphql('FetchMoreSections',
                                          _fetch_more_sections_variables(page_id, cursor),
                                          GRAPHQL_OP_FETCH_MORE_SECTIONS)
            except (APIError, req_exceptions.RequestException) as exc:
                LOG.warn('{}: FetchMoreSections failed ({}); using the rows collected so far',
                         log_label, type(exc).__name__)
                return
            connection = ((data.get('page') or {}).get('sections') or {})
            found = False
            for item in _carousel_sections_of_connection(connection):
                found = True
                yield item
            page_info = connection.get('pageInfo') or {}
            cursor = page_info.get('endCursor')
            has_next_page = bool(page_info.get('hasNextPage'))
            if not found and not has_next_page:
                return
        else:
            if has_next_page:
                LOG.warn('{}: stopped after {} FetchMoreSections pages, Netflix has more rows',
                         log_label, FETCH_MORE_SECTIONS_MAX_PAGES)

    def _category_sections(self, category_id):
        """The rows of a page of a category (a genre, New & Popular), the way the website asks them"""
        cache = self.__dict__.setdefault('_category_sections_cache', {})
        cached = cache.get(category_id)
        if cached and time.monotonic() - cached[0] < CATEGORY_PAGE_CACHE_SECS:
            return cached[1]
        data = self._post_graphql('GetBrowsePage',
                                  graphql_params.browse_page_variables(category_id, FETCH_MORE_SECTIONS_PAGE_SIZE),
                                  GRAPHQL_OP_GET_BROWSE_PAGE)
        page = data.get('page') or {}
        connection = page.get('sections') or {}
        page_info = connection.get('pageInfo') or {}
        sections = []
        seen = set()
        label = f'CATEGORY {category_id}'
        for item in itertools.chain(
                _carousel_sections_of_connection(connection),
                self._iter_more_sections(page.get('id'), page_info.get('endCursor'),
                                         bool(page_info.get('hasNextPage')), label)):
            key = _home_section_key(item[0])
            if key in seen:
                continue
            seen.add(key)
            sections.append(item)
        if not sections:
            raise InvalidVideoListTypeError(f'The page of {category_id} has no rows')
        LOG.info('{}: {} rows', label, len(sections))
        cache[category_id] = (time.monotonic(), sections)
        return sections

    def forget_home_rows(self):
        """Forget the rows of the home page kept for a while (after a playback, a profile change)"""
        self.__dict__.pop('_home_rows_cache', None)
        self.__dict__.pop('_browse_data_cache', None)

    def _rows_source(self, category_id):
        """(cache of the page, rows) of the home page or of the page of a category"""
        if category_id:
            return {}, self._category_sections(category_id)
        # The rows of the home are kept a short time: listing the rows and opening one of them
        # do not download the browse page (and ask its later rows) twice
        cache_key = G.LOCAL_DB.get_active_profile_guid()
        cached = self.__dict__.get('_home_rows_cache')
        if cached and cached[0] == cache_key and time.monotonic() - cached[1] < HOME_PAGE_CACHE_SECS:
            return cached[2], cached[3]
        graphql_data = self._browser_home_graphql_data()
        sections = list(self._iter_home_sections(graphql_data))
        self.__dict__['_home_rows_cache'] = (cache_key, time.monotonic(), graphql_data, sections)
        return graphql_data, sections

    def _section_videos(self, graphql_data, section_id, section, connection, all_pages=True):
        """The videos of a row, with the pages the website loads on scroll"""
        videos = OrderedDict()
        row_id = section.get('_id') or section.get('id') or section_id
        if graphql_data and all_pages:
            # The cards of the browse page were asked by the website without the poster: the row
            # is asked again from its start, one page for many titles instead of a poster each
            connection = self._row_first_page(row_id, connection)
        self._append_standard_graphql_edges(videos, graphql_data, _iter_graphql_edges(connection))
        page_info = connection.get('pageInfo') or {}
        page_size = (CAROUSEL_GRAPHQL_PAGE_SIZE if self.__dict__.get('_large_carousel_pages_refused')
                     else CAROUSEL_GRAPHQL_LARGE_PAGE_SIZE)
        while all_pages and page_info.get('hasNextPage') and page_info.get('endCursor'):
            try:
                data = self._post_graphql('CarouselPage',
                                          _carousel_graphql_variables(row_id, page_info['endCursor'], page_size),
                                          GRAPHQL_OP_CAROUSEL_PAGE)
            except APIError:
                if page_size == CAROUSEL_GRAPHQL_PAGE_SIZE:
                    raise
                # The page asked bigger than the website does was refused, go on as the website
                LOG.warn('CarouselPage refused {} titles a page, asking {}', page_size, CAROUSEL_GRAPHQL_PAGE_SIZE)
                self.__dict__['_large_carousel_pages_refused'] = True
                page_size = CAROUSEL_GRAPHQL_PAGE_SIZE
                continue
            next_connection = (data.get('node') or {}).get('entities') or {}
            previous_count = len(videos)
            self._append_standard_graphql_edges(videos, {}, _iter_graphql_edges(next_connection))
            page_info = next_connection.get('pageInfo') or {}
            if len(videos) == previous_count:
                break
        return videos

    def _row_first_page(self, row_id, connection):
        """The first page of a row asked with the variables of the add-on, the given one if it fails"""
        try:
            page_size = (CAROUSEL_GRAPHQL_PAGE_SIZE if self.__dict__.get('_large_carousel_pages_refused')
                         else CAROUSEL_GRAPHQL_LARGE_PAGE_SIZE)
            data = self._post_graphql('CarouselPage', _carousel_graphql_variables(row_id, None, page_size),
                                      GRAPHQL_OP_CAROUSEL_PAGE)
            first_page = (data.get('node') or {}).get('entities') or {}
            if any(True for _edge in _iter_graphql_edges(first_page)):
                return first_page
        except (APIError, KeyError, TypeError, ValueError, req_exceptions.RequestException) as exc:
            LOG.debug('The first page of the row is not available ({}), using the browse page cards',
                      type(exc).__name__)
        return connection

    def req_new_and_popular_videos(self, kind, sort_type=None):
        """A list of the New & Popular page: 'top10' (its ranked rows) or 'new' (its row of new titles)

        The rows carry no context name, the Top 10 rows are told by their ranked cards, the row of
        the new titles by its name (English or the first row that is not a Top 10)"""
        graphql_data, sections = self._rows_source(graphql_params.CATEGORY_NEW_AND_POPULAR)
        picked = []
        first_other = None
        for item in sections:
            _section_id, section, connection = item
            ranked = _first_entity_typename(graphql_data, connection) == 'PinotRankedBoxshotEntityTreatment'
            name = str(section.get('displayString') or '').casefold()
            if kind == 'top10':
                if ranked:
                    picked.append(item)
            elif not ranked:
                if any(label in name for label in NEW_TITLES_ROW_LABELS):
                    picked = [item]
                    break
                first_other = first_other or item
        if kind != 'top10' and not picked and first_other:
            picked = [first_other]
        if not picked:
            raise InvalidVideoListTypeError(f'No {kind} row in New & Popular')
        videos = OrderedDict()
        for section_id, section, connection in picked:
            for video_id, video in self._section_videos(graphql_data, section_id, section, connection).items():
                videos.setdefault(video_id, video)
        LOG.info('NEW & POPULAR: {} titles for {} from {}', len(videos), kind,
                 [item[1].get('displayString') for item in picked])
        return CustomVideoList({'videos': _sort_videos(videos, sort_type)})

    def req_notifications_video_list(self):
        """The titles of the notifications of the website (the bell: new arrivals, available now)"""
        data = self._post_graphql('GetHeader', {'profileIconSize': 'SQUARE_64', 'maxNotifications': 40,
                                                # Required by the query of 12/2026
                                                'canHandleSportEvent': False},
                                  graphql_params.OP_GET_HEADER)
        video_ids = []
        for edge in ((data.get('notifications') or {}).get('edges') or []):
            node = (edge or {}).get('node') or {}
            title_id = (node.get('trackingInfo') or {}).get('titleId')
            if node.get('contentType', 'VIDEO') == 'VIDEO' and title_id and title_id not in video_ids:
                video_ids.append(int(title_id))
        LOG.info('NOTIFICATIONS: {} titles', len(video_ids))
        if not video_ids:
            raise InvalidVideoListTypeError('No notifications with titles')
        video_list = self._similar_video_list_graphql(video_ids)
        # Opened like the bell of the website: the notifications are read now
        unread = [node.get('messageId') for node in
                  (((edge or {}).get('node') or {}) for edge in (data.get('notifications') or {}).get('edges') or [])
                  if node.get('messageId') and node.get('isRead') is False]
        if unread:
            try:
                result = self._post_graphql('MarkNotificationsAsRead', {'messageIds': unread},
                                            graphql_params.OP_MARK_NOTIFICATIONS_READ)
                LOG.info('NOTIFICATIONS: {} marked as read ({})', len(unread),
                         (result.get('markNotificationsAsRead') or {}).get('success'))
            except (APIError, req_exceptions.RequestException, ValueError) as exc:
                LOG.warn('NOTIFICATIONS: not marked as read ({})', type(exc).__name__)
        return video_list

    def _account_activity_ids(self, operation_name, operation_id, connection_key, max_titles):
        """The titles of the viewing / rating activity of the account site, the newest first: a list of
        (shown id, own id, is episode), an episode shown as its show, once"""
        from resources.lib.services.nfsession.session.http_requests import ACCOUNT_GRAPHQL_URL
        from resources.lib.services.nfsession.session.access import clcs_context_headers
        guid = G.LOCAL_DB.get_active_profile_guid()
        referer = f'https://www.netflix.com/settings/viewed/{guid}'
        items = OrderedDict()
        after = None
        for _page in range(6):
            response = self.nfsession.post_graphql(
                operation_name, {'profileGuid': guid, 'first': 50, 'after': after},
                operation_id, referer, ACCOUNT_GRAPHQL_URL,
                clcs_context_headers(operation_name, referer), resolve_id=False)
            connection = common.get_path_safe(['data', 'profile', connection_key],
                                              response, False, None) or {}
            for edge in connection.get('edges') or []:
                video = ((edge or {}).get('node') or {}).get('video') or {}
                own_id = video.get('videoId')
                shown_id = (video.get('parentShow') or {}).get('videoId') or own_id
                if shown_id and int(shown_id) not in items:
                    items[int(shown_id)] = (int(own_id), bool(video.get('parentShow')))
            page_info = connection.get('pageInfo') or {}
            if len(items) >= max_titles or not (page_info.get('hasNextPage') and page_info.get('endCursor')):
                break
            after = page_info['endCursor']
        return [(shown_id, own_id, is_episode) for shown_id, (own_id, is_episode) in items.items()][:max_titles]

    def req_viewing_history_video_list(self, max_titles=100):
        """The titles the profile watched, the newest first (the viewing activity page of the account site)

        An episode is shown as its show, once"""
        items = self._account_activity_ids('ViewingHistoryPaginated', graphql_params.OP_ACCOUNT_VIEWING_HISTORY,
                                           'viewingHistoryPaginated', max_titles)
        LOG.info('VIEWING HISTORY: {} titles', len(items))
        if not items:
            raise InvalidVideoListTypeError('No viewing history')
        # The record to hide for each title shown: the last episode watched of a show (with all its episodes)
        G.CACHE.add(cache_utils.CACHE_COMMON, 'viewing_history_items',
                    {str(shown_id): [own_id, is_episode] for shown_id, own_id, is_episode in items})
        return self._similar_video_list_graphql([shown_id for shown_id, _own_id, _is_episode in items])

    def req_rated_titles_video_list(self, max_titles=100):
        """The titles the profile rated (thumbs), the newest first (the rating activity of the account site)"""
        items = self._account_activity_ids('RatingHistoryPaginated', graphql_params.OP_ACCOUNT_RATING_HISTORY,
                                           'ratingHistoryPaginated', max_titles)
        LOG.info('RATED TITLES: {} titles', len(items))
        if not items:
            raise InvalidVideoListTypeError('No rated titles')
        return self._similar_video_list_graphql([shown_id for shown_id, _own_id, _is_episode in items])

    def req_popular_searches_video_list(self):
        """The titles of the search page of the website before anything is typed"""
        variables = _search_graphql_variables('')
        del variables['searchTerm']
        variables['sectionCount'] = 24
        data = self._post_graphql('SearchPagePreQueryResults', variables, graphql_params.OP_SEARCH_PRE_QUERY)
        videos = OrderedDict()
        for section in ((data.get('page') or {}).get('sections') or {}).get('edges') or []:
            section_node = (section or {}).get('node') or {}
            if section_node.get('__typename') not in ('PinotGallerySection', 'PinotCarouselSection'):
                continue
            for edge in _iter_graphql_edges(section_node.get('entities') or {}):
                item = _search_graphql_node_to_item((edge or {}).get('node') or {})
                if item:
                    videos.setdefault(item[0], item[1])
        LOG.info('POPULAR SEARCHES: {} titles', len(videos))
        if not videos:
            raise InvalidVideoListTypeError('No popular searches')
        return CustomVideoList({'videos': videos})

    def req_category_video_list(self, category_id, sort_type=None):
        """All the titles of the rows of a category page in one list, once each

        The website has no single sorted list of a genre anymore, its page is made of rows"""
        _graphql_data, sections = self._rows_source(category_id)
        videos = OrderedDict()
        for section_id, section, connection in sections:
            for video_id, item in self._section_videos({}, section_id, section, connection,
                                                       all_pages=False).items():
                videos.setdefault(video_id, item)
        if not videos:
            raise InvalidVideoListTypeError(f'No videos in the page of {category_id}')
        videos = _sort_videos(videos, sort_type)
        LOG.info('CATEGORY {}: {} titles', category_id, len(videos))
        return CustomVideoList({'videos': videos})

    def req_home_rows(self, category_id=None):
        """Return the rows of the Netflix home page (or of a category page), in the website order"""
        graphql_data, sections = self._rows_source(category_id)
        rows = []
        for index, (section_id, section, connection) in enumerate(sections):
            if self._is_games_row(graphql_data, connection):
                continue  # The games of Netflix cannot be played in Kodi
            rows.append({
                'index': index,
                'id': _home_section_key(section_id),
                'name': str(section.get('displayString')),
                'total': connection.get('totalCount') or 0,
                'menu_id': self._home_row_menu_id(graphql_data, section, connection)
            })
        if not rows:
            _log_carousel_sections(graphql_data)
            raise InvalidVideoListTypeError('No Netflix home rows available')
        LOG.info('HOME ROWS: the Netflix page {} exposes {} rows', category_id or 'home', len(rows))
        return rows

    def _is_games_row(self, graphql_data, connection):
        first_edge = next(iter(_iter_graphql_edges(connection)), None)
        node = self._continue_watching_graphql_node(graphql_data, first_edge) if first_edge else None
        return ((node or {}).get('unifiedEntity') or {}).get('__typename') == 'Game'

    def _home_row_menu_id(self, graphql_data, section, connection):
        """The main menu item that already shows this row, if any"""
        for edge in _iter_graphql_edges(connection):
            edge_data = _graphql_ref_node(graphql_data, edge) or edge
            node = _graphql_ref_node(graphql_data, (edge_data or {}).get('node')) or {}
            if isinstance(node, dict) and node.get('__typename') == 'PinotContinueWatchingEntityTreatment':
                return 'continueWatching'
            break
        label = str(section.get('displayString') or '').casefold()
        if label in ('my list', str(common.get_local_string(30167) or '').casefold()):
            return 'myList'
        try:
            top_picks, _connection = self._top_picks_graphql_section({'section': section})
            if top_picks is section:
                return 'chosenForYou'
        except InvalidVideoListTypeError:
            pass
        return None

    def req_home_row_videos(self, row_index, row_id=None, category_id=None):
        """Return the videos of a single row of the Netflix home page (or of a category page)"""
        graphql_data, sections = self._rows_source(category_id)
        index = int(str(row_index).rsplit('_', 1)[-1])
        match = None
        fallback = None
        for position, item in enumerate(sections):
            if row_id and _home_section_key(item[0]) == row_id:
                match = item
                break
            if position == index:
                fallback = item
                if not row_id:
                    match = item
                    break
        match = match or fallback
        if match is None:
            raise InvalidVideoListTypeError(f'Netflix home row {row_index} is no longer available')
        section_id, section, connection = match
        videos = self._section_videos(graphql_data, section_id, section, connection)
        if not videos:
            raise InvalidVideoListTypeError(f'Netflix home row {row_index} has no videos')
        LOG.info('HOME ROWS: row {} "{}" returned {} of {} videos', row_index,
                 section.get('displayString'), len(videos), connection.get('totalCount') or 0)
        return _row_video_list(videos, section)

    def _cached_browse_graphql_data(self):
        """The GraphQL data of the home page read in the last 2 minutes by this profile, None if none"""
        guid = G.LOCAL_DB.get_active_profile_guid()
        for key in ('_home_rows_cache', '_browse_data_cache'):
            cached = self.__dict__.get(key)
            if cached and cached[0] == guid and time.monotonic() - cached[1] < HOME_PAGE_CACHE_SECS:
                return cached[2]
        return None

    def _browser_graphql_carousel_section(self, section_resolver):
        # The home page (about 700 KB) is downloaded once for a while: the rows (Continue Watching,
        # Top Picks) only take their section from it, their titles are asked fresh (_row_first_page)
        cached = self._cached_browse_graphql_data()
        if cached:
            try:
                section, connection = section_resolver(cached)
                return cached, section, connection
            except InvalidVideoListTypeError:
                pass
        browse_html = self.nfsession.get_safe('browse')
        graphql_data = self._browser_graphql_data(browse_html)
        self.__dict__['_browse_data_cache'] = (G.LOCAL_DB.get_active_profile_guid(), time.monotonic(),
                                               graphql_data)
        try:
            section, connection = section_resolver(graphql_data)
        except InvalidVideoListTypeError as section_error:
            try:
                browse_html = self._active_profile_browse_html(browse_html)
            except InvalidVideoListTypeError:
                raise section_error
            graphql_data = self._browser_graphql_data(browse_html)
            section, connection = section_resolver(graphql_data)
        return graphql_data, section, connection

    def _browser_graphql_data(self, browse_html):
        api_data = self.nfsession.website_extract_session_data(browse_html)
        self.nfsession.auth_url = api_data['auth_url']
        react_context = website.extract_json(browse_html, 'reactContext')
        return _title_page_graphql_data(browse_html, react_context)

    def _active_profile_browse_html(self, profile_gate_html):
        parser = _ActiveProfileLinkParser(G.LOCAL_DB.get_active_profile_guid())
        parser.feed(profile_gate_html.decode('utf-8', 'replace')
                    if isinstance(profile_gate_html, bytes) else str(profile_gate_html))
        if not parser.href:
            raise InvalidVideoListTypeError('No active profile switch link available')
        response = self.nfsession.session.get(
            urljoin('https://www.netflix.com/browse', parser.href),
            headers={
                'Accept': 'text/html,application/xhtml+xml,application/xml',
                'Referer': 'https://www.netflix.com/browse',
                'User-Agent': common.get_user_agent(enable_android_mediaflag_fix=True)
            },
            timeout=8)
        response.raise_for_status()
        return response.content

    @staticmethod
    def _continue_watching_graphql_section(graphql_data):
        for section in graphql_data.values():
            if not isinstance(section, dict) or section.get('__typename') != 'PinotCarouselSection':
                continue
            connection = _graphql_ref_node(graphql_data, section.get('entities'))
            if not isinstance(connection, dict):
                continue
            for edge in _iter_graphql_edges(connection):
                edge_data = _graphql_ref_node(graphql_data, edge)
                node = _graphql_ref_node(graphql_data, (edge_data or {}).get('node'))
                if isinstance(node, dict) and node.get('__typename') == 'PinotContinueWatchingEntityTreatment':
                    return section, connection
        _log_carousel_sections(graphql_data)
        raise InvalidVideoListTypeError('No GraphQL Continue Watching section available')

    @staticmethod
    def _top_picks_graphql_section(graphql_data):
        labels = set(TOP_PICKS_SECTION_LABELS)
        labels.add(str(common.get_local_string(30169) or '').casefold())
        for section in graphql_data.values():
            if not isinstance(section, dict) or section.get('__typename') != 'PinotCarouselSection':
                continue
            # Netflix writes the apostrophe in both ways (you'll / you’ll)
            label = str(section.get('displayString') or '').casefold().replace('\u2019', "'")
            if not any(candidate and candidate in label for candidate in labels):
                continue
            connection = _graphql_ref_node(graphql_data, section.get('entities'))
            if isinstance(connection, dict):
                return section, connection
        raise InvalidVideoListTypeError('No personalized GraphQL Top Picks section available')

    @staticmethod
    def _continue_watching_graphql_node(graphql_data, edge):
        edge_data = _graphql_ref_node(graphql_data, edge) if graphql_data else edge
        node = ((edge_data or {}).get('node') or {})
        node = _graphql_ref_node(graphql_data, node) if graphql_data else node
        if not isinstance(node, dict):
            return None
        entity = node.get('unifiedEntity') or {}
        entity = _graphql_ref_node(graphql_data, entity) if graphql_data else entity
        artwork_context = node.get('contextualArtwork') or {}
        artwork_context = (_graphql_ref_node(graphql_data, artwork_context)
                           if graphql_data else artwork_context)
        artwork = {}
        poster = {}
        if isinstance(artwork_context, dict):
            artwork_value = next(
                (value for key, value in artwork_context.items() if key == 'artwork' or key.startswith('artwork(')),
                {})
            artwork = (_graphql_ref_node(graphql_data, artwork_value)
                       if graphql_data else artwork_value)
            # The second image, asked as the portrait box art (see POSTER_ARTWORK_PARAMS)
            poster_value = artwork_context.get('artworkHighRes') or {}
            poster = (_graphql_ref_node(graphql_data, poster_value)
                      if graphql_data else poster_value) or {}
        return {
            'displayString': node.get('displayString'),
            'unifiedEntity': entity or {},
            'contextualArtwork': {'artwork': artwork or {}, 'artworkHighRes': poster}
        }

    def _append_continue_watching_graphql_edges(self, videos, graphql_data, edges):
        for edge in edges:
            node = self._continue_watching_graphql_node(graphql_data, edge)
            item_data = _search_graphql_node_to_item(node or {})
            if not item_data:
                continue
            video_id, item = item_data
            entity = node.get('unifiedEntity') or {}
            progress_entity = entity.get('currentEpisode') or entity
            if graphql_data:
                progress_entity = _graphql_ref_node(graphql_data, progress_entity) or progress_entity
            bookmark = progress_entity.get('bookmark') or {}
            if graphql_data:
                bookmark = _graphql_ref_node(graphql_data, bookmark) or bookmark
            item['bookmarkPosition'] = _value(bookmark.get('position', 0))
            item['runtime'] = _value(progress_entity.get('runtimeSec') or entity.get('runtimeSec') or 0)
            videos[video_id] = item

    def _append_standard_graphql_edges(self, videos, graphql_data, edges):
        episodes = {}
        for edge in edges:
            node = self._continue_watching_graphql_node(graphql_data, edge)
            item_data = _search_graphql_node_to_item(node or {})
            if not item_data:
                item_data = _row_episode_node_to_item(node or {})
                if not item_data:
                    continue
                episodes[item_data[0]] = item_data[1]
            video_id, item = item_data
            videos.setdefault(video_id, item)
        if episodes:
            for video_id in self._complete_episodes(episodes):
                videos.pop(video_id, None)

    def _complete_episodes(self, items):
        """Add to the episodes of a row (e.g. "WWE: Live & Upcoming") what the row does not give: plot, rating,
        if it can be played now, and its show and season, needed to play it. Returns the ids to leave out"""
        nodes = {}
        video_ids = [int(video_id) for video_id in items]
        try:
            for start in range(0, len(video_ids), VIDEOS_BY_ID_BATCH):
                self._videos_by_id_nodes(video_ids[start:start + VIDEOS_BY_ID_BATCH], nodes)
        except (KeyError, TypeError, ValueError, req_exceptions.RequestException) as exc:
            LOG.warn('EPISODES OF A ROW: the details are not available ({})', type(exc).__name__)
        show_ids = list({item['tvshow']['id'] for item in items.values()})
        with ThreadPoolExecutor(max_workers=min(10, len(show_ids))) as executor:
            shows = dict(zip(show_ids, executor.map(self._show_metadata, show_ids)))
        self._apply_show_posters(items)
        incomplete = []
        for video_id, item in items.items():
            show = shows[item['tvshow']['id']]
            season_id = _season_id_of_episode(show, video_id, nodes.get(video_id) or {})
            if season_id is None:
                LOG.warn('EPISODES OF A ROW: no season for the episode {} of the show {}', video_id, item['tvshow']['id'])
                incomplete.append(video_id)
                continue
            item['tvshow'].update({'season_id': str(season_id), 'title': _value(show.get('title') or '')})
            if show.get('title'):
                title = f"{show['title']}: {item['title']['value']}"
                item['title'] = _value(title)
                item['summary']['value']['name'] = title
            node = nodes.get(video_id)
            if node:
                synopsis = (node.get('contextualSynopsis') or {}).get('text') or ''
                item['synopsis'] = _value(synopsis)
                item['regularSynopsis'] = _value(synopsis)
                item['maturity'] = _value(graphql_advisory_maturity(node.get('contentAdvisory')))
                item['availability']['value']['isPlayable'] = node.get('isPlayable') is not False
        return incomplete

    def _show_metadata(self, show_id):
        return (self.nfsession.graphql_player_metadata(show_id) or [{}])[0] or {}

    def _apply_show_posters(self, items):
        """Give the poster of the show to the episodes without a portrait image of their own"""
        without_poster = [item for item in items.values()
                          if not common.get_path_safe(['boxarts', ART_SIZE_POSTER, 'jpg', 'value', 'url'], item)]
        posters = {item['tvshow']['id']: {} for item in without_poster}
        self.apply_graphql_posters(posters)
        for item in without_poster:
            boxart = posters[item['tvshow']['id']].get('boxarts')
            if boxart:
                item.setdefault('boxarts', {}).update(boxart)

    def _browser_continue_watching_loco_list(self):
        try:
            root_id, auth_url = self._get_current_loco_root_id()
        except InvalidVideoListTypeError:
            return self._browser_continue_watching_genre_fallback()
        root_response = self._browser_continue_watching_loco_response(
            root_id, auth_url, BROWSER_LOCO_HOME_ROW_RANGE)
        list_id = self._continue_watching_list_id(root_response)
        if not list_id:
            root_response = self._browser_continue_watching_loco_response(
                root_id, auth_url, BROWSER_LOCO_HOME_VISIBLE_RANGE)
            list_id = self._continue_watching_list_id(root_response)
        if not list_id:
            raise InvalidVideoListTypeError('No current home Continue Watching list available')
        try:
            direct_response = self._browser_continue_watching_direct_response(list_id)
            root_response.setdefault('lists', {}).setdefault(list_id, {}).update(
                direct_response.get('lists', {}).get(list_id, {}))
            root_response.setdefault('videos', {}).update(direct_response.get('videos', {}))
            _normalize_browser_video_fields(root_response)
        except req_exceptions.HTTPError as exc:
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('Continue Watching direct list range returned {}; using home row data',
                     getattr(exc.response, 'status_code', None))
        length = root_response['lists'][list_id].get('componentSummary', {}).get('value', {}).get('length', 0)
        if length > BROWSER_LOCO_CONTINUE_LAZY_RANGE['from']:
            try:
                lazy_response = self._post_browser_path_evaluator([
                    ['lists', list_id, BROWSER_LOCO_CONTINUE_LAZY_RANGE, 'itemSummary'],
                    *_browser_reference_paths(['lists', list_id, BROWSER_LOCO_CONTINUE_LAZY_RANGE, 'reference']),
                    ['lists', list_id, BROWSER_LOCO_CONTINUE_LAZY_RANGE, 'reference', 'current',
                     BROWSER_LOCO_CONTINUE_FIELDS]
                ], 'https://www.netflix.com/browse')
                root_response.setdefault('lists', {}).setdefault(list_id, {}).update(
                    lazy_response.get('lists', {}).get(list_id, {}))
                root_response.setdefault('videos', {}).update(lazy_response.get('videos', {}))
                _normalize_browser_video_fields(root_response)
            except req_exceptions.HTTPError as exc:
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                LOG.warn('Continue Watching lazy range returned {}; using available row data',
                         getattr(exc.response, 'status_code', None))
        return VideoList(root_response, str(list_id))

    def _browser_continue_watching_genre_fallback(self):
        LOG.warn('Home LoCo discovery failed for Continue Watching; using genre fallback')
        try:
            loco_list = self.req_loco_list_genre('1592210')
            for list_id, video_list in loco_list.lists.items():
                if video_list.get('context') != 'continueWatching':
                    continue
                try:
                    return self._browser_genre_video_list_by_id('1592210', list_id)
                except Exception:  # pylint: disable=broad-except
                    LOG.warn('Using materialized Continue Watching genre row after browser list lookup failed')
                    return video_list
        except Exception:  # pylint: disable=broad-except
            LOG.warn('Continue Watching genre fallback failed after home LoCo discovery failure')
        return CustomVideoList({'videos': {}})

    def _first_loco_video_list(self, loco):
        for _list_id, video_list in loco.lists.items():
            if video_list.videos:
                return video_list
        return next(iter(loco.lists.values()))

    def _first_full_browser_genre_video_list(self, genre_id):
        loco = self._req_browser_genre_loco(genre_id)
        first_list_id = None
        first_video_list = None
        for list_id, video_list in loco.lists.items():
            if first_list_id is None:
                first_list_id = list_id
                first_video_list = video_list
            if video_list.videos:
                first_list_id = list_id
                first_video_list = video_list
                break
        if first_list_id is None:
            raise InvalidVideoListTypeError(f'No browser genre rows available for {genre_id}')
        try:
            return self._browser_genre_video_list_by_id(genre_id, first_list_id)
        except Exception as exc:  # pylint: disable=broad-except
            LOG.warn('Using materialized genre preview row after full row lookup failed: {}', exc)
            return first_video_list

    def _req_current_loco_root_data(self):
        root_id, auth_url = self._get_current_loco_root_id()
        return self._post_current_loco_paths(self._current_loco_paths(root_id), auth_url)

    def _current_loco_list_by_context(self, context):
        loco = LoCo(self._req_current_loco_root_data())
        list_id, video_list = loco.find_by_context(context)
        if not list_id:
            category_contexts = LOCO_CATEGORY_CONTEXTS.get('comingSoon', ())
            if context in category_contexts:
                for _list_id, summary, category_video_list in self.req_lolomo_category('comingSoon').lists():
                    if summary.get('context') == context:
                        return category_video_list
            raise InvalidVideoListTypeError(f'No current LoCo list with context {context} available')
        return video_list

    def _current_loco_list_by_id(self, list_id):
        loco = LoCo(self._req_current_loco_root_data())
        if str(list_id) not in loco.data.get('lists', {}):
            raise InvalidVideoListTypeError(f'No current LoCo list with id {list_id} available')
        return VideoList(loco.data, str(list_id))

    def _current_lolomo_category(self, category_name):
        contexts = LOCO_CATEGORY_CONTEXTS.get(category_name)
        if not contexts:
            raise InvalidVideoListTypeError(f'No current LoCo fallback for category {category_name}')
        loco = LoCo(self._req_current_loco_root_data())
        lists = OrderedDict(
            (list_id, list_data)
            for list_id, list_data in loco.data.get('lists', {}).items()
            if list_data.get('componentSummary', {}).get('value', {}).get('context') in contexts)
        root_id = loco.id
        root = OrderedDict()
        root['componentSummary'] = _value({'length': len(lists)})
        for index, list_id in enumerate(lists):
            root[index] = {
                'reference': _value(['lists', list_id]),
                'itemSummary': _value({'id': list_id})
            }
        return LoLoMoCategory({
            'locos': {root_id: root},
            'lists': lists,
            'videos': loco.data.get('videos', {})
        })


    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_append_from_kwarg_name='perpetual_range_start',
                              ignore_self_class=True)
    def req_video_list(self, list_id, perpetual_range_start=None, menu_data=None):
        """Retrieve a video list"""
        # Some of this type of request have results fixed at ~40 from netflix
        # The 'length' tag never return to the actual total count of the elements
        LOG.debug('Requesting video list {}', list_id)
        browser_genre_id = str((menu_data or {}).get('browser_genre_id') or '')
        if browser_genre_id:
            if str(list_id) == browser_genre_id:
                return self._first_full_browser_genre_video_list(browser_genre_id)
            return self._browser_genre_video_list_by_id(browser_genre_id, list_id)
        paths = (build_paths(['lists', list_id, RANGE_PLACEHOLDER, 'reference'], VIDEO_LIST_PARTIAL_PATHS) +
                 [['lists', list_id, 'componentSummary']])
        call_args = {
            'paths': paths,
            'length_params': ['stdlist', ['lists', list_id]],
            'perpetual_range_start': perpetual_range_start
        }
        if not self.refused_video_list_fields:
            try:
                return VideoList(self.nfsession.perpetual_path_request(**call_args))
            except req_exceptions.HTTPError as exc:
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                self.refused_video_list_fields = True
                LOG.warn('The reference fields of the list {} were refused (404), '
                         'the next lists ask the browser-shaped one straight away', list_id)
        return self._browser_shaped_video_list(list_id, menu_data)

    def _browser_shaped_video_list(self, list_id, menu_data):
        """Ask a list the way the website asks it, the reference fields are refused"""
        initial_menu_id = (menu_data or {}).get('initial_menu_id')
        if initial_menu_id in ('newAndPopular', 'recommendations'):
            LOG.warn('Asking the browser-shaped LoLoMo category list {}', list_id)
            return self._browser_lolomo_video_list_by_id('comingSoon', list_id)
        LOG.warn('Asking the browser-shaped list {}', list_id)
        try:
            return self._browser_video_list_by_id(list_id)
        except req_exceptions.HTTPError:
            return self._current_loco_list_by_id(list_id)

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_from_kwarg_name='context_id',
                              identify_append_from_kwarg_name='perpetual_range_start', ignore_self_class=True)
    # pylint: disable=too-many-branches
    def req_video_list_sorted(self, context_name, context_id=None, perpetual_range_start=None, menu_data=None):
        """Retrieve a video list sorted"""
        # This type of request allows to obtain more than ~40 results
        LOG.debug('Requesting video list sorted for context name: "{}", context id: "{}"',
                  context_name, context_id)
        if context_name == 'mylist':
            try:
                return self._browser_mylist_video_list()
            except InvalidVideoListTypeError:
                LOG.warn('Returning empty My List after current queue lookup failed')
                return CustomVideoList({'videos': {}})
            except req_exceptions.HTTPError as exc:
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                LOG.warn('Returning empty My List after browser-shaped request returned {}',
                         getattr(exc.response, 'status_code', None))
                return CustomVideoList({'videos': {}})

        if context_name == 'genres' and context_id:
            video_list = self._graphql_genre_video_list(context_id, menu_data)
            if video_list is not None:
                return video_list

        base_path = [context_name]
        response_type = 'stdlist'
        if context_id:
            base_path.append(context_id)
            response_type = 'stdlist_wid'

        # enum order: AZ|ZA|Suggested|Year
        # sort order the "mylist" is supported only in US country, the only way to query is use 'az'
        sort_order_types = ['az', 'za', 'su', 'yr'] if not context_name == 'mylist' else ['az', 'az']
        req_sort_order_type = sort_order_types[
            int(G.ADDON.getSettingInt('menu_sortorder_' + menu_data.get('initial_menu_id', menu_data['path'][1])))
        ]
        base_path.append(req_sort_order_type)
        _base_path = list(base_path)
        _base_path.append(RANGE_PLACEHOLDER)
        if not menu_data.get('query_without_reference', False):
            _base_path.append('reference')
        paths = (build_paths(_base_path, VIDEO_LIST_PARTIAL_PATHS) +
                 [base_path[:-1] + [['id', 'name', 'requestId', 'trackIds']]])

        length_params = [response_type, base_path]
        if context_name in self.refused_sorted_fields:
            path_response = self._sorted_list_website_fields(base_path, length_params,
                                                             perpetual_range_start, context_id, None)
        else:
            path_response = None
            try:
                path_response = self.nfsession.perpetual_path_request(paths, length_params,
                                                                      perpetual_range_start)
            except req_exceptions.HTTPError as exc:
                status_code = getattr(exc.response, 'status_code', None)
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                self.refused_sorted_fields.add(context_name)
                path_response = self._sorted_list_website_fields(base_path, length_params,
                                                                 perpetual_range_start, context_id,
                                                                 status_code)
        if path_response is None:
            context = SORTED_LIST_CONTEXT_FALLBACKS.get((context_name, str(context_id)))
            if context_name != 'genres' and not context:
                raise InvalidVideoListTypeError(f'No list available for {context_id}')
            LOG.warn('Falling back to browser-shaped genre {} after the fields were refused',
                     context_id)
            return self._first_full_browser_genre_video_list(context_id)
        return VideoListSorted(path_response, context_name, context_id, req_sort_order_type)

    def _graphql_genre_video_list(self, genre_id, menu_data):
        """The titles of a genre gathered from the rows of its page, None when not available"""
        # A genre is a page of rows on the website, it has no single sorted list anymore
        try:
            return self.req_category_video_list(graphql_params.genre_category_id(genre_id),
                                                self._sort_setting_type(menu_data))
        except (InvalidVideoListTypeError, APIError, KeyError, TypeError, ValueError,
                req_exceptions.RequestException) as exc:
            LOG.warn('Genre {} page not available through GraphQL ({}), asking the previous way',
                     genre_id, type(exc).__name__)
        return None

    @staticmethod
    def _sort_setting_type(menu_data):
        """The sort order the settings ask for a menu: az, za, su or yr"""
        if not menu_data:
            return None
        try:
            index = int(G.ADDON.getSettingInt(
                'menu_sortorder_' + menu_data.get('initial_menu_id', menu_data['path'][1])))
        except (TypeError, ValueError, KeyError, IndexError):
            return None
        sort_types = ['az', 'za', 'su', 'yr']
        return sort_types[index] if 0 <= index < len(sort_types) else None

    def _sorted_list_website_fields(self, base_path, length_params, perpetual_range_start,
                                    context_id, status_code):
        """Ask the sorted list with the fields the website asks, None if it is refused too"""
        if status_code is None:
            LOG.debug('Asking the sorted list {} with the fields of the website', context_id)
        else:
            LOG.warn('The fields of the sorted list {} were refused ({}), '
                     'asking the ones the website asks', context_id, status_code)
        try:
            path_response = self.nfsession.perpetual_path_request(
                _browser_sorted_list_paths(base_path), length_params, perpetual_range_start)
        except req_exceptions.HTTPError as exc:
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            return None
        if not path_response:
            return None
        _normalize_browser_sorted_fields(path_response, base_path)
        # The website does not ask the cast and the genres of the items of a grid,
        # asking them one by one costs a request per item and the listing times out
        path_response['_website_fields'] = True
        LOG.info('SORTED LIST: the list {} was read with the fields of the website', context_id)
        return path_response


    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_from_kwarg_name='context_id',
                              identify_append_from_kwarg_name='perpetual_range_start', ignore_self_class=True)
    def req_videos_list_sorted(self, context_name, context_id=None, perpetual_range_start=None, menu_data=None):
        """Retrieve a video's list sorted"""
        # This type of request allows to obtain more than ~40 results
        LOG.debug('Requesting video\'s list sorted for context name: "{}", context id: "{}"',
                  context_name, context_id)
        base_path = [context_name]
        response_type = 'videoslist'
        if context_id:
            base_path.append(context_id)

        # enum order: AZ|ZA|Suggested|Year
        # sort order the "mylist" is supported only in US country, the only way to query is use 'az'
        sort_order_types = ['az', 'za', 'su', 'yr'] if context_name != 'mylist' else ['az', 'az']
        req_sort_order_type = sort_order_types[
            int(G.ADDON.getSettingInt('menu_sortorder_' + menu_data.get('initial_menu_id', menu_data['path'][1])))
        ]
        base_path.append(req_sort_order_type)
        _base_path = list(base_path)
        _base_path.append(RANGE_PLACEHOLDER)
        if not menu_data.get('query_without_reference', False):
            _base_path.append('reference')
        paths = (build_paths(_base_path, VIDEO_LIST_PARTIAL_PATHS) +
                 [base_path[:-1] + [['id', 'name', 'requestId', 'trackIds']]])

        length_params = [response_type, ['videos']]
        if context_name in self.refused_sorted_fields:
            path_response = self._sorted_list_website_fields(base_path, length_params,
                                                             perpetual_range_start, context_id, None)
        else:
            try:
                path_response = self.nfsession.perpetual_path_request(paths, length_params,
                                                                      perpetual_range_start)
            except req_exceptions.HTTPError as exc:
                status_code = getattr(exc.response, 'status_code', None)
                if not graphql_params.is_old_api_unavailable(exc):
                    raise
                self.refused_sorted_fields.add(context_name)
                path_response = self._sorted_list_website_fields(base_path, length_params,
                                                                 perpetual_range_start, context_id,
                                                                 status_code)
        if path_response is None:
            raise InvalidVideoListTypeError(f'No list available for {context_id}')
        return VideosList(path_response, [context_name, context_id])

    @cache_utils.cache_output(cache_utils.CACHE_SUPPLEMENTAL, identify_append_from_kwarg_name='supplemental_type',
                              ignore_self_class=True)
    def req_video_list_supplemental(self, videoid, supplemental_type):
        """Retrieve a video list of supplemental type videos"""
        if videoid.mediatype not in (common.VideoId.SHOW, common.VideoId.MOVIE):
            raise InvalidVideoId(f'Cannot request video list supplemental for {videoid}')
        LOG.debug('Requesting video list supplemental of type "{}" for {}', supplemental_type, videoid)
        if supplemental_type == SUPPLEMENTAL_TYPE_TRAILERS:
            try:
                trailer_list = self._req_video_list_supplemental_graphql(videoid)
                if trailer_list.videos:
                    return trailer_list
                LOG.warn('Website GraphQL returned no trailers for {}', videoid)
                return trailer_list
            except (APIError, KeyError, TypeError, ValueError, req_exceptions.RequestException) as exc:
                LOG.warn('Website trailer collection lookup failed for {} ({}), trying title page fallback',
                         videoid, type(exc).__name__)
                return self._req_video_list_supplemental_title_page(videoid)

        path = build_paths(
            ['videos', videoid.value, supplemental_type, {"from": 0, "to": 35}], TRAILER_PARTIAL_PATHS
        )
        parent_metadata = {'loaded': False, 'value': None}

        def _get_parent_metadata():
            if not parent_metadata['loaded']:
                parent_metadata['loaded'] = True
                parent_metadata['value'] = self._metadata_for_video(videoid.value, 'Parent supplemental')
            return parent_metadata['value']

        def _inherit_parent_metadata(video_list):
            metadata_video = _get_parent_metadata()
            if metadata_video:
                for supplemental_id, supplemental_video in video_list.videos.items():
                    normalize_metadata_references(video_list.data, supplemental_id, metadata_video, supplemental_video)
            return video_list

        def _empty_fallback():
            return SimpleNamespace(
                perpetual_range_selector=None,
                videos=OrderedDict(),
                artitem=None,
                contained_titles=[],
                component_summary={})

        def _title_page_fallback():
            trailer_list = self._req_video_list_supplemental_title_page(videoid)
            return _inherit_parent_metadata(trailer_list) if trailer_list.videos else _empty_fallback()
        try:
            path_response = self.nfsession.path_request(path)
            trailer_list = VideoListSupplemental(path_response, 'videos', videoid.value, supplemental_type)
            if trailer_list.videos:
                return _inherit_parent_metadata(trailer_list)
            LOG.warn('Trailer supplemental response was empty for {}, trying title page fallback', videoid)
            return _title_page_fallback()
        except req_exceptions.HTTPError as exc:
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('Trailer supplemental path returned 404 for {}, trying title page fallback', videoid)
            return _title_page_fallback()

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_from_kwarg_name='videoid',
                              ttl=900, ignore_self_class=True)
    def req_similar_video_list(self, videoid):
        """Retrieve the titles the website suggests next to a video"""
        similar_ids = self._similar_video_ids(videoid)
        if not similar_ids:
            raise InvalidVideoListTypeError(f'No similar titles for {videoid}')
        try:
            return self._similar_video_list_graphql(similar_ids)
        except (req_exceptions.RequestException, APIError, KeyError, TypeError,
                ValueError) as exc:
            LOG.warn('The suggested titles of {} are not available through GraphQL ({}), '
                     'reading them the previous way', videoid, type(exc).__name__)
        return self.req_video_list_chunked(
            chunked_video_list=[[str(video_id) for video_id in similar_ids]])

    def _similar_video_ids(self, videoid):
        """The website reads the suggestions out of the detail of the video"""
        video_id = int(videoid.value)
        detail_data = self._post_graphql(
            'DetailModal',
            graphql_params.detail_modal_variables(video_id),
            GRAPHQL_OP_DETAIL_MODAL)
        entity = (detail_data.get('unifiedEntities') or [None])[0] or {}
        similar_ids = []
        for similar in entity.get('similars') or []:
            similar_id = (similar or {}).get('videoId')
            if similar_id and similar_id != video_id and similar_id not in similar_ids:
                similar_ids.append(similar_id)
        LOG.info('SIMILARS: the video {} suggests {} titles', video_id, len(similar_ids))
        return similar_ids

    def _similar_video_list_graphql(self, similar_ids):
        videos = OrderedDict()
        nodes_by_id = {}
        # The website asks a few titles at time: a long list (the viewing history has up to 100) is
        # asked 25 at time, a refused batch (e.g. a title no longer on Netflix) is split to skip it
        for start in range(0, len(similar_ids), VIDEOS_BY_ID_BATCH):
            self._videos_by_id_nodes(similar_ids[start:start + VIDEOS_BY_ID_BATCH], nodes_by_id)
        for similar_id in similar_ids:
            item = _similar_node_to_item(nodes_by_id.get(str(similar_id), {}))
            if item:
                videos[item[0]] = item[1]
        if not videos:
            raise InvalidVideoListTypeError('No suggested titles returned')
        # The posters of the whole list in one request, /metadata only for a title left without
        self.apply_graphql_posters(videos)
        return CustomVideoList({'videos': videos})

    def _videos_by_id_nodes(self, video_ids, nodes_by_id, depth=0):
        """Add to nodes_by_id the GraphQL nodes of the videos; a refused or empty batch is split in two"""
        try:
            data = self._post_graphql(
                'VideoDetailsModalSimilars',
                {
                    'artworkContext': {},
                    'isKids': G.LOCAL_DB.get_profile_config('isKids', False),
                    'opaqueImageFormat': 'JPG',
                    'provideCanonicalEntityView': True,
                    'videoIds': video_ids,
                    # The query of 12/2026 asks the ids as 'ids' and answers 'entities'
                    'ids': [str(video_id) for video_id in video_ids]
                },
                GRAPHQL_OP_DETAIL_MODAL_SIMILARS)
            nodes = [node for node in data.get('entities') or data.get('videos') or []
                     if isinstance(node, dict) and node.get('videoId')]
        except APIError as exc:
            LOG.debug('VIDEOS BY ID: {} ids refused ({})', len(video_ids), exc)
            nodes = []
        if not nodes and len(video_ids) > 1 and depth < 5:
            half = len(video_ids) // 2
            self._videos_by_id_nodes(video_ids[:half], nodes_by_id, depth + 1)
            self._videos_by_id_nodes(video_ids[half:], nodes_by_id, depth + 1)
            return
        if not nodes:
            LOG.warn('VIDEOS BY ID: no data for {}', video_ids)
        for node in nodes:
            nodes_by_id[str(node['videoId'])] = node

    def apply_graphql_posters(self, videos):
        """Give their poster (the portrait title art, GraphQL) to the videos {id: video} in one request
        for 50 titles; returns the ids that got it, the others keep the backup way (/metadata)"""
        if not videos:
            return set()
        try:
            posters = self.nfsession.graphql_title_posters(list(videos))
        except Exception as exc:  # pylint: disable=broad-except
            LOG.warn('POSTERS: not read ({}), the titles keep the backup way', type(exc).__name__)
            return set()
        done = set()
        for video_id, url in posters.items():
            if video_id in videos and isinstance(videos[video_id], dict):
                videos[video_id].setdefault('boxarts', {})[ART_SIZE_POSTER] = {'jpg': {'value': {'url': url}}}
                done.add(video_id)
        return done

    def _req_video_list_supplemental_graphql(self, videoid):
        """Load the website's ordered Trailers & More collection."""
        video_id = int(videoid.value)
        detail_data = self._post_graphql(
            'DetailModal',
            graphql_params.detail_modal_variables(video_id),
            GRAPHQL_OP_DETAIL_MODAL)
        entity = (detail_data.get('unifiedEntities') or [None])[0] or {}
        edges = common.get_path_safe(['supplementalVideosList', 'edges'], entity, False, [])
        trailer_ids = []
        for edge in edges:
            node = edge.get('node') or edge
            trailer_id = node.get('videoId')
            if trailer_id and trailer_id not in trailer_ids:
                trailer_ids.append(trailer_id)
        if not trailer_ids:
            return self._empty_supplemental_list()

        trailer_data = self._post_graphql(
            'DetailModalTrailers',
            {
                'artworkContext': {},
                'opaqueImageFormat': 'WEBP',
                'provideCanonicalEntityView': True,
                'videoIds': trailer_ids
            },
            GRAPHQL_OP_DETAIL_MODAL_TRAILERS)
        nodes_by_id = {
            str(node.get('videoId')): node
            for node in trailer_data.get('videos') or []
            if isinstance(node, dict) and node.get('videoId')
        }
        videos = OrderedDict()
        for trailer_id in trailer_ids:
            item = _supplemental_node_to_item(nodes_by_id.get(str(trailer_id), {}))
            if item:
                videos[item[0]] = item[1]
        trailer_list = CustomVideoList({'videos': videos})
        trailer_list.is_supplemental_type = True
        trailer_list.component_summary = {}
        LOG.debug('Website GraphQL returned {} trailers for {}', len(videos), videoid)
        return trailer_list

    def _req_video_list_supplemental_title_page(self, videoid):
        try:
            response = self.nfsession.session.get(
                NETFLIX_TITLE_URL.format(videoid.value),
                headers={
                    'Accept': 'text/html,application/xhtml+xml,application/xml',
                    'User-Agent': common.get_user_agent(enable_android_mediaflag_fix=True)
                },
                timeout=8)
            response.raise_for_status()
            react_context = website.extract_json(response.content, 'reactContext')
        except (req_exceptions.RequestException, WebsiteParsingError) as exc:
            LOG.warn('Title page trailer fallback failed for {} ({})', videoid, type(exc).__name__)
            return self._empty_supplemental_list()
        graphql_data = _title_page_graphql_data(response.content, react_context)
        videos = _supplemental_videos_from_graphql_cache(graphql_data, videoid.value)
        if not videos:
            LOG.warn('No title page supplemental videos found for {}', videoid)
            return self._empty_supplemental_list()
        LOG.debug('Title page trailer fallback found {} supplemental videos for {}', len(videos), videoid)
        trailer_list = CustomVideoList({'videos': videos})
        trailer_list.is_supplemental_type = True
        trailer_list.component_summary = {}
        return trailer_list

    @staticmethod
    def _empty_supplemental_list():
        trailer_list = CustomVideoList({'videos': OrderedDict()})
        trailer_list.is_supplemental_type = True
        trailer_list.component_summary = {}
        return trailer_list

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_from_kwarg_name='chunked_video_list',
                              ttl=900, ignore_self_class=True)
    def req_video_list_chunked(self, chunked_video_list, perpetual_range_selector=None):
        """Retrieve a video list which contains the video ids specified"""
        if not any(isinstance(item, list) for item in chunked_video_list):
            raise InvalidVideoListTypeError('The chunked_video_list not contains a list of a list of videoids')
        all_ids = [int(video_id) for videoids_list in chunked_video_list for video_id in videoids_list
                   if str(video_id).isdigit()]
        try:
            video_list = self._similar_video_list_graphql(all_ids)
            if perpetual_range_selector:
                video_list.data.update(perpetual_range_selector)
            return video_list
        except (InvalidVideoListTypeError, APIError, KeyError, TypeError, ValueError,
                req_exceptions.RequestException) as exc:
            LOG.warn('Video list of {} ids not available through GraphQL ({}), asking the previous way',
                     len(all_ids), type(exc).__name__)
        merged_response = {}
        for videoids_list in chunked_video_list:
            path = build_paths(['videos', videoids_list], VIDEO_LIST_PARTIAL_PATHS)
            path_response = self.nfsession.path_request(path)
            common.merge_dicts(path_response, merged_response)

        if perpetual_range_selector:
            merged_response.update(perpetual_range_selector)
        return CustomVideoList(merged_response)

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_from_kwarg_name='search_term',
                              ttl=3600, ignore_self_class=True)
    def req_search_suggestion_collections(self, search_term):
        """Return the collections the website suggests for a search term"""
        data = self._post_graphql('SearchPageQueryResults',
                                  _search_graphql_variables(search_term),
                                  GRAPHQL_OP_SEARCH)
        collections = []
        seen = set()
        for section in ((data.get('page') or {}).get('sections') or {}).get('edges') or []:
            entities = (section.get('node') or {}).get('entities') or {}
            for edge in _iter_graphql_edges(entities):
                node = edge.get('node') or {}
                entity_id = node.get('suggestionEntityId') or ''
                if not entity_id.startswith('Collection:') or entity_id in seen:
                    continue
                seen.add(entity_id)
                collections.append({'id': entity_id,
                                    'name': node.get('displayString') or entity_id})
        LOG.info('SEARCH COLLECTIONS: "{}" suggests {} collections', search_term, len(collections))
        if not collections:
            raise InvalidVideoListTypeError(f'No collections suggested for "{search_term}"')
        return collections

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, identify_from_kwarg_name='entity_id',
                              ttl=900, ignore_self_class=True)
    def req_search_entity_video_list(self, entity_id, display_string, query_string):
        """Retrieve the videos of a collection the way the website asks them"""
        videos = OrderedDict()
        end_cursor = None
        while True:
            data = self._post_graphql(
                'SearchPageEntityResults',
                _search_entity_graphql_variables(entity_id, display_string, query_string, end_cursor),
                GRAPHQL_OP_SEARCH_ENTITY)
            connection = {}
            for section in ((data.get('page') or {}).get('sections') or {}).get('edges') or []:
                node = section.get('node') or {}
                if node.get('entities'):
                    connection = node['entities']
                    break
            previous_count = len(videos)
            for edge in _iter_graphql_edges(connection):
                item = _search_graphql_node_to_item(edge.get('node') or {})
                if item:
                    videos.setdefault(item[0], item[1])
            page_info = connection.get('pageInfo') or {}
            if (not page_info.get('hasNextPage') or not page_info.get('endCursor')
                    or len(videos) == previous_count):
                break
            end_cursor = page_info['endCursor']
        LOG.info('COLLECTION: {} ({}) holds {} videos', display_string, entity_id, len(videos))
        if not videos:
            raise InvalidVideoListTypeError(f'No videos available in {entity_id}')
        return CustomVideoList({'videos': videos})

    def req_video_list_search(self, search_term, perpetual_range_start=None):
        """Retrieve a video list by search term"""
        LOG.debug('Requesting video list by search term "{}"', search_term)
        return self._req_video_list_search_graphql(search_term)

    def _req_video_list_search_graphql(self, search_term):
        data = self._post_graphql(
            'SearchPageQueryResults',
            _search_graphql_variables(search_term),
            GRAPHQL_OP_SEARCH)
        videos = OrderedDict()
        path_response = {'videos': videos}
        page = data.get('page') or {}
        sections = (page.get('sections') or {}).get('edges') or []
        for section in sections:
            section_node = section.get('node') or {}
            # The results come in the gallery, the search can add rows of related titles too
            if section_node.get('__typename') not in ('PinotGallerySection', 'PinotCarouselSection'):
                continue
            entities = (section_node.get('entities') or {}).get('edges') or []
            for entity_edge in entities:
                item = _search_graphql_node_to_item(entity_edge.get('node') or {})
                if item:
                    video_id, video_data = item
                    videos.setdefault(video_id, video_data)
        self._enrich_search_video_list(path_response)
        LOG.debug('GraphQL search returned {} video results for "{}"', len(videos), search_term)
        return CustomVideoList(path_response)

    def _enrich_search_video_list(self, path_response):
        """The info of the found titles: the GraphQL detail (plot, cast, year), /metadata only for a title
        without its poster, the public title page only for a title still without its cast"""
        videos = path_response.get('videos') or {}
        video_ids = list(videos)[:SEARCH_TITLE_PAGE_METADATA_LIMIT]
        if not video_ids:
            return
        metadata_by_video = {video_id: {} for video_id in video_ids}
        try:
            metadata_request = self._prepare_metadata_request()
        except Exception as exc:  # pylint: disable=broad-except
            LOG.debug('Search metadata request setup failed ({})', type(exc).__name__)
            metadata_request = None
        # The missing posters in one GraphQL request, /metadata stays the backup for a title left without
        self.apply_graphql_posters(
            {video_id: videos[video_id] for video_id in video_ids
             if not common.get_path_safe(['boxarts', ART_SIZE_POSTER, 'jpg', 'value', 'url'], videos[video_id])})
        if metadata_request:
            need_poster = {
                video_id: not common.get_path_safe(['boxarts', ART_SIZE_POSTER, 'jpg', 'value', 'url'],
                                                   videos[video_id])
                for video_id in video_ids}
            max_workers = min(SEARCH_TITLE_PAGE_METADATA_WORKERS, len(video_ids))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(self._metadata_for_video_from_request, video_id, metadata_request,
                                    need_poster[video_id]): video_id
                    for video_id in video_ids
                }
                for future in as_completed(futures):
                    try:
                        metadata_by_video[futures[future]] = future.result()
                    except Exception as exc:  # pylint: disable=broad-except
                        LOG.debug('Search metadata worker failed ({})', type(exc).__name__)
            LOG.debug('SEARCH: {} titles, {} asked for their poster', len(video_ids), sum(need_poster.values()))
        # Only the titles the detail left without cast go to their public title page
        self._enrich_search_title_page_metadata(metadata_by_video)
        for video_id in video_ids:
            metadata = metadata_by_video[video_id]
            video = _merge_search_metadata_video(videos[video_id], metadata)
            videos[video_id] = video
            normalize_metadata_references(path_response, video_id, metadata, video)

    def _enrich_search_title_page_metadata(self, metadata_by_video):
        video_ids = [
            video_id
            for video_id, metadata_video in metadata_by_video.items()
            if not _metadata_has_reference_names(metadata_video)
        ][:SEARCH_TITLE_PAGE_METADATA_LIMIT]
        if not video_ids:
            return
        max_workers = min(SEARCH_TITLE_PAGE_METADATA_WORKERS, len(video_ids))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_by_video_id = {
                executor.submit(_search_title_page_metadata, video_id): video_id
                for video_id in video_ids
            }
            for future in as_completed(future_by_video_id):
                video_id = future_by_video_id[future]
                try:
                    title_page_metadata = future.result()
                except Exception as exc:  # pylint: disable=broad-except
                    LOG.debug('Search title page metadata failed for {} ({})', video_id, type(exc).__name__)
                    continue
                metadata_by_video[video_id] = _merge_title_page_metadata(
                    metadata_by_video.get(video_id), title_page_metadata)

    def _prepare_metadata_request(self):
        # Resolve DB-backed auth/profile state before worker threads start. The add-on's
        # shared SQLite connection and requests session are not safe for concurrent use.
        endpoint_conf = ENDPOINTS['metadata']
        _, headers, params = self.nfsession._prepare_request_properties(  # pylint: disable=protected-access
            endpoint_conf, {'params': {}})
        request_headers = dict(self.nfsession.session.headers)
        request_headers.update(headers)
        # Stored Netflix cookies use PickleableCookieJar (a plain CookieJar),
        # which has no .copy() method. Clone it into RequestsCookieJar so a
        # missing method cannot disable all list/search metadata enrichment.
        request_cookies = requests.cookies.merge_cookies(
            requests.cookies.RequestsCookieJar(), self.nfsession.session.cookies)
        api_url = G.LOCAL_DB.get_value('api_endpoint_url', table=TABLE_SESSION)
        # The GraphQL detail is asked the same way, everything is resolved here, before the threads
        graphql_headers = dict(self.nfsession.session.headers)
        graphql_headers.update(_graphql_headers())
        graphql_params.resolve_operation_id('DetailModal', GRAPHQL_OP_DETAIL_MODAL)
        return SimpleNamespace(
            url=f"{api_url.rstrip('/')}{endpoint_conf['address']}",
            headers=request_headers,
            params=params,
            cookies=request_cookies,
            graphql=SimpleNamespace(url=GRAPHQL_URL, headers=graphql_headers, cookies=request_cookies))

    @staticmethod
    def _metadata_for_video_from_request(video_id, metadata_request, need_poster=False):
        """The info of a title: the GraphQL detail first, /metadata when it fails

        The detail has no portrait poster: when the poster is needed /metadata is asked first, it has
        the info too, so a title costs one request; the detail fills only what /metadata lacks"""
        if need_poster:
            old_metadata = DirectoryPathRequests._old_metadata_from_request(video_id, metadata_request)
            if old_metadata and (old_metadata.get('synopsis') or old_metadata.get('regularSynopsis')):
                return old_metadata
            metadata = DirectoryPathRequests._graphql_metadata_from_request(video_id, metadata_request)
            if metadata and old_metadata:
                return dict(metadata, **{key: value for key, value in old_metadata.items() if value})
            return metadata or old_metadata
        metadata = DirectoryPathRequests._graphql_metadata_from_request(video_id, metadata_request)
        return metadata or DirectoryPathRequests._old_metadata_from_request(video_id, metadata_request)

    @staticmethod
    def _graphql_metadata_from_request(video_id, metadata_request):
        graphql_request = getattr(metadata_request, 'graphql', None)
        if not graphql_request or not str(video_id).isdigit():
            return {}
        try:
            response = requests.post(
                graphql_request.url,
                json=graphql_detail_payload(video_id),
                headers=graphql_request.headers,
                cookies=graphql_request.cookies,
                timeout=(2, 6))
            response.raise_for_status()
            data = response.json() if response.content else {}
            if data.get('errors'):
                raise APIError(data['errors'][0].get('message'))
            entities = (data.get('data') or {}).get('unifiedEntities') or [None]
            return detail_entity_to_metadata(entities[0])
        except (APIError, KeyError, TypeError, ValueError, req_exceptions.RequestException) as exc:
            LOG.debug('GraphQL detail of {} not available ({})', video_id, type(exc).__name__)
            return {}

    @staticmethod
    def _old_metadata_from_request(video_id, metadata_request):
        if not getattr(metadata_request, 'url', None):
            return {}
        try:
            params = dict(metadata_request.params)
            params.update({'movieid': video_id, '_': int(time.time() * 1000)})
            response = requests.get(
                metadata_request.url,
                headers=metadata_request.headers,
                params=params,
                cookies=metadata_request.cookies,
                timeout=(2, 4))
            response.raise_for_status()
            metadata_data = response.json() if response.content else {}
            return metadata_data.get('video') or {}
        except (MetadataNotAvailable, KeyError, TypeError, ValueError, req_exceptions.RequestException):
            LOG.debug('Search metadata enrichment skipped for video {}', video_id)
            return {}

    def graphql_video_metadata(self, video_id):
        """The GraphQL detail of a title in the shape of /metadata, {} when not available"""
        try:
            data = self._post_graphql('DetailModal', graphql_params.detail_modal_variables(int(video_id)),
                                      GRAPHQL_OP_DETAIL_MODAL)
            return detail_entity_to_metadata((data.get('unifiedEntities') or [None])[0])
        except (APIError, KeyError, TypeError, ValueError, req_exceptions.RequestException) as exc:
            LOG.debug('GraphQL detail of {} not available ({})', video_id, type(exc).__name__)
            return {}

    def _metadata_for_video(self, video_id, context):
        metadata = self.graphql_video_metadata(video_id)
        if metadata:
            return metadata_with_title_page_fallback(video_id, metadata)
        try:
            metadata_data = self.nfsession.get_safe(
                endpoint='metadata',
                params={'movieid': video_id, '_': int(time.time() * 1000)})
            return metadata_with_title_page_fallback(video_id, metadata_data.get('video') or {})
        except (MetadataNotAvailable, KeyError, TypeError, req_exceptions.RequestException):
            LOG.warn('{} metadata enrichment skipped for video {}', context, video_id)
            return metadata_with_title_page_fallback(video_id)

    def req_subgenres(self, genre_id):
        """Retrieve sub-genres for the given genre"""
        LOG.debug('Requesting sub-genres of the genre {}', genre_id)
        try:
            return SubgenreList(self._graphql_subgenres_response([genre_id]))
        except (InvalidVideoListTypeError, APIError, KeyError, TypeError, ValueError,
                req_exceptions.RequestException) as exc:
            LOG.warn('SUBGENRES: GetGenreSubgenres failed for {} ({}), asking the previous way',
                     genre_id, type(exc).__name__)
        path = [['genres', genre_id, 'subgenres', {'from': 0, 'to': 47}, ['id', 'name']]]
        path_response = self.nfsession.path_request(path)
        return SubgenreList(path_response)

    def _graphql_subgenres_response(self, genre_ids):
        """The sub-genres of genres the way the website menu asks them, shaped as the previous response"""
        subgenres = OrderedDict()
        for genre_id in genre_ids:
            data = self._post_graphql('GetGenreSubgenres',
                                      graphql_params.genre_subgenres_variables(genre_id),
                                      GRAPHQL_OP_GENRE_SUBGENRES)
            for category in data.get('navigationMenuCategories') or []:
                for subgenre in (category or {}).get('subGenres') or []:
                    sub_id = str((subgenre or {}).get('id') or '')
                    sub_id = sub_id[len('genre-'):] if sub_id.startswith('genre-') else sub_id
                    if not sub_id.isdigit() or not subgenre.get('title'):
                        continue
                    subgenres.setdefault(sub_id, subgenre['title'])
        if not subgenres:
            raise InvalidVideoListTypeError(f'No sub-genres for {genre_ids}')
        LOG.info('SUBGENRES: {} sub-genres for {}', len(subgenres), genre_ids)
        items = OrderedDict(
            (str(index), {'id': _value(int(sub_id)), 'name': _value(title)})
            for index, (sub_id, title) in enumerate(subgenres.items()))
        return {'genres': {str(genre_ids[0]): {'subgenres': items}}}

    def req_genres_menu(self):
        """The genres of the website menu: the ones of TV shows and of movies"""
        return SubgenreList(self._graphql_subgenres_response(['83', '34399']))

    def req_datatype_video_list_full(self, context_name, switch_profiles=False):
        """
        Retrieve the FULL video list for a context name (no limits to the number of path requests)
        contains only minimal video info
        """
        LOG.debug('Requesting the full video list for {}', context_name)
        if context_name == 'mylist' and not switch_profiles:
            return self._browser_mylist_video_list()
        if context_name == 'mylist':
            try:
                return self._graphql_mylist_of_sync_profile()
            except (InvalidVideoListTypeError, APIError, WebsiteParsingError, KeyError, TypeError, ValueError,
                    req_exceptions.RequestException) as exc:
                LOG.warn('MY LIST: the My List of the sync profile is not available through GraphQL ({}), '
                         'asking the previous way', type(exc).__name__)

        paths = (build_paths([context_name, 'az', RANGE_PLACEHOLDER], VIDEO_LIST_BASIC_PARTIAL_PATHS) +
                 [[context_name, ['id', 'name', 'requestId', 'trackIds']]])
        call_args = {
            'paths': paths,
            'length_params': ['stdlist', [context_name, 'az']],
            'perpetual_range_start': None,
            'request_size': PATH_REQUEST_SIZE_MAX,
            'no_limit_req': True
        }
        if switch_profiles:
            # Used only with library auto-update with the sync with Netflix "My List" enabled.
            # It may happen that the user browses the frontend with a different profile used by library sync,
            # and it could cause a wrong query request to nf server.
            # So we try to switch the profile, get My List items and restore previous
            # active profile in a "single call" to try perform the operations in a faster way.
            path_response = self.nfsession.perpetual_path_request_switch_profiles(**call_args)
        else:
            path_response = self.nfsession.perpetual_path_request(**call_args)
        return None if not path_response else VideoListSorted(path_response, context_name, None, 'az')

    def req_datatype_video_list_byid(self, video_ids, custom_partial_paths=None):
        """Retrieve a video list which contains the specified by video ids and return a CustomVideoList object"""
        LOG.debug('Requesting a video list for {} videos', video_ids)
        if not custom_partial_paths:
            try:
                return self._similar_video_list_graphql([int(video_id) for video_id in video_ids])
            except (InvalidVideoListTypeError, APIError, KeyError, TypeError, ValueError,
                    req_exceptions.RequestException) as exc:
                LOG.warn('The video list of {} videos is not available through GraphQL ({}), '
                         'asking the previous way', len(video_ids), type(exc).__name__)
        paths = build_paths(['videos', video_ids],
                            custom_partial_paths if custom_partial_paths else VIDEO_LIST_PARTIAL_PATHS)
        try:
            path_response = self.nfsession.path_request(paths)
            return CustomVideoList(path_response)
        except req_exceptions.HTTPError as exc:
            status_code = getattr(exc.response, 'status_code', None)
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('The video list of {} videos was refused ({}), asking it through GraphQL',
                     len(video_ids), status_code)
        try:
            return self._similar_video_list_graphql([int(video_id) for video_id in video_ids])
        except (InvalidVideoListTypeError, APIError, KeyError, TypeError, ValueError,
                req_exceptions.RequestException) as exc:
            LOG.warn('Falling back to metadata video list ({})', type(exc).__name__)
        videos = OrderedDict()
        for video_id in video_ids:
            metadata_video = self._metadata_for_video(str(video_id), 'Video id list')
            if metadata_video:
                videos[str(video_id)] = _metadata_video_to_item(str(video_id), metadata_video)
        return CustomVideoList({'videos': videos})

    @cache_utils.cache_output(cache_utils.CACHE_COMMON, fixed_identifier='lolomo_category',
                              identify_append_from_kwarg_name='category_name', ignore_self_class=True)
    def req_lolomo_category(self, category_name):
        """Retrieve LoLoMo by category lists"""
        LOG.debug('Requesting LoLoMo "{}" category lists', category_name)
        try:
            return self._req_browser_lolomo_category(category_name)
        except req_exceptions.HTTPError as exc:
            if not graphql_params.is_old_api_unavailable(exc):
                raise
            LOG.warn('Falling back to current LoCo rows for LoLoMo category after pathEvaluator {}', getattr(exc.response, 'status_code', None))
            return self._current_lolomo_category(category_name)
