"""Setup Transfer: back up this Kodi setup to one zip, or restore one."""
import datetime
import json
import os
import platform
import re
import struct
import subprocess
import sys
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
NAME = ADDON.getAddonInfo('name')
sys.path.insert(0, os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo('path')), 'resources', 'lib'))
import transfer  # noqa: E402

# The PS Vita port (github.com/SilverCrow2323/kodi-vita): a path has at most
# 10 names after the drive. In ux0:data/kodi-spdw/addons/ an add-on has 7 for
# itself, in ux0:kodi-addons/ 9; the port finds an add-on in either place.
VITA_DEEP_ADDONS = 'ux0:kodi-addons'
VITA_MAX_NAMES, VITA_MAX_DEEP_NAMES = 7, 9
VITA_MAX_FILE = (2 << 30) - 1

PLATFORMS = ('android', 'uwp', 'windows', 'ios', 'tvos', 'osx', 'webos', 'linux')


def S(string_id):
    return ADDON.getLocalizedString(string_id)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def tp(path):
    return xbmcvfs.translatePath(path)


def profile_path(name=''):
    path = tp('special://profile/addon_data/%s' % ADDON_ID)
    os.makedirs(path, exist_ok=True)
    return os.path.join(path, name)


def roots():
    return {'addons': os.path.join(tp('special://home'), 'addons'),
            'userdata': tp('special://masterprofile').rstrip('/\\')}


def is_vita():
    return tp('special://home').lower().startswith('ux0:')


def linux_distro():
    try:
        with open('/etc/os-release') as f:
            m = re.search(r'^ID="?([A-Za-z0-9._-]+)', f.read(), re.M)
        return m.group(1).lower() if m else ''
    except OSError:
        return ''


def this_platform():
    """What add-ons with compiled code must have been built for, e.g.
    'linux-x86_64-libreelec-py3.11', 'android-aarch64-py3.11'.

    Includes the Python version (compiled modules only load in the Python
    they were built for) and, on Linux, the distribution (LibreELEC and a
    desktop Linux on the same CPU still need different builds).
    """
    if is_vita():
        return 'vita-arm-py%d.%d' % sys.version_info[:2]
    os_name = next((p for p in PLATFORMS
                    if xbmc.getCondVisibility('System.Platform.%s' % p)), sys.platform)
    m = platform.machine().lower()
    arch = {'amd64': 'x86_64', 'x64': 'x86_64', 'arm64': 'aarch64',
            'armv7l': 'arm', 'armv8l': 'arm', 'armv7': 'arm'}.get(m, m)
    if arch == 'aarch64' and struct.calcsize('P') == 4:
        arch = 'arm'  # 32-bit Kodi on a 64-bit Android box
    if arch == 'x86_64' and struct.calcsize('P') == 4:
        arch = 'x86'
    parts = [os_name, arch]
    if os_name == 'linux' and linux_distro():
        parts.append(linux_distro())
    parts.append('py%d.%d' % sys.version_info[:2])
    return '-'.join(parts)


def kodi_major():
    try:
        return int(xbmc.getInfoLabel('System.BuildVersion').split('.')[0])
    except ValueError:
        return 0


def device_name():
    return xbmc.getInfoLabel('System.FriendlyName') or 'Kodi'


class Progress:
    def __init__(self, heading, line):
        self.dialog = xbmcgui.DialogProgress()
        self.dialog.create(heading, line)
        self.line, self.last = line, 0

    def __call__(self, done, total, name):
        if self.dialog.iscanceled():
            raise transfer.Cancelled()
        now = time.time()
        if now - self.last < 0.25 and done < total:
            return
        self.last = now
        self.dialog.update(int(done * 100 / total), '%s\n%s / %s\n%s' % (
            self.line, transfer.human_size(done), transfer.human_size(total), name[-60:]))

    def close(self):
        self.dialog.close()


# --- Backup --------------------------------------------------------------------

def choose_folder():
    folder = ADDON.getSetting('backup_folder')
    picked = xbmcgui.Dialog().browse(3, S(30110), 'files', '', False, False, folder)
    if not picked:
        return None
    ADDON.setSetting('backup_folder', picked)
    return picked


