"""Referer que exige cada CDN: el mismo para comprobar el enlace y para entregarlo.

Con dos tablas, un enlace podía pasar la comprobación con un Referer y fallar
al reproducirse con otro. Para añadir un hoster se toca solo `_BY_HOST`.
"""
from __future__ import annotations

from typing import Tuple
from urllib.parse import urlparse

# (trozos del nombre del CDN, Referer del hoster). Si el enlace es de uno de
# estos, se ignora el del portal que lo embebe: mp4upload responde 403 con el de
# monoschinos y Uqload manda una cortinilla en vez de la película.
_BY_HOST: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("mp4upload",), "https://www.mp4upload.com/"),
    (("streamwish", "swishsrv", "streamhg", "ahvsh"), "https://streamwish.to/"),
    (("filemoon", "bysekoze"), "https://filemoon.sx/"),
    (("mixdrop", "mxdcontent", "mxcontent"), "https://mixdrop.ag/"),
    (("supercdn.ws",), "https://superplayer.ws/"),
    (("voe",), "https://voe.sx/"),
    (("vmpx.online",), "https://vidmoly.biz/"),
    (("luluvdo", "luluvid", "lulustream", "luluvido", "luplaylu", "lplaygo", "streamhihi"), "https://lulustream.com/"),
    (("savefiles", "streamhls"), "https://savefiles.com/"),
    (("hexload", "hexupload"), "https://hexload.com/"),
    (("uqload",), "https://uqload.vc/"),
    # JtgFlix: CDN de Punkflix (Cinezo/Helium) y VidBolt.
    (("punkflix",), "https://player.cinezo.live/"),
    (("vidbolt",), "https://vidbolt.xyz/"),
    (("vidgold", "infinix.st"), "https://player.cinezo.live/"),
)


def referer_for(url: str, ref: str = "") -> str:
    """Referer con el que pedir `url`; `ref` es el que propone el proveedor."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except (TypeError, ValueError):
        host = ""
    for marks, own in _BY_HOST:
        if any(mark in host for mark in marks):
            return own
    return ref or ""
