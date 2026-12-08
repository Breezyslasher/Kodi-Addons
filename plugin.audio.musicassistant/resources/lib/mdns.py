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


# ------------------------------------------------------------- advertising
def _encode_name(name):
    return b''.join(bytes([len(p)]) + p.encode('utf-8') for p in name.strip('.').split('.')) + b'\0'


def _record(name, rtype, rdata, ttl, unique):
    cls = 0x8001 if unique else 1        # cache-flush bit on records only we own
    return _encode_name(name) + struct.pack('>HHIH', rtype, cls, ttl, len(rdata)) + rdata


def local_ip():
    """This device's IPv4 address on the local network (no packet is sent)."""
    for target in ('224.0.0.251', '10.255.255.255'):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 5353))
            ip = s.getsockname()[0]
            if _usable(ip):
                return ip
        except OSError:
            pass
        finally:
            s.close()
    return None


def parse_questions(data):
    """(id, [(name, type, unicast_wanted)]) of a DNS query; [] for answers."""
    qid, flags, qd = struct.unpack_from('>HHH', data, 0)
    if flags & 0x8000:
        return qid, []
    pos, out = 12, []
    for _ in range(qd):
        name, pos = _name(data, pos)
        qtype, qclass = struct.unpack_from('>HH', data, pos)
        pos += 4
        out.append((name.lower(), qtype, bool(qclass & 0x8000)))
    return qid, out


class Advertiser:
    """Announces one DNS-SD service (e.g. this speaker, `_sendspin._tcp`) and
    answers queries for it on the local network, until stop()."""

    T_ANY = 255

    def __init__(self, service, instance, port, txt, host=None, ip=None):
        import threading
        self.service = service.strip('.').lower()
        self.instance = f"{instance}.{self.service}"
        self.port = port
        self.txt = txt
        self.ip = ip or local_ip()
        self.host = (host or 'kodi-' + format(random.getrandbits(32), '08x')) + '.local'
        self._sock = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name='mdns-advertiser', daemon=True)

    def _records(self, ttl=120, which=None):
        txt = b''.join(bytes([len(e)]) + e for e in
                       (f'{k}={v}'.encode('utf-8')[:255] for k, v in self.txt.items())) or b'\0'
        recs = {
            'ptr': _record(self.service, T_PTR, _encode_name(self.instance), ttl, False),
            'srv': _record(self.instance, T_SRV, struct.pack('>HHH', 0, 0, self.port) +
                           _encode_name(self.host), ttl, True),
            'txt': _record(self.instance, T_TXT, txt, ttl, True),
        }
        if self.ip:
            recs['a'] = _record(self.host, T_A, socket.inet_aton(self.ip), ttl, True)
        return [recs[k] for k in (which or recs) if k in recs]

    def _message(self, qid, answers, additional, question=b''):
        qd = 1 if question else 0
        return struct.pack('>HHHHHH', qid, 0x8400, qd, len(answers), 0, len(additional)) + \
            question + b''.join(answers) + b''.join(additional)

    def answer(self, data):
        """(reply bytes, unicast?) for a query, or (None, False)."""
        try:
            qid, questions = parse_questions(data)
        except (ValueError, struct.error, IndexError):
            return None, False
        answers, additional, unicast = [], [], False
        for name, qtype, qu in questions:
            any_ = qtype == self.T_ANY
            if name == self.service and qtype in (T_PTR, self.T_ANY):
                answers += self._records(which=['ptr'])
                additional += self._records(which=['srv', 'txt', 'a'])
            elif name == self.instance.lower() and qtype in (T_SRV, T_TXT, self.T_ANY):
                answers += self._records(which=(['srv', 'txt'] if any_ else
                                                ['srv'] if qtype == T_SRV else ['txt']))
                additional += self._records(which=['a'])
            elif name == self.host.lower() and qtype in (T_A, self.T_ANY):
                answers += self._records(which=['a'])
            elif name == '_services._dns-sd._udp.local' and qtype in (T_PTR, self.T_ANY):
                answers.append(_record(name, T_PTR, _encode_name(self.service), 120, False))
            else:
                continue
            unicast = unicast or qu
        if not answers:
            return None, False
        additional = [r for r in additional if r not in answers]
        return self._message(0, answers, additional), unicast

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, 'SO_REUSEPORT'):
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        s.bind(('', 5353))
        iface = socket.inet_aton(self.ip) if self.ip else socket.inet_aton('0.0.0.0')
        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(MDNS_ADDR[0]) + iface)
        if self.ip:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, iface)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.settimeout(1.0)
        self._sock = s
        self._thread.start()

    def _announce(self, ttl=120):
        try:
            self._sock.sendto(self._message(0, self._records(ttl), []), MDNS_ADDR)
        except OSError:
            pass

    def _run(self):
        next_announce, announced = time.monotonic(), 0
        while not self._stop.is_set():
            if announced < 3 and time.monotonic() >= next_announce:
                self._announce()                       # at start: 0, 1, 3 s (RFC 6762 8.3)
                announced += 1
                next_announce = time.monotonic() + 2 ** (announced - 1)
            try:
                data, sender = self._sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            reply, unicast = self.answer(data)
            if reply is None:
                continue
            try:
                if sender[1] != 5353:
                    # Legacy unicast query: same id and question, to its port.
                    qid = struct.unpack_from('>H', data, 0)[0]
                    end = _name(data, 12)[1] + 4
                    reply = struct.pack('>H', qid) + reply[2:4] + struct.pack('>H', 1) + \
                        reply[6:12] + data[12:end] + reply[12:]
                    self._sock.sendto(reply, sender)
                elif unicast:
                    self._sock.sendto(reply, sender)
                else:
                    self._sock.sendto(reply, MDNS_ADDR)
            except (OSError, IndexError, struct.error):
                pass

    def stop(self):
        self._stop.set()
        if self._sock:
            self._announce(ttl=0)                    # goodbye
            self._thread.join(2)
            self._sock.close()
