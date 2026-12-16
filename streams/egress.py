"""Salida por proxy para providers bloqueados por IP desde la VM.

Algunos sitios (embed69.org, vixsrc.to, …) rechazan por ASN a las IPs de
datacenter con un 403 de Cloudflare (1005/1020) o un 444. No es captcha ni
reto JS: mismo UA, misma huella TLS y mismas cookies dan el mismo 403, y un
Chromium headless tampoco pasa un 1005 (solo gasta RAM). Lo único que cambia
el resultado es la IP de salida.

Se configura una lista de proxies con el mismo formato que `PROXY_LIST` y
`PLAYBACK_PROXY_LIST`:

    STREAM_EGRESS_PROXY_LIST=host:port:user:pass,http://host:port,socks5h://127.0.0.1:10808

Comportamiento:
  - Sin `STREAM_EGRESS_PROXY_LIST` no se hace nada distinto (comportamiento actual).
  - Si la respuesta directa parece un bloqueo, se reintenta por los proxies de
    la lista (hasta 3). Cada proxy se prueba con perfil de navegador y, si el
    WAF cierra la conexión (444) al fingerprint de Chrome, con perfil "plain"
    (sin impersonate: el mismo cliente básico que sí deja pasar embed69).
  - El proxy (y el perfil) que funciona queda fijado por host durante
    `STREAM_EGRESS_TTL` segundos (1800 por defecto).
  - Un host ya bloqueado sale por su proxy desde el primer intento hasta que
    caduca el pin.
  - Si un proxy falla, se sigue con el siguiente; si ninguno sirve, se devuelve
    la respuesta original sin romper la cadena de providers.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

_BLOCK_STATUS = (403, 429, 444, 503)
_BODY_MARKERS = (
    "just a moment",
    "attention required",
    "used cloudflare to restrict access",
    "cf-mitigated",
    "cf_chl_opt",
    "checking your browser",
    "sorry, you have been blocked",
    "error code: 1005",
    "error code: 1009",
    "error code: 1020",
    "error code: 1027",
    "access denied",
)
_DEFAULT_TTL = 1800.0
_MAX_SERVERS = 3

_lock = threading.Lock()
# host -> (servidor, caduca, perfil_plain)
_PINS: Dict[str, Tuple[str, float, bool]] = {}
_PARSED: Tuple[str, List[str]] = ("", [])
_IDX = 0


def _parse_proxy_list(raw: str) -> List[str]:
    out: List[str] = []
    for line in (raw or "").replace(";", ",").split(","):
        line = line.strip()
        if not line:
            continue
        if "://" in line:
            out.append(line)
            continue
        parts = line.split(":")
        if len(parts) >= 4:
            host, port, user, passwd = parts[0], parts[1], parts[2], ":".join(parts[3:])
            out.append(
                "http://%s:%s@%s:%s" % (quote(user, safe=""), quote(passwd, safe=""), host, port)
            )
        elif "@" in line:
            out.append("http://" + line)
        elif len(parts) == 2:
            out.append("http://%s:%s" % (parts[0], parts[1]))
    return out


def servers() -> List[str]:
    global _PARSED
    raw = (os.environ.get("STREAM_EGRESS_PROXY_LIST") or "").strip()
    cached_raw, cached = _PARSED
    if raw == cached_raw:
        return cached
    parsed = _parse_proxy_list(raw)
    _PARSED = (raw, parsed)
    return parsed


def enabled() -> bool:
    return bool(servers())


def _ttl() -> float:
    try:
        return max(0.0, float(os.environ.get("STREAM_EGRESS_TTL") or _DEFAULT_TTL))
    except ValueError:
        return _DEFAULT_TTL


def host_of(url: str) -> str:
    try:
        return (urlsplit(str(url)).hostname or "").lower()
    except ValueError:
        return ""


def _dict(server: str) -> Dict[str, str]:
    return {"http": server, "https": server}


def blocked(response: Any) -> bool:
    """¿La respuesta es un bloqueo por IP/ASN (Cloudflare 1005, WAF, 444)?"""
    if response is None:
        return False
    try:
        status = int(getattr(response, "status_code", 0) or 0)
    except (TypeError, ValueError):
        return False
    if status not in _BLOCK_STATUS:
        return False
    if status == 444:
        return True
    headers = getattr(response, "headers", {}) or {}
    for key in ("cf-mitigated", "CF-Mitigated"):
        if str(headers.get(key) or "").lower() == "challenge":
            return True
    try:
        text = (getattr(response, "text", "") or "")[:4096].lower()
    except Exception:  # noqa: BLE001 - cuerpo ilegible: no adivinar
        return False
    if any(marker in text for marker in _BODY_MARKERS):
        return True
    server = str(headers.get("server") or headers.get("Server") or "").lower()
    if status in (403, 429) and "cloudflare" in server and len(text) < 2048 and "forbidden" in text:
        return True
    return False


def pinned(url: str) -> Optional[Tuple[str, Dict[str, str], bool]]:
    """(servidor, proxies, plain) fijado para el host, o None si no hay pin vivo."""
    servers_now = servers()
    host = host_of(url)
    if not host or not servers_now:
        return None
    now = time.time()
    with _lock:
        entry = _PINS.get(host)
        if not entry:
            return None
        server, expires, plain = entry
        if expires <= now or server not in servers_now:
            _PINS.pop(host, None)
            return None
    return server, _dict(server), bool(plain)


def pinned_proxies(url: str) -> Optional[Dict[str, str]]:
    entry = pinned(url)
    return entry[1] if entry else None


def fallbacks(
    url: str, tried_server: Optional[str] = None, tried_plain: Optional[bool] = None
) -> List[Tuple[str, Dict[str, str], bool]]:
    """(servidor, proxies, plain) a probar tras un bloqueo, sin repetir el intento."""
    global _IDX
    servers_now = servers()
    if not servers_now:
        return []
    with _lock:
        start = _IDX % len(servers_now)
        _IDX += 1
    ordered = servers_now[start:] + servers_now[:start]
    out: List[Tuple[str, Dict[str, str], bool]] = []
    count = 0
    for server in ordered:
        count += 1
        if count > _MAX_SERVERS:
            break
        proxies = _dict(server)
        for plain in (False, True):
            if server == tried_server and plain == tried_plain:
                continue
            out.append((server, proxies, plain))
    return out


def remember(url: str, server: str, *, plain: bool = False) -> None:
    """Fija el proxy (y el perfil) que pasó el bloqueo para este host."""
    host = host_of(url)
    if not host or not server:
        return
    now = time.time()
    expires = now + _ttl()
    with _lock:
        _PINS[host] = (server, expires, bool(plain))
        if len(_PINS) > 512:
            for key, (_srv, exp, _pl) in list(_PINS.items()):
                if exp <= now:
                    _PINS.pop(key, None)


def forget(url: str) -> None:
    host = host_of(url)
    if not host:
        return
    with _lock:
        _PINS.pop(host, None)


def reset() -> None:
    """Limpia pines y contadores (tests)."""
    global _IDX, _PARSED
    with _lock:
        _PINS.clear()
        _IDX = 0
    _PARSED = ("", [])


__all__ = [
    "blocked",
    "enabled",
    "fallbacks",
    "forget",
    "host_of",
    "pinned",
    "pinned_proxies",
    "remember",
    "reset",
    "servers",
]
