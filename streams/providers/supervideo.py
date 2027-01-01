"""SuperVideo / SuperPlayer (supervideo.cc, superplayer.ws): hoster de vídeos.

SuperVideo es una plataforma de subida, no un catálogo: su buscador público no
está disponible sin cuenta (`/?op=search` redirige a la portada). El reproductor
de cada archivo es `https://superplayer.ws/e/<código>` (también se llega desde
`https://supervideo.cc/e/<código>`, que redirige al primero).

La página trae un JW Player empaquetado (Dean Edwards) con:
  `sources:[{file:"https://sNN.supercdn.ws/hls2/.../master.m3u8?...&t=..."}]`
o, en subidas antiguas, el CDN `r1.dropcdn.io`. El CDN exige el `Referer` del
reproductor (`https://superplayer.ws/`); sin él devuelve 403.

Se usa como familia `supervideo` de `streams.providers.hosters` para que
PlayLatinSRC, DeVideoSrc, `manual` y cualquier provider que llame a
`resolve_hoster_url` resuelvan estos enlaces como los de cualquier otro hoster.
"""
from __future__ import annotations

import re
from html import unescape
from typing import List
from urllib.parse import urljoin, urlsplit

from streams import cancel, host_headers, http_client
from streams.hls_local import trust_host

EMBED_HOSTS = ("supervideo.cc", "superplayer.ws")
MEDIA_HOSTS = ("supercdn.ws", "dropcdn.io", "supervideo.tv")
REFERER = "https://superplayer.ws/"
EMBED = "https://superplayer.ws/e/{code}"
_TIMEOUT = 8

_CODE_PATH = re.compile(r"/(?:e|v|embed)/([A-Za-z0-9]{6,32})(?:[/?#]|$)")
_CODE_TRAILING = re.compile(r"^/([A-Za-z0-9]{12})/?$")
_CODE_EMBED = re.compile(r"/embed-([A-Za-z0-9]{6,32})\.html$")
_M3U8 = re.compile(r"""(?:https?:)?//[^"'\s<>\\]+?\.m3u8[^"'\s<>\\]*""", re.I)


def _host(value: str) -> str:
    try:
        return (urlsplit(value).hostname or "").lower()
    except ValueError:
        return ""


def _on_host(host: str, suffixes) -> bool:
    return any(host == suffix or host.endswith("." + suffix) for suffix in suffixes)


def is_supervideo_url(url: str) -> bool:
    """¿El enlace es una página de SuperVideo / SuperPlayer?"""
    return _on_host(_host(url), EMBED_HOSTS)


def code_from_url(url: str) -> str:
    """Código del archivo: `/e/<código>`, `/v/<código>`, `/embed-<código>.html` o `/<código>`."""
    try:
        path = urlsplit(url or "").path or ""
    except ValueError:
        return ""
    for pattern in (_CODE_PATH, _CODE_EMBED, _CODE_TRAILING):
        match = pattern.search(path)
        if match:
            return match.group(1)
    return ""


def embed_url(code: str) -> str:
    return EMBED.format(code=code.strip())


def _remember(stream: str) -> None:
    """El CDN de SuperVideo solo responde con el Referer del reproductor."""
    host = _host(stream)
    if not host:
        return
    trust_host(host)
    host_headers.remember(stream, {"Referer": REFERER, "Origin": "https://superplayer.ws"})


def parse_streams(html: str, base_url: str = "") -> List[str]:
    """Manifiestos HLS de la página del reproductor (packer o HTML plano)."""
    raw = html or ""
    if not raw or "File Not Found" in raw:
        return []
    try:
        from streams.providers.hosters import unpack_packer

        unpacked = unpack_packer(raw) or ""
    except Exception:  # noqa: BLE001 - sin packer se intenta con el HTML tal cual
        unpacked = ""
    blob = unescape(unpacked + "\n" + raw).replace("\\/", "/")
    streams: List[str] = []
    for match in _M3U8.finditer(blob):
        candidate = match.group(0).strip()
        if candidate.startswith("//"):
            candidate = "https:" + candidate
        candidate = urljoin(base_url, candidate) if base_url else candidate
        try:
            parts = urlsplit(candidate)
            host = (parts.hostname or "").lower()
        except ValueError:
            continue
        if parts.scheme != "https" or not _on_host(host, MEDIA_HOSTS):
            continue
        if not parts.path.lower().endswith(".m3u8"):
            continue
        if candidate not in streams:
            streams.append(candidate)
    for stream in streams:
        _remember(stream)
    return streams


def resolve_supervideo(url: str, referer: str = "") -> List[str]:
    """Resuelve una página de SuperVideo/SuperPlayer a sus master.m3u8."""
    raw = (url or "").strip()
    if not raw:
        return []
    # `resolve_hoster_url` puede recibir la página con un `|referer` pegado.
    if "|" in raw:
        page, _, inline = raw.partition("|")
        raw = page.strip()
        referer = inline.strip() or referer
    host = _host(raw)
    code = code_from_url(raw) if host else ""
    if not is_supervideo_url(raw):
        if not re.fullmatch(r"[A-Za-z0-9]{6,32}", raw):
            return []
        code = raw
    target = raw if host in EMBED_HOSTS else embed_url(code)
    if not target:
        return []
    cancel.check()
    response = None
    try:
        response = http_client.get(
            target,
            headers={"Referer": referer or REFERER, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
            timeout=_TIMEOUT,
        )
        if response.status_code != 200:
            return []
        html = response.text or ""
        final = getattr(response, "url", None) or target
    except Exception:  # noqa: BLE001 - red caída o archivo borrado: sin resultado
        cancel.check()
        return []
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:  # noqa: BLE001
                pass
    return parse_streams(html, str(final))
