#!/usr/bin/python3
"""CI helper for plugin.program.steamlink: create a virtual keyboard or
gamepad through /dev/uinput and press the add-on's exit hotkey.

  press_exit_hotkey.py keyboard   Ctrl + Alt + Backspace
  press_exit_hotkey.py gamepad    L1 + R1 + Select + Start, held 1.5 s
"""
import fcntl
import os
import struct
import sys
import time

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
EV_SYN, EV_KEY = 0, 1

COMBOS = {
    'keyboard': ([29, 56, 14], 0.3),                 # LEFTCTRL, LEFTALT, BACKSPACE
    'gamepad': ([0x136, 0x137, 0x13a, 0x13b], 1.5),  # TL, TR, SELECT, START
}


def emit(fd, ev_type, code, value):
    os.write(fd, struct.pack('llHHi', 0, 0, ev_type, code, value))


def main():
    keys, hold = COMBOS[sys.argv[1]]
    fd = os.open('/dev/uinput', os.O_WRONLY | os.O_NONBLOCK)
    fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
    for key in keys:
        fcntl.ioctl(fd, UI_SET_KEYBIT, key)
    # struct uinput_user_dev: name[80], input_id (4 x u16), ff_effects_max,
    # absmax/absmin/absfuzz/absflat[64]
    name = f'steamlink-ci-{sys.argv[1]}'.encode()
    os.write(fd, struct.pack('80s4HI256i', name, 3, 1, 1, 1, 0, *([0] * 256)))
    fcntl.ioctl(fd, UI_DEV_CREATE)
    time.sleep(4)  # let the watcher's rescan (every 2 s) open the new device

    for key in keys:
        emit(fd, EV_KEY, key, 1)
        emit(fd, EV_SYN, 0, 0)
        time.sleep(0.05)
    time.sleep(hold)
    for key in reversed(keys):
        emit(fd, EV_KEY, key, 0)
        emit(fd, EV_SYN, 0, 0)

    time.sleep(0.5)
    fcntl.ioctl(fd, UI_DEV_DESTROY)
    os.close(fd)
    print(f'pressed {sys.argv[1]} exit hotkey')


if __name__ == '__main__':
    main()
