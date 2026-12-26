# -*- coding: utf-8 -*-
"""
    Copyright (C) 2017 Sebastian Golasch (plugin.video.netflix)
    The persisted GraphQL operations of the website and the variables it sends with them

    SPDX-License-Identifier: MIT
    See LICENSES/MIT.md for more information.
"""
import copy
import json
import re
import threading

from resources.lib.database.db_utils import TABLE_SESSION
from resources.lib.globals import G
from resources.lib.utils.logging import LOG

# The persisted query ids of the website client (akiraClient bundle of 2026-11-30, build vf7eddfd4).
# An id changes whenever Netflix changes the text of its query, then the variables below have to
# follow the variable definitions of the new query, a non-null one left out fails the whole request.
OP_CAROUSEL_PAGE = 'ce5560f4-ec0f-4bf0-b52f-4df8f8d413f4'
OP_FETCH_MORE_SECTIONS = 'f8743514-47ad-4489-a879-6dc8118c067b'
OP_DETAIL_MODAL = 'd0865001-118d-438b-a55b-d5df78963df2'
OP_DETAIL_MODAL_TRAILERS = '3fee5422-7420-4f7b-83c2-9b75ba6dae68'
OP_DETAIL_MODAL_SIMILARS = '7da3aa45-6418-40ec-85f0-292b8824df7a'
OP_SEASONS = 'dbc3b274-d4f9-4811-aaf1-d082d3b936f2'
OP_EPISODES = '6cd10540-2b8c-47a9-adfb-2517c8c79286'
OP_SEARCH = 'cb5322e8-752f-4856-97b1-57028cdf4f3f'
OP_SEARCH_ENTITY = '3896c209-2004-4c61-abed-c32c772325ea'
OP_PROFILES_SUMMARY = '2d907549-08ae-495b-a2c8-6777d38e9e0f'
OP_ADD_TO_PLAYLIST = '5426b5a2-bb59-4b4a-a1f1-d04290c1160f'
OP_REMOVE_FROM_PLAYLIST = '480bd380-1207-41b6-ae7e-85471893cfc0'
OP_ADD_REMINDER = 'fbda616f-d7e0-4068-a88a-d3d5ff3c9301'
OP_REMOVE_REMINDER = 'ea8643e4-52ee-483d-b5be-85544837bb32'
OP_REMOVE_FROM_CONTINUE_WATCHING = 'be9e05b8-229b-4b3e-89b2-0db8681718e1'
OP_SET_THUMB_RATING = '699dce5b-9632-493d-9b6a-5b2713c4769a'
# A page of rows of a category: 'genre-<id>' (the genre pages, TV shows 83, movies 34399),
# 'comingSoon' (New & Popular), None (home)
OP_GET_BROWSE_PAGE = '043926fc-d6f9-45ba-8d28-1f4471f44802'
OP_GENRE_SUBGENRES = '563f7889-6145-41c4-a335-d3928c9edabd'
# videos(videoIds) with title, synopsis and box art: the query of the similar titles of the detail
OP_VIDEOS_BY_ID = '7da3aa45-6418-40ec-85f0-292b8824df7a'
CATEGORY_NEW_AND_POPULAR = 'comingSoon'
# The header of the website: profiles and the notifications of the bell (new arrivals, available now)
OP_GET_HEADER = 'a78099e7-2082-4d7c-a2d1-3b051016c8d7'
# The search page before anything is typed (the popular searches)
OP_SEARCH_PRE_QUERY = 'dc795766-ffc0-4668-829e-1036813efdd6'
# What the player asks before starting: resume point, runtime and the logical end (where the credits start)
# The metadata of the website player: the title, its seasons and episodes, the resume point, the skip
# markers (recap, intro) and the logical end (the credits) of the played video
OP_PLAYER_METADATA = '0984fd4a-29bc-473d-86f7-297eb369ff55'
# The track ids of the player: the next episode and its episode selector
OP_PLAYER_TRACK_IDS = 'ba7d862d-2609-483d-824e-aed34769f113'
# Operations of the account site (www.netflix.com/graphql), read from its clients (accountClient,
# MfaStandaloneClient, viewingAndRatingActivityClient). They are asked with their own ids: a name
# can be the one of a different query of the member site (ViewingHistoryPaginated is)
OP_SAVE_MATURITY_RATINGS = '50b0933f-da78-461e-b2fb-35b2d0de823b'
OP_ACCOUNT_VIEWING_HISTORY = 'd17f5a15-6eff-464c-8099-1a1fe5a4d82c'
# The art the website player shows on pause, for any list of video ids: its title art is the
# portrait VERTICAL_STORY_ART, the poster of the titles that do not come from a row
OP_PAUSE_ADS_ARTWORK = '2c0e654e-eb67-4c02-9507-c15a8a6de3af'
# Account site (viewingAndRatingActivityClient): sent to the account gateway, ids not resolved
OP_ACCOUNT_RATING_HISTORY = '208eaf7d-ac76-4e64-ad6f-051c5b73ae31'
OP_HIDE_TITLE_VIEWING = '573bcc5d-b976-4302-8b57-c3f99479532d'
OP_HIDE_ALL_VIEWINGS = '10977669-9ba3-49f3-9786-cd9e5e2acbd9'
# Member site (akiraClient)
OP_ADD_ROLLING_REMINDERS = 'cb703c31-6551-43c6-b611-dffb12020f52'
OP_REMOVE_ROLLING_REMINDERS = '366a858d-002e-478b-acdb-0773b3f37fab'
OP_MARK_NOTIFICATIONS_READ = 'dbe357c7-20a6-4e87-a376-5862ae72e70f'
OP_REMOVE_FROM_CONTINUE_ENGAGING = 'fde9b7cc-e085-4210-9dad-3190081bcc41'
OP_PLAYBACK_START_DATA = '6a8db9cc-c6a9-4aa1-96f9-66c0af614830'

