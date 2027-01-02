# -*- coding: utf-8 -*-
"""The profiles screen: switch to one, and add, change or delete kids profiles.

What Tubi asks a password for - a profile's ages, the PIN, deleting - is asked
for here each time and not kept. An account with no password, one made with
Google, confirms those with an emailed code on Tubi's site, which is where it
is sent.
"""
import xbmcgui

from resources.lib.tubi_auth import TubiAuthError

# Tubi's number for each of a kids profile's age ranges, youngest first
AGES = [(4, '1-3'), (0, '4-6'), (1, '7-9'), (5, '10-12')]
NAME_LENGTH = 60
PIN_LENGTH = 4


def agesOf(kid):
    return dict(AGES).get(kid.get('rating'), '')


class Profiles(object):

    def __init__(self, auth, text, mayLeaveKids):
        self.auth, self.text, self.mayLeaveKids = auth, text, mayLeaveKids
        self.dialog, self.title = xbmcgui.Dialog(), text(30065)
        self.asked = False              # whether a password was

    def say(self, words):
        self.dialog.ok(self.title, words)

    def show(self):
        """The list, again after each change, until one is picked. True when switched."""
        while True:
            people = self.auth.profiles()
            current = self.auth.active.get('tubi_id')
            lines = [self.line(person, person['tubi_id'] == current) for person in people]
            actions = [(30080, self.add)]
            if len(people) > 1:
                actions += [(30081, self.manage), (30082, self.changePin)]
            chosen = self.dialog.select(self.title, lines + [self.text(label) for label, _ in actions])
            if chosen < 0:
                return False
            if chosen < len(people):
                if people[chosen]['tubi_id'] == current:
                    return False
                if self.switch(people[chosen], own=chosen == 0):
                    return True
            # Past the list, the account itself is being changed
            elif self.auth.kid is None or self.mayLeaveKids():
                self.asked = False
                try:
                    actions[chosen - len(people)][1](people[1:])
                except TubiAuthError as err:
                    self.say(self.text(30087) if self.asked and err.status == 403 else self.text(30021) % err)

    def line(self, person, current):
        ages = agesOf(person)
        name = person.get('name') or '?'
        name = self.text(30083) % (name, ages) if ages else name
        return '[B]%s[/B]' % name if current else name

    def switch(self, person, own):
        if not own and not person.get('access_token'):
            self.say(self.text(30066))
            return False
        if own and not self.mayLeaveKids():
            return False
        self.auth.switchProfile(None if own else person['tubi_id'])
        self.dialog.notification(self.title, self.text(30071) % (person.get('name') or '?'))
        return True

    # --------------------------------------------------------------- asking

    def askName(self, now=''):
        return (self.dialog.input(self.text(30084), defaultt=now) or '').strip()[:NAME_LENGTH]

    def askAges(self, now=None):
        """Tubi's number for the ages picked, or None."""
        numbers = [number for number, _ in AGES]
        chosen = self.dialog.select(self.text(30085), [self.text(30086) % ages for _, ages in AGES],
                                    preselect=numbers.index(now) if now in numbers else 0)
        return numbers[chosen] if chosen >= 0 else None

    def askNewPin(self):
        """A new four digit PIN, or None when given up on."""
        while True:
            pin = self.dialog.input(self.text(30088), type=xbmcgui.INPUT_NUMERIC)
            if not pin:
                return None
            if len(pin) == PIN_LENGTH and pin.isdigit():
                return pin
            self.say(self.text(30089))

    def askPassword(self):
        """The account's password, which Tubi then checks, or None."""
        if not self.auth.accountHas()[0]:
            self.say(self.text(30090))
            return None
        self.asked = True
        return self.dialog.input(self.text(30091), option=xbmcgui.ALPHANUM_HIDE_INPUT) or None

    # -------------------------------------------------------------- changing

    def add(self, kids):
        name = self.askName()
        if not name:
            return
        ages = self.askAges()
        if ages is None:
            return
        pin = None
        if not self.auth.accountHas()[1] and self.dialog.yesno(self.title, self.text(30092)):
            pin = self.askNewPin()
            if pin is None:
                return
        self.auth.addKid(name, ages, pin)
        self.dialog.notification(self.title, self.text(30093) % name)

    def manage(self, kids):
        chosen = self.dialog.select(self.text(30081), [self.line(kid, False) for kid in kids])
        if chosen < 0:
            return
        kid = kids[chosen]
        what = self.dialog.contextmenu([self.text(30094), self.text(30095), self.text(30096)])
        if what >= 0:
            (self.rename, self.changeAges, self.delete)[what](kid)

    def rename(self, kid):
        name = self.askName(kid.get('name') or '')
        if name and name != kid.get('name'):
            self.auth.renameKid(kid['tubi_id'], name)

    def changeAges(self, kid):
        ages = self.askAges(kid.get('rating'))
        if ages is None or ages == kid.get('rating'):
            return
        password = self.askPassword()
        if password:
            self.auth.rateKid(kid['tubi_id'], ages, password)

    def changePin(self, kids):
        pin = self.askNewPin()
        password = self.askPassword() if pin else None
        if password:
            self.auth.setPin(pin, password)
            self.dialog.notification(self.title, self.text(30097))

    def delete(self, kid):
        name = kid.get('name') or '?'
        if not self.dialog.yesno(self.text(30096), self.text(30098) % name):
            return
        password = self.askPassword()
        if password:
            self.auth.deleteKid(kid['tubi_id'], password)
            self.dialog.notification(self.title, self.text(30099) % name)


def show(auth, text, mayLeaveKids):
    """Open the screen. True when another profile was switched to."""
    screen = Profiles(auth, text, mayLeaveKids)
    if not auth.signedIn:
        screen.say(text(30072))
        return False
    try:
        return screen.show()
    except TubiAuthError as err:
        screen.say(text(30021) % err)
        return False
