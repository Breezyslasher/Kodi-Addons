"""Minimal RFC 6455 WebSocket client (standard library only).

Kodi's Python has no websocket module on every platform (Android, LibreELEC),
so this is a small blocking client: one reader thread calls recv(), any
thread may send. Supports ws:// and wss://, an HTTP CONNECT proxy taken from
the usual environment variables, ping/pong, fragmented messages and the
close handshake. recv() also reports when each message's last byte arrived,
which Sendspin's clock sync needs.
"""
import base64
import hashlib
import ipaddress
import os
import socket
import ssl
import struct
import threading
import time
from urllib.parse import urlsplit

OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
MAX_MESSAGE = 8 * 1024 * 1024


class WebSocketError(Exception):
    pass


class WebSocketClosed(WebSocketError):
    pass


def now_us():
    """Monotonic clock in microseconds (the client clock Sendspin uses)."""
    return time.monotonic_ns() // 1000


def _bypass_proxy(host):
    no_proxy = os.environ.get('no_proxy') or os.environ.get('NO_PROXY') or ''
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    for entry in (e.strip() for e in no_proxy.split(',')):
        if not entry:
            continue
        if entry == '*':
            return True
        if ip is not None and '/' in entry:
            try:
                if ip in ipaddress.ip_network(entry, strict=False):
                    return True
            except ValueError:
                pass
            continue
        entry = entry.lstrip('*')
        if host == entry.lstrip('.') or (entry.startswith('.') and host.endswith(entry)):
            return True
    return False


def _proxy_for(scheme, host):
    if _bypass_proxy(host):
        return None
    names = ('https_proxy', 'HTTPS_PROXY') if scheme == 'wss' else ('http_proxy', 'HTTP_PROXY')
    for name in names:
        value = os.environ.get(name)
        if value:
            p = urlsplit(value if '://' in value else 'http://' + value)
            return p.hostname, p.port or 8080, p.username, p.password
    return None


class WebSocket:
    """A connected WebSocket. Use connect() or accept() to make one."""

    def __init__(self, sock, server_side=False):
        self._sock = sock
        self._server_side = server_side      # servers send unmasked frames
        self._buf = bytearray()
        self._send_lock = threading.Lock()
        self.closed = False

    # ---------------------------------------------------------------- reading
    def _fill(self, n):
        while len(self._buf) < n:
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                raise
            except OSError as e:
                raise WebSocketClosed(f'connection lost: {e}')
            if not chunk:
                raise WebSocketClosed('connection closed by server')
            self._buf += chunk

    def _take(self, n):
        self._fill(n)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _read_frame(self):
        b1, b2 = self._take(2)
        fin, opcode = b1 & 0x80, b1 & 0x0F
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack('!H', self._take(2))[0]
        elif length == 127:
            length = struct.unpack('!Q', self._take(8))[0]
        if length > MAX_MESSAGE:
            raise WebSocketError(f'frame too large ({length} bytes)')
        mask = self._take(4) if b2 & 0x80 else None
        data = self._take(length)
        if mask:
            data = _xor(data, mask)
        return bool(fin), opcode, data

    def recv(self):
        """Block for the next data message.

        Returns (opcode, data, arrived_us): opcode is OP_TEXT (data is str) or
        OP_BINARY (bytes); arrived_us is when the last byte arrived.
        Raises WebSocketClosed when the connection ends; socket.timeout if a
        read timeout is set and nothing arrives.
        """
        parts, first_op = [], None
        while True:
            fin, opcode, data = self._read_frame()
            arrived = now_us()
            if opcode == OP_PING:
                self._send_frame(OP_PONG, data)
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                code = struct.unpack('!H', data[:2])[0] if len(data) >= 2 else 1005
                try:
                    self._send_frame(OP_CLOSE, data[:2])
                except Exception:
                    pass
                self._shutdown()
                raise WebSocketClosed(f'closed by server ({code} {data[2:].decode("utf-8", "replace")})')
            if opcode in (OP_TEXT, OP_BINARY):
                if first_op is not None:
                    raise WebSocketError('new message before previous one finished')
                first_op = opcode
            elif opcode != OP_CONT or first_op is None:
                raise WebSocketError(f'unexpected opcode {opcode}')
            parts.append(data)
            if sum(len(p) for p in parts) > MAX_MESSAGE:
                raise WebSocketError('message too large')
            if fin:
                payload = b''.join(parts)
                if first_op == OP_TEXT:
                    return OP_TEXT, payload.decode('utf-8'), arrived
                return OP_BINARY, payload, arrived

    # ---------------------------------------------------------------- writing
    def _send_frame(self, opcode, data):
        header = bytearray([0x80 | opcode])
        n = len(data)
        bit = 0 if self._server_side else 0x80
        if n < 126:
            header.append(bit | n)
        elif n < 65536:
            header.append(bit | 126)
            header += struct.pack('!H', n)
        else:
            header.append(bit | 127)
            header += struct.pack('!Q', n)
        if self._server_side:
            masked = bytes(data)
        else:
            mask = os.urandom(4)
            header += mask
            masked = _xor(data, mask)
        with self._send_lock:
            if self.closed:
                raise WebSocketClosed('connection is closed')
            try:
                self._sock.sendall(bytes(header) + masked)
            except OSError as e:
                raise WebSocketClosed(f'send failed: {e}')

    def send_text(self, text):
        self._send_frame(OP_TEXT, text.encode('utf-8'))

    def send_binary(self, data):
        self._send_frame(OP_BINARY, bytes(data))

    def ping(self, data=b''):
        self._send_frame(OP_PING, data)

    def settimeout(self, seconds):
        self._sock.settimeout(seconds)

    def close(self, code=1000):
        if self.closed:
            return
        try:
            self._send_frame(OP_CLOSE, struct.pack('!H', code))
        except Exception:
            pass
        self._shutdown()

    def _shutdown(self):
        self.closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