# The ids above are only the fallback: at every refresh of the session data the add-on reads the
# persisted ids out of the scripts the website itself loads (see update_from_page), so a new build
# of the website does not break the requests as long as the variables of the queries stay the same
BUNDLE_URL_RES = (
    # The website client of the member pages (browse, title, search)
    re.compile(r'https:(?://|\\x2F\\x2F)assets\.nflxext\.com(?:/|\\x2F)[\w./\\-]*?akiraClient\.[0-9a-f]{8,}\.js'),
    # The CLCS client of the sign in pages
    re.compile(r'https:(?://|\\x2F\\x2F)assets\.nflxext\.com(?:/|\\x2F)[\w./\\-]*?/clcs/[\w/-]*?client\.[0-9a-f]{8,}\.js'),
)
_DOCUMENT_RE = re.compile(
    r'__meta__:\{q:"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"\},kind:"Document",'
    r'definitions:\[\{kind:"OperationDefinition",operation:"(?:query|mutation)",name:\{kind:"Name",value:"(\w+)"\}')
_DB_KEY = 'graphql_persisted_ops'
_LOCK = threading.Lock()
# {'bundles': [bundle urls], 'ops': {operation name: id}}
_DISCOVERED = None


def parse_bundle_operations(script):
    """Return {operation name: persisted id} of a website script, the names with more ids are left out"""
    found = {}
    for match in _DOCUMENT_RE.finditer(script):
        found.setdefault(match.group(2), set()).add(match.group(1))
    return {name: ids.pop() for name, ids in found.items() if len(ids) == 1}


def _load_discovered():
    global _DISCOVERED  # pylint: disable=global-statement
    if _DISCOVERED is None:
        try:
            _DISCOVERED = json.loads(G.LOCAL_DB.get_value(_DB_KEY, '', table=TABLE_SESSION) or '{}')
        except Exception:  # pylint: disable=broad-except
            _DISCOVERED = {}
        if not isinstance(_DISCOVERED, dict):
            _DISCOVERED = {}
    return _DISCOVERED


def update_from_page(page, user_agent=None):
    """Read the persisted ids out of the website scripts a page loads, a script is downloaded once"""
    text = page.decode('utf-8', 'replace') if isinstance(page, bytes) else str(page or '')
    urls = []
    for bundle_re in BUNDLE_URL_RES:
        for match in bundle_re.finditer(text):
            url = match.group(0).replace('\\x2F', '/')
            if url not in urls:
                urls.append(url)
    if not urls:
        return
    with _LOCK:
        discovered = _load_discovered()
        known = discovered.get('bundles') or []
        new_urls = [url for url in urls if url not in known]
        if not new_urls:
            return
        import requests
        ops = dict(discovered.get('ops') or {})
        for url in new_urls:
            try:
                response = requests.get(url, timeout=30, headers={
                    'User-Agent': user_agent or 'Mozilla/5.0',
                    'Accept': '*/*',
                    'Referer': 'https://www.netflix.com/'})
                response.raise_for_status()
                bundle_ops = parse_bundle_operations(response.text)
            except Exception as exc:  # pylint: disable=broad-except
                LOG.warn('GRAPHQL IDS: the website script {} could not be read ({}), the built-in ids stay in use',
                         url, type(exc).__name__)
                continue
            if not bundle_ops:
                LOG.warn('GRAPHQL IDS: no persisted query found in {}', url)
                continue
            changed = sorted(name for name, op_id in bundle_ops.items() if ops.get(name) not in (None, op_id))
            ops.update(bundle_ops)
            known.append(url)
            LOG.info('GRAPHQL IDS: {} operations read from {}{}', len(bundle_ops), url.rsplit('/', 1)[-1],
                     f', changed: {changed}' if changed else '')
        # Keep only the last scripts, the older ones have been replaced by the website
        discovered = {'bundles': known[-6:], 'ops': ops}
        globals()['_DISCOVERED'] = discovered
        try:
            G.LOCAL_DB.set_value(_DB_KEY, json.dumps(discovered), TABLE_SESSION)
        except Exception as exc:  # pylint: disable=broad-except
            LOG.debug('GRAPHQL IDS: not saved ({})', type(exc).__name__)


