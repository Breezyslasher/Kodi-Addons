# -*- coding: utf-8 -*-
"""
scrcpy Launcher Service - Auto-detect USB devices
"""

import os
import subprocess
import platform
import time
import xbmcaddon
import xbmcgui
import xbmc

import scrcpy_common as common

ADDON = xbmcaddon.Addon(id='script.scrcpy-launcher')
ADDON_PATH = ADDON.getAddonInfo('path')
ADDON_NAME = ADDON.getAddonInfo('name')

ARCH = platform.machine()

if ARCH == 'aarch64':
    BIN_PATH = os.path.join(ADDON_PATH, 'bin', 'lib_arm64')
else:
    BIN_PATH = os.path.join(ADDON_PATH, 'bin', 'lib_x64')

ADB_PATH = os.path.join(BIN_PATH, 'adb')
SCRCPY_PATH = os.path.join(BIN_PATH, 'scrcpy')
SCRCPY_SERVER = os.path.join(BIN_PATH, 'scrcpy-server')

IS_LIBREELEC = os.path.exists('/storage/.kodi')

# Serial of the device auto-start last launched for. Persisted because
# Kodi (and this service) restarts after scrcpy exits; without it the
# still-plugged-in phone would be "new" again and relaunch immediately.
LAST_DEVICE_FILE = '/storage/.kodi/temp/scrcpy_autostart_device'

# Track state
last_device = None
scrcpy_running = False


def log(msg):
    xbmc.log(f"[{ADDON_NAME}] {msg}", xbmc.LOGINFO)


def get_setting(sid, stype='string'):
    # Refresh addon to get latest settings
    addon = xbmcaddon.Addon(id='script.scrcpy-launcher')
    val = addon.getSetting(sid)
    if stype == 'bool':
        return val.lower() == 'true'
    elif stype == 'int':
        try:
            return int(val) if val else 0
        except:
            return 0
    return val


def get_render():
    r = get_setting('render_driver', 'int')
    return {0: '', 1: 'opengles2', 2: 'opengl', 3: 'software'}.get(r, 'opengles2')


def read_option_settings():
    return {
        'fps': get_setting('fps', 'int'),
        'size': get_setting('size', 'int'),
        'bitrate': get_setting('bitrate'),
        'video_codec': get_setting('video_codec', 'int'),
        'crop': get_setting('crop'),
        'fullscreen': get_setting('fullscreen', 'bool'),
        'audio_enabled': get_setting('audio_enabled', 'bool'),
        'audio_codec': get_setting('audio_codec', 'int'),
        'stay_awake': get_setting('stay_awake', 'bool'),
        'turn_screen_off': get_setting('turn_screen_off', 'bool'),
        'shortcut_mod': get_setting('shortcut_mod', 'int'),
        'extra_args': get_setting('extra_args'),
    }


def build_env():
    env = os.environ.copy()
    env['PATH'] = f"{BIN_PATH}:{env.get('PATH', '')}"
    env['LD_LIBRARY_PATH'] = BIN_PATH
    env['SCRCPY_SERVER_PATH'] = SCRCPY_SERVER
    env['ADB'] = ADB_PATH
    return env


def start_adb_server():
    """Start the adb server; returns True only if adb reports success."""
    try:
        res = subprocess.run([ADB_PATH, 'start-server'], env=build_env(),
                             capture_output=True, text=True, timeout=10)
    except Exception as e:
        log(f"Failed to start ADB server: {e}")
        return False
    if res.returncode != 0:
        log(f"Failed to start ADB server (exit {res.returncode}): "
            f"{(res.stderr or res.stdout or '').strip()}")
        return False
    log("ADB server started")
    return True


def get_usb_device():
    """Check for connected USB device"""
    try:
        result = subprocess.run(
            [ADB_PATH, 'devices'],
            env=build_env(),
            capture_output=True,
            text=True,
            timeout=5
        )
        
        if result.returncode == 0:
            lines = result.stdout.strip().split('\n')
            for line in lines[1:]:
                if '\tdevice' in line:
                    device_id = line.split('\t')[0]
                    # Only return USB devices (no IP:port format)
                    if ':' not in device_id:
                        return device_id
        else:
            log(f"adb devices failed (exit {result.returncode}): {result.stderr.strip()}")
    except Exception as e:
        log(f"Error checking devices: {e}")
    
    return None


def load_last_device():
    try:
        with open(LAST_DEVICE_FILE) as f:
            return f.read().strip() or None
    except OSError:
        return None


def save_last_device(device):
    try:
        if device:
            with open(LAST_DEVICE_FILE, 'w') as f:
                f.write(device)
        elif os.path.exists(LAST_DEVICE_FILE):
            os.remove(LAST_DEVICE_FILE)
    except OSError as e:
        log(f"Could not update {LAST_DEVICE_FILE}: {e}")


def launch_scrcpy(device):
    """Launch scrcpy for USB device"""
    global scrcpy_running
    
    log("=== Auto-launching scrcpy ===")
    
    common.ensure_executable(ADB_PATH, log)
    common.ensure_executable(SCRCPY_PATH, log)
    
    if not IS_LIBREELEC:
        # Desktop - just notify, don't auto-launch (would block Kodi)
        xbmcgui.Dialog().notification(ADDON_NAME, "Phone connected! Use addon to stream.", time=3000)
        return

    caps = common.Caps(common.detect_version(
        SCRCPY_PATH,
        run=lambda cmd: subprocess.run(cmd, env=build_env(),
                                       capture_output=True, timeout=10)))
    log(f"scrcpy client version: {caps.label}")

    cmd = [SCRCPY_PATH]
    render = get_render()
    if render:
        cmd.append(f'--render-driver={render}')
    cmd.extend(['-s', device])
    cmd.extend(common.build_option_args(read_option_settings(), caps, log))
    
    log(f"scrcpy cmd: {cmd}")
    
    launcher = "/storage/.kodi/temp/scrcpy_launch.sh"
    script = common.build_launch_script(
        BIN_PATH, ADB_PATH, SCRCPY_SERVER, cmd,
        log_path="/storage/.kodi/temp/scrcpy.log",
        title='AUTO START')
    with open(launcher, 'w') as f:
        f.write(script)
    common.ensure_executable(launcher, log)
    
    xbmcgui.Dialog().notification(ADDON_NAME, "Phone connected! Starting scrcpy...", time=2000)
    time.sleep(1)
    
    scrcpy_running = True
    save_last_device(device)
    subprocess.Popen(['systemd-run', '/bin/sh', launcher])


class ScrcpyMonitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.check_interval = 3  # seconds
        log("Service started")
    
    def run(self):
        global last_device, scrcpy_running
        
        if IS_LIBREELEC:
            last_device = load_last_device()
        adb_started = False
        
        while not self.abortRequested():
            # Only touch adb when auto-start is enabled
            if get_setting('auto_start', 'bool'):
                if not adb_started:
                    common.ensure_executable(ADB_PATH, log)
                    adb_started = start_adb_server()
                    if not adb_started:
                        if self.waitForAbort(30):
                            break
                        continue
                
                device = get_usb_device()
                
                if device and device != last_device and not scrcpy_running:
                    log(f"New device detected: {device}")
                    last_device = device
                    launch_scrcpy(device)
                elif not device:
                    if last_device:
                        save_last_device(None)
                    last_device = None
                    scrcpy_running = False
            
            # Wait before next check
            if self.waitForAbort(self.check_interval):
                break
        
        log("Service stopped")


if __name__ == '__main__':
    monitor = ScrcpyMonitor()
    monitor.run()
