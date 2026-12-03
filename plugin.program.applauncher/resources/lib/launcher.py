"""Start an app on LibreELEC, the way the Steamlink and VitaPlex add-ons do.

resources/bin/launch.sh is started as a transient systemd unit, so it keeps
running after it stops Kodi. It runs the app in a Docker container (see
resources/bin/run.sh and bin/launch-container.sh) and starts Kodi again when
the app exits. Until Kodi is stopped, this follows the unit's log to show
progress: lines starting ###STATUS(n):text, ###ACTION(...) and ###ERROR(n).
"""
import getpass
import json
import os
import pathlib
import re

import xbmc
import xbmcgui
from xbmcvfs import translatePath

ADDON_ID = 'plugin.program.applauncher'
UNIT = 'applauncher'

# Progress (percent) once each status is reached
STATUS_PERCENT = {
    100: 2, 102: 4, 103: 6, 104: 8, 105: 10, 106: 45, 107: 50, 108: 55, 109: 85, 110: 92, 120: 100,
}
# Lines worth showing under the status while it works
DETAIL = re.compile(r'^(Get:\d+|Unpacking |Setting up |Downloading update|Installing |Installed |'
                    r'.* is up to date|Update check failed|Update failed)')


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def addon_data_path(sub=''):
    return translatePath('special://profile/addon_data/%s' % ADDON_ID).rstrip('/') + sub


def resource_path(sub_path):
    here = pathlib.Path(__file__).parent.parent.absolute()   # resources/
    return translatePath('%s/%s' % (here, sub_path))


def kodi_alsa_device():
    """Kodi's ALSA output as an ALSA device name, or '' if not ALSA.

    The setting is 'ALSA:hdmi:CARD=PCH,DEV=0', and on newer Kodi versions
    'ALSA:hdmi:CARD=PCH,DEV=0|HDA Intel PCH' (a label after the '|').
    """
    try:
        req = {'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.GetSettingValue',
               'params': {'setting': 'audiooutput.audiodevice'}}
        value = json.loads(xbmc.executeJSONRPC(json.dumps(req)))['result']['value']
    except Exception as e:
        log('could not read the audio device: %s' % e, xbmc.LOGWARNING)
        return ''
    service, _, device = value.partition(':')
    if service != 'ALSA':
        return ''
    return device.split('|', 1)[0]


def write_launch_file(app, addon):
    data = addon_data_path('/data')
    os.makedirs(data, exist_ok=True)
    spec = dict(app)
    spec['update'] = addon.getSettingBool('update_on_launch')
    spec['stable_only'] = addon.getSettingBool('stable_only')
    with open(os.path.join(data, 'launch.json'), 'w', encoding='utf-8') as f:
        json.dump(spec, f)


def launch(app, addon):
    name = app['name']
    write_launch_file(app, addon)

    systemd_args = ['--property=Type=exec', '--unit=%s' % UNIT]
    command = 'bash "%s"' % resource_path('bin/launch.sh')
    if os.environ.get('DBUS_SESSION_BUS_ADDRESS') or os.environ.get('XDG_RUNTIME_DIR'):
        systemd_args.append('--user')
    elif os.geteuid() != 0:
        command = 'sudo -u %s %s' % (getpass.getuser(), command)

    env = {'ADDON_PROFILE_PATH': addon_data_path()}
    try:
        env['APPLAUNCHER_EXIT_KEYBOARD'] = '1' if addon.getSettingBool('exit_hotkey_keyboard') else '0'
        env['APPLAUNCHER_EXIT_GAMEPAD'] = ['off', 'l1r1', 'l3r3', 'selectstart'][addon.getSettingInt('exit_hotkey_gamepad')]
        env['APPLAUNCHER_EXIT_HOLD'] = str(addon.getSettingInt('exit_hotkey_hold'))
    except Exception as e:
        log('could not read settings: %s' % e, xbmc.LOGWARNING)
    device = kodi_alsa_device()
    if device:
        env['KODI_AUDIO_DEVICE'] = device
    for key, value in env.items():
        systemd_args.append('--setenv=%s="%s"' % (key, value))
    launch_command = 'systemd-run %s %s' % (' '.join(systemd_args), command)

    logfile = addon_data_path('/applauncher.log')
    if os.path.exists(logfile):
        os.unlink(logfile)

    log('launching %s: %s' % (app['id'], launch_command))
    dialog = xbmcgui.DialogProgress()
    dialog.create(name, addon.getLocalizedString(30201) % name)
    xbmc.sleep(200)

    if os.system(launch_command) != 0:
        log('launch failed: %s' % launch_command, xbmc.LOGERROR)
        dialog.close()
        xbmcgui.Dialog().ok(name, addon.getLocalizedString(30203) % name)
        return

    monitor = xbmc.Monitor()
    waited = 0
    while not os.path.exists(logfile):
        if monitor.waitForAbort(0.1) or dialog.iscanceled() or waited > 300:
            dialog.close()
            if waited > 300:
                xbmcgui.Dialog().ok(name, addon.getLocalizedString(30203) % name)
            return
        waited += 1

    percent, message, detail, last_line = 1, addon.getLocalizedString(30201) % name, '', ''
    with open(logfile, 'r', encoding='utf-8', errors='replace') as f:
        while not monitor.abortRequested():
            if dialog.iscanceled():
                log('cancelled, stopping %s' % UNIT)
                os.system('systemctl %s stop %s' % ('--user' if '--user' in systemd_args else '', UNIT))
                return
            line = f.readline()
            if not line:
                xbmc.sleep(20)
                continue
            line = line.rstrip('\r\n')

            if line.startswith('###ACTION(kodi-stop)'):
                xbmc.sleep(1000)  # keep the dialog up until Kodi goes away
                return
            if line.startswith('###ACTION(kodi-start)'):
                dialog.close()
                return
            if line.startswith('###ERROR('):
                dialog.close()
                xbmcgui.Dialog().ok(name, '%s\n\n%s\n\n%s' % (
                    addon.getLocalizedString(30203) % name, last_line, addon.getLocalizedString(30204)))
                return

            match = re.match(r'###STATUS\((\d+)\):(.+)', line)
            if match:
                percent = max(percent, STATUS_PERCENT.get(int(match.group(1)), percent))
                message, detail = match.group(2), ''
            else:
                if line.strip():
                    last_line = line.strip()
                if DETAIL.match(line):
                    detail = line
                    if percent < 45 and line.startswith(('Get:', 'Setting up')):
                        percent += 0.05  # first start's packages: creep along
                m = re.match(r'Downloading update (\d+)%', line)
                if m:
                    percent = 55 + int(m.group(1)) * 3 // 10
            dialog.update(int(percent), '%s\n%s' % (message, detail))


def reset():
    cmd = 'ADDON_PROFILE_PATH="%s" bash "%s"' % (addon_data_path(), resource_path('bin/cleanup.sh'))
    log(cmd)
    return os.system(cmd) == 0