# The ids read from the website that Netflix refused in this run (their query asks other variables)
_REFUSED_IDS = set()
# The errors of a query that cannot run with the variables sent, or that Netflix does not know
_QUERY_REFUSED_MARKERS = ('has an invalid value', 'coerced Null value', 'is not defined', 'PersistedQueryNotFound',
                          'persisted query', 'Unknown operation')


def is_query_refused(decoded):
    """True when a GraphQL answer has no data because the query refused the variables or the id"""
    if not isinstance(decoded, dict) or isinstance(decoded.get('data'), dict):
        return False
    message = ' '.join(str((error or {}).get('message') or '') for error in decoded.get('errors') or [])
    return any(marker.lower() in message.lower() for marker in _QUERY_REFUSED_MARKERS)


def operation_ids_to_try(operation_name, default_id, resolve=True):
    """The ids to send in order: the one read from the website, then the built-in one"""
    first = resolve_operation_id(operation_name, default_id) if resolve else default_id
    return [first] if first == default_id else [first, default_id]


def mark_refused(operation_name, op_id):
    """Do not send again in this run an id read from the website that Netflix refused"""
    if op_id not in _REFUSED_IDS:
        _REFUSED_IDS.add(op_id)
        LOG.warn('GRAPHQL IDS: {} refused the variables of the add-on with the website id {}, '
                 'the built-in id is used', operation_name, op_id)


def resolve_operation_id(operation_name, default_id):
    """The persisted id the current website uses for an operation, the built-in one when not known"""
    try:
        op_id = (_load_discovered().get('ops') or {}).get(operation_name)
    except Exception:  # pylint: disable=broad-except
        op_id = None
    if op_id in _REFUSED_IDS:
        op_id = None
    if op_id and op_id != default_id:
        LOG.debug('GRAPHQL IDS: {} sent with the website id {} (built-in {})', operation_name, op_id, default_id)
    return op_id or default_id


# The answers of the old pathEvaluator API that mean the path is no longer served the way it was asked:
# then the caller has a newer way to get the same data. 401 / 403 are left out, they mean the
# session is not valid and must be handled as such
OLD_API_UNAVAILABLE_STATUS = (400, 404, 410, 412, 500, 502, 503)


def is_old_api_unavailable(exc):
    """Tell if a failed request of the old API should give way to the newer request"""
    if isinstance(exc, (KeyError, TypeError, ValueError)):
        # The answer came without the asked fields
        return True
    response = getattr(exc, 'response', None)
    status = getattr(response, 'status_code', None)
    return status is None or status in OLD_API_UNAVAILABLE_STATUS


# The kinds of entity a row of videos is able to show (VIDEO_ENTITY_KINDS of the website)
VIDEO_ENTITY_KINDS = ['MOVIE', 'SHOW', 'EPISODE', 'SEASON', 'SUPPLEMENTAL', 'SPORT_EVENT']
MAX_CAROUSEL_ENTITIES = 150

_FORMATS = ['WEBP', 'JPG', 'PNG']
_SDP_SIZE = {'width': 342, 'height': 192}
_SDP_SIZE_HIGHRES = {'width': 665, 'height': 375}
_APP_ICON_SIZE = {'width': 200, 'height': 200}
_APP_ICON_SIZE_HIGHRES = {'width': 400, 'height': 400}


def _sdp_highres(lock_badge=False):
    features = {'fallbackStrategy': 'STILL'}
    if lock_badge:
        features['enableLockBadgeChecks'] = True
    return {'artworkType': 'SDP', 'dimension': dict(_SDP_SIZE_HIGHRES), 'features': features}