def _xor(data, mask):
    """data XOR the repeated 4-byte mask, as one big integer (fast)."""
    n = len(data)
    if not n:
        return b''
    key = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, 'big') ^ int.from_bytes(key, 'big')).to_bytes(n, 'big')


def _read_http_head(sock):
    data = b''
    while b'\r\n\r\n' not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise WebSocketError('connection closed during handshake')
        data += chunk
        if len(data) > 65536:
            raise WebSocketError('handshake response too large')
    head, rest = data.split(b'\r\n\r\n', 1)
    lines = head.decode('latin-1').split('\r\n')
    parts = lines[0].split(' ', 2)
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    headers = {}
    for line in lines[1:]:
        if ':' in line:
            k, v = line.split(':', 1)
            headers[k.strip().lower()] = v.strip()
    return status, headers, rest


def connect(url, timeout=10, headers=None, user_agent='Kodi Music Assistant'):
    """Open a WebSocket to url (ws:// or wss://, http(s):// accepted too)."""
    u = urlsplit(url)
    scheme = {'http': 'ws', 'https': 'wss'}.get(u.scheme, u.scheme)
    if scheme not in ('ws', 'wss'):
        raise WebSocketError(f'not a websocket url: {url}')
    host = u.hostname
    port = u.port or (443 if scheme == 'wss' else 80)
    path = (u.path or '/') + (f'?{u.query}' if u.query else '')

    proxy = _proxy_for(scheme, host)
    if proxy:
        phost, pport, puser, ppass = proxy
        sock = socket.create_connection((phost, pport), timeout=timeout)
        req = f'CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n'
        if puser:
            cred = base64.b64encode(f'{puser}:{ppass or ""}'.encode()).decode()
            req += f'Proxy-Authorization: Basic {cred}\r\n'
        sock.sendall((req + '\r\n').encode())
        status, _, _ = _read_http_head(sock)
        if status != 200:
            sock.close()
            raise WebSocketError(f'proxy refused CONNECT ({status})')
    else:
        sock = socket.create_connection((host, port), timeout=timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    if scheme == 'wss':
        ctx = ssl.create_default_context()
        sock = ctx.wrap_socket(sock, server_hostname=host)

    key = base64.b64encode(os.urandom(16)).decode()
    host_header = host if port in (80, 443) else f'{host}:{port}'
    lines = [f'GET {path} HTTP/1.1', f'Host: {host_header}', 'Upgrade: websocket',
             'Connection: Upgrade', f'Sec-WebSocket-Key: {key}',
             'Sec-WebSocket-Version: 13', f'User-Agent: {user_agent}']
    for k, v in (headers or {}).items():
        lines.append(f'{k}: {v}')
    sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
    status, resp_headers, rest = _read_http_head(sock)
    if status != 101:
        sock.close()
        raise WebSocketError(f'websocket upgrade refused ({status})')
    expect = base64.b64encode(hashlib.sha1(key.encode() + _GUID).digest()).decode()
    if resp_headers.get('sec-websocket-accept') != expect:
        sock.close()
        raise WebSocketError('bad Sec-WebSocket-Accept from server')
    ws = WebSocket(sock)
    ws._buf += rest
    return ws


def accept(sock, path='/sendspin', timeout=10):
    """Server side of the handshake on an accepted socket: a WebSocket, or
    None after refusing it. Requests with an Origin header (a web page on
    the network) are refused, as Sendspin requires."""
    sock.settimeout(timeout)
    try:
        data = b''
        while b'\r\n\r\n' not in data:
            chunk = sock.recv(4096)
            if not chunk or len(data) > 65536:
                raise WebSocketError('bad request')
            data += chunk
        head, rest = data.split(b'\r\n\r\n', 1)
        lines = head.decode('latin-1').split('\r\n')
        method, target = (lines[0].split(' ') + ['', ''])[:2]
        headers = {}
        for line in lines[1:]:
            if ':' in line:
                k, v = line.split(':', 1)
                headers[k.strip().lower()] = v.strip()
        key = headers.get('sec-websocket-key')
        ok = (method == 'GET' and target.split('?', 1)[0] == path and key and
              'websocket' in headers.get('upgrade', '').lower() and 'origin' not in headers)
        if not ok:
            code = '403 Forbidden' if 'origin' in headers else '404 Not Found'
            sock.sendall(f'HTTP/1.1 {code}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n'.encode())
            sock.close()
            return None
        accept_key = base64.b64encode(hashlib.sha1(key.encode() + _GUID).digest()).decode()
        sock.sendall(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                      'Connection: Upgrade\r\nSec-WebSocket-Accept: %s\r\n\r\n' % accept_key).encode())
        sock.settimeout(None)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        ws = WebSocket(sock, server_side=True)
        ws._buf += rest
        return ws
    except (OSError, WebSocketError, UnicodeError):
        try:
            sock.close()
        except OSError:
            pass
        return None
