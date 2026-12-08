"""This speaker's Sendspin identity for encrypted connections (spec 7.3, 11).

Kept in one JSON file in the add-on's data folder:
- the static Curve25519 key pair: the public key, base64url, IS the
  client_id Music Assistant knows this speaker by;
- the pairing PSK, shown to the user as a pairing token (SP:0...) to paste
  into Music Assistant;
- pairing records: the long-term PSK agreed with each server (by server_id).

All three are secrets: the file is written owner-only.
"""
import base64
import json
import os
import threading

from . import crypto
from .noise import b64url, b64url_decode

MAX_RECORDS = 8


class Identity:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        data = {}
        try:
            with open(path) as f:
                data = json.load(f)
        except (OSError, ValueError):
            pass
        try:
            self.private = b64url_decode(data['private'])
            self.pairing_psk = b64url_decode(data['pairing_psk'])
            if len(self.private) != 32 or len(self.pairing_psk) != 32:
                raise ValueError
        except (KeyError, ValueError, TypeError):
            self.private = crypto.generate_private()
            self.pairing_psk = os.urandom(32)
            data = {}
        self.public = crypto.x25519_public(self.private)
        self.records = {}          # server_id -> {'psk': bytes, 'used': n}
        for sid, rec in (data.get('records') or {}).items():
            try:
                self.records[sid] = {'psk': b64url_decode(rec['psk']), 'used': int(rec.get('used', 0))}
            except (KeyError, ValueError, TypeError):
                pass
        if not data:
            self.save()

    @property
    def client_id(self):
        return b64url(self.public)

    def pairing_token(self):
        """Version-0 pairing token (spec 11.5, 11.10): paste into Music
        Assistant to pair. Anyone holding it can pair a server with this
        speaker, so it is shown only on request."""
        body = base64.b32encode(self.public + self.pairing_psk).decode('ascii').rstrip('=')
        return 'SP:0' + body.replace('2', '9')

    def save(self):
        with self._lock:
            data = {'private': b64url(self.private), 'pairing_psk': b64url(self.pairing_psk),
                    'records': {sid: {'psk': b64url(r['psk']), 'used': r['used']}
                                for sid, r in self.records.items()}}
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            tmp = self.path + '.tmp'
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w') as f:
                json.dump(data, f)
            os.replace(tmp, self.path)

    def add_record(self, server_id, psk, keep=()):
        """Persist a pairing (replacing the server's old one). At capacity the
        least recently used record goes, never one in `keep` (open sessions)."""
        counter = max([r['used'] for r in self.records.values()] + [0]) + 1
        self.records[server_id] = {'psk': psk, 'used': counter}
        while len(self.records) > MAX_RECORDS:
            victims = [s for s in self.records if s != server_id and s not in keep]
            if not victims:
                break
            del self.records[min(victims, key=lambda s: self.records[s]['used'])]
        self.save()

    def remove_record(self, server_id):
        if self.records.pop(server_id, None) is not None:
            self.save()

    def touch(self, server_id):
        rec = self.records.get(server_id)
        if rec is not None:
            rec['used'] = max([r['used'] for r in self.records.values()] + [0]) + 1
            self.save()
