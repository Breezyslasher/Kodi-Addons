import getpass
import json
import re
import io
import subprocess
from subprocess import Popen, PIPE, STDOUT, DEVNULL
import os
import pathlib
import xbmc
import xbmcgui
from xbmcvfs import translatePath

def launch(addon):
    # Initialise argument vars
    systemd_args = []
    steamlink_command = f'bash {get_resource_path("bin/launch.sh")}'
    steamlink_args = []

    systemd_args.append('--property=Type=exec')
    systemd_args.append('--unit=steamlink')

    # Check if systemd-run can be used in user-mode
    systemctl_mode = ''
    if user_systemd_running():
        systemd_args.append('--user')
        systemctl_mode = ' --user'  # the unit has to be stopped in the same mode
    elif os.geteuid() != 0:
        # If systemd user-mode can't be used and the current kodi-user is not root, try sudo for switching (OSMC)
        steamlink_command = f'sudo -u {getpass.getuser()} {steamlink_command}'

    # Append addon path
    systemd_args.append(f'--setenv=ADDON_PROFILE_PATH="{get_addon_data_path()}"')

    # Exit hotkey settings (x86_64 container, see resources/bin/bin/exit-hotkey.py)
    try:
        gamepad = ['off', 'l1r1', 'l3r3', 'selectstart'][addon.getSettingInt('exit_hotkey_gamepad')]
        systemd_args.append('--setenv=STEAMLINK_EXIT_KEYBOARD={}'.format(
            1 if addon.getSettingBool('exit_hotkey_keyboard') else 0))
        systemd_args.append(f'--setenv=STEAMLINK_EXIT_GAMEPAD={gamepad}')
        systemd_args.append('--setenv=STEAMLINK_EXIT_HOLD={}'.format(addon.getSettingInt('exit_hotkey_hold')))
        update_days = [0, 1, 7][addon.getSettingInt('update_check')]
        systemd_args.append(f'--setenv=STEAMLINK_UPDATE_DAYS={update_days}')
    except Exception as e:
        xbmc.log(f'steamlink: could not read exit hotkey settings: {e}', xbmc.LOGWARNING)

    # Pass Kodi's ALSA output device so Steam Link plays on the same output
    # (used by the x86_64 container, which runs its own PulseAudio)
    try:
        service, device_name = get_kodi_audio_device()
        if service == 'ALSA' and device_name:
            systemd_args.append(f'--setenv=KODI_AUDIO_DEVICE="{device_name}"')
    except Exception as e:
        xbmc.log(f'steamlink: could not read Kodi audio device: {e}', xbmc.LOGWARNING)

    # Create command to launch steamlink
    launch_command = 'systemd-run {} {}'.format(' '.join(systemd_args), steamlink_command)

    # Prepare logging
    logfile = f'{get_addon_data_path()}/steamlink.log'
    if os.path.exists(logfile):
        os.unlink(logfile)

    # Prepare the command
    command = f'{launch_command} ' + ' '.join(steamlink_args)
    stop_command = f'systemctl{systemctl_mode} stop steamlink'

    # Log the command so debugging problems is easier
    xbmc.log(f'Launching steamlink: {command}', xbmc.LOGINFO)

    # Show a dialog
    launch_label = "" #addon.getLocalizedString(30202)
    message = launch_label

    p_dialog = xbmcgui.DialogProgress()
    p_dialog.create(addon.getLocalizedString(30200), launch_label)

    # Wait for the dialog to pop up
    xbmc.sleep(200)

    # Run the command
    exitcode = os.system(command)

    if exitcode != 0:
        # If steamlink did not start notify the user
        xbmc.log(f'Launching steamlink failed ({exitcode}): ' + command, xbmc.LOGERROR)
        p_dialog.close()
        dialog = xbmcgui.Dialog()
        dialog.ok(addon.getLocalizedString(30200), addon.getLocalizedString(30203))
        return

    # This is an estimate of how many lines of output there should be to guess the progress
    line_max = 3500
    line_nr = 0
    line = ''
    message=''
    sub_message=''

    # Wait for log file to exist. launch.sh can fail before it creates it (for
    # example on an unsupported platform), so give up after a while, and let
    # the user cancel meanwhile.
    xbmc.log(f'Waiting to read: {logfile}', xbmc.LOGINFO)
    waited_ms = 0
    while not os.path.exists(logfile):
        if p_dialog.iscanceled() or waited_ms >= 30000:
            xbmc.log(f'steamlink: no log after {waited_ms} ms, stopping: {stop_command}', xbmc.LOGERROR)
            os.system(stop_command)
            p_dialog.close()
            if waited_ms >= 30000:
                xbmcgui.Dialog().ok(addon.getLocalizedString(30200), addon.getLocalizedString(30203))
            return
        xbmc.sleep(50)
        waited_ms += 50

    # If the command was successful, display status messages and wait for steamlink to shut down kodi
    xbmc.log(f'Reading: {logfile}', xbmc.LOGINFO)
    is_active_command = ['systemctl'] + systemctl_mode.split() + ['is-active', '--quiet', 'steamlink']
    idle_ms = 0
    with open(logfile, 'r', encoding='utf-8') as f:
        while True:
            if p_dialog.iscanceled():
                xbmc.log(f'Stopping steamlink: {stop_command}', xbmc.LOGINFO)
                exitcode = os.system(stop_command)

                if exitcode != 0:
                    # If steamlink did not stop notify the user
                    xbmc.log(f'Stopping steamlink failed ({exitcode}): ' + stop_command, xbmc.LOGERROR)
                    p_dialog.close()
                    dialog = xbmcgui.Dialog()
                    dialog.ok(addon.getLocalizedString(30200), 'Stop failed')

                return

            line = f.readline()

            if not line:
                xbmc.sleep(10)
                idle_ms += 10
                # The launcher ended without a final status line (killed, or
                # an old launcher): don't wait forever.
                if idle_ms >= 1000:
                    idle_ms = 0
                    if subprocess.run(is_active_command, stdout=DEVNULL, stderr=DEVNULL).returncode != 0:
                        line = f.readline()  # anything written just before it ended
                        if not line:
                            xbmc.log('steamlink: launcher ended without a result', xbmc.LOGERROR)
                            p_dialog.close()
                            xbmcgui.Dialog().ok(addon.getLocalizedString(30200), addon.getLocalizedString(30203))
                            return
                if not line:
                    continue
            idle_ms = 0

            if line.startswith("###ACTION(kodi-stop)"):
                xbmc.log(f'steamlink: Waiting to exit...', xbmc.LOGINFO)
                xbmc.sleep(1000) # Keep dialog open until kodi stops
                xbmc.log(f'steamlink: Finished waiting', xbmc.LOGINFO)
                return

            if line.startswith("###ACTION(kodi-start)"):
                xbmc.log(f'steamlink: Finished waiting', xbmc.LOGINFO)
                return

            if line.startswith("###ERROR("):
                xbmc.log(f'steamlink: Finished waiting due to error: {line.strip()}', xbmc.LOGINFO)
                p_dialog.close()
                # '###ERROR(code)' or '###ERROR(code):explanation'
                detail = line.split(':', 1)[1].strip() if ':' in line else ''
                dialog = xbmcgui.Dialog()
                dialog.ok(addon.getLocalizedString(30200), f'Failed to launch\n{detail}'.strip())

                return

            # Download progress from flatpak (x86_64): fills the bar up to
            # where status 110 continues, so the first start shows real
            # progress instead of a guess.
            progress = re.search(r"###PROGRESS\((\d+)\):(.*)", line)
            if progress is not None:
                line_nr = max(line_nr, 200 + int(progress.group(1)) * 1550 // 100)
                sub_message = progress.group(2)
                p_dialog.update(int(round(line_nr / line_max * 100)), f'{message}\n{sub_message}')
                continue

            match = re.search(r"###STATUS\((\d+)\):(.+)", line);
            if match is not None:
                # Bump the progress along at certain milestones. (No 'match'
                # statement: it needs Python 3.10, Kodi 19 has 3.8.)
                status = match.group(1)
                if status == '110': # Steamlink dependencies (check and possibly installing)
                    xbmc.log(f'Line count: {line_nr}', xbmc.LOGINFO)
                    line_nr = 1800
                elif status == '120': # Starting steamlink 'shell'
                    xbmc.log(f'Line count: {line_nr}', xbmc.LOGINFO)
                    line_nr = line_max * 2

                message = match.group(2)
                sub_message = ''
            else:
                match = re.search(r"^(Step \d+/\d+|Get:\d+|Unpacking |Setting up |Downloading update|Unpacking update)", line);
                if match is not None:
                    sub_message = line

            percent = int(round(line_nr / line_max * 100))
            p_dialog.update(percent, f'{message}\n{sub_message}')
            line_nr += 1

def reset(addon):
    c_dialog = xbmcgui.Dialog()
    confirm_reset = c_dialog.yesno(f'{addon.getLocalizedString(30002)}', f'{addon.getLocalizedString(30003)}?')

    if confirm_reset is False:
        return

    cmd = ['bash', get_resource_path('bin/cleanup.sh')]
    xbmc.log(f'steamlink: {" ".join(cmd)}', xbmc.LOGINFO)
    result = subprocess.run(cmd, stdout=PIPE, stderr=STDOUT, text=True)
    xbmc.log(f'steamlink: reset exited {result.returncode}: {result.stdout}', xbmc.LOGINFO)

    message = addon.getLocalizedString(30204 if result.returncode == 0 else 30205)
    xbmcgui.Dialog().ok(addon.getLocalizedString(30002), message)

def speaker_test(addon, speakers):
    dialog = xbmcgui.Dialog()
    service, device_name = get_kodi_audio_device()

    if service == 'ALSA':
        p_dialog = xbmcgui.DialogProgress()
        p_dialog.create('Speaker test', 'Initializing...')

        # Make sure Kodi does not keep the device occupied
        streamsilence_user_setting = get_kodi_setting('audiooutput.streamsilence')
        set_kodi_setting('audiooutput.streamsilence', 0)

        # Write new config file
        speaker_setup_write_alsa_config(addon)

        # Get Path for steamlink home
        home_path = get_steamlink_home_path()

        # Get device name foor surround sound
        non_lfe_speakers = speakers - 1
        device_name = 'surround{}1'.format(non_lfe_speakers)

        for speaker in range(speakers):
            # Display dialog text
            speaker_channel = addon.getSettingInt('alsa_surround_{}1_{}'.format(non_lfe_speakers, speaker))

            # Prepare dialog info
            dialog_percent = int(round((speaker + 1) / speakers * 100))
            dialog_text = 'Testing {} speaker on channel {}...' \
                .format(addon.getLocalizedString(30030 + speaker), speaker_channel)

            # Prepare command
            cmd = 'HOME="{}" speaker-test --nloops 1 --device {} --channels {} --speaker {}' \
                .format(home_path, device_name, speakers, speaker + 1)

            # For same reason the device is not always available, try until the command succeeds
            exit_code = 1
            while exit_code != 0:
                # Stop if user aborts test dialog
                if p_dialog.iscanceled():
                    break

                # Update dialog info
                p_dialog.update(dialog_percent, dialog_text)

                # Play test sound
                xbmc.log(cmd, xbmc.LOGINFO)
                exit_code = os.system(cmd)

                # If the command failed, tell the user and wait for a short time before retrying
                if exit_code != 0:
                    xbmc.log('Failed executing "{}"'.format(cmd), xbmc.LOGWARNING)

                    p_dialog.update(
                        dialog_percent,
                        'Waiting for {}.1 Surround audio device to become available...'.format(non_lfe_speakers)
                    )

                    xbmc.sleep(500)

            # Stop if user aborts test dialog
            if p_dialog.iscanceled():
                break

        # Restore user setting
        set_kodi_setting('audiooutput.streamsilence', streamsilence_user_setting)

        # Close the progress bar
        p_dialog.close()

    else:
        dialog.ok('Speaker test', 'Audio service is {}, not ALSA.\n\nTest aborted.'.format(service))

    addon.openSettings()


def speaker_setup_write_alsa_config(addon):
    asoundrc_template_path = get_resource_path('template/asoundrc')
    asoundrc_dir = "{}/.config/alsa".format(get_steamlink_home_path())
    asoundrc_path = "{}/asoundrc".format(asoundrc_dir)

    service, device_name = get_kodi_audio_device()
    template = pathlib.Path(asoundrc_template_path).read_text()

    # Only set default device if a non-default device is configured
    if device_name == 'default':
        template = template.replace('%default_device%', '')
    else:
        template = template.replace('%default_device%', 'pcm.!default "{}"'.format(device_name))

    # Set the device
    template = template.replace('%device%', device_name)

    for speakers in [6, 8]:
        for speaker in range(speakers):
            # Get setting id and channel
            setting_id = 'alsa_surround_{}1_{}'.format(speakers - 1, speaker)
            template_var = '%{}%'.format(setting_id)
            channel = addon.getSetting(setting_id)

            # Replace template var
            template = template.replace(template_var, channel)

    # Ensure dir exists
    if not os.path.exists(asoundrc_dir):
        os.mkdir(asoundrc_dir)

    # Write new config to asoundrc file
    pathlib.Path(asoundrc_path).write_text(template)
    xbmc.log('New ALSA config file written to {}'.format(asoundrc_path), xbmc.LOGINFO)


def user_systemd_running():
    """True if a systemd user instance is running, so 'systemd-run --user' works.

    XDG_RUNTIME_DIR or DBUS_SESSION_BUS_ADDRESS being set doesn't prove that.
    """
    try:
        state = subprocess.run(['systemctl', '--user', 'is-system-running'], stdout=PIPE,
                               stderr=DEVNULL, text=True, timeout=5).stdout.strip()
    except Exception as e:
        xbmc.log(f'steamlink: systemctl --user is-system-running failed: {e}', xbmc.LOGINFO)
        return False
    xbmc.log(f'steamlink: systemd user instance: {state or "none"}', xbmc.LOGINFO)
    return state in ('running', 'degraded', 'starting', 'initializing')


def get_resource_path(sub_path):
    return translatePath(pathlib.Path(__file__).parent.absolute().__str__() + '/resources/' + sub_path)


def get_addon_data_path(sub_path=''):
    return translatePath('special://profile/addon_data/plugin.program.steamlink' + sub_path)


def get_steamlink_home_path():
    return "{}/steamlink-home".format(get_addon_data_path())

def get_kodi_setting(setting):
    request = {
        'jsonrpc': '2.0',
        'method': 'Settings.GetSettingValue',
        'params': {'setting': setting},
        'id': 1
    }
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    return response['result']['value']


def set_kodi_setting(setting, value):
    request = {
        'jsonrpc': '2.0',
        'method': 'Settings.SetSettingValue',
        'params': {'setting': setting, 'value': value},
        'id': 1
    }
    json.loads(xbmc.executeJSONRPC(json.dumps(request)))


def get_kodi_audio_device():
    """Kodi's audio device as (service, device), e.g. ('ALSA', 'hdmi:CARD=PCH,DEV=0').

    Newer Kodi versions append the device's display name after a '|'
    ('ALSA:hdmi:CARD=PCH,DEV=0|HDA Intel PCH, HDMI 0'), which is not part of
    the ALSA device name and must not be passed on.
    """
    setting = get_kodi_setting('audiooutput.audiodevice').split('|', 1)[0]
    service, _, device = setting.partition(':')
    return service, device
