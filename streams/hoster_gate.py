"""Retos ligeros de hosters resueltos en memoria, sin navegador.

VOE mete delante del player una página «Confirm you're human» con un widget
ALTCHA: no es un captcha de imágenes ni un reto de Cloudflare, es un proof of
work PBKDF2. El servidor pide que la clave derivada empiece por un prefijo
(`keyPrefix`) y el cliente solo tiene que encontrar el contador que la produce
(~200 intentos de 10 000 iteraciones: unos 2 s en Python).

Resolverlo aquí evita levantar Chromium (Playwright/nodriver) para un cálculo
que en la VM de 1 GB no cabe, y sirve para cualquier hoster que use ALTCHA.

También resuelve el reto de Byse (byseraguci, byse*, filemoon): una huella
con firma ECDSA P-256 y un proof of work propio (hash de 32 bits con memoria)
que antes solo resolvía el navegador.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import re
import time
from typing import Any, Dict, List, Mapping, Optional

from streams import cancel, http_client

_DIGEST = {
    "PBKDF2/SHA-512": "sha512",
    "PBKDF2/SHA-384": "sha384",
    "PBKDF2/SHA-256": "sha256",
}
_GATE_MARK = "altcha-widget"
_MAX_COUNTER = 2_000_000
_SOLVE_SECONDS = 15.0


def gate_present(html: str) -> bool:
    """¿La página es el reto ALTCHA y no el player?"""
    return bool(html) and _GATE_MARK in html and ('name="altcha"' not in html or "challenge=" in html)


def solve(parameters: Mapping[str, Any], *, seconds: float = _SOLVE_SECONDS) -> Optional[Dict[str, Any]]:
    """Busca el contador cuyo PBKDF2 empieza por `keyPrefix` (ALTCHA v2).

    password = nonce (hex→bytes) || counter (uint32 big endian)
    salt     = salt (hex→bytes)   ·   dklen/cost/algorithm del reto
    La solución es el par (counter, derivedKey) en hexadecimal.
    """
    try:
        nonce = bytes.fromhex(str(parameters["nonce"]))
        salt = bytes.fromhex(str(parameters["salt"]))
        prefix = str(parameters.get("keyPrefix") or "")
        cost = int(parameters.get("cost") or 0)
        dklen = int(parameters.get("keyLength") or 32)
    except (KeyError, ValueError):
        return None
    if cost <= 0:
        return None
    digest = _DIGEST.get(str(parameters.get("algorithm") or ""), "sha256")
    started = time.monotonic()
    counter = 0
    while counter <= _MAX_COUNTER and time.monotonic() - started < seconds:
        cancel.check()  # cada intento cuesta milisegundos: se puede mirar siempre
        key = hashlib.pbkdf2_hmac(digest, nonce + counter.to_bytes(4, "big"), salt, cost, dklen)
        if key.hex().startswith(prefix):
            return {
                "counter": counter,
                "derivedKey": key.hex(),
                "time": int((time.monotonic() - started) * 1000),
            }
        counter += 1
    return None


def payload(challenge: Mapping[str, Any], solution: Mapping[str, Any]) -> str:
    """Lo que el widget manda en el campo `altcha` (base64 de JSON)."""
    return base64.b64encode(json.dumps({
        "challenge": {
            "parameters": challenge.get("parameters"),
            "signature": challenge.get("signature"),
        },
        "solution": solution,
    }, separators=(",", ":")).encode()).decode()


def _form(html: str) -> Optional[Dict[str, str]]:
    token = re.search(r'name="_token"\s+value="([^"]+)"', html)
    action = re.search(r"<form[^>]+action=\"([^\"]+)\"", html)
    challenge = re.search(r'challenge="([^"]+)"', html)
    if not (action and challenge):
        return None
    return {
        "action": action.group(1).replace("&amp;", "&"),
        "challenge": challenge.group(1).replace("&amp;", "&"),
        "token": token.group(1) if token else "",
    }


def pass_gate(url: str, referer: str = "", *, timeout: float = 8) -> str:
    """Resuelve el reto ALTCHA de `url` y devuelve el HTML que hay detrás.

    Devuelve "" si la página no tiene reto o si no se pudo resolver, para que
    el hoster siga su camino (mirrors) sin quedarse esperando.
    """
    headers = {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "cross-site"}
    if referer:
        headers["Referer"] = referer
    session = http_client.session()
    try:
        page = http_client.get(url, headers=headers, timeout=timeout, session=session)
        html = page.text if page.status_code == 200 else ""
        form = _form(html) if gate_present(html) else None
        if not form:
            return html
        challenge = session.get(
            form["challenge"],
            headers={"Accept": "application/json", "Referer": url},
            timeout=timeout,
        )
        if challenge.status_code != 200:
            return ""
        data = challenge.json()
        solution = solve(data.get("parameters") or {})
        if not solution:
            return ""
        post = session.post(
            form["action"],
            headers={**headers, "Content-Type": "application/x-www-form-urlencoded"},
            data={"_token": form["token"], "altcha": payload(data, solution), "access": "0"},
            timeout=timeout * 3,
        )
        return post.text if post.status_code == 200 else ""
    except Exception:  # noqa: BLE001 - un reto que falla no debe tumbar el mirror siguiente
        return ""


# ── Filemoon: playback cifrado con AES-256-GCM ───────────────────
#
# El player nuevo pide /api/videos/{code} y descifra `playback` en el navegador.
# La clave son dos trozos de `key_parts` elegidos por `version` (n → n y 31-n,
# 1-based), así que el servidor descifra exactamente igual sin navegador.


def _b64url(text: str) -> bytes:
    cleaned = str(text or "").replace("-", "+").replace("_", "/")
    try:
        return base64.b64decode(cleaned + "=" * (-len(cleaned) % 4))
    except (ValueError, TypeError):
        return b""


def filemoon_key(playback: Mapping[str, Any]) -> bytes:
    parts = [part for part in (playback.get("key_parts") or []) if isinstance(part, str) and part]
    try:
        version = int(playback.get("version") or 0)
    except (TypeError, ValueError):
        version = 0
    picked = parts
    if 1 <= version <= len(parts) and 1 <= 31 - version <= len(parts):
        picked = [parts[version - 1], parts[31 - version - 1]]
    return b"".join(_b64url(part) for part in picked)


def decrypt_filemoon(playback: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Fuentes (`sources`) del `playback` cifrado de filemoon; [] si no abre."""
    if not playback:
        return []
    payload = _b64url(playback.get("payload") or "")
    iv = _b64url(playback.get("iv") or "")
    if not payload or not iv:
        return []
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = filemoon_key(playback)
    candidates: List[bytes] = [key] if len(key) in (16, 24, 32) else []
    # El servidor a veces manda partes de más: probar los trozos que sí dan
    # una longitud válida de AES antes de rendirse.
    for size in (32, 24, 16):
        if len(key) >= size and key[:size] not in candidates:
            candidates.append(key[:size])
    for candidate in candidates:
        try:
            plain = AESGCM(candidate).decrypt(iv, payload, None)
        except Exception:  # noqa: BLE001 - clave que no es: siguiente candidata
            continue
        try:
            data = json.loads(plain.decode("utf-8", "replace"))
        except ValueError:
            continue
        sources = data.get("sources") if isinstance(data, dict) else None
        return [source for source in (sources or []) if isinstance(source, dict)]
    return []