_DEFAULT_ARTWORK_PARAMS = {
    'imageParamsForStandardBoxart': {
        'artworkType': 'SDP', 'dimension': _SDP_SIZE,
        'features': {'enableLockBadgeChecks': True, 'fallbackStrategy': 'STILL'}},
    'imageParamsForStandardBoxartHighRes': _sdp_highres(lock_badge=True),
    'imageParamsForPodcastEpisodicStill': {
        'artworkType': 'SEGMENT_STILL', 'dimension': {**_SDP_SIZE, 'scaleStrategy': 'COVER'},
        'features': {'graybox': False}},
    'imageParamsForPodcastEpisodicStillHighRes': {
        'artworkType': 'SEGMENT_STILL', 'dimension': {**_SDP_SIZE_HIGHRES, 'scaleStrategy': 'COVER'},
        'features': {'graybox': False}},
    # Required by the queries of pages of rows of the website build of 12/2026 (vf16ba85d)
    'imageParamsForSportClipStill': {
        'artworkType': 'SPORTS_CLIP_STILL', 'dimension': {**_SDP_SIZE, 'scaleStrategy': 'COVER'},
        'features': {'graybox': False}},
    'imageParamsForSportClipStillHighRes': {
        'artworkType': 'SPORTS_CLIP_STILL', 'dimension': {**_SDP_SIZE_HIGHRES, 'scaleStrategy': 'COVER'},
        'features': {'graybox': False}},
    'imageParamsForPodcastEpisodicLogo': {
        'artworkType': 'LOGO_UNBRANDED_HORIZONTAL',
        'dimension': {'width': 600, 'height': 160, 'scaleStrategy': 'CONTAIN'},
        'features': {'tone': 'LIGHT'}},
    'imageParamsForRankedBoxart': {
        'artworkType': 'BOXSHOT', 'dimension': {'width': 426, 'height': 607},
        'features': {'fallbackStrategy': 'STILL', 'suppressTop10Badge': True}},
    'imageParamsForContinueWatchingBoxart': {
        'artworkType': 'SDP', 'dimension': _SDP_SIZE, 'features': {'fallbackStrategy': 'STILL'}},
    'imageParamsForContinueWatchingBoxartHighRes': _sdp_highres(),
    'imageParamsForMobileGameBoxart': {
        'artworkType': 'APP_ICON', 'dimension': _APP_ICON_SIZE, 'formats': _FORMATS},
    'imageParamsForMobileGameBoxartHighRes': {
        'artworkType': 'APP_ICON', 'dimension': _APP_ICON_SIZE_HIGHRES, 'formats': _FORMATS},
    'imageParamsForCloudGameBoxart': {
        'artworkType': 'SDP', 'dimension': _SDP_SIZE, 'features': {'fallbackStrategy': 'STILL'}},
    'imageParamsForCloudGameBoxartHighRes': _sdp_highres(),
    'imageParamsForBillboardLogo': {
        'artworkType': 'LOGO_UNBRANDED_STACKED', 'dimension': {'height': 260, 'width': 650},
        'formats': _FORMATS},
    'imageParamsForBrandLogo': {
        'artworkType': 'BRAND_LOGO_SMALL_FLEX', 'formats': _FORMATS, 'dimension': {'height': 30},
        'features': {'graybox': False, 'tone': 'LIGHT'}},
    'imageParamsForAppIcon': {
        'artworkType': 'APP_ICON', 'dimension': _APP_ICON_SIZE, 'formats': _FORMATS},
    'imageParamsForHorizontalBillboardBackground': {
        'artworkType': 'ECLIPSE_BILLBOARD_REDUX', 'formats': _FORMATS,
        'dimension': {'width': 1190, 'height': 544}},
    'imageParamsForCreatorHubHeaderAvatar': {
        'artworkType': 'COLLECTION_AVATAR_CIRCLE', 'formats': _FORMATS,
        'dimension': {'width': 200, 'height': 200}},
    'imageParamsForHubHeaderBackground': {
        'artworkType': 'COLLECTION_HUB_HEADER', 'formats': _FORMATS,
        'dimension': {'width': 2560, 'height': 800}},
    'imageParamsForHubHeaderMobileBackground': {
        'artworkType': 'MLP_MOBILE_BILLBOARD', 'formats': _FORMATS,
        'dimension': {'width': 1280, 'height': 720}},
    'imageParamsForVerticalBillboardBackground': {
        'artworkType': 'VERTICAL_BILLBOARD_PLUS', 'dimension': {'height': 1000, 'width': 640},
        'formats': _FORMATS},
    'imageParamsForVerticalBackgroundFallback': {
        'artworkType': 'ECLIPSE_BOXART_BACKGROUND', 'formats': _FORMATS, 'dimension': {'width': 500}},
    'imageParamsForCharacterCircle': {
        'artworkType': 'SQUAREHEADSHOT_1000x1000', 'dimension': {'width': 200, 'height': 200},
        'formats': _FORMATS},
    'imageParamsForChannel': {
        'artworkType': 'CHANNEL_TILE_BACKGROUND', 'dimension': _SDP_SIZE, 'formats': _FORMATS},
    'imageParamsForChannelLogo': {
        'artworkType': 'CHANNEL_LOGO_COLOR_CROPPED', 'dimension': {'height': 44},
        'formats': ['WEBP', 'PNG']},
    'imageParamsForEntryPointBackground': {
        'artworkType': 'MLP_ENTRY_POINT_BACKGROUND', 'dimension': {'width': 1024},
        'features': {'fallbackStrategy': 'STILL'}},
    'imageParamsForEntryPointSectionBackground': {
        'artworkType': 'MLP_BACKGROUND_SHARED', 'dimension': {'width': 3840}, 'formats': _FORMATS},
    'imageParamsForEntryPointLogo': {
        'artworkType': 'LOGO_STACKED_CROPPED', 'dimension': {'height': 260}, 'formats': _FORMATS},
}

