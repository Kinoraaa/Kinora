"""VSEmbed: reproductor nuevo al que StreamWish redirige a las IPs de datacenter.

Desde una IP residencial, `streamwish.top/e/<code>` devuelve la página clásica
(packer → m3u8). Desde la VM responde `302 → https://vsembed.com/<slug>`, una
SPA sin el enlace en el HTML. La SPA pide las fuentes así:

  GET /api/stream/tracking?c=<AES-CBC(slug)>&ld=1  →  204 + cabecera `x-tracking`
  x-tracking = AES-CBC(JSON {"stream": {"hls": ".../master.txt", ...}})

Clave: puntos de código (hex) de unos caracteres fijos + día UTC en hex, 32
dígitos. IV: puntos de código de unos emojis + host en hex, 32 dígitos. Todo
sale del bundle público del reproductor; no hay captcha ni cuenta de por medio.
Si cambian el esquema, `resolve_vsembed` devuelve [] y la cadena sigue.
"""
from __future__ import annotations

import json
import re
import time
from typing import List, Optional
from urllib.parse import quote, urlparse

from streams import http_client

VSEMBED_HOSTS = ("vsembed.com",)
_TIMEOUT = 8
_KEY_CHARS = (
    "\U0001D54A", "\U0001D53C", "\U0001D56E", "\U0001D681", "\U0001D53C", "\U0001D683",
    "\U0001D4DA", "\U0001D4D4", "\U0001D4E8", "\U0001D7D9", "\U0001D7DA", "\U0001D7DB",
)
_SALT_CHARS = ("\U0001F510", "\U0001F5DD", "\U0001F511", "\U0001F6AA", "\U0001F6E1", "⚡")
_SLUG_RE = re.compile(r"^/(?:e/)?([A-Za-z0-9_-]{3,40})/?$")


def is_vsembed(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in VSEMBED_HOSTS)


def _key(day: Optional[int] = None) -> bytes:
    text = "".join("%x" % ord(c) for c in _KEY_CHARS)
    text += "%x" % (int(time.time() // 86400) if day is None else day)
    return bytes.fromhex(text[:32].ljust(32, "0"))


def _iv(salt: str) -> bytes:
    text = "".join("%x" % ord(c) for c in _SALT_CHARS) + salt.encode().hex()
    return bytes.fromhex(text[:32].ljust(32, "0"))


def _cipher(salt: str, day: Optional[int] = None):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    return Cipher(algorithms.AES(_key(day)), modes.CBC(_iv(salt)))


def encrypt(text: str, salt: str, day: Optional[int] = None) -> str:
    from cryptography.hazmat.primitives import padding

    padder = padding.PKCS7(128).padder()
    data = padder.update(text.encode()) + padder.finalize()
    enc = _cipher(salt, day).encryptor()
    return (enc.update(data) + enc.finalize()).hex()


def decrypt(hexdata: str, salt: str, day: Optional[int] = None) -> str:
    from cryptography.hazmat.primitives import padding

    dec = _cipher(salt, day).decryptor()
    raw = dec.update(bytes.fromhex(hexdata)) + dec.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return (unpadder.update(raw) + unpadder.finalize()).decode()


def resolve_vsembed(url: str, referer: str = "") -> List[str]:
    """`https://vsembed.com/<slug>` → URLs HLS (master.txt)."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    match = _SLUG_RE.match(parsed.path or "")
    if not is_vsembed(url) or not match:
        return []
    slug = match.group(1)
    page = f"https://{host}/{slug}"
    headers = {"Referer": page, "Origin": f"https://{host}", "Accept": "*/*",
               "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
    today = int(time.time() // 86400)
    try:
        response = http_client.get(
            f"https://{host}/api/stream/tracking?c={quote(encrypt(slug, host, today))}&ld=1",
            headers=headers, timeout=_TIMEOUT,
        )
    except Exception:  # noqa: BLE001 - red/hoster caído: la cadena sigue
        return []
    blob = (response.headers.get("x-tracking") or "").strip()
    if response.status_code not in (200, 204) or not blob:
        return []
    data = None
    # El servidor cifra con su día UTC; cerca de medianoche puede ir uno por delante/detrás.
    for day in (today, today - 1, today + 1):
        try:
            data = json.loads(decrypt(blob, host, day))
            break
        except Exception:  # noqa: BLE001 - clave de otro día o formato nuevo
            continue
    stream = (data or {}).get("stream") if isinstance(data, dict) else None
    if not isinstance(stream, dict):
        return []
    found = []
    for key in ("hls", "hls2", "hls3"):
        value = stream.get(key)
        if isinstance(value, str) and value.startswith("https://") and value not in found:
            found.append(value)
    if found:
        print(f"[VSEMBED] {slug} -> {len(found)} hls", flush=True)
    return found