def do_backup():
    folder = choose_folder()
    if not folder:
        return
    stamp = datetime.datetime.now().strftime('%Y-%m-%d-%H%M')
    safe = re.sub(r'[^A-Za-z0-9._-]+', '-', device_name()).strip('-') or 'Kodi'
    filename = 'kodi-setup-%s-%s.zip' % (safe, stamp)

    local_folder = tp(folder)
    if os.path.isdir(local_folder):
        work_dir, remote = local_folder, None
    else:  # a network share: build in temp, then copy
        work_dir, remote = tp('special://temp'), folder.rstrip('/') + '/' + filename
    dest = os.path.join(work_dir, filename)

    r = roots()
    exclude = [profile_path(), tp('special://temp')]
    if remote is None:
        exclude.append(local_folder)  # don't back up older backups
    include_thumbs = ADDON.getSettingBool('include_thumbnails')

    estimate = sum(f[2] for f in transfer.collect(r, include_thumbs, exclude))
    try:
        free = transfer.shutil.disk_usage(work_dir).free
    except OSError:
        free = None
    if free is not None and free < estimate * 0.9 and not xbmcgui.Dialog().yesno(
            NAME, S(30111) % (transfer.human_size(estimate), transfer.human_size(free))):
        return

    manifest = {'created': datetime.datetime.now().isoformat(timespec='seconds'),
                'device': device_name(), 'platform': this_platform(),
                'kodi': xbmc.getInfoLabel('System.BuildVersion'), 'kodi_major': kodi_major(),
                'made_by': '%s %s' % (ADDON_ID, ADDON.getAddonInfo('version'))}
    progress = Progress(NAME, S(30112))
    try:
        manifest = transfer.backup(r, dest, manifest, include_thumbs, exclude, progress,
                                   temp_dir=tp('special://temp'))
        if remote:
            progress.dialog.update(100, S(30113))
            ok = xbmcvfs.copy(dest, remote)
            os.remove(dest)
            if not ok:
                raise IOError(S(30114) % folder)
            dest = remote
    except transfer.Cancelled:
        progress.close()
        return
    except Exception as e:
        progress.close()
        log('backup failed: %r' % e, xbmc.LOGERROR)
        xbmcgui.Dialog().ok(NAME, '%s\n%s' % (S(30115), e))
        return
    progress.close()
    size = xbmcvfs.Stat(dest).st_size() if remote else os.path.getsize(dest)
    log('backup written: %s (%d files)' % (dest, manifest['files']))
    xbmcgui.Dialog().ok(NAME, S(30116) % (dest, transfer.human_size(size), len(manifest['addons'])))


# --- Restore -------------------------------------------------------------------

def restart_kodi_later():
    """LibreELEC/CoreELEC: have systemd start Kodi again after it closes."""
    try:
        with open('/etc/os-release') as f:
            release = f.read()
    except OSError:
        return False
    if not re.search(r'^ID=(libreelec|coreelec)', release, re.M):
        return False
    try:
        subprocess.call(['systemd-run', '--on-active=4', '--unit=setuptransfer-restart',
                         'systemctl', 'start', 'kodi'])
        return True
    except OSError:
        return False


def do_restore():
    picked = xbmcgui.Dialog().browse(1, S(30120), 'files', '.zip', False, False,
                                     ADDON.getSetting('backup_folder'))
    if not picked:
        return
    zip_path, temp_copy = tp(picked), None
    if not os.path.isfile(zip_path):  # on a network share: copy it here first
        temp_copy = os.path.join(tp('special://temp'), 'setuptransfer-restore.zip')
        xbmc.executebuiltin('ActivateWindow(busydialognocancel)')
        try:
            ok = xbmcvfs.copy(picked, temp_copy)
        finally:
            xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
        if not ok:
            xbmcgui.Dialog().ok(NAME, S(30121))
            return
        zip_path = temp_copy
    try:
        _restore(zip_path)
    finally:
        if temp_copy and os.path.exists(temp_copy):
            os.remove(temp_copy)


