#!/usr/bin/python3
"""Exit hotkey for Steam Link on x86_64.

The desktop (Flathub) Steam Link has no Exit button: it expects its window to
be closed, and the kiosk compositor it runs in (cage) has no window controls.
This watches every keyboard and gamepad and signals the launch script (the
PID given as argument) with SIGUSR1 when an exit combination is pressed:

  Keyboard: Ctrl + Alt + Backspace                      (--keyboard 1)
  Gamepad:  held together for --hold seconds (default 1), one of
            l1r1         L1 + R1 + Select (Back/View/Share) + Start (Menu/Options)
            l3r3         L3 + R3 (stick clicks) + Select + Start
            selectstart  Select + Start
            off          no gamepad exit

Both are set in the add-on settings, so a game that needs one can keep it.

Devices are read without grabbing them, so Steam Link still sees every event.
"""
import argparse
import glob
import os
import select
import signal
import struct
import sys
import time

EVENT = struct.Struct('llHHi')  # struct input_event on 64-bit
EV_KEY = 1

KEY_LEFTCTRL, KEY_RIGHTCTRL = 29, 97
KEY_LEFTALT, KEY_RIGHTALT = 56, 100
KEY_BACKSPACE = 14
BTN_TL, BTN_TR, BTN_SELECT, BTN_START = 0x136, 0x137, 0x13a, 0x13b
BTN_THUMBL, BTN_THUMBR = 0x13d, 0x13e

PAD_COMBOS = {
    'off': None,
    'l1r1': {BTN_TL, BTN_TR, BTN_SELECT, BTN_START},
    'l3r3': {BTN_THUMBL, BTN_THUMBR, BTN_SELECT, BTN_START},
    'selectstart': {BTN_SELECT, BTN_START},
}
RESCAN_SECONDS = 2.0


def keyboard_combo(pressed):
    return (KEY_BACKSPACE in pressed
            and (KEY_LEFTCTRL in pressed or KEY_RIGHTCTRL in pressed)
            and (KEY_LEFTALT in pressed or KEY_RIGHTALT in pressed))


def main():
    parser = argparse.ArgumentParser(description='Exit hotkey for Steam Link')
    parser.add_argument('--keyboard', type=int, choices=(0, 1), default=1)
    parser.add_argument('--gamepad', choices=sorted(PAD_COMBOS), default='l1r1')
    parser.add_argument('--hold', type=float, default=1.0)
    parser.add_argument('pid', type=int, help='process to send SIGUSR1')
    args = parser.parse_args()
    target = args.pid
    pad_combo = PAD_COMBOS[args.gamepad]

    if not args.keyboard and pad_combo is None:
        print('Exit hotkey disabled', flush=True)
        return 0

    devices = {}  # path -> fd
    pressed = {}  # fd -> set of held key codes
    last_scan = 0.0
    pad_since = None

    while True:
        now = time.monotonic()

        # Pick up controllers connected later, drop ones that went away
        if now - last_scan >= RESCAN_SECONDS:
            last_scan = now
            for path in glob.glob('/dev/input/event*'):
                if path not in devices:
                    try:
                        devices[path] = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                    except OSError:
                        pass

        readable, _, _ = select.select(list(devices.values()), [], [], 0.25)
        for fd in readable:
            try:
                data = os.read(fd, EVENT.size * 64)
            except BlockingIOError:
                continue
            except OSError:  # unplugged
                path = next(p for p, f in devices.items() if f == fd)
                del devices[path]
                pressed.pop(fd, None)
                os.close(fd)
                continue
            held = pressed.setdefault(fd, set())
            for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
                _, _, ev_type, code, value = EVENT.unpack_from(data, offset)
                if ev_type != EV_KEY:
                    continue
                if value:  # 1 = press, 2 = autorepeat
                    held.add(code)
                else:
                    held.discard(code)

        all_held = set().union(*pressed.values()) if pressed else set()

        triggered = bool(args.keyboard) and keyboard_combo(all_held)
        if pad_combo and pad_combo <= all_held:
            pad_since = pad_since or now
            triggered = triggered or now - pad_since >= args.hold
        else:
            pad_since = None

        if triggered:
            print('Exit hotkey pressed', flush=True)
            os.kill(target, signal.SIGUSR1)
            return 0


if __name__ == '__main__':
    sys.exit(main())
