"""Music Assistant speaker service: makes this Kodi a Music Assistant player.

Runs in the background while Kodi runs (turn it off in the add-on settings,
Speaker > Use this Kodi as a speaker). See resources/lib/sendspin/.
"""
import os
import sys

import xbmcaddon

sys.path.insert(0, os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'lib'))

from sendspin.kodi_bridge import run  # noqa: E402

if __name__ == '__main__':
    run()
