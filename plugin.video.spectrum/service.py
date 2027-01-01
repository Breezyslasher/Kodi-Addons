"""What goes on while a stream plays.

Spectrum allows three streams at once per account: the playing one's session
is refreshed as often as Spectrum asks, and given back when it stops or
another starts. The position in an On Demand title is saved on the account,
as Spectrum's own apps do (setting), so it can be resumed on any device.
"""

import json
import time

import xbmc
import xbmcgui

from lib import kodiutils as ku
from lib.api import ApiError, SpectrumTV

PLAYING = "spectrum.playing"         # set by default.py for each stream it opens
START = 45                           # seconds a stream may take to start
SETTLE = 20                          # after this, whatever address is in the player is ours
SAVE = 60                            # seconds between saved positions
SAVE_FROM = 30                       # and none in the first ones: only looked at


def get_api():
    return SpectrumTV(ku.read_json("signin.json", {}) or {}, save=lambda s: ku.write_json("signin.json", s),
                      load=lambda: ku.read_json("signin.json", {}) or {}, log=ku.log)


class Session(object):
    """The one stream this Kodi has open."""

    def __init__(self):
        self.key = self.aegis = self.asset = self.address = self.before = ""
        self.next = self.opened = self.at = self.length = self.saved = self.saved_at = 0

    def tick(self, wanted, address, now, at=0, length=0):
        """wanted: the PLAYING property. address: of what is in the player,
        "" when nothing is. at, length: its position and length (seconds)."""
        if (wanted.get("aegis") or wanted.get("asset")) and wanted.get("at") != self.key:
            self.finish()
            self.__init__()
            self.key, self.aegis, self.asset = wanted.get("at"), wanted.get("aegis") or "", wanted.get("asset") or ""
            self.before, self.opened, self.saved_at = address, now, now     # the one before is still in the player
            self.next = now + wanted["refresh"] * 0.8 if wanted.get("refresh") else 0
        if not (self.aegis or self.asset):
            return
        if not self.address:
            if self.ours(address) and (address != self.before or now - self.opened > SETTLE):
                self.address = address
            elif now - self.opened > START:
                self.finish()
                return
        elif address != self.address:            # stopped, or something else plays
            self.finish()
            return
        if self.address and at and length:
            self.at, self.length = at, length
            if now - self.saved_at >= SAVE:
                self.saved_at = now
                self.save()
        if self.aegis and self.next and now >= self.next:
            try:
                self.aegis, seconds = get_api().refresh_session(self.aegis)
                self.next = now + max(20, seconds * 0.8) if seconds else 0
            except ApiError as exc:
                ku.log_error("stream session refresh: %s" % exc)
                self.next = now + 30

    @staticmethod
    def ours(address):
        # pvr://: a channel in Kodi's TV section (IPTV Manager, IPTV Merge)
        return ku.ADDON_ID in address or address.startswith("pvr://")

    def save(self):
        if not self.asset or self.at < SAVE_FROM or abs(self.at - self.saved) < 5 \
                or not ku.get_setting_bool("resume", True):
            return
        try:
            get_api().save_position(self.asset, self.at, self.length)
            self.saved = self.at
        except ApiError as exc:
            ku.log_error("position not saved: %s" % exc)

    def finish(self):
        self.save()
        if self.aegis:
            ku.log("stream session given back: %s" % get_api().release(self.aegis))
        self.aegis = self.asset = ""


def run():
    monitor, player, home, session = xbmc.Monitor(), xbmc.Player(), xbmcgui.Window(10000), Session()
    while not monitor.waitForAbort(1):
        try:
            wanted = json.loads(home.getProperty(PLAYING) or "{}")
        except ValueError:
            wanted = {}
        address, at, length = "", 0, 0
        if player.isPlaying():
            address = xbmc.getInfoLabel("Player.Filenameandpath")
            try:
                at, length = player.getTime(), player.getTotalTime()
            except RuntimeError:                 # stopped just now
                pass
        try:
            session.tick(wanted, address, time.time(), at, length)
        except Exception as exc:  # noqa: BLE001  the service must go on
            ku.log_error("service: %r" % exc)
    session.finish()


if __name__ == "__main__":
    run()
