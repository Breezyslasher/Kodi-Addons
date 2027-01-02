# -*- coding: utf-8 -*-
"""The sign-in screens: what to pick, a code to type in or scan, an emailed link.

They follow Shout! Factory TV's, so the two sign in the same way. The QR code
holds what Tubi's own TV app puts in its one: the activate page with the code
in it, which the page then fills in by itself.
"""
import os
import time
import urllib.parse

import xbmc
import xbmcgui

from resources.lib import qr
from resources.lib.tubi_auth import ACTIVATE_URL, TubiAuthError

# How long a code is shown, and how often Tubi is asked about it, in seconds
CODE_LIFE = 600
CODE_EVERY = 5
WHITE = 'special://home/addons/plugin.video.tubitv/resources/images/white.png'
# Tubi's purple and yellow, as in the addon's icon
PURPLE, YELLOW = 'FF44019C', 'FFFFFF15'


def scanUrl(code):
    return 'https://%s?%s' % (ACTIVATE_URL, urllib.parse.urlencode({'code': code, 'option': 'qr'}))


class WaitDialog(object):
    """What to do elsewhere, in Kodi's own progress dialog, until it is done."""

    def __init__(self, title, words):
        self.dialog = xbmcgui.DialogProgress()
        self.dialog.create(title, words)

    def update(self, left):
        self.dialog.update(int(100 * left / CODE_LIFE))

    def givenUp(self):
        return self.dialog.iscanceled()

    def done(self):
        self.dialog.close()


def codeDialog(code, auth, text):
    """Device Code: the code to type in."""
    return WaitDialog(text(30074), text(30062) % (ACTIVATE_URL, code))


class QrWindow(xbmcgui.WindowDialog):
    """QR Code: a card with the code to scan, over whatever Kodi is showing.

    Back gives up. Laid out on 1280x720, which Kodi scales.
    """

    BACK = (9, 10, 92)                  # parent folder, previous menu, back

    def __init__(self, code, auth, text):
        super(QrWindow, self).__init__()
        self.cancelled, self.text = False, text
        # A name of its own: Kodi keeps showing the first picture of a name
        self.image = os.path.join(auth.profile, 'login-%d.png' % int(time.time() * 1000))
        os.makedirs(auth.profile, exist_ok=True)
        qr.png(scanUrl(code), self.image)

        def box(left, top, width, height, color):
            # One white square, stretched and tinted, is every plain shape here
            return xbmcgui.ControlImage(left, top, width, height, WHITE, colorDiffuse=color)

        def line(top, height, words, color):
            # 2 centres it across, 4 down
            return xbmcgui.ControlLabel(390, top, 500, height, words, font='font13', textColor=color,
                                        alignment=2 | 4)
        self.clock = line(608, 42, '', 'FFBBBBBB')
        self.addControls([
            box(0, 0, 1280, 720, '99000000'), box(390, 60, 500, 600, 'FF1C1C1C'), box(390, 60, 500, 58, PURPLE),
            line(60, 58, text(30076), YELLOW), xbmcgui.ControlImage(405, 133, 470, 470, self.image),
            self.clock])
        self.show()

    def onAction(self, action):
        if action.getId() in self.BACK:
            self.cancelled = True

    def update(self, left):
        self.clock.setLabel(self.text(30078) % ('%d:%02d' % divmod(int(left), 60)))

    def givenUp(self):
        return self.cancelled

    def done(self):
        self.close()
        try:
            os.remove(self.image)       # it holds the code
        except OSError:
            pass


def waitForCode(auth, screen, text):
    code, token = auth.startLink()
    return waitFor(lambda: auth.checkLink(token), screen(code, auth, text))


def waitForEmail(auth, email, text):
    uid = auth.startEmailLink(email)
    return waitFor(lambda: auth.checkEmailLink(uid), WaitDialog(text(30100), text(30101) % email))


def waitFor(check, shown):
    """Wait for the sign-in: True, False if given up, None if time ran out.

    Counted on a clock that setting the time does not move.
    """
    monitor = xbmc.Monitor()
    began = asked = time.monotonic()
    try:
        while True:
            left = CODE_LIFE - (time.monotonic() - began)
            if left <= 0:
                return None
            shown.update(left)
            if monitor.waitForAbort(0.5) or shown.givenUp():
                return False
            if time.monotonic() - asked < CODE_EVERY:
                continue
            try:
                if check() is not None:
                    return True
            except TubiAuthError as err:
                if err.expired:
                    return None
                if err.reached:
                    raise
                # The network may be back in a moment: asked again soon
            asked = time.monotonic()
    finally:
        shown.done()


def withPassword(auth, text):
    """Email and password, typed here and not kept. True when signed in."""
    dialog = xbmcgui.Dialog()
    email = (dialog.input(text(30016)) or '').strip()
    password = dialog.input(text(30017), option=xbmcgui.ALPHANUM_HIDE_INPUT) if email else ''
    if not password:
        return False
    auth.signInOnce(email, password)
    return True


def signIn(auth, text):
    """Ask how, and sign in that way. True when signed in."""
    dialog, title = xbmcgui.Dialog(), text(30061)
    how = dialog.contextmenu([text(30075), text(30074), text(30079), text(30100)])
    if how < 0:
        return False
    try:
        if how == 0:
            return withPassword(auth, text)
        email = (dialog.input(text(30016)) or '').strip() if how == 3 else None
        if email == '':
            return False
        while True:
            if email:
                entered = waitForEmail(auth, email, text)
            else:
                entered = waitForCode(auth, codeDialog if how == 1 else QrWindow, text)
            if entered is not None:
                return entered
            if not dialog.yesno(title, text(30102 if email else 30064)):
                return False
    except (TubiAuthError, KeyError, OSError, ValueError) as err:
        dialog.ok(title, text(30021) % err)
        return False
