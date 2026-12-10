"""Firma `sign_o3` del CDN de XuperTV (portal «masnew»).

El CDN exige un header `Content-Auth` con un `sign2` por petición. Esa firma
sale de un MD5 modificado que la app lleva en `libranger-jni.so`; aquí está
reimplementado en Python puro (sin el `.so` ni emulación).

    SALT  = b"salt3333=4" + bytes.fromhex("980d0a1532c9c3821708c0")
    msg   = f"token={TOKEN}&sign2_method=sign_o3&instance=0&start_moment={MS}".encode() + SALT
    sign2 = tweaked_md5(msg)

Respecto al MD5 estándar cambian dos cosas:

  • El *message schedule* de la primera vuelta es
    `[10, 11, 12, 13, 14, 15, 6, 7, 8, 9, 0, 1, 2, 3, 4, 5]`; las otras tres
    vueltas usan los índices normales.
  • Cuatro rondas (42, 45, 54 y 62) usan una constante K distinta.

El resto es MD5 de manual (IV, funciones F/G/H/I, rotaciones, padding y
feed-forward Davies-Meyer). El vector de prueba está en el test.
"""
from __future__ import annotations

import struct
import time

SALT = b"salt3333=4" + bytes.fromhex("980d0a1532c9c3821708c0")

_M32 = 0xFFFFFFFF
_IV = bytes.fromhex("0123456789abcdeffedcba9876543210")

_K = [
    0xD76AA478, 0xE8C7B756, 0x242070DB, 0xC1BDCEEE, 0xF57C0FAF, 0x4787C62A, 0xA8304613, 0xFD469501,
    0x698098D8, 0x8B44F7AF, 0xFFFF5BB1, 0x895CD7BE, 0x6B901122, 0xFD987193, 0xA679438E, 0x49B40821,
    0xF61E2562, 0xC040B340, 0x265E5A51, 0xE9B6C7AA, 0xD62F105D, 0x02441453, 0xD8A1E681, 0xE7D3FBC8,
    0x21E1CDE6, 0xC33707D6, 0xF4D50D87, 0x455A14ED, 0xA9E3E905, 0xFCEFA3F8, 0x676F02D9, 0x8D2A4C8A,
    0xFFFA3942, 0x8771F681, 0x6D9D6122, 0xFDE5380C, 0xA4BEEA44, 0x4BDECFA9, 0xF6BB4B60, 0xBEBFBC70,
    0x289B7EC6, 0xEAA127FA, 0xD4EF3085, 0x04881D05, 0xD9D4D039, 0xE6DB99E5, 0x1FA27CF8, 0xC4AC5665,
    0xF4292244, 0x432AFF97, 0xAB9423A7, 0xFC93A039, 0x655B59C3, 0x8F0CCC92, 0xFFEFF47D, 0x85845DD1,
    0x6FA87E4F, 0xFE2CE6E0, 0xA3014314, 0x4E0811A1, 0xF7537E82, 0xBD3AF235, 0x2AD7D2BB, 0xEB86D391,
]
# Las cuatro constantes que difieren del MD5 estándar.
_K[42] = 0xD46F3085
_K[45] = 0xE6BD99E5
_K[54] = 0xFFECC47D
_K[62] = 0x2DA7D2BB

_S = ([7, 12, 17, 22] * 4) + ([5, 9, 14, 20] * 4) + ([4, 11, 16, 23] * 4) + ([6, 10, 15, 21] * 4)

_G = (
    [10, 11, 12, 13, 14, 15, 6, 7, 8, 9, 0, 1, 2, 3, 4, 5]
    + [(5 * i + 1) % 16 for i in range(16, 32)]
    + [(3 * i + 5) % 16 for i in range(32, 48)]
    + [(7 * i) % 16 for i in range(48, 64)]
)


def _compress(state16: bytes, block64: bytes) -> bytes:
    a0, b0, c0, d0 = struct.unpack("<4I", state16)
    m = struct.unpack("<16I", block64)
    a, b, c, d = a0, b0, c0, d0
    for i in range(64):
        if i < 16:
            f = (b & c) | (~b & d)
        elif i < 32:
            f = (d & b) | (~d & c)
        elif i < 48:
            f = b ^ c ^ d
        else:
            f = c ^ (b | (~d & _M32))
        f = (f + a + _K[i] + m[_G[i]]) & _M32
        s = _S[i]
        a, d, c = d, c, b
        b = (b + (((f << s) | (f >> (32 - s))) & _M32)) & _M32
    return struct.pack("<4I", (a + a0) & _M32, (b + b0) & _M32, (c + c0) & _M32, (d + d0) & _M32)


def tweaked_md5_hex(msg: bytes) -> str:
    """Digest completo con el padding little-endian estándar de MD5."""
    state = _IV
    whole = len(msg) - len(msg) % 64
    for i in range(0, whole, 64):
        state = _compress(state, msg[i:i + 64])
    rem = msg[whole:]
    final = rem + b"\x80" + b"\x00" * ((56 - (len(rem) + 1)) % 64) + struct.pack("<Q", len(msg) * 8)
    for j in range(0, len(final), 64):
        state = _compress(state, final[j:j + 64])
    return state.hex()


def now_moment_ms() -> int:
    return int(time.time() * 1000)


def sign_o3(token: str, moment_ms: int) -> str:
    """`sign2` del header Content-Auth para un token y un `start_moment`."""
    msg = (
        f"token={token}&sign2_method=sign_o3&instance=0&start_moment={int(moment_ms)}".encode("ascii")
        + SALT
    )
    return tweaked_md5_hex(msg)