# The second ("high resolution") image of a card is asked as the portrait box art: the poster of
# the title, the image the website shows in its Top 10 rows. The first image stays the landscape one
POSTER_ARTWORK_PARAMS = {'artworkType': 'BOXSHOT', 'dimension': {'width': 426, 'height': 607},
                         'features': {'fallbackStrategy': 'STILL', 'suppressTop10Badge': True}}
_DEFAULT_ARTWORK_PARAMS['imageParamsForStandardBoxartHighRes'] = POSTER_ARTWORK_PARAMS
_DEFAULT_ARTWORK_PARAMS['imageParamsForContinueWatchingBoxartHighRes'] = POSTER_ARTWORK_PARAMS

# The switches the website reads from its A/B properties, sent with their default (off) value,
# but the second image of the cards, which carries the poster
_FEATURE_FLAGS = {
    'fetchHighResCards': True,
    'includeSearchDestinationCards': False,
    'includeEntryPointSectionBackground': False,
    'channelsCardV2Enabled': False,
    'eddEnabled': False,
    'loceEnabled': False,
}


# The capabilities the website declares when it asks a page of rows (useBrowsePageCapabilities),
# as the browse page of 2026-11-30 sent them
_BROWSE_PAGE_OPTIONS = json.loads(
    '{"pageCapabilities":{"base":{"canHandleLiveOnChannelEventState":false,"canHandlePlayingCloudGames":f'
    'alse,"canHandlePlayingLiveOnChannelEvents":false,"capabilitiesBySection":{"pinotCarousel":{"base":{"'
    'capabilitiesBySectionTreatment":{"pinotCharacter":{"base":{"capabilitiesByEntityTreatment":{"pinotCh'
    'aracterCircle":{"base":{"canHandleEntityKinds":["CHARACTER"]}}},"maxTotalEntities":150}},"pinotEmpty'
    '":{},"pinotEpisodicPodcast":{"base":{"capabilitiesByEntityTreatment":{"pinotCreatorEmphasizedDestina'
    'tion":{"base":{"canHandleEntityKinds":["GENERIC_CONTAINER"]},"capabilitiesByButton":{"pinotHawkins":'
    '{"base":{"canHandleActions":["NAVIGATE_TO_COLLECTION_PAGE","NAVIGATE_TO_GAMES_PAGE"]}}}},"pinotCurat'
    'edPodcastEpisodic":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL"'
    ',"SPORT_EVENT"]}},"pinotEmphasizedDestination":{"base":{"canHandleEntityKinds":["GENERIC_CONTAINER"]'
    '},"capabilitiesByButton":{"pinotHawkins":{"base":{"canHandleActions":["NAVIGATE_TO_COLLECTION_PAGE",'
    '"NAVIGATE_TO_GAMES_PAGE"]}}}},"pinotEpisodicPodcast":{"base":{"canHandleEntityKinds":["MOVIE","SHOW"'
    ',"EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotStandardDestination":{"base":{"canHandleEn'
    'tityKinds":["GENERIC_CONTAINER"]},"capabilitiesByButton":{"pinotHawkins":{"base":{"canHandleActions"'
    ':["NAVIGATE_TO_COLLECTION_PAGE","NAVIGATE_TO_GAMES_PAGE"]}}}},"pinotTimelyPodcastEpisodic":{"base":{'
    '"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}}},"maxTotal'
    'Entities":150}},"pinotStandard":{"base":{"capabilitiesByEntityTreatment":{"pinotContinueWatching":{"'
    'base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pi'
    'notCreatorEmphasizedDestination":{"base":{"canHandleEntityKinds":["GENERIC_CONTAINER"]},"capabilitie'
    'sByButton":{"pinotHawkins":{"base":{"canHandleActions":["NAVIGATE_TO_COLLECTION_PAGE","NAVIGATE_TO_G'
    'AMES_PAGE"]}}}},"pinotCuratedPodcastEpisodic":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISO'
    'DE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotCuratedStandardEpisodic":{"base":{"canHandleEntit'
    'yKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotEmphasizedDestinati'
    'on":{"base":{"canHandleEntityKinds":["GENERIC_CONTAINER"]},"capabilitiesByButton":{"pinotHawkins":{"'
    'base":{"canHandleActions":["NAVIGATE_TO_COLLECTION_PAGE","NAVIGATE_TO_GAMES_PAGE"]}}}},"pinotEpisodi'
    'cPodcast":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_E'
    'VENT"]}},"pinotRankedBoxshot":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SU'
    'PPLEMENTAL","SPORT_EVENT"]}},"pinotStandardBoxshot":{"base":{"canHandleEntityKinds":["MOVIE","SHOW",'
    '"EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotStandardCloudAppIcon":{"base":{"canHandleEn'
    'tityKinds":["GAME"]}},"pinotStandardDestination":{"base":{"canHandleEntityKinds":["GENERIC_CONTAINER'
    '"]},"capabilitiesByButton":{"pinotHawkins":{"base":{"canHandleActions":["NAVIGATE_TO_COLLECTION_PAGE'
    '","NAVIGATE_TO_GAMES_PAGE"]}}}},"pinotStandardEpisodic":{"base":{"canHandleEntityKinds":["MOVIE","SH'
    'OW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotStandardMobileAppIcon":{"base":{"canHan'
    'dleEntityKinds":["GAME"]}},"pinotTimelyPodcastEpisodic":{"base":{"canHandleEntityKinds":["MOVIE","SH'
    'OW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotTimelyStandardEpisodic":{"base":{"canHa'
    'ndleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}}},"maxTotalEntiti'
    'es":150}},"pinotStandardChannel":{"base":{"capabilitiesByEntityTreatment":{"pinotStandardChannel":{"'
    'base":{"canHandleEntityKinds":["CHANNEL"]}}}}},"pinotTextButtonWithChevron":{"base":{"capabilitiesBy'
    'EntityTreatment":{"pinotContinueWatching":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE",'
    '"SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotCuratedPodcastEpisodic":{"base":{"canHandleEntityKind'
    's":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotCuratedStandardEpisodic"'
    ':{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},'
    '"pinotEpisodicPodcast":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMEN'
    'TAL","SPORT_EVENT"]}},"pinotRankedBoxshot":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE"'
    ',"SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotStandardBoxshot":{"base":{"canHandleEntityKinds":["M'
    'OVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotStandardCloudAppIcon":{"base":'
    '{"canHandleEntityKinds":["GAME"]}},"pinotStandardEpisodic":{"base":{"canHandleEntityKinds":["MOVIE",'
    '"SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotStandardMobileAppIcon":{"base":{"can'
    'HandleEntityKinds":["GAME"]}},"pinotTimelyPodcastEpisodic":{"base":{"canHandleEntityKinds":["MOVIE",'
    '"SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}},"pinotTimelyStandardEpisodic":{"base":{"ca'
    'nHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]}}},"maxTotalEnt'
    'ities":150}}}}},"pinotSingleItem":{"base":{"capabilitiesBySectionTreatment":{"pinotBanner":{"base":{'
    '"capabilitiesByEntityTreatment":{"pinotBannerWithTrailer":{"base":{"canHandleEntityKinds":["GENERIC_'
    'CONTAINER"]}}},"maxTotalEntities":1}},"pinotBillboard":{"base":{"capabilitiesByEntityTreatment":{"pi'
    'notAwardsBillboard":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL'
    '","SPORT_EVENT"]},"capabilitiesByButton":{"pinotHawkins":{"base":{"canHandleActions":["ENTITY_PLAYBA'
    'CK","NAVIGATE_TO_DISPLAY_PAGE"]}}}},"pinotCloudAppIconBillboard":{"base":{"canHandleEntityKinds":["G'
    'AME"]},"capabilitiesByButton":{"pinotHawkins":{"base":{"canHandleActions":["START_GAME","NAVIGATE_TO'
    '_DISPLAY_PAGE","ENTITY_ADD_TO_REMINDERS"]}}}},"pinotEpisodicBillboard":{"base":{"canHandleEntityKind'
    's":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]},"capabilitiesByButton":{"pinotH'
    'awkins":{"base":{"canHandleActions":["ENTITY_PLAYBACK","NAVIGATE_TO_DISPLAY_PAGE","NAVIGATE_TO_EPISO'
    'DES_PAGE"]}}}},"pinotMobileAppIconBillboard":{"base":{"canHandleEntityKinds":["GAME"]},"capabilities'
    'ByButton":{"pinotHawkins":{"base":{"canHandleActions":["GET_MOBILE_APP","SEND_TO_MOBILE_DEVICE","NAV'
    'IGATE_TO_DISPLAY_PAGE"]}}}},"pinotPrelaunchBillboard":{"base":{"canHandleEntityKinds":["MOVIE","SHOW'
    '","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]},"canHandleClientSideTransitionsForLiveEvents":tr'
    'ue,"capabilitiesByButton":{"pinotHawkins":{"base":{"canHandleActions":["ENTITY_PLAYBACK","NAVIGATE_T'
    'O_DISPLAY_PAGE","ENTITY_ADD_TO_REMINDERS"]}}}},"pinotReminderBillboard":{"base":{"canHandleEntityKin'
    'ds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTAL","SPORT_EVENT"]},"capabilitiesByButton":{"pinot'
    'Hawkins":{"base":{"canHandleActions":["ENTITY_ADD_TO_REMINDERS","NAVIGATE_TO_DISPLAY_PAGE"]}}}},"pin'
    'otStandardBillboard":{"base":{"canHandleEntityKinds":["MOVIE","SHOW","EPISODE","SEASON","SUPPLEMENTA'
    'L","SPORT_EVENT"]},"capabilitiesByButton":{"pinotHawkins":{"base":{"canHandleActions":["ENTITY_PLAYB'
    'ACK","NAVIGATE_TO_DISPLAY_PAGE","ENTITY_ADD_TO_REMINDERS"]}}}}},"maxTotalEntities":1}},"pinotHeader"'
    ':{"base":{"capabilitiesByEntityTreatment":{"pinotCreatorHubHeader":{"base":{"canHandleEntityKinds":['
    '"GENERIC_CONTAINER"]}},"pinotHubHeader":{"base":{"canHandleEntityKinds":["GENERIC_CONTAINER"]}}},"ma'
    'xTotalEntities":1}},"pinotSpotlight":{"base":{"capabilitiesByEntityTreatment":{"pinotCloudAppIconSpo'
    'tlight":{"base":{"canHandleEntityKinds":["GAME"]},"capabilitiesByButton":{"pinotHawkins":{"base":{"c'
    'anHandleActions":["START_GAME","NAVIGATE_TO_DISPLAY_PAGE"]}}}}},"maxTotalEntities":1}}}}}},"maxTotal'
    'Sections":72,"viewportWidthInBoxshots":8}}}')


