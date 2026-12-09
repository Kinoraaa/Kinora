"""
Firmas HMAC para URLs del Cloudflare Worker (proxy HLS de respaldo).

El backend firma; el Worker verifica. Render nunca sirve bytes de video.
Formato de query (compatible con el worker nuevo):

    ?u=<base64url URL> &e=<unix_exp> &s=<mac16> [&r=<base64url referer>]

Clave: STREAM_SIGN_KEY (env). Si no existe, se genera una efímera en arranque
(solo útil en local; en producción debe ser fija y compartida con el Worker).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional, Tuple
from urllib.parse import urlencode

from streams.http_client import AETHER_CDN_DOMAINS
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_SIGN_TTL = int(os.environ.get("STREAM_SIGN_TTL", "21600"))
_KEY_RAW = (os.environ.get("STREAM_SIGN_KEY") or "").strip()
if not _KEY_RAW:
    _KEY_RAW = secrets.token_hex(32)
    import sys

    print(
        "[signing] AVISO: STREAM_SIGN_KEY no definida; usando clave efímera. "
        "Las URLs firmadas dejarán de valer al reiniciar o al cambiar de instancia.",
        file=sys.stderr,
        flush=True,
    )
_SIGN_KEY = _KEY_RAW.encode("utf-8") if isinstance(_KEY_RAW, str) else _KEY_RAW


def _safe_eq(a: str, b: str) -> bool:
    """compare_digest revienta con str no-ASCII → 500 en vez de 403."""
    try:
        return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))
    except Exception:
        return False


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode((s + "=" * (-len(s) % 4)).encode("ascii"))


# ── URLs opacas ──────────────────────────────────────────────────
# Antes `u` era base64 del CDN: cualquiera con una URL del player la decodifica
# y obtiene el host/proveedor. Ahora se cifra con AES-GCM (clave derivada de
# STREAM_SIGN_KEY) y la firma HMAC sigue validando exp/ref/url en claro.
_AES_KEY = hashlib.sha256(_SIGN_KEY + b"|kinora-aes").digest()


def _seal(raw: bytes) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(_AES_KEY).encrypt(nonce, raw, None)
    return _b64e(b"k2" + nonce + ct)


def _open(sealed: str) -> bytes:
    raw = _b64d(sealed)
    if raw.startswith(b"k2") and len(raw) > 14:
        nonce, ct = raw[2:14], raw[14:]
        return AESGCM(_AES_KEY).decrypt(nonce, ct, None)
    raise ValueError("encrypted_token_required")


def _mac(url: str, ref: str, exp: int, grant: str = "", role: str = "") -> str:
    text = f"{exp}\n{ref}\n{url}"
    msg = (f"playback\n/api/hls\n{role}\n{grant}\n{text}" if grant else text).encode("utf-8")
    return _b64e(hmac.new(_SIGN_KEY, msg, hashlib.sha256).digest()[:16])


# ── Blobs opacos para el cliente ─────────────────────────────────
# El reproductor necesita recordar qué proveedores ya usó (botón "Cambiar de
# proveedor") sin que los nombres viajen en claro: se cifran igual que las URLs
# y se firman con HMAC para que nadie los edite.
def sign_blob(payload: dict) -> str:
    """dict → token opaco `cuerpo.firma` (apto para query string)."""
    body = _seal(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64e(hmac.new(_SIGN_KEY, body.encode("utf-8"), hashlib.sha256).digest()[:16])
    return f"{body}.{sig}"


def open_blob(token: str) -> Optional[dict]:
    """token opaco → dict, o None si la firma no cuadra."""
    if not token or not isinstance(token, str) or "." not in token:
        return None
    body, _, sig = token.rpartition(".")
    if not body or not sig:
        return None
    expected = _b64e(hmac.new(_SIGN_KEY, body.encode("utf-8"), hashlib.sha256).digest()[:16])
    if not _safe_eq(sig, expected):
        return None
    try:
        data = json.loads(_open(body).decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def signed_query(url: str, ref: str = "", ttl: int = _SIGN_TTL, *, grant: str = "", role: str = "segment") -> str:
    """Query string firmada (sin path)."""
    exp = int(time.time()) + max(60, ttl)
    parts = {
        "u": _seal(url.encode("utf-8")),
        "e": str(exp),
        "s": _mac(url, ref or "", exp, grant, role),
    }
    if grant:
        parts["p"] = grant
        parts["m"] = role
    if ref:
        parts["r"] = _seal(ref.encode("utf-8"))
    return urlencode(parts)


# CDNs que amarran el token a la IP que resolvió (Render).
# El Worker de Cloudflare usa otra IP → 403 nginx. Mejor proxy local same-origin.
_LOCAL_PROXY_SUFFIXES = (
    "vimeos.net",
    "vimeos.zip",
    "vmpx.online",
    *AETHER_CDN_DOMAINS,
)


def _needs_local_proxy(stream_url: str) -> bool:
    try:
        from urllib.parse import urlparse
        host = (urlparse(stream_url).hostname or "").lower()
    except Exception:
        return False
    for suf in _LOCAL_PROXY_SUFFIXES:
        if host == suf or host.endswith("." + suf):
            return True
    return False


def proxy_url(stream_url: str, *, ref: str = "", worker_base: str = "") -> str:
    """
    URL del proxy HLS para el player.

    - Hosts IP-bound (vimeos, etc.): siempre /api/hls relativo (Render, misma IP
      que resolvió el token).
    - Resto: Worker de Cloudflare si STREAM_WORKER_BASE está definido.
    - Sin worker: path relativo /api/hls?...
    """
    q = signed_query(stream_url, ref=ref)
    path = f"/api/hls?{q}"
    if _needs_local_proxy(stream_url):
        return path  # same-origin → Render
    base = (worker_base or "").rstrip("/")
    return f"{base}{path}" if base else path


def verify_signed(args: dict) -> Tuple[Optional[Tuple[str, str]], str]:
    """
    Verifica firma. Útil si el backend también expone un endpoint de diagnóstico.
    Returns: ((url, ref), "ok") | (None, reason)
    """
    try:
        exp = int(args.get("e", "0"))
        if exp <= time.time():
            return None, "expired"
        url = _open(args.get("u", "")).decode("utf-8")
        ref = _open(args["r"]).decode("utf-8") if args.get("r") else ""
        sig = args.get("s", "")
        grant = args.get("p", "")
        role = args.get("m", "")
    except Exception:
        return None, "malformed"
    if not _safe_eq(sig, _mac(url, ref, exp, grant, role)):
        return None, "bad_signature"
    return (url, ref), "ok"


