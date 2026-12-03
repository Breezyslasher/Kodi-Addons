# -*- coding: utf-8 -*-
"""
Shared helpers for main.py and service.py (no Kodi imports, so this
module can be tested outside Kodi).

- scrcpy client version detection, so only flags the bundled client
  understands are passed (the arm64 build is scrcpy 1.25, the x86_64
  build is 4.0).
- scrcpy argument building from settings.
- the LibreELEC systemd-run launch script, with every value quoted.
"""

import os
import re
import shlex
import subprocess

_VERSION_RE = re.compile(r'scrcpy v?(\d+)\.(\d+)(?:\.(\d+))?')
_BINARY_VERSION_RE = re.compile(rb'scrcpy v?(\d+)\.(\d+)(?:\.(\d+))? <https://')


def parse_version(text):
    """'scrcpy 3.3.4 <https://...>' -> (3, 3, 4); None if not found."""
    m = _VERSION_RE.search(text or '')
    if not m:
        return None
    return tuple(int(g or 0) for g in m.groups())


def version_from_binary(path):
    """Read the version banner embedded in the scrcpy executable.

    Works even when the binary cannot be executed here (missing shared
    libraries, sandboxing), because it only reads the file.
    """
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    m = _BINARY_VERSION_RE.search(data)
    if not m:
        return None
    return tuple(int(g or b'0') for g in m.groups())


def detect_version(scrcpy_path, run=None):
    """Return the scrcpy client version as a tuple, or None if unknown.

    run(cmd) -> CompletedProcess-like object with stdout/stderr bytes;
    defaults to a plain subprocess.run. Falls back to scanning the
    binary if `scrcpy --version` fails.
    """
    try:
        if run is None:
            res = subprocess.run([scrcpy_path, '--version'],
                                 capture_output=True, timeout=10)
        else:
            res = run([scrcpy_path, '--version'])
        out = (res.stdout or b'').decode(errors='replace')
        out += (res.stderr or b'').decode(errors='replace')
        ver = parse_version(out)
        if ver:
            return ver
    except Exception:
        pass
    return version_from_binary(scrcpy_path)


class Caps(object):
    """Which command-line flags a given scrcpy client version supports.

    An unknown version (None) is treated as current (3.x+), which is
    what the add-on was written for.
    """

    def __init__(self, version):
        self.version = version
        v = version or (99, 0, 0)
        self.v2 = v >= (2, 0, 0)      # audio, --video-codec, --video-bit-rate,
                                      # --list-displays, --display-id
        self.mouse_bind = v >= (2, 5, 0)   # --mouse-bind (replaced --forward-all-clicks)
        self.flac = v >= (2, 3, 0)
        self.new_display = v >= (3, 0, 0)

    @property
    def label(self):
        return '.'.join(str(x) for x in self.version) if self.version else 'unknown'

    def display_arg(self, display_id):
        if self.v2:
            return f'--display-id={display_id}'
        return f'--display={display_id}'

    def list_displays_args(self):
        """Args that make scrcpy print the display ids.

        scrcpy 1.x has no --list-displays; asking for a display that does
        not exist makes its server print the available ids instead.
        """
        if self.v2:
            return ['--list-displays']
        return ['--display=99999', '--no-display', '--no-control']


DISPLAY_ID_RE = re.compile(r'--display(?:-id)?[= ](\d+)')


def parse_display_ids(output):
    return sorted({int(i) for i in DISPLAY_ID_RE.findall(output or '')})