def browse_page_options():
    """The options of pinotBrowsePage, the same for the home, the genres and New & Popular"""
    return copy.deepcopy(_BROWSE_PAGE_OPTIONS)


def genre_category_id(genre_id):
    """The category of a genre page (getGenreCategoryId of the website)"""
    genre_id = str(genre_id)
    return genre_id if genre_id.startswith('genre-') else f'genre-{genre_id}'


def browse_page_variables(category_id, section_count):
    """The variables of GetBrowsePage"""
    return page_query_variables(
        categoryId=category_id,
        options=browse_page_options(),
        sectionCount=section_count,
        sectionsAfterCursor=None,
        carouselPageSize=13,
        enableTheming=False)


def genre_subgenres_variables(genre_id):
    """The variables of GetGenreSubgenres (useGenreSubgenresQuery of the website)"""
    return {'options': {'aroGalleryEnabled': True, 'categoryFilter': [genre_category_id(genre_id)]}}


def default_artwork_params():
    """The image parameters the website sends with every query of a page of rows (getArtworkParams)"""
    return copy.deepcopy(_DEFAULT_ARTWORK_PARAMS)


def page_query_variables(**variables):
    """The artwork parameters and the feature switches of a page of rows, plus the given variables"""
    result = default_artwork_params()
    result.update(_FEATURE_FLAGS)
    result.update(variables)
    return result


