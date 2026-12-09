"""Find the Music Assistant player that is this Kodi box.

Music Assistant can reach a Kodi box in several ways: the Kodi-Sendspin
service (service.sendspin), Kodi's built-in UPnP/DLNA renderer, or its AirPlay
receiver. MA 2.10 merges those into one "universal" player that lists each
route under output_protocols. This module picks that player from the
players/all result so playback defaults to this Kodi, no dialog needed.

Pure functions only (no xbmc imports), so tools/smoke_test.py can test them.
"""


WEB_PLAYER_MODELS = ('web browser', 'music assistant web player')


def norm_mac(mac):
    """'74:86:7a:5d:32:ef' / '74-86-7A-5D-32-EF' -> '74867A5D32EF'."""
    if not mac:
        return ''
    out = ''.join(ch for ch in str(mac).upper() if ch in '0123456789ABCDEF')
    return out if len(out) == 12 and out != '000000000000' else ''


def _ids(player):
    """Every id MA knows this player by (its own and each output route)."""
    ids = {player.get('player_id') or ''}
    for proto in player.get('output_protocols') or []:
        ids.add(proto.get('output_protocol_id') or '')
    ids.discard('')
    return ids


def _device(player):
    info = player.get('device_info') or {}
    idents = info.get('identifiers') or {}
    ip = info.get('ip_address') or idents.get('ip_address') or ''
    mac = info.get('mac_address') or idents.get('mac_address') or ''
    return ip, norm_mac(mac)


def _name(player):
    return (player.get('display_name') or player.get('name') or '').strip().lower()


def match_score(player, sendspin_ids=(), ips=(), macs=(), names=()):
    """How sure we are this player is this Kodi: 0 = not it.

    3 = it carries our Kodi-Sendspin client id (exact),
    2 = its device MAC or IP is one of ours,
    1 = its name is our Kodi device name.
    """
    if set(sendspin_ids) & _ids(player):
        return 3
    # A browser's web player on this box shares its address and maybe its
    # name, but is not this Kodi.
    model = ((player.get('device_info') or {}).get('model') or '').lower()
    if model in WEB_PLAYER_MODELS:
        return 0
    ip, mac = _device(player)
    if (mac and mac in {norm_mac(m) for m in macs}) or (ip and ip in set(ips)):
        return 2
    name = _name(player)
    if name and name in {n.strip().lower() for n in names if n}:
        return 1
    return 0


def find_local_player(players, sendspin_ids=(), ips=(), macs=(), names=()):
    """Return the player dict that is this Kodi, or None.

    Prefers available players, then the strongest match. Players grouped
    under another player (synced_to set) are skipped: playing on those
    would hijack the group.
    """
    best, best_key = None, (0, False)
    for p in players or []:
        if p.get('enabled') is False or p.get('synced_to'):
            continue
        score = match_score(p, sendspin_ids, ips, macs, names)
        if not score:
            continue
        key = (score, bool(p.get('available')))
        # availability first, then score
        if (key[1], key[0]) > (best_key[1], best_key[0]):
            best, best_key = p, key
    return best
