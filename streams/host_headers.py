"""Cabeceras por host de CDN que el reproductor debe reenviar (p. ej. Byse).

Algunos CDN atan el token al User-Agent del reproductor y devuelven 404 con el
UA por defecto. El resolver guarda aquí las cabeceras del host del stream para
que la validación y el proxy las apliquen aunque el provider solo devuelva la
URL. La entrada caduca sola y la tabla tiene un tope fijo.
"""
from __future__ import annotations

import threading
import time
from typing import Dict, Mapping, Optional
from urllib.parse import urlparse

_TTL = 6 * 3600
_MAX = 512
_LOCK = threading.Lock()
_ENTRIES: Dict[str, tuple] = {}


def headers_for(url: str, *, now: Optional[float] = None) -> Dict[str, str]:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return {}
    if not host:
        return {}
    current = time.monotonic() if now is None else now
    with _LOCK:
        item = _ENTRIES.get(host)
        if not item:
            return {}
        headers, expires = item
        if expires <= current:
            _ENTRIES.pop(host, None)
            return {}
        return dict(headers)


def remember(url: str, headers: Mapping[str, str], *, ttl: float = _TTL) -> None:
    if not headers:
        return
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return
    clean = {
        str(name): str(value)
        for name, value in headers.items()
        if isinstance(name, str) and isinstance(value, str) and value
    }
    if not host or not clean:
        return
    expires = time.monotonic() + max(0.0, ttl)
    with _LOCK:
        _ENTRIES[host] = (clean, expires)
        if len(_ENTRIES) > _MAX:
            excess = len(_ENTRIES) - _MAX
            for key in sorted(_ENTRIES, key=lambda name: _ENTRIES[name][1])[:excess]:
                _ENTRIES.pop(key, None)


def clear() -> None:
    with _LOCK:
        _ENTRIES.clear()
