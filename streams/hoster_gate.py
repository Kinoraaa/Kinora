"""Retos ligeros de hosters resueltos en memoria, sin navegador.

VOE mete delante del player una página «Confirm you're human» con un widget
ALTCHA: no es un captcha de imágenes ni un reto de Cloudflare, es un proof of
work PBKDF2. El servidor pide que la clave derivada empiece por un prefijo
(`keyPrefix`) y el cliente solo tiene que encontrar el contador que la produce
(~200 intentos de 10 000 iteraciones: unos 2 s en Python).

Resolverlo aquí evita levantar Chromium (Playwright/nodriver) para un cálculo
que en la VM de 1 GB no cabe, y sirve para cualquier hoster que use ALTCHA.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from typing import Any, Dict, List, Mapping, Optional

from streams import http_client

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