# ── Byse: huella del cliente y proof of work ──────────────────────
#
# El player de Byse pide una atestación: firma un nonce con ECDSA P-256
# (clave nueva por sesión) y manda la huella del dispositivo. Después encadena
# captcha (pow_nonce/pow_difficulty) → captcha/verify → playback. El hash del
# proof of work es propio (no SHA-256, pese al nombre en el panel): 32 bits
# con una memoria de 512 palabras. Se evalúan 64 candidatos a la vez en
# enteros grandes para que el reto de dificultad 12–14 tarde segundos.

BYSE_UA = (
    "Mozilla/5.0 (Linux; Android 6.0.1; SAMSUNG SM-G5510 Build/MMB29M) "
    "AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/7.2 "
    "Chrome/59.0.3071.125 Mobile Safari/537.36"
)
_M32 = 0xFFFFFFFF
_BYSE_INIT = (1779033703, 3144134277, 1013904242, 2773480762)


def _rotl32(value: int, bits: int) -> int:
    value &= _M32
    return ((value << bits) | (value >> (32 - bits))) & _M32


def _byse_mix(a: int, b: int, c: int, d: int):
    a = (a + b) & _M32
    d = _rotl32(d ^ a, 16)
    c = (c + d) & _M32
    b = _rotl32(b ^ c, 12)
    a = (a + b) & _M32
    d = _rotl32(d ^ a, 8)
    c = (c + d) & _M32
    b = _rotl32(b ^ c, 7)
    return a, b, c, d