def detail_modal_variables(video_id, video_merch_enabled=False):
    """The variables the website sends to open the detail of a title (useCommonQueryParameters)"""
    return {
        'unifiedEntityId': f'Video:{video_id}',
        'videoMerchEnabled': video_merch_enabled,
        'hasPromoVideoOverride': False,
        'fetchPromoVideoOverride': False,
        'promoVideoId': 0,
        'isLiveEpisodic': False,
        'includeCroppedLogo': False,
        'videoMerchContext': 'BROWSE',
        'textEvidenceUiContext': 'ODP',
        'artworkContext': {},
        'opaqueImageFormat': 'WEBP',
        'transparentImageFormat': 'WEBP',
        'provideCanonicalEntityView': True,
        'loceEnabled': False,
        'includeUnlockButton': False,
        'minimizeUnlockButtonEvidence': False,
    }


def search_options(session_id):
    """The capabilities the website declares with a search request"""
    video = {'base': {'canHandleEntityKinds': list(VIDEO_ENTITY_KINDS)}}
    entity_treatments = {
        'pinotStandardBoxshot': video,
        'pinotStandardCloudAppIcon': {'base': {'canHandleEntityKinds': ['GAME']}},
        'pinotStandardMobileAppIcon': {'base': {'canHandleEntityKinds': ['GAME']}},
    }
    games = {
        'pinotStandardCloudAppIcon': {'base': {'canHandleEntityKinds': ['GAME']}},
        'pinotStandardMobileAppIcon': {'base': {'canHandleEntityKinds': ['GAME']}},
    }
    carousel_treatments = {name: copy.deepcopy(video) for name in (
        'pinotStandardBoxshot', 'pinotRankedBoxshot', 'pinotContinueWatching', 'pinotStandardEpisodic',
        'pinotEpisodicPodcast', 'pinotCuratedStandardEpisodic', 'pinotCuratedPodcastEpisodic',
        'pinotTimelyStandardEpisodic', 'pinotTimelyPodcastEpisodic')}
    carousel_treatments.update(copy.deepcopy(games))
    # The search page can answer with rows (carousels) besides the gallery, like the website accepts
    carousel = {'base': {'capabilitiesBySectionTreatment': {
        'pinotEmpty': {},
        'pinotStandard': {'base': {'capabilitiesByEntityTreatment': carousel_treatments,
                                   'maxTotalEntities': MAX_CAROUSEL_ENTITIES}},
        'pinotCharacter': {'base': {
            'capabilitiesByEntityTreatment': {'pinotCharacterCircle': {'base': {'canHandleEntityKinds': ['CHARACTER']}}},
            'maxTotalEntities': MAX_CAROUSEL_ENTITIES}},
        'pinotEpisodicPodcast': {'base': {
            'capabilitiesByEntityTreatment': {name: copy.deepcopy(video) for name in (
                'pinotEpisodicPodcast', 'pinotCuratedPodcastEpisodic', 'pinotTimelyPodcastEpisodic')},
            'maxTotalEntities': MAX_CAROUSEL_ENTITIES}},
    }}}
    return {
        'pageCapabilities': {
            'base': {
                'canHandlePlayingCloudGames': False,
                'capabilitiesBySection': {
                    'pinotCarousel': carousel,
                    'pinotGallery': {'base': {'capabilitiesBySectionTreatment': {
                        'pinotCreatorHome': {'base': {
                            'capabilitiesByEntityTreatment': copy.deepcopy(entity_treatments),
                            'maxTotalEntities': 300}},
                        'pinotStandard': {'base': {
                            'capabilitiesByEntityTreatment': copy.deepcopy(entity_treatments),
                            'maxTotalEntities': 300}}
                    }}},
                    'pinotList': {'base': {'capabilitiesBySectionTreatment': {
                        'pinotSuggestions': {'base': {
                            'capabilitiesByEntityTreatment': {
                                'pinotSuggestion': {'base': {'canHandleEntityKinds': (
                                    ['AUTOCOMPLETE'] + VIDEO_ENTITY_KINDS +
                                    ['CHARACTER', 'GENERIC_CONTAINER', 'GENRE', 'PERSON'])}}
                            },
                            'maxTotalEntities': 100}}
                    }}}
                },
                'maxTotalSections': 24
            },
            'canHandleComplexSectionId': True,
            'canSupportPreLaunchGames': False
        },
        'session': {'id': session_id}
    }
