# -*- coding: utf-8 -*-
"""
    Copyright (C) 2017 Sebastian Golasch (plugin.video.netflix)
    The metadata of the website player (GraphQL PlayerMetadataData) in the shape of /metadata

    SPDX-License-Identifier: MIT
    See LICENSES/MIT.md for more information.
"""
# The variables the website player sends (r6 of the akiraClient bundle)
SEASON_LIMIT = 100
EPISODE_LIMIT = 1000


def player_metadata_variables(video_id):
    return {
        # The query of the website build of 12/2026 asks videoId / altCastLookupId, the previous one
        # entityId / unifiedEntityId: both are sent, a query ignores the variables it does not declare
        'videoId': str(video_id),
        'altCastLookupId': f'Video:{video_id}',
        'entityId': str(video_id),
        'unifiedEntityId': f'Video:{video_id}',
        'imageFormat': 'JPG',
        'seasonLimit': SEASON_LIMIT,
        'episodeLimit': EPISODE_LIMIT,
        'includeAltCasts': False
    }


def _image(value):
    url = (value or {}).get('url') if isinstance(value, dict) else None
    return [{'url': url, 'w': value.get('width') or 0, 'h': value.get('height') or 0}] if url else []


def _timings(entity, target):
    """The skip markers and the credits of a title: what Up Next, the watched threshold and the skip
    buttons read. Netflix gives the recap and the intro ("credit") in ms, the logical end in seconds"""
    logical_end = entity.get('logicalEndOffsetSec')
    if logical_end:
        target['creditsOffset'] = logical_end
        target['watchedToEndOffset'] = logical_end
    markers = {}
    for section, start_key, end_key in (('credit', 'startCreditOffsetMs', 'endCreditOffsetMs'),
                                        ('recap', 'startRecapOffsetMs', 'endRecapOffsetMs')):
        start, end = entity.get(start_key), entity.get(end_key)
        if end:
            markers[section] = {'start': start or 0, 'end': end}
    if markers:
        target['skipMarkers'] = {'credit': markers.get('credit', {'start': 0, 'end': 0}),
                                 'recap': markers.get('recap', {'start': 0, 'end': 0})}
    return target


def _video(entity, video_type):
    synopsis = entity.get('synopsis')
    if isinstance(synopsis, dict):
        synopsis = synopsis.get('text')
    video = {
        'id': int(entity['videoId']),
        'type': video_type,
        'title': entity.get('title') or '',
        'synopsis': synopsis or '',
        'year': entity.get('releaseYear') or 0,
        'rating': (entity.get('certificationRating') or {}).get('value') or '',
        'runtime': entity.get('runtimeSec') or entity.get('displayRuntimeSec') or 0,
        'bookmark': {'offset': (entity.get('bookmark') or {}).get('position') or 0},
        'boxart': _image(entity.get('artwork720')),
        'storyart': _image(entity.get('storyart720')),
        '_source': 'graphql_player'
    }
    return _timings(entity, video)


def _episode(entity):
    episode = _video(entity, 'episode')
    episode['seq'] = entity.get('number') or 0
    thumbs = _image(entity.get('thumb197')) or _image(entity.get('still1080'))
    episode['thumbs'] = thumbs
    episode['stills'] = _image(entity.get('still1080')) or thumbs
    return episode


def _season(node, index):
    episodes = [_episode(edge['node']) for edge in (node.get('episodes') or {}).get('edges') or []
                if (edge or {}).get('node', {}).get('videoId')]
    return {
        'id': int(node['videoId']),
        'seq': node.get('number') or index + 1,
        'title': node.get('title') or '',
        'shortName': node.get('numberLabelV2') or node.get('title') or '',
        'longName': node.get('longNumberLabel') or node.get('title') or '',
        'year': node.get('releaseYear') or 0,
        'hiddenEpisodeNumbers': bool(node.get('hasTitleBehavior')),
        'episodes': episodes
    }


def _show(entity):
    show = _video(entity, 'show')
    show['seasons'] = [_season(edge['node'], index)
                       for index, edge in enumerate((entity.get('seasons') or {}).get('edges') or [])
                       if (edge or {}).get('node', {}).get('videoId')]
    return show


def player_metadata(entity, playing=False):
    """The /metadata shaped data of an entity of PlayerMetadataData

    playing=False: like /metadata, the show of an episode or season, the movie of a movie: (video, None)
    playing=True: for the playback, an episode as (episode, season, show), its timings in the episode"""
    if not isinstance(entity, dict) or not entity.get('__typename'):
        return None
    typename = entity['__typename']
    if typename == 'Episode':
        show = _show(entity.get('parentShow') or {}) if entity.get('parentShow') else None
        if not playing:
            return (show, None) if show else None
        episode = _episode(entity)
        if not show:
            return episode, {'id': 0, 'seq': 0, 'episodes': [episode]}, {'id': 0, 'seasons': []}
        for season in show['seasons']:
            for index, season_episode in enumerate(season['episodes']):
                if season_episode['id'] == episode['id']:
                    # The episode of the list has fewer fields, the played one has them all
                    merged = dict(season_episode, **{key: value for key, value in episode.items() if value})
                    season['episodes'][index] = merged
                    return merged, season, show
        return episode, {'id': 0, 'seq': 0, 'episodes': [episode]}, show
    if typename in ('Show', 'Season'):
        show_entity = entity if typename == 'Show' else (entity.get('parentShow') or {})
        return (_show(show_entity), None) if show_entity.get('videoId') else None
    if entity.get('videoId'):
        return _video(entity, 'movie' if typename == 'Movie' else typename.lower()), None
    return None