def _byse_mix_packed(a: int, b: int, c: int, d: int, mask: int):
    a = (a + b) & mask
    x = d ^ a
    d = (((x << 16) | (x >> 16)) & mask)
    c = (c + d) & mask
    x = b ^ c
    b = (((x << 12) | (x >> 20)) & mask)
    a = (a + b) & mask
    x = d ^ a
    d = (((x << 8) | (x >> 24)) & mask)
    c = (c + d) & mask
    x = b ^ c
    b = (((x << 7) | (x >> 25)) & mask)
    return a, b, c, d


def byse_hash_words(text: str) -> List[int]:
    """Hash escalar de Byse (8 palabras de 32 bits); referencia del solver."""
    a, b, c, d = _BYSE_INIT
    for char in text:
        a = _rotl32(a + (ord(char) & 255), 7)
        a, b, c, d = _byse_mix(a, b, c, d)
    for _ in range(8):
        a, b, c, d = _byse_mix(a, b, c, d)
    memory = [0] * 512
    for index in range(512):
        a, b, c, d = _byse_mix(a, b, c, d)
        memory[index] = (a ^ c) & _M32
    for _ in range(2):
        for index in range(512):
            addr = memory[index] & 511
            value = _rotl32((memory[index] + memory[addr]) & _M32, 13)
            value = (value ^ ((memory[(index + 1) & 511] * 2654435761) & _M32)) & _M32
            memory[index] = value
            a = (a ^ value) & _M32
            a, b, c, d = _byse_mix(a, b, c, d)
    words = []
    for index in range(8):
        a, b, c, d = _byse_mix(a, b, c, d)
        value = a
        for offset in range(64):
            item = memory[index * 64 + offset]
            value = (_rotl32((value + item) & _M32, 5) ^ ((item * 2246822519) & _M32)) & _M32
        words.append((value ^ c) & _M32)
    return words


def byse_leading_zeros(words: List[int]) -> int:
    total = 0
    for word in words:
        word &= _M32
        total += 32 if word == 0 else 32 - word.bit_length()
        if word != 0:
            break
    return total


def byse_pow(nonce: str, difficulty: int, *, seconds: float = 25.0) -> Optional[str]:
    """Contador mínimo `s` con `byse_hash_words(nonce:s)` de ceros iniciales."""
    from array import array
    from operator import itemgetter
    import struct

    if difficulty <= 0:
        return "0"
    if difficulty > 32:
        return None
    lanes = 64
    mask = _M32
    ones = sum(1 << (64 * lane) for lane in range(lanes))
    full = ones * mask
    index_mask = ones * 511
    lane_numbers = sum(lane << (64 * lane) for lane in range(lanes))
    width = 8 * lanes
    top = ((mask << (32 - difficulty)) & mask) * ones
    pack = struct.Struct("<%dQ" % lanes).pack
    unpack = struct.Struct("<%dQ" % lanes).unpack
    a, b, c, d = _BYSE_INIT
    for byte in (str(nonce) + ":").encode("ascii"):
        a = _rotl32(a + byte, 7)
        a, b, c, d = _byse_mix(a, b, c, d)
    initial = (a * ones, b * ones, c * ones, d * ones)
    started = time.monotonic()
    start, digits, limit = 0, 1, 10
    while True:
        count = min(lanes, limit - start)
        texts = [str(value) for value in range(start, start + count)]
        texts += [texts[-1]] * (lanes - count)
        a, b, c, d = initial
        for pos in range(digits):
            adds = int.from_bytes(pack(*[ord(text[pos]) for text in texts]), "little")
            a = (a + adds) & full
            a = ((a << 7) | (a >> 25)) & full
            a, b, c, d = _byse_mix_packed(a, b, c, d, full)
        for _ in range(8):
            a, b, c, d = _byse_mix_packed(a, b, c, d, full)
        memory = [0] * 512
        for index in range(512):
            a, b, c, d = _byse_mix_packed(a, b, c, d, full)
            memory[index] = (a ^ c) & full
        flat = array("Q")
        flat.frombytes(b"".join(value.to_bytes(width, "little") for value in memory))
        view = memoryview(flat)
        for _ in range(2):
            for index in range(512):
                x = memory[index]
                indices = unpack(((x & index_mask) * lanes + lane_numbers).to_bytes(width, "little"))
                gathered = int.from_bytes(pack(*itemgetter(*indices)(flat)), "little")
                y = ((x + gathered) & full)
                y = (((y << 13) | (y >> 19)) & full)
                y = (y ^ ((memory[(index + 1) & 511] * 2654435761) & full)) & full
                memory[index] = y
                view[index * lanes:(index + 1) * lanes] = memoryview(y.to_bytes(width, "little")).cast("Q")
                a, b, c, d = _byse_mix_packed(a ^ y, b, c, d, full)
        a, b, c, d = _byse_mix_packed(a, b, c, d, full)
        x = a
        for item in memory[:64]:
            x = ((x + item) & full)
            x = (((x << 5) | (x >> 27)) & full)
            x = (x ^ ((item * 2246822519) & full)) & full
        decision = unpack(((x ^ c) & top).to_bytes(width, "little"))
        for lane in range(count):
            if not decision[lane]:
                return str(start + lane)
        start += count
        if start == limit:
            digits, limit = digits + 1, limit * 10
        if time.monotonic() - started > seconds:
            return None


