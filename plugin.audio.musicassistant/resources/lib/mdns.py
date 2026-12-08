"""Find Music Assistant servers on the local network (mDNS / DNS-SD).

Music Assistant advertises its web server as `_mass._tcp.local.`, with its
server info in the TXT record (base_url, server_id, server_version, ...).
One multicast query is sent from an ordinary UDP port; responders answer
such "legacy" queries by unicast to that port (RFC 6762, section 6.7), so
nothing needs to bind port 5353. Pure Python, no dependencies.
"""
import ipaddress
import random
import socket
import struct
import time

MDNS_ADDR = ('224.0.0.251', 5353)
SERVICE = '_mass._tcp.local'

T_A, T_PTR, T_TXT, T_SRV = 1, 12, 16, 33


def build_query(service=SERVICE, qid=None):
    """A DNS query for the PTR records of `service`."""
    qid = random.randint(1, 0xFFFF) if qid is None else qid
    header = struct.pack('>HHHHHH', qid, 0, 1, 0, 0, 0)
    name = b''.join(bytes([len(p)]) + p.encode('ascii') for p in service.strip('.').split('.')) + b'\0'
    return header + name + struct.pack('>HH', T_PTR, 1)


def _name(data, pos, depth=0):
    """(dotted name, position after it); follows compression pointers."""
    labels = []
    while True:
        if pos >= len(data) or depth > 20:
            raise ValueError('bad name')
        n = data[pos]
        if n == 0:
            return '.'.join(labels), pos + 1
        if n & 0xC0 == 0xC0:
            ptr = struct.unpack_from('>H', data, pos)[0] & 0x3FFF
            rest, _ = _name(data, ptr, depth + 1)
            if rest:
                labels.append(rest)
            return '.'.join(labels), pos + 2
        labels.append(data[pos + 1:pos + 1 + n].decode('utf-8', 'replace'))
        pos += 1 + n


def parse_response(data):
    """Records of one DNS message: list of (name, type, value)."""
    qid, flags, qd, an, ns, ar = struct.unpack_from('>HHHHHH', data, 0)
    pos = 12
    for _ in range(qd):
        _, pos = _name(data, pos)
        pos += 4
    records = []
    for _ in range(an + ns + ar):
        name, pos = _name(data, pos)
        rtype, _, _, rdlen = struct.unpack_from('>HHIH', data, pos)
        pos += 10
        rdata = data[pos:pos + rdlen]
        if len(rdata) != rdlen:
            raise ValueError('truncated record')
        if rtype == T_PTR:
            value = _name(data, pos)[0]
        elif rtype == T_SRV:
            _, _, port = struct.unpack_from('>HHH', data, pos)
            value = (_name(data, pos + 6)[0], port)
        elif rtype == T_TXT:
            value, i = {}, 0
            while i < len(rdata):
                n = rdata[i]
                entry = rdata[i + 1:i + 1 + n].decode('utf-8', 'replace')
                i += 1 + n
                if entry:
                    key, _, val = entry.partition('=')
                    value[key.lower()] = val
        elif rtype == T_A and rdlen == 4:
            value = socket.inet_ntoa(rdata)
        else:
            value = None
        if value is not None:
            records.append((name.lower(), rtype, value))
        pos += rdlen
    return records


def servers_from(records, sender=None, service=SERVICE):
    """Music Assistant servers described by `records`: list of dicts."""
    service = service.lower()
    ptrs = [v for n, t, v in records if t == T_PTR and n == service]
    srv = {n: v for n, t, v in records if t == T_SRV}
    txt = {n: v for n, t, v in records if t == T_TXT}
    addrs = {}
    for n, t, v in records:
        if t == T_A:
            addrs.setdefault(n, []).append(v)
    found = []
    for inst in ptrs:
        info = txt.get(inst.lower(), {})
        target, port = srv.get(inst.lower(), (None, None))
        hosts = [a for a in addrs.get((target or '').lower(), []) if _usable(a)]
        host = hosts[0] if hosts else (sender if sender and _usable(sender) else None)
        url = info.get('base_url') or ''
        if not url.startswith(('http://', 'https://')):
            url = f'http://{host}:{port}' if host and port else ''
        if not url:
            continue
        found.append({
            'url': url.rstrip('/'),
            'name': inst[:-len(service) - 1] if inst.endswith('.' + service) else inst,
            'server_id': info.get('server_id', ''),
            'version': info.get('server_version', ''),
            'host': host,
        })
    return found


def _usable(addr):
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_unspecified or ip.is_multicast)


def discover(timeout=2.0, service=SERVICE, target=MDNS_ADDR):
    """Music Assistant servers that answer within `timeout` seconds."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    found = {}
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.bind(('', 0))
        query = build_query(service)
        sock.sendto(query, target)
        deadline = time.monotonic() + timeout
        resent = False
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if not resent and left < timeout / 2:
                sock.sendto(query, target)   # one retry: multicast can be lost
                resent = True
            sock.settimeout(min(left, timeout / 2))
            try:
                data, sender = sock.recvfrom(9000)
            except socket.timeout:
                continue
            try:
                records = parse_response(data)
            except (ValueError, struct.error, IndexError):
                continue
            for server in servers_from(records, sender[0], service):
                found.setdefault(server['server_id'] or server['url'], server)
    except OSError:
        pass
    finally:
        sock.close()
    return list(found.values())
