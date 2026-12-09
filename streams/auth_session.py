"""Sesión propia de Kinora a partir del token del proveedor.

El front obtiene un access token de Google o Discord; este módulo lo valida
contra el proveedor, guarda/actualiza el perfil y emite una cookie firmada.

La cookie es la única fuente de identidad para escribir comentarios: el
`user_id` nunca se toma del cuerpo de la petición. El token del proveedor no se
persiste.
"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Any, Dict, Optional

from streams.signing import open_blob, sign_blob

COOKIE_NAME = "kinora_session"
COOKIE_TTL = int(os.environ.get("KINORA_SESSION_TTL", str(30 * 24 * 3600)))

_GOOGLE_TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"
# tokeninfo solo devuelve el correo: el nombre y la foto están en userinfo.
_GOOGLE_USERINFO = "https://www.googleapis.com/oauth2/v3/userinfo"
# Devuelve la app dueña del token además del usuario: así se rechazan tokens
# emitidos para otra aplicación de Discord (reutilizados para suplantar).
_DISCORD_AUTH = "https://discord.com/api/v10/oauth2/@me"
_DISCORD_EPOCH = 1420070400000


def discord_created_at(user_id: str) -> int:
    """Fecha de creación de una cuenta de Discord (segundos) desde su snowflake.

    Discord no la devuelve como campo: el id lleva el timestamp en los bits
    altos. Si el id no es numérico se devuelve 0 (antigüedad desconocida).
    """
    try:
        snowflake = int(str(user_id or "").strip())
    except (TypeError, ValueError):
        return 0
    if snowflake <= 0:
        return 0
    return int(((snowflake >> 22) + _DISCORD_EPOCH) // 1000)


def _expected_google_aud() -> str:
    return (
        os.environ.get("KINORA_GOOGLE_CLIENT_ID")
        or os.environ.get("VITE_GOOGLE_CLIENT_ID")
        or ""
    ).strip()


def _expected_discord_app() -> str:
    return (
        os.environ.get("KINORA_DISCORD_CLIENT_ID")
        or os.environ.get("VITE_DISCORD_CLIENT_ID")
        or ""
    ).strip()


def exchange_discord_code(code: str, verifier: str, redirect_uri: str) -> str:
    """Código + PKCE → access token. El token nunca pasa por el navegador.

    Si hay KINORA_DISCORD_CLIENT_SECRET se usa (app confidencial); si no, la app
    de Discord debe tener activado «Public Client» para aceptar solo PKCE.
    """
    client_id = _expected_discord_app()
    if not client_id or not code or not verifier or not redirect_uri:
        return ""
    form = {
        "grant_type": "authorization_code",
        "code": code[:512],
        "code_verifier": verifier[:128],
        "redirect_uri": redirect_uri[:400],
        "client_id": client_id,
    }
    secret = (os.environ.get("KINORA_DISCORD_CLIENT_SECRET") or "").strip()
    if secret:
        form["client_secret"] = secret
    try:
        import requests

        r = requests.post(
            "https://discord.com/api/v10/oauth2/token",
            data=form,
            headers={"Accept": "application/json"},
            timeout=8,
        )
        if r.status_code != 200:
            print(f"[auth] discord token {r.status_code}", flush=True)
            return ""
        return str((r.json() or {}).get("access_token") or "")
    except Exception as exc:  # noqa: BLE001
        print(f"[auth] discord token falló: {type(exc).__name__}", flush=True)
        return ""


def verify_provider(provider: str, token: str) -> Optional[Dict[str, Any]]:
    """Token del proveedor → perfil público, o None si no es válido."""
    import requests

    provider = (provider or "").strip().lower()
    token = (token or "").strip()
    if not token or provider not in ("google", "discord"):
        return None
    expected = _expected_google_aud() if provider == "google" else _expected_discord_app()
    if not expected:
        return None

    try:
        if provider == "google":
            r = requests.get(
                _GOOGLE_TOKENINFO,
                params={"access_token": token},
                timeout=6,
                headers={"Accept": "application/json"},
            )
            if r.status_code != 200:
                return None
            data = r.json() or {}
            sub = str(data.get("sub") or "").strip()
            if not sub:
                return None
            if str(data.get("aud") or "") != expected:
                print("[auth] google aud no coincide", flush=True)
                return None
            # tokeninfo no trae `name` ni `picture`; sin esta llamada el nombre
            # caía al correo y se publicaba la dirección en los comentarios.
            profile: Dict[str, Any] = {}
            try:
                info = requests.get(
                    _GOOGLE_USERINFO,
                    timeout=6,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                )
                if info.status_code == 200:
                    profile = info.json() or {}
            except Exception as exc:  # noqa: BLE001
                print(f"[auth] google perfil falló: {type(exc).__name__}", flush=True)
            if profile.get("sub") and str(profile.get("sub")) != sub:
                profile = {}
            name = str(profile.get("name") or data.get("name") or "").strip()
            # Nunca usar el correo como nombre público.
            if not name or "@" in name:
                name = "Usuario"
            email = str(profile.get("email") or data.get("email") or "")
            return {
                "id": f"google:{sub}",
                "name": name[:60],
                "email": email[:160],
                "avatar": str(profile.get("picture") or data.get("picture") or "")[:400],
                "provider": "google",
                # Google no expone la fecha de creación de la cuenta.
                "created_at": 0,
            }

        r = requests.get(
            _DISCORD_AUTH,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=6,
        )
        if r.status_code != 200:
            return None
        auth = r.json() or {}
        app_id = str((auth.get("application") or {}).get("id") or "")
        if app_id != expected:
            print("[auth] discord app no coincide", flush=True)
            return None
        data = auth.get("user") or {}
        sub = str(data.get("id") or "").strip()
        if not sub:
            return None
        avatar = ""
        if data.get("avatar"):
            ext = "gif" if str(data["avatar"]).startswith("a_") else "png"
            avatar = f"https://cdn.discordapp.com/avatars/{sub}/{data['avatar']}.{ext}?size=128"
        return {
            "id": f"discord:{sub}",
            "name": str(data.get("global_name") or data.get("username") or "Discord")[:60],
            "email": "",
            "avatar": avatar[:400],
            "provider": "discord",
            "created_at": discord_created_at(sub),
        }
    except Exception as exc:  # noqa: BLE001
        print(f"[auth] verify {provider} falló: {type(exc).__name__}", flush=True)
        return None


def _epoch(uid: str) -> int:
    """«Cerrar sesión en todos lados» sube este número y tumba las cookies viejas."""
    from streams.comments import session_epoch

    return session_epoch(uid)


def _public_name(name: Any) -> str:
    """Nunca exponer un correo como nombre visible."""
    cleaned = str(name or "").strip()
    if not cleaned or "@" in cleaned:
        return "Usuario"
    return cleaned[:60]


def issue_session(user: Dict[str, Any], provider: str, *, epoch: Optional[int] = None) -> str:
    """Perfil → token de sesión firmado (cuerpo cifrado + HMAC)."""
    now = int(time.time())
    return sign_blob(
        {
            "sub": str(user.get("id") or ""),
            "v": _epoch(str(user.get("id") or "")) if epoch is None else epoch,
            "n": _public_name(user.get("name")),
            "a": str(user.get("avatar") or "")[:400],
            "p": str(provider or "")[:20],
            "e": now + COOKIE_TTL,
        }
    )


def read_cookie(handler, *, include_epoch: bool = False) -> Optional[Dict[str, Any]]:
    """Lee la cookie de sesión de la petición y devuelve el perfil."""
    raw = ""
    try:
        header = handler.headers.get("Cookie") or ""
        for part in header.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE_NAME:
                raw = value.strip()
                break
    except Exception:
        return None
    if not raw:
        return None
    data = open_blob(raw)
    if not isinstance(data, dict):
        return None
    if int(data.get("e") or 0) < int(time.time()):
        return None
    sub = str(data.get("sub") or "").strip()
    if not sub:
        return None
    epoch = int(data.get("v") or 0)
    try:
        active_epoch = _epoch(sub)
    except (OSError, sqlite3.Error):
        return None
    if epoch != active_epoch:
        return None
    return {
        "id": sub,
        "name": _public_name(data.get("n")),
        "avatar": str(data.get("a") or ""),
        "provider": str(data.get("p") or ""),
        **({"session_epoch": epoch} if include_epoch else {}),
    }


def cookie_header(token: str, secure: bool = True) -> str:
    parts = [
        f"{COOKIE_NAME}={token}",
        "Path=/",
        f"Max-Age={COOKIE_TTL}",
        "HttpOnly",
        "SameSite=Lax",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def clear_cookie_header(secure: bool = True) -> str:
    parts = [f"{COOKIE_NAME}=", "Path=/", "Max-Age=0", "HttpOnly", "SameSite=Lax"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)
