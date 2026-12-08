"""Crypto for Sendspin's Noise layer: X25519 and ChaCha20-Poly1305.

X25519 (RFC 7748) is pure Python: it runs a handful of times per
connection. The AEAD encrypts every message, audio included, so it uses
the fastest implementation present, in this order:

1. PyCryptodome (Cryptodome or Crypto), where Kodi has it installed,
2. OpenSSL's libcrypto through ctypes (Kodi itself ships and loads it),
3. pure Python (RFC 8439): correct everywhere, but slow; fine for the
   handshake and control messages, too slow for audio on weak devices.
"""
import ctypes
import ctypes.util
import hashlib
import hmac
import logging
import os
import struct
import sys

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ X25519
_P = 2 ** 255 - 19
_A24 = 121665


def _decode_scalar(k):
    k = bytearray(k)
    k[0] &= 248
    k[31] &= 127
    k[31] |= 64
    return int.from_bytes(k, 'little')


def x25519(scalar, u_bytes):
    """RFC 7748 X25519(scalar, u): 32-byte shared value."""
    k = _decode_scalar(scalar)
    u = int.from_bytes(u_bytes, 'little') & ((1 << 255) - 1)
    x1, x2, z2, x3, z3, swap = u, 1, 0, u, 1, 0
    for t in reversed(range(255)):
        kt = (k >> t) & 1
        swap ^= kt
        if swap:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = kt
        a, b = (x2 + z2) % _P, (x2 - z2) % _P
        aa, bb = a * a % _P, b * b % _P
        e = (aa - bb) % _P
        c, d = (x3 + z3) % _P, (x3 - z3) % _P
        da, cb = d * a % _P, c * b % _P
        x3 = (da + cb) ** 2 % _P
        z3 = x1 * (da - cb) ** 2 % _P
        x2 = aa * bb % _P
        z2 = e * (aa + _A24 * e) % _P
    if swap:
        x2, z2 = x3, z3
    return (x2 * pow(z2, _P - 2, _P) % _P).to_bytes(32, 'little')


def x25519_public(private):
    return x25519(private, (9).to_bytes(32, 'little'))


def generate_private():
    return os.urandom(32)


# ------------------------------------------------- ChaCha20-Poly1305 (pure)
def _rotl(v, c):
    return ((v << c) & 0xffffffff) | (v >> (32 - c))