def split_user_args(text):
    """Split the free-form "extra arguments" setting like a shell would."""
    if not text:
        return []
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def build_option_args(s, caps, log=None, include_shortcut=True):
    """Build scrcpy options from a settings dict.

    s keys: fps, size, bitrate, video_codec, crop, fullscreen,
    audio_enabled, audio_codec, stay_awake, turn_screen_off,
    shortcut_mod, extra_args. Returns a list of argv items.
    """
    def note(msg):
        if log:
            log(msg)

    args = []
    if s.get('fps', 0) > 0:
        args.append(f"--max-fps={s['fps']}")
    if s.get('size', 0) > 0:
        args.append(f"--max-size={s['size']}")

    bitrate = (s.get('bitrate') or '').strip()
    if bitrate:
        flag = '--video-bit-rate' if caps.v2 else '--bit-rate'
        args.append(f'{flag}={bitrate}')

    codecs = {0: 'h264', 1: 'h265', 2: 'av1'}
    vc = s.get('video_codec', 0)
    if caps.v2:
        if vc in codecs:
            args.append(f'--video-codec={codecs[vc]}')
    elif vc not in (0, None):
        note(f"scrcpy {caps.label} only supports H.264; ignoring video codec setting")

    crop = (s.get('crop') or '').strip()
    if crop:
        args.append(f'--crop={crop}')

    if s.get('fullscreen'):
        args.append('--fullscreen')

    if caps.v2:
        if s.get('audio_enabled'):
            acodecs = {0: 'opus', 1: 'aac', 2: 'flac', 3: 'raw'}
            ac = acodecs.get(s.get('audio_codec', 0), 'opus')
            if ac == 'flac' and not caps.flac:
                ac = 'opus'
            args.append(f'--audio-codec={ac}')
        else:
            args.append('--no-audio')
    elif s.get('audio_enabled'):
        note(f"scrcpy {caps.label} has no audio forwarding; audio disabled")

    if s.get('stay_awake'):
        args.append('--stay-awake')
    if s.get('turn_screen_off'):
        args.append('--turn-screen-off')

    if include_shortcut:
        shortcut_map = {1: 'lalt', 2: 'lsuper', 3: 'ralt', 4: 'rsuper'}
        mod = shortcut_map.get(s.get('shortcut_mod', 0))
        if mod:
            args.append(f'--shortcut-mod={mod}')

    args.extend(split_user_args(s.get('extra_args')))
    return args


def forward_clicks_arg(caps):
    # "++++" forwards right/middle/4th/5th clicks to the device.
    return '--mouse-bind=++++' if caps.mouse_bind else '--forward-all-clicks'


def lib_env_exports(bin_path, adb_path, server_path):
    """Shell lines exporting what the bundled binaries need."""
    q = shlex.quote
    return (
        f'export PATH={q(bin_path)}"${{PATH:+:$PATH}}"\n'
        f'export LD_LIBRARY_PATH={q(bin_path)}"${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"\n'
        f'export SCRCPY_SERVER_PATH={q(server_path)}\n'
        f'export ADB={q(adb_path)}\n'
    )


def build_launch_script(bin_path, adb_path, server_path, scrcpy_argv,
                        log_path, connect_target=None, title='SCRCPY START'):
    """LibreELEC launcher: stop Kodi, run scrcpy, start Kodi again.

    Everything that comes from settings is passed through shlex.quote,
    because systemd-run executes this script as root.
    """
    q = shlex.quote
    cmd = ' '.join(q(a) for a in scrcpy_argv)
    lines = [
        '#!/bin/sh',
        f'LOG={q(log_path)}',
        f'echo {q("=== " + title + " ===")} > "$LOG"',
        'date >> "$LOG"',
        '',
        lib_env_exports(bin_path, adb_path, server_path).rstrip('\n'),
        '',
        'systemctl stop kodi',
        'sleep 1',
        '',
        f'{q(adb_path)} kill-server >> "$LOG" 2>&1',
        f'{q(adb_path)} start-server >> "$LOG" 2>&1 || echo "adb start-server failed: $?" >> "$LOG"',
        'sleep 1',
        '',
    ]
    if connect_target:
        lines += [f'{q(adb_path)} connect {q(connect_target)} >> "$LOG" 2>&1',
                  'sleep 1', '']
    lines += [
        f'echo {q("Running: " + cmd)} >> "$LOG"',
        f'{cmd} >> "$LOG" 2>&1',
        'echo "Exit: $?" >> "$LOG"',
        '',
        'systemctl start kodi',
        'echo "=== END ===" >> "$LOG"',
        '',
    ]
    return '\n'.join(lines)


def ensure_executable(path, log=None):
    """chmod +x if needed; never raises (the add-on dir may be read-only)."""
    try:
        if os.path.exists(path) and not os.access(path, os.X_OK):
            os.chmod(path, 0o755)
    except OSError as e:
        if log:
            log(f"Could not make {path} executable: {e}")
    return os.access(path, os.X_OK)
