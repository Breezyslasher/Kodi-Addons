"""Sendspin's Noise layer (spec section 7): Noise_KKpsk2_25519_ChaChaPoly_SHA256,
this client always the responder, the server the initiator.

Implements the parts of the Noise Protocol Framework (revision 34) this
pattern uses: CipherState, SymmetricState and the two handshake messages
    -> e, es, ss            (server, payload: psk_id + psk_category)
    <- e, ee, se, psk       (client, payload: "{}")
with both static keys known in advance (pre-messages -> s, <- s) and the
PSK mixed in at the end of message 2.
"""
import base64
import json
import struct

from . import crypto

PROTOCOL_NAME = b'Noise_KKpsk2_25519_ChaChaPoly_SHA256'
SUITE = '25519_ChaChaPoly_SHA256'
MAX_MESSAGE = 65535
TAG = 16
SENTINEL_PSK = crypto.sha256(b'sendspin-sentinel-psk-v1')
PSK_ID_LABEL = b'sendspin-psk-id-v1'


class NoiseError(Exception):
    """A handshake or transport failure: close the connection silently."""


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def b64url_decode(text):
    text = text.strip()
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def psk_id(psk):
    return b64url(crypto.sha256(PSK_ID_LABEL, psk))


def _hkdf(ck, ikm, n):
    temp = crypto.hmac_sha256(ck, ikm)
    out, prev = [], b''
    for i in range(1, n + 1):
        prev = crypto.hmac_sha256(temp, prev + bytes([i]))
        out.append(prev)
    return out


class CipherState:
    def __init__(self, key=None):
        self.k = key
        self.n = 0

    def _nonce(self):
        # ChaChaPoly: 32 bits of zeros, then the 64-bit counter little-endian.
        return b'\0\0\0\0' + struct.pack('<Q', self.n)

    def encrypt(self, ad, pt):
        if self.k is None:
            return pt
        if self.n >= 2 ** 64 - 1:
            raise NoiseError('nonce exhausted')
        ct = crypto.aead().encrypt(self.k, self._nonce(), ad, pt)
        self.n += 1
        return ct

    def decrypt(self, ad, ct):
        if self.k is None:
            return ct
        try:
            pt = crypto.aead().decrypt(self.k, self._nonce(), ad, ct)
        except Exception:
            raise NoiseError('decryption failed')
        self.n += 1
        return pt


class SymmetricState:
    def __init__(self):
        self.h = PROTOCOL_NAME.ljust(32, b'\0') if len(PROTOCOL_NAME) <= 32 else crypto.sha256(PROTOCOL_NAME)
        self.ck = self.h
        self.cs = CipherState()

    def mix_hash(self, data):
        self.h = crypto.sha256(self.h, data)

    def mix_key(self, ikm):
        self.ck, temp_k = _hkdf(self.ck, ikm, 2)
        self.cs = CipherState(temp_k)

    def mix_key_and_hash(self, ikm):
        self.ck, temp_h, temp_k = _hkdf(self.ck, ikm, 3)
        self.mix_hash(temp_h)
        self.cs = CipherState(temp_k)

    def encrypt_and_hash(self, pt):
        ct = self.cs.encrypt(self.h, pt)
        self.mix_hash(ct)
        return ct

    def decrypt_and_hash(self, ct):
        pt = self.cs.decrypt(self.h, ct)
        self.mix_hash(ct)
        return pt

    def split(self):
        k1, k2 = _hkdf(self.ck, b'', 2)
        return CipherState(k1), CipherState(k2)