def _chacha_block(key_words, counter, nonce_words):
    s = [0x61707865, 0x3320646e, 0x79622d32, 0x6b206574] + key_words + [counter] + nonce_words
    x = list(s)
    for _ in range(10):
        for a, b, c, d in ((0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
                           (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14)):
            x[a] = (x[a] + x[b]) & 0xffffffff
            x[d] = _rotl(x[d] ^ x[a], 16)
            x[c] = (x[c] + x[d]) & 0xffffffff
            x[b] = _rotl(x[b] ^ x[c], 12)
            x[a] = (x[a] + x[b]) & 0xffffffff
            x[d] = _rotl(x[d] ^ x[a], 8)
            x[c] = (x[c] + x[d]) & 0xffffffff
            x[b] = _rotl(x[b] ^ x[c], 7)
    return struct.pack('<16I', *((x[i] + s[i]) & 0xffffffff for i in range(16)))


def _chacha20(key, counter, nonce, data):
    kw = list(struct.unpack('<8I', key))
    nw = list(struct.unpack('<3I', nonce))
    out = bytearray()
    for i in range(0, len(data), 64):
        block = _chacha_block(kw, counter + i // 64, nw)
        chunk = data[i:i + 64]
        out += (int.from_bytes(chunk, 'little') ^ int.from_bytes(block[:len(chunk)], 'little')
                ).to_bytes(len(chunk), 'little')
    return bytes(out)


def _poly1305(key, msg):
    r = int.from_bytes(key[:16], 'little') & 0x0ffffffc0ffffffc0ffffffc0fffffff
    s = int.from_bytes(key[16:], 'little')
    p = (1 << 130) - 5
    acc = 0
    for i in range(0, len(msg), 16):
        n = int.from_bytes(msg[i:i + 16] + b'\x01', 'little')
        acc = (acc + n) * r % p
    return ((acc + s) & ((1 << 128) - 1)).to_bytes(16, 'little')


def _pad16(b):
    return b'\0' * (-len(b) % 16)


class _PureChaChaPoly:
    name = 'pure Python'

    def _tag(self, key, nonce, ad, ct):
        otk = _chacha20(key, 0, nonce, b'\0' * 32)
        mac = ad + _pad16(ad) + ct + _pad16(ct) + struct.pack('<QQ', len(ad), len(ct))
        return _poly1305(otk, mac)

    def encrypt(self, key, nonce, ad, pt):
        ct = _chacha20(key, 1, nonce, pt)
        return ct + self._tag(key, nonce, ad, ct)

    def decrypt(self, key, nonce, ad, data):
        if len(data) < 16:
            raise ValueError('ciphertext too short')
        ct, tag = data[:-16], data[-16:]
        if not hmac.compare_digest(self._tag(key, nonce, ad, ct), tag):
            raise ValueError('authentication failed')
        return _chacha20(key, 1, nonce, ct)


class _DomeChaChaPoly:
    def __init__(self, cipher_mod, name):
        self._mod = cipher_mod
        self.name = name

    def encrypt(self, key, nonce, ad, pt):
        c = self._mod.new(key=key, nonce=nonce)
        c.update(ad)
        ct, tag = c.encrypt_and_digest(pt)
        return ct + tag

    def decrypt(self, key, nonce, ad, data):
        if len(data) < 16:
            raise ValueError('ciphertext too short')
        c = self._mod.new(key=key, nonce=nonce)
        c.update(ad)
        return c.decrypt_and_verify(data[:-16], data[-16:])


class _OpenSSLChaChaPoly:
    """EVP_chacha20_poly1305 from the libcrypto Kodi (and Python's ssl) use."""
    _CTRL_SET_IVLEN, _CTRL_GET_TAG, _CTRL_SET_TAG = 0x9, 0x10, 0x11

    def __init__(self, lib, name):
        self.name = name
        self._lib = lib
        vp, ip = ctypes.c_void_p, ctypes.c_int
        lib.EVP_CIPHER_CTX_new.restype = vp
        lib.EVP_CIPHER_CTX_free.argtypes = [vp]
        lib.EVP_chacha20_poly1305.restype = vp
        for fn in (lib.EVP_EncryptInit_ex, lib.EVP_DecryptInit_ex):
            fn.argtypes = [vp, vp, vp, vp, vp]
        for fn in (lib.EVP_EncryptUpdate, lib.EVP_DecryptUpdate):
            fn.argtypes = [vp, vp, ctypes.POINTER(ip), vp, ip]
        for fn in (lib.EVP_EncryptFinal_ex, lib.EVP_DecryptFinal_ex):
            fn.argtypes = [vp, vp, ctypes.POINTER(ip)]
        lib.EVP_CIPHER_CTX_ctrl.argtypes = [vp, ip, ip, vp]
        self._cipher = lib.EVP_chacha20_poly1305()
        if not self._cipher:
            raise OSError('no chacha20-poly1305 in libcrypto')

    def _run(self, encrypt, key, nonce, ad, data, tag=None):
        lib = self._lib
        ctx = lib.EVP_CIPHER_CTX_new()
        if not ctx:
            raise MemoryError('EVP_CIPHER_CTX_new')
        try:
            init = lib.EVP_EncryptInit_ex if encrypt else lib.EVP_DecryptInit_ex
            update = lib.EVP_EncryptUpdate if encrypt else lib.EVP_DecryptUpdate
            final = lib.EVP_EncryptFinal_ex if encrypt else lib.EVP_DecryptFinal_ex
            n = ctypes.c_int(0)
            if init(ctx, self._cipher, None, None, None) != 1:
                raise ValueError('init')
            lib.EVP_CIPHER_CTX_ctrl(ctx, self._CTRL_SET_IVLEN, len(nonce), None)
            if init(ctx, None, None, key, nonce) != 1:
                raise ValueError('key')
            if ad and update(ctx, None, ctypes.byref(n), ad, len(ad)) != 1:
                raise ValueError('ad')
            out = ctypes.create_string_buffer(len(data) + 16)
            if data and update(ctx, out, ctypes.byref(n), data, len(data)) != 1:
                raise ValueError('update')
            total = n.value if data else 0
            if not encrypt:
                tbuf = ctypes.create_string_buffer(tag, 16)
                lib.EVP_CIPHER_CTX_ctrl(ctx, self._CTRL_SET_TAG, 16, tbuf)
            if final(ctx, ctypes.addressof(out) + total, ctypes.byref(n)) != 1:
                raise ValueError('authentication failed')
            total += n.value
            if encrypt:
                tbuf = ctypes.create_string_buffer(16)
                lib.EVP_CIPHER_CTX_ctrl(ctx, self._CTRL_GET_TAG, 16, tbuf)
                return out.raw[:total] + tbuf.raw
            return out.raw[:total]
        finally:
            lib.EVP_CIPHER_CTX_free(ctx)

    def encrypt(self, key, nonce, ad, pt):
        return self._run(True, key, nonce, ad, pt)

    def decrypt(self, key, nonce, ad, data):
        if len(data) < 16:
            raise ValueError('ciphertext too short')
        return self._run(False, key, nonce, ad, data[:-16], data[-16:])


def _libcrypto_candidates():
    names = []
    found = ctypes.util.find_library('crypto')
    if found:
        names.append(found)
    names += ['libcrypto.so.3', 'libcrypto.so.1.1', 'libcrypto.so', 'libcrypto.dylib',
              'libcrypto-3-x64.dll', 'libcrypto-1_1-x64.dll', 'libcrypto-3.dll', 'libcrypto-1_1.dll']
    # Next to Python's own ssl modules (Kodi's bundled Python on Windows/Android).
    try:
        import _ssl
        folder = os.path.dirname(getattr(_ssl, '__file__', '') or '')
        if folder and os.path.isdir(folder):
            names += [os.path.join(folder, f) for f in os.listdir(folder) if f.startswith('libcrypto')]
    except ImportError:
        pass
    if sys.platform == 'darwin':
        names.append('/usr/lib/libcrypto.dylib')
    return names


def _pick_aead():
    for mod_name in ('Cryptodome.Cipher.ChaCha20_Poly1305', 'Crypto.Cipher.ChaCha20_Poly1305'):
        try:
            mod = __import__(mod_name, fromlist=['new'])
            impl = _DomeChaChaPoly(mod, mod_name.split('.')[0])
            if impl.decrypt(b'k' * 32, b'n' * 12, b'', impl.encrypt(b'k' * 32, b'n' * 12, b'', b'x')) == b'x':
                return impl
        except Exception:
            pass
    for name in _libcrypto_candidates():
        try:
            impl = _OpenSSLChaChaPoly(ctypes.CDLL(name), 'OpenSSL ' + os.path.basename(name))
            if impl.decrypt(b'k' * 32, b'n' * 12, b'a', impl.encrypt(b'k' * 32, b'n' * 12, b'a', b'xy')) == b'xy':
                return impl
        except Exception:
            continue
    return _PureChaChaPoly()


_AEAD = None


def aead():
    """The ChaCha20-Poly1305 implementation in use (picked once)."""
    global _AEAD
    if _AEAD is None:
        _AEAD = _pick_aead()
        log.info('sendspin: ChaCha20-Poly1305 via %s', _AEAD.name)
    return _AEAD


# ------------------------------------------------------------ hash helpers
def sha256(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p)
    return h.digest()


def hmac_sha256(key, data):
    return hmac.new(key, data, hashlib.sha256).digest()
