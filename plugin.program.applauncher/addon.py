"""App Launcher: a list of desktop apps (Flathub or AppImage) to run from Kodi."""
import os
import shutil
import sys
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'lib'))
import apps as applist  # noqa: E402
import launcher  # noqa: E402

ADDON = xbmcaddon.Addon()
BASE = sys.argv[0]
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].lstrip('-').isdigit() else -1
APPS = applist.AppList(launcher.addon_data_path('/apps.json'))


def S(string_id):
    return ADDON.getLocalizedString(string_id)


def url(**params):
    return '%s?%s' % (BASE, urlencode(params))


def refresh():
    xbmc.executebuiltin('Container.Refresh')


# --- List ------------------------------------------------------------------------

def list_apps():
    xbmcplugin.setContent(HANDLE, 'files')
    default_icon = ADDON.getAddonInfo('icon')
    for app in APPS.load():
        li = xbmcgui.ListItem(app['name'])
        li.setProperty('IsPlayable', 'false')
        icon = app.get('icon') or default_icon
        li.setArt({'icon': icon, 'thumb': icon, 'fanart': ADDON.getAddonInfo('fanart')})
        kind = 'Flathub' if app['kind'] == 'flatpak' else 'AppImage'
        li.setInfo('video', {'title': app['name'], 'plot': '%s: %s' % (kind, app['source'])})
        li.addContextMenuItems([
            (S(30030), 'RunPlugin(%s)' % url(action='rename', id=app['id'])),
            (S(30031), 'RunPlugin(%s)' % url(action='remove', id=app['id'])),
        ])
        xbmcplugin.addDirectoryItem(HANDLE, url(action='launch', id=app['id']), li, isFolder=False)

    for label, action, icon in ((S(30010), 'add_flathub', 'DefaultAddSource.png'),
                                (S(30011), 'add_appimage', 'DefaultAddSource.png')):
        li = xbmcgui.ListItem('[B]%s[/B]' % label)
        li.setProperty('IsPlayable', 'false')
        li.setArt({'icon': icon, 'thumb': icon})
        xbmcplugin.addDirectoryItem(HANDLE, url(action=action), li, isFolder=False)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


# --- Add -------------------------------------------------------------------------

def add_flathub():
    query = xbmcgui.Dialog().input(S(30012))
    if not query:
        return
    try:
        hits = applist.search_flathub(query)
    except Exception as e:
        xbmcgui.Dialog().ok(S(30010), '%s\n%s' % (S(30013), e))
        return
    if not hits:
        xbmcgui.Dialog().notification(S(30010), S(30014) % query)
        return
    items = []
    for h in hits[:30]:
        li = xbmcgui.ListItem(h['name'], h['summary'])
        li.setArt({'icon': h['icon'], 'thumb': h['icon']})
        items.append(li)
    idx = xbmcgui.Dialog().select(S(30015), items, useDetails=True)
    if idx < 0:
        return
    hit = hits[idx]
    APPS.add(hit['name'], 'flatpak', hit['app_id'], hit['icon'])
    unqueue_uninstall(hit['app_id'])
    xbmcgui.Dialog().notification(S(30010), S(30016) % hit['name'], hit['icon'])
    refresh()


def add_appimage():
    choice = xbmcgui.Dialog().select(S(30011), [S(30020), S(30021), S(30022)])
    if choice < 0:
        return
    dialog = xbmcgui.Dialog()
    if choice == 0:      # GitHub releases
        repo = applist.parse_github_repo(dialog.input(S(30023)) or '')
        if not repo:
            return
        source, default_name = 'github:' + repo, repo.split('/')[1]
    elif choice == 1:    # direct link
        link = (dialog.input(S(30024)) or '').strip()
        if not link.startswith(('http://', 'https://')):
            return
        source, default_name = link, os.path.basename(link.split('?')[0]).rsplit('.', 1)[0]
    else:                # a file
        path = dialog.browse(1, S(30025), 'files', '.AppImage|.appimage')
        if not path:
            return
        source, default_name = 'local', os.path.basename(path).rsplit('.', 1)[0]

    name = dialog.input(S(30026), default_name)
    if not name:
        return
    app = APPS.add(name, 'appimage', source)
    if source == 'local':
        dest_dir = launcher.addon_data_path('/data/apps/%s' % app['id'])
        os.makedirs(dest_dir, exist_ok=True)
        if not xbmcvfs.copy(path, os.path.join(dest_dir, 'source.AppImage')):
            APPS.remove(app['id'])
            dialog.ok(S(30011), S(30027))
            return
    dialog.notification(S(30011), S(30016) % name)
    refresh()


# --- Manage ----------------------------------------------------------------------

def uninstall_list_path():
    return os.path.join(launcher.addon_data_path('/data'), 'uninstall.txt')


def unqueue_uninstall(app_id):
    """An app added again before the next start must not be uninstalled."""
    path = uninstall_list_path()
    try:
        with open(path, encoding='utf-8') as f:
            ids = [line.strip() for line in f if line.strip()]
    except OSError:
        return
    if app_id in ids:
        with open(path, 'w', encoding='utf-8') as f:
            f.writelines(i + '\n' for i in ids if i != app_id)


def remove(app_id):
    app = APPS.get(app_id)
    if not app or not xbmcgui.Dialog().yesno(app['name'], S(30032) % app['name']):
        return
    APPS.remove(app_id)
    data = launcher.addon_data_path('/data')
    if app['kind'] == 'flatpak':
        # Uninstalled in the container at the next start (prepare-app.py)
        if not any(a['source'] == app['source'] for a in APPS.load()):
            os.makedirs(data, exist_ok=True)
            with open(uninstall_list_path(), 'a', encoding='utf-8') as f:
                f.write(app['source'] + '\n')
    else:
        shutil.rmtree(os.path.join(data, 'apps', app_id), ignore_errors=True)
    refresh()


def rename(app_id):
    app = APPS.get(app_id)
    if not app:
        return
    name = xbmcgui.Dialog().input(S(30030), app['name'])
    if name:
        APPS.rename(app_id, name)
        refresh()


def main():
    params = dict(parse_qsl(sys.argv[2][1:] if len(sys.argv) > 2 else ''))
    action = params.get('action')
    if action == 'reset':        # button in the settings
        if xbmcgui.Dialog().yesno(S(30200), S(30003)):
            launcher.reset()
            xbmcgui.Dialog().notification(S(30200), S(30004))
    elif action == 'launch':
        app = APPS.get(params.get('id'))
        if app:
            launcher.launch(app, ADDON)
    elif action == 'add_flathub':
        add_flathub()
    elif action == 'add_appimage':
        add_appimage()
    elif action == 'remove':
        remove(params.get('id'))
    elif action == 'rename':
        rename(params.get('id'))
    else:
        list_apps()


if __name__ == '__main__':
    main()
