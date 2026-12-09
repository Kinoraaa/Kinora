"""Identidad firmada del chat (sin base de datos).

`/api/chat/session` solo emite token a partir de la cookie de sesión de Kinora
(ya validada contra Google/Discord), así que el nombre, el avatar y el id que
ve la sala no se pueden elegir a mano. El token HMAC de corta vida permite:

  · que el servidor no acepte WebSockets anónimos,
  · que nadie pueda escribir en una sala cambiando el `name` a mano,
  · que el avatar/nombre que se muestra salga del token, no del mensaje.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time

_TTL = max(300, int(os.environ.get("CHAT_TOKEN_TTL", str(6 * 3600))))
_SAFE = re.compile(r"[^\w\s.:@-]+", re.UNICODE)


# Sin clave configurada se usa una aleatoria por arranque: con la fija de antes
# ("kinora-chat-dev") cualquiera podía firmar tokens con el nombre que quisiera.
_FALLBACK = secrets.token_hex(32)


def _secret() -> bytes:
    raw = os.environ.get("CHAT_SIGN_KEY") or os.environ.get("STREAM_SIGN_KEY") or _FALLBACK
    return raw.encode("utf-8")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(raw: str) -> bytes:
    pad = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def clean_text(value, limit: int) -> str:
    text = _SAFE.sub("", str(value or "")).strip()
    return text[:limit]


_OWN_AVATAR = re.compile(r"/api/pimg/[0-9a-f]{32}\.webp")


def issue_session(profile: dict) -> dict:
    """Firma el perfil público y devuelve {token, exp, user}."""
    provider = clean_text(profile.get("provider"), 16).lower() or "anon"
    name = clean_text(profile.get("name"), 40) or "Invitado"
    avatar = str(profile.get("avatar") or "")[:400]
    # Foto subida a Kinora: ruta propia (/api/pimg/<hash>.webp), no URL externa.
    if avatar and not (avatar.startswith(("https://", "http://")) or _OWN_AVATAR.fullmatch(avatar)):
        avatar = ""
    raw_id = clean_text(profile.get("id"), 80) or name
    uid = hashlib.sha256(f"{provider}:{raw_id}".encode("utf-8")).hexdigest()[:16]

    exp = int(time.time()) + _TTL
    badge = clean_text(profile.get("badge"), 12)
    font = clean_text(profile.get("font"), 12)
    payload = {"u": uid, "n": name, "a": avatar, "p": provider, "b": badge, "f": font, "e": exp}
    body = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    sig = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return {"token": f"{body}.{sig}", "exp": exp, "user": {"id": uid, "name": name, "avatar": avatar, "provider": provider, "badge": badge, "font": font}}


def verify_session(token: str) -> dict | None:
    """Devuelve el perfil del token o None si es inválido o venció."""
    token = str(token or "").strip()
    if not token or "." not in token:
        return None
    body, _, sig = token.rpartition(".")
    try:
        expected = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
    except (ValueError, UnicodeEncodeError):
        return None
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_unb64(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if int(payload.get("e") or 0) < int(time.time()):
        return None
    if not payload.get("u"):
        return None
    return {
        "id": str(payload["u"]),
        "name": clean_text(payload.get("n"), 40) or "Invitado",
        "avatar": str(payload.get("a") or "")[:400],
        "provider": clean_text(payload.get("p"), 16),
        "badge": clean_text(payload.get("b"), 12),
        "font": clean_text(payload.get("f"), 12),
    }