def _restore(zip_path):
    dialog = xbmcgui.Dialog()
    try:
        manifest = transfer.read_manifest(zip_path)
    except transfer.TransferError as e:
        dialog.ok(NAME, '%s\n%s' % (S(30122), e))
        return

    here = this_platform()
    skip, reinstall = transfer.plan_restore(manifest, here, ADDON_ID)
    deep, too_deep, setting_ids = {}, [], transfer.DEVICE_SETTINGS
    if is_vita():
        if os.path.getsize(zip_path) > VITA_MAX_FILE:
            dialog.ok(NAME, S(30133) % transfer.human_size(os.path.getsize(zip_path)))
            return
        for folder, names in sorted(transfer.addon_depths(zip_path).items()):
            if folder in skip:
                continue
            if names > VITA_MAX_DEEP_NAMES:
                too_deep.append(folder)
                skip.add(folder)
            elif names > VITA_MAX_NAMES:
                deep[folder] = VITA_DEEP_ADDONS
        # The old device's skin may be too heavy for the Vita: keep the
        # Vita's. The restored skins are installed; switch in Settings.
        setting_ids = setting_ids + ('lookandfeel.skin',)
    summary = S(30123) % (manifest.get('device', '?'), manifest.get('created', '?').replace('T', ' '),
                          manifest.get('kodi', '?').split(' ')[0], manifest.get('platform', '?'),
                          len(manifest.get('addons', [])), transfer.human_size(manifest.get('bytes', 0)))
    if not dialog.yesno(NAME, summary + '\n\n' + S(30124)):
        return
    if manifest.get('kodi_major', 0) > kodi_major() > 0:
        if not dialog.yesno(NAME, S(30125) % (manifest['kodi_major'], kodi_major())):
            return
    if reinstall and not dialog.yesno(NAME, S(30126) % (manifest.get('platform'), here, ', '.join(reinstall))):
        return
    if too_deep and not dialog.yesno(NAME, S(30134) % ', '.join(too_deep)):
        return

    r = roots()
    guisettings = os.path.join(r['userdata'], 'guisettings.xml')
    kept = transfer.device_settings(guisettings, setting_ids) if ADDON.getSettingBool('keep_device_settings') else {}

    if xbmc.Player().isPlaying():
        xbmc.Player().stop()
    progress = Progress(NAME, S(30127))
    try:
        written, failed = transfer.restore(zip_path, r, skip, progress, deep)
    except transfer.Cancelled:
        progress.close()
        dialog.ok(NAME, S(30128))
        quit_without_saving()
        return
    except Exception as e:
        progress.close()
        log('restore failed: %r' % e, xbmc.LOGERROR)
        dialog.ok(NAME, '%s\n%s' % (S(30129), e))
        return
    progress.close()

    transfer.keep_settings(guisettings, kept)
    with open(profile_path('post-restore.json'), 'w', encoding='utf-8') as f:
        json.dump({'reinstall': reinstall, 'from': manifest.get('device'), 'attempts': 0}, f)
    log('restored %d files, %d failed: %s' % (written, len(failed), failed[:20]))

    message = S(30130) % written
    if failed:
        message += '\n' + S(30131) % (len(failed), failed[0])
    dialog.ok(NAME, message + '\n\n' + S(30132))
    quit_without_saving()


def quit_without_saving():
    """Close Kodi at once. A normal quit would write the settings Kodi has in
    memory (guisettings.xml, ...) over the restored ones."""
    restart_kodi_later()
    log('closing Kodi so the restored setup is used at the next start')
    try:
        os.sync()
    except AttributeError:
        pass
    os._exit(0)


def main():
    args = sys.argv[1:]
    action = args[0] if args else None
    if action is None:
        choice = xbmcgui.Dialog().select(NAME, [S(30100), S(30101), S(30102)])
        action = {0: 'backup', 1: 'restore', 2: 'settings'}.get(choice)
    if action == 'backup':
        do_backup()
    elif action == 'restore':
        do_restore()
    elif action == 'settings':
        ADDON.openSettings()


if __name__ == '__main__':
    main()
