"""Reproductores embebidos (iframe) como último recurso.

Algunos hosters ya no dejan sacar el vídeo desde el servidor: piden una
verificación anti-bots que debe pasar una persona en su navegador. Si ningún
proveedor da un stream directo, Kinora puede mostrar el reproductor del
propio hoster en un iframe y el usuario pasa esa verificación él mismo.

Solo se aceptan hosters probados en navegador con pocos anuncios:
  - vimeos (Cinecalidad): un anuncio en vídeo que se salta a los 5 s.
  - byse / filemoon: verificación de un clic, sin popups engañosos. Cada dueño
    decide si pone anuncios y dónde se puede incrustar: se lee de `/embed/settings`.
dood queda fuera: su página pide "Permitir notificaciones" con un anuncio
engañoso. Ninguno acepta `sandbox` (lo detectan y no reproducen).

Antes de ofrecer un iframe se comprueba desde el servidor que el vídeo existe
(sin pasar ninguna verificación): así no se ofrece un reproductor vacío.

Los hosters que abre cada proveedor se anotan sin gastar red (`cancel.note_embed`)
y solo se comprueban al final, si falta el audio pedido. El vídeo va del hoster al
navegador: no usa ni CPU ni tráfico del servidor.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Iterable, List, Optional
from urllib.parse import urlsplit

from streams import cancel, http_client

_TIMEOUT = 6
_UA_HEADERS = {"Accept-Language": "es-ES,es;q=0.9"}
# Orden de preferencia: el de menos anuncios primero.
_RANK = ("vimeos", "byse", "vidfast")
_BYSE_HOSTS = ("filemoon.sx", "filemoon.to", "filemoon.eu", "kerapoxy.cc", "pomfy-cdn.shop")
_SITE = "kinora.com.co"
# Resultado de la última comprobación de cada vídeo: (caduca, puntos).
_CHECKED: dict = {}
_CHECKED_LOCK = threading.Lock()
_CHECKED_MAX = 2000
_ALIVE_TTL, _DEAD_TTL = 3600.0, 600.0
# VidFast: el reproductor se genera con una máquina virtual ofuscada
# (`_protection/v3`, `vm-key-v2`): la URL del m3u8 sale de un POST de un solo
# uso y repetirlo desde el servidor da 409. La página sí se puede embeber (no
# manda X-Frame-Options ni CSP) y el CDN sólo pide `Referer: vidfast.vc`.
_VIDFAST_HOSTS = ("vidfast.vc", "vidfast.pro", "vidfast.in", "vidfast.net", "vidfast.xyz")
_VIDFAST_PATH = re.compile(r"^/(?:movie|tv)/\d+(?:/\d+/\d+)?/?$")
_CODE = re.compile(r"^[A-Za-z0-9]{6,32}$")
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="iframe-check")


def _family(url: str) -> Optional[str]:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        return None
    if host in ("vimeos.net", "www.vimeos.net"):
        return "vimeos"
    if host.startswith("byse") or host in _BYSE_HOSTS:
        return "byse"
    if host in _VIDFAST_HOSTS:
        return "vidfast"
    return None


def _code(url: str, family: str) -> Optional[str]:
    path = urlsplit(url).path
    if family == "vidfast":
        # Aquí el "código" es la ruta completa: /movie/603 o /tv/1399/1/1
        return path if _VIDFAST_PATH.match(path) else None
    match = re.match(r"^/embed-([A-Za-z0-9]+)\.html$", path) if family == "vimeos" \
        else re.match(r"^/(?:e|d|v)/([A-Za-z0-9]+)", path)
    code = match.group(1) if match else None
    return code if code and _CODE.match(code) else None


def embed_url(url: str) -> Optional[str]:
    """URL canónica del reproductor si el hoster se puede embeber, o None."""
    family = _family(url)
    code = _code(url, family) if family else None
    if not code:
        return None
    host = urlsplit(url).hostname
    if family == "vidfast":
        return f"https://{host}{code.rstrip('/')}"
    return f"https://{host}/embed-{code}.html" if family == "vimeos" else f"https://{host}/e/{code}"


def is_alive(url: str, page_status: int, page_text: str) -> bool:
    """¿La respuesta de la comprobación indica que el vídeo existe?"""
    family = _family(url)
    if family == "byse":
        return page_status == 200 and '"code"' in (page_text or "")
    if family == "vimeos":
        return page_status == 200 and "file_code" in (page_text or "") and "deleted" not in (page_text or "").lower()
    if family == "vidfast":
        # Ficha viva = el chunk del reproductor de ese tipo de contenido. El
        # token `"en"` sirve igual, pero viaja escapado y al final del RSC.
        text = page_text or ""
        return page_status == 200 and ("app/movie" in text or "app/tv" in text)
    return False


def _byse_points(host: str, code: str, headers: dict) -> int:
    """0 = no se puede incrustar aquí · 1 = se puede · 2 = además, sin anuncios."""
    try:
        response = http_client.get(
            f"https://{host}/api/videos/{code}/embed/settings", headers=headers, timeout=_TIMEOUT,
        )
        rules = json.loads(response.text) if response.status_code == 200 else None
    except Exception:  # noqa: BLE001 - sin ajustes no se sabe: se ofrece detrás
        rules = None
    if not isinstance(rules, dict):
        return 1
    allowed = str(rules.get("embed_domain_allowed") or "").lower()
    if rules.get("premium_only") or (allowed and _SITE not in allowed):
        return 0
    return 2 if str(rules.get("ads_mode")) == "0" else 1


def _checked(url: str, referer: str) -> int:
    """`_check` recordado: el mismo título no se vuelve a preguntar en una hora."""
    now = time.monotonic()
    with _CHECKED_LOCK:
        known = _CHECKED.get(url)
    if known and known[0] > now:
        return known[1]
    points = int(_check(url, referer))
    with _CHECKED_LOCK:
        if len(_CHECKED) >= _CHECKED_MAX:
            _CHECKED.clear()
        _CHECKED[url] = (now + (_ALIVE_TTL if points else _DEAD_TTL), points)
    return points


def _check(url: str, referer: str) -> int:
    """0 si no se puede ofrecer; más puntos cuanto menos moleste."""
    family = _family(url)
    code = _code(url, family) if family else None
    if not code:
        return False
    host = urlsplit(url).hostname
    target = f"https://{host}/api/videos/{code}/embed/details" if family == "byse" else url
    headers = dict(_UA_HEADERS, Referer=referer or f"https://{host}/")
    try:
        response = http_client.get(target, headers=headers, timeout=_TIMEOUT)
    except Exception:  # noqa: BLE001 - hoster caído: no se ofrece
        return False
    # Una ficha de VidFast pasa de 200 KB y el token del reproductor viaja al
    # final del RSC: recortar a 20 KB daba el vídeo por muerto.
    if not is_alive(url, response.status_code, (response.text or "")[:200_000]):
        return 0
    return _byse_points(host, code, headers) if family == "byse" else 1


def enabled() -> bool:
    """Apagado por defecto: voe, filemoon y dood vuelven a resolverse en directo.

    STREAM_IFRAME_FALLBACK=1 lo reactiva sin tocar código.
    """
    return (os.environ.get("STREAM_IFRAME_FALLBACK") or "").strip().lower() in ("1", "true", "yes")


def iframe_fallbacks(
    embeds: Iterable[str], *, referer: str = "", limit: int = 3, seconds: float = _TIMEOUT + 2,
) -> List[str]:
    """Reproductores embebibles con el vídeo vivo, del de menos anuncios al de más."""
    if not enabled():
        return []
    cancel.check()
    seen = []
    for url in embeds or ():
        canonical = embed_url(url) if isinstance(url, str) else None
        if canonical and canonical not in seen:
            seen.append(canonical)
    seen.sort(key=lambda u: _RANK.index(_family(u)))
    seen = seen[: limit * 2]
    if not seen:
        return []
    checks = {url: _pool.submit(cancel.carry(_checked), url, referer) for url in seen}
    done, _ = wait(checks.values(), timeout=seconds)
    points = {
        url: future.result() for url, future in checks.items()
        if future in done and not future.cancelled() and future.exception() is None
    }
    alive = [url for url in seen if points.get(url)]
    # Dentro de cada familia, primero el que no tiene anuncios.
    alive.sort(key=lambda url: (_RANK.index(_family(url)), -points[url]))
    return alive[:limit]
