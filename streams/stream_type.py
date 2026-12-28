"""Tipo de vídeo de cada enlace: `hls`, `mp4` o `ts`.

Un proveedor declara un solo tipo para todos sus candidatos, pero puede mezclar
servidores. Si un MP4 viaja marcado como HLS, el reproductor (que por el proxy
no ve la extensión) intenta abrirlo como playlist y falla. Aquí se decide por
enlace: primero la URL, luego lo aprendido al leer sus primeros bytes y, si
nada lo aclara, lo que dijo el proveedor.
"""
from __future__ import annotations

import threading
from typing import Dict, Optional
from urllib.parse import urlparse

# CDN de DoodStream: MP4 directo sin extensión en la ruta.
_MP4_HOSTS = ("cloudatacdn.com", "doodcdn.io", "doodcdn.com")
_MAX_LEARNED = 512
_LEARNED: Dict[str, None] = {}
_LOCK = threading.Lock()


def is_mp4_body(head) -> bool:
    """¿Empieza como un MP4? (caja `ftyp`)."""
    return head[4:8] == (b"ftyp" if isinstance(head, (bytes, bytearray)) else "ftyp")


def remember_mp4(url: str) -> None:
    """Sus primeros bytes son de un MP4 aunque la URL no lo diga."""
    with _LOCK:
        _LEARNED.pop(url, None)
        _LEARNED[url] = None
        while len(_LEARNED) > _MAX_LEARNED:
            _LEARNED.pop(next(iter(_LEARNED)))


def forget() -> None:
    with _LOCK:
        _LEARNED.clear()


def is_extensionless_mp4(url: str) -> bool:
    """MP4 directo sin `.mp4` en la ruta: Dood, Streamtape o visto en sus bytes."""
    try:
        parsed = urlparse(url or "")
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
    except ValueError:
        return False
    if path.endswith("/get_video") or any(name in host for name in _MP4_HOSTS):
        return True
    with _LOCK:
        return url in _LEARNED


def stream_type_for(url: str, declared: Optional[str] = None) -> str:
    kind = (declared or "hls").lower()
    path = (url or "").lower().split("?")[0]
    if kind == "ts":
        return "ts"
    if path.endswith(".m3u8"):
        return "hls"
    if path.endswith((".mp4", ".mkv")) or is_extensionless_mp4(url):
        return "mp4"
    # Archivo MPEG-TS progresivo (no playlist): hls.js no lo abre, lo lleva mpegts.js.
    # Solo https: el tipo "ts" es el único que admite http y eso lo decide el proveedor.
    if kind == "hls" and path.endswith(".ts") and path.startswith("https://"):
        return "ts"
    return kind