def _byse_b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_json(data: Mapping[str, Any]) -> str:
    return _byse_b64url(json.dumps(data, separators=(",", ":")).encode("utf-8"))


def byse_fingerprint() -> Dict[str, Any]:
    """Huella que Byse pide en playback cuando no hay captcha."""
    viewer = os.urandom(16).hex()
    device = os.urandom(16).hex()
    confidence = round(random.uniform(0.83, 0.94), 2)
    now = int(time.time())
    body = _b64url_json({
        "viewer_id": viewer,
        "device_id": device,
        "confidence": confidence,
        "iat": now,
        "exp": now + 600,
    })
    signature = _byse_b64url(hashlib.sha256(body.encode("ascii")).digest())
    return {
        "viewer_id": viewer,
        "device_id": device,
        "confidence": confidence,
        "token": f"{body}.{signature}",
    }


def byse_attest(challenge: Mapping[str, Any], user_agent: str = BYSE_UA) -> Dict[str, Any]:
    """Respuesta de /api/videos/access/attest: nonce firmado + huella del cliente."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    key = ec.generate_private_key(ec.SECP256R1())
    nonce = str(challenge.get("nonce") or "")
    der = key.sign(nonce.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    signature = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    point = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )

    def _hash(value: float) -> str:
        return _byse_b64url(hashlib.sha256(str(value).encode("ascii")).digest())

    seed = random.random()
    return {
        "viewer_id": "",
        "device_id": "",
        "challenge_id": challenge.get("challenge_id"),
        "nonce": challenge.get("nonce"),
        "signature": _byse_b64url(signature),
        "public_key": {
            "crv": "P-256",
            "ext": True,
            "key_ops": ["verify"],
            "kty": "EC",
            "x": _byse_b64url(point[1:33]),
            "y": _byse_b64url(point[33:65]),
        },
        "client": {
            "user_agent": user_agent,
            "architecture": "arm",
            "bitness": "32",
            "platform": "Android",
            "platform_version": "6.0.1",
            "model": "SM-G5510",
            "ua_full_version": "59.0.3071.125",
            "brand_full_versions": [{"brand": "SamsungBrowser", "version": "7.2"}],
            "pixel_ratio": 1,
            "screen_width": 1280,
            "screen_height": 720,
            "color_depth": 24,
            "languages": ["en-US"],
            "timezone": "America/New_York",
            "hardware_concurrency": 4,
            "device_memory": 2,
            "touch_points": 1,
            "canvas_hash": _hash(seed),
            "audio_hash": _hash(seed + 1),
            "fonts_hash": _hash(seed + 3),
            "codecs_hash": _hash(seed + 4),
            "media_devices": "ai1ao1vi4",
            "pointer_type": "coarse",
            "extra": {"vendor": "Samsung", "appVersion": "7.2"},
        },
        "storage": {},
        "attributes": {"entropy": "high"},
    }