class Responder:
    """One KKpsk2 handshake from the client's side.

    read_message_1() returns message 1's payload (decryptable before the PSK
    is chosen: it names the PSK by psk_id); write_message_2(psk) answers and
    returns (message bytes, Transport).
    """

    def __init__(self, static_private, server_static_public, prologue):
        self.s_priv = static_private
        self.s_pub = crypto.x25519_public(static_private)
        self.rs = server_static_public
        self.ss = SymmetricState()
        self.ss.mix_hash(prologue)
        self.ss.mix_hash(self.rs)       # pre-message -> s (initiator's static)
        self.ss.mix_hash(self.s_pub)    # pre-message <- s (ours)
        self.re = None

    def read_message_1(self, msg):
        if len(msg) < 32 or len(msg) > MAX_MESSAGE:
            raise NoiseError('bad message 1 length')
        self.re = msg[:32]
        self.ss.mix_hash(self.re)
        self.ss.mix_key(self.re)                                   # psk pattern: e also mixes key
        self.ss.mix_key(crypto.x25519(self.s_priv, self.re))       # es
        self.ss.mix_key(crypto.x25519(self.s_priv, self.rs))       # ss
        return self.ss.decrypt_and_hash(msg[32:])

    def write_message_2(self, psk, payload=b'{}'):
        e_priv = crypto.generate_private()
        e_pub = crypto.x25519_public(e_priv)
        self.ss.mix_hash(e_pub)
        self.ss.mix_key(e_pub)                                     # psk pattern: e mixes key
        self.ss.mix_key(crypto.x25519(e_priv, self.re))            # ee
        self.ss.mix_key(crypto.x25519(e_priv, self.rs))            # se
        self.ss.mix_key_and_hash(psk)                              # psk
        msg = e_pub + self.ss.encrypt_and_hash(payload)
        c_in, c_out = self.ss.split()      # initiator->responder, responder->initiator
        return msg, Transport(c_in, c_out, self.ss.h)


class Transport:
    """Noise transport mode: one Noise message per WebSocket binary message,
    Sendspin's binary type byte first inside (spec 8.1), with fragmentation
    of messages over 65518 bytes (spec 8.2)."""

    MAX_PLAIN = MAX_MESSAGE - TAG          # type byte included

    def __init__(self, recv_cipher, send_cipher, handshake_hash):
        self.rx = recv_cipher
        self.tx = send_cipher
        self.h = handshake_hash
        self._frag = None                  # (orig_type, bytearray) in flight

    def seal(self, plaintext):
        """Noise messages (bytes) carrying one Sendspin binary message."""
        if len(plaintext) <= self.MAX_PLAIN:
            return [self.tx.encrypt(b'', plaintext)]
        orig, body = plaintext[0], plaintext[1:]
        room = self.MAX_PLAIN - 3
        out = []
        for i in range(0, len(body), room):
            part = body[i:i + room]
            first, last = i == 0, i + room >= len(body)
            flags = (0x02 if first else 0) | (0x01 if last else 0)
            head = bytes([1, flags, orig]) if first else bytes([1, flags])
            out.append(self.tx.encrypt(b'', head + part))
        return out

    def seal_json(self, message):
        return self.seal(b'\0' + json.dumps(message, separators=(',', ':')).encode('utf-8'))

    def open(self, data):
        """Decrypt one received message: a complete Sendspin binary message
        (bytes, type first), or None while a fragmented one is incomplete."""
        pt = self.rx.decrypt(b'', bytes(data))
        if not pt:
            raise NoiseError('empty message')
        if pt[0] != 1:
            if self._frag is not None:
                raise NoiseError('message inside a fragmented one')
            return pt
        if len(pt) < 2 or pt[1] & 0xFC:
            raise NoiseError('bad fragment flags')
        flags = pt[1]
        if flags & 0x02:
            if self._frag is not None or len(pt) < 3 or pt[2] == 1:
                raise NoiseError('bad first fragment')
            self._frag = (pt[2], bytearray(pt[3:]))
        else:
            if self._frag is None:
                raise NoiseError('fragment without a first one')
            self._frag[1].extend(pt[2:])
            if len(self._frag[1]) > 64 * 1024 * 1024:
                raise NoiseError('fragmented message too large')
        if flags & 0x01:
            orig, body = self._frag
            self._frag = None
            return bytes([orig]) + bytes(body)
        return None
