"""After a restore from another kind of device: install the add-ons that were
left out (they had native code for the other device) from their repositories,
and enable them."""
import json
import os

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
MAX_ATTEMPTS = 3


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def rpc(method, **params):
    reply = xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}))
    return json.loads(reply)


def installed(addon_id):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % addon_id)


def main():
    path = os.path.join(xbmcvfs.translatePath('special://profile/addon_data/%s' % ADDON_ID),
                        'post-restore.json')
    try:
        with open(path, encoding='utf-8') as f:
            state = json.load(f)
    except (OSError, ValueError):
        return
    monitor = xbmc.Monitor()
    if monitor.waitForAbort(10):
        return
    name = ADDON.getAddonInfo('name')
    todo = [a for a in state.get('reinstall', []) if not installed(a)]
    if not todo:
        os.remove(path)
        xbmcgui.Dialog().notification(name, ADDON.getLocalizedString(30140), ADDON.getAddonInfo('icon'), 6000)
        return

    log('installing again: %s' % ', '.join(todo))
    xbmc.executebuiltin('UpdateAddonRepos', True)
    if monitor.waitForAbort(20):
        return
    for addon_id in todo:
        if installed(addon_id):
            continue
        xbmc.executebuiltin('InstallAddon(%s)' % addon_id, True)
        for _ in range(120):  # the install runs in the background
            if installed(addon_id) or monitor.waitForAbort(1):
                break
    for addon_id in todo:
        if installed(addon_id):
            rpc('Addons.SetAddonEnabled', addonid=addon_id, enabled=True)

    missing = [a for a in todo if not installed(a)]
    state['attempts'] = state.get('attempts', 0) + 1
    if not missing or state['attempts'] >= MAX_ATTEMPTS:
        os.remove(path)
    else:
        state['reinstall'] = missing
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(state, f)
    if missing:
        log('could not install: %s' % ', '.join(missing), xbmc.LOGWARNING)
        xbmcgui.Dialog().notification(name, ADDON.getLocalizedString(30141) % ', '.join(missing), ADDON.getAddonInfo('icon'), 10000)
    else:
        xbmcgui.Dialog().notification(name, ADDON.getLocalizedString(30142) % len(todo), ADDON.getAddonInfo('icon'), 6000)


if __name__ == '__main__':
    main()
