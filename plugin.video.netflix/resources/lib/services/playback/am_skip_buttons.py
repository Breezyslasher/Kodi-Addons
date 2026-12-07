# -*- coding: utf-8 -*-
"""
    Copyright (C) 2017 Sebastian Golasch (plugin.video.netflix)
    Skip recap / Skip intro / Next episode buttons of script.module.skipbuttons

    SPDX-License-Identifier: MIT
    See LICENSES/MIT.md for more information.
"""
import time

import xbmc
import xbmcvfs

import resources.lib.common as common
from resources.lib.common.exceptions import DBRecordNotExistError
from resources.lib.globals import G
from resources.lib.utils.logging import LOG
from .action_manager import ActionManager
from .am_upnext_notifier import _upnext_get_next_episode_videoid
from .markers import get_timeline_markers, OFFSET_CREDITS, OFFSET_WATCHED_TO_END

SKIP_BUTTONS_MODULE = 'script.module.skipbuttons'


def skip_buttons_in_use():
    """True when the buttons of script.module.skipbuttons take the place of the add-on skip dialog"""
    return (G.ADDON.getSettingBool('SkipButtons_enabled') and
            xbmc.getCondVisibility(f'System.HasAddon({SKIP_BUTTONS_MODULE})'))


def upnext_owns_credits():
    """The Up Next add-on shows its own pop-up at the credits, the countdown is left to it"""
    return (G.ADDON.getSettingBool('UpNextNotifier_enabled') and
            xbmc.getCondVisibility('System.AddonIsEnabled(service.upnext)'))


class AMSkipButtons(ActionManager):
    """Show the buttons the streaming apps have, with the times Netflix gives (the same the website uses)

    Recap and intro come from the skip markers of the metadata, the credits from its credits offset
    (or the logical end of the player data). Netflix counts the times from the start of the title,
    an ads stream starts earlier, so the times are moved by the offset of the ads."""

    SETTING_ID = 'SkipButtons_enabled'

    def __init__(self):
        super().__init__()
        self.controller = None
        self.marks = {}
        self.has_next = False
        self.own_credits = True
        self.play_url = None
        self.pts_offset = None

    def __str__(self):
        return f'enabled={self.enabled}, marks={self.marks}, has_next={self.has_next}, credits={self.own_credits}'

    def initialize(self, data):
        if not skip_buttons_in_use():
            self.enabled = False
            return
        try:
            from skipbuttons import SkipController  # pylint: disable=import-error,import-outside-toplevel
        except ImportError as exc:
            LOG.warn('SKIP BUTTONS: {} cannot be loaded ({})', SKIP_BUTTONS_MODULE, exc)
            self.enabled = False
            return
        metadata = data['metadata'][0] if data.get('metadata') else {}
        markers = get_timeline_markers(metadata or {})
        self.marks = {}
        if markers.get('recap'):
            self.marks['recap'] = (markers['recap']['start'], markers['recap']['end'])
        if markers.get('credit'):
            # Netflix names the opening titles 'credit', its skip button says "Skip intro"
            self.marks['intro'] = (markers['credit']['start'], markers['credit']['end'])
        credits_start = markers.get(OFFSET_CREDITS) or markers.get(OFFSET_WATCHED_TO_END)
        if credits_start:
            self.marks['credits'] = credits_start
        self.play_url = self._next_episode_url(data)
        self.has_next = bool(self.play_url)
        self.own_credits = not upnext_owns_credits()
        self.controller = SkipController(xbmc.Player(), play_next=self._play_next)

    def _next_episode_url(self, data):
        if self.videoid.mediatype != common.VideoId.EPISODE:
            return None
        videoid_next = _upnext_get_next_episode_videoid(data['videoid'], data['metadata'])
        if not videoid_next:
            return None
        if data.get('is_played_from_strm'):
            try:
                file_path = G.SHARED_DB.get_episode_filepath(
                    videoid_next.tvshowid, videoid_next.seasonid, videoid_next.episodeid)
                return xbmcvfs.translatePath(file_path)
            except DBRecordNotExistError:
                LOG.warn('SKIP BUTTONS: the next episode is not exported to the library, no Next episode')
                return None
        return common.build_url(videoid=videoid_next, mode=G.MODE_PLAY,
                                params={'profile_guid': G.LOCAL_DB.get_active_profile_guid()})

    def _play_next(self):
        if self.play_url:
            LOG.info('SKIP BUTTONS: playing the next episode')
            xbmc.executebuiltin(f'PlayMedia({self.play_url})')

    def _reset_controller(self, pts_offset):
        """Give the marks to the buttons, in the time of the stream (the ads come before the title)"""
        self.pts_offset = pts_offset
        marks = {}
        for name, value in self.marks.items():
            if isinstance(value, tuple):
                marks[name] = (value[0] + pts_offset, value[1] + pts_offset)
            else:
                marks[name] = value + pts_offset
        self.controller.reset(marks, has_next=self.has_next, credits=self.own_credits)
        LOG.debug('SKIP BUTTONS: marks {} (ads offset {}s), next episode {}', marks, pts_offset, self.has_next)

    def on_tick(self, player_state):
        if not self.controller or player_state.get('nf_is_ads_stream'):
            return
        pts_offset = player_state.get('nf_pts_offset') or 0
        if pts_offset != self.pts_offset:
            self._reset_controller(pts_offset)
        self.controller.tick(player_state['elapsed_seconds'], time.time())

    def on_playback_stopped(self, player_state):
        if self.controller:
            self.controller.reset()
