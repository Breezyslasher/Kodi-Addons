"""Runs the local playlist/licence proxy for as long as Kodi runs."""

import xbmc

from lib import kodiutils
from lib.proxy import Proxy

if __name__ == "__main__":
    proxy = Proxy()
    try:
        proxy.start()
    except Exception as exc:
        kodiutils.log_error("Failed to start the proxy: %s" % exc)
        proxy = None
    xbmc.Monitor().waitForAbort()
    if proxy:
        proxy.stop()
        kodiutils.log("Proxy stopped")
