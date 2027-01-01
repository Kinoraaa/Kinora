"""Calidad de video: el tope, el orden y cuánto se espera por una mejor.

Todo lo que decide «cuál se ve mejor» pasa por aquí: el elector de enlaces de
cada proveedor y la cadena (`registry.py`), y el proxy (`hls_local.py`).

Para aceptar 4K cuando el servidor lo aguante basta con poner
`STREAM_PROXY_MAX_HEIGHT=2160` en el entorno; no hay que tocar código.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

# De mejor a peor. Una resolución real se lleva al escalón que le corresponde.
LADDER = (2160, 1440, 1080, 720, 480, 360, 240)
_DEFAULT_MAX = 1080
# Una calidad que nadie declara va detrás de 480p: suele ser un MP4 de un hoster.
_UNKNOWN_RANK = 479
# Por encima del tope solo se usa si no hay nada más.
_OVER_RANK = 1

_RESOLUTION = re.compile(r"RESOLUTION=(\d+)x(\d+)", re.IGNORECASE)
_LABEL = re.compile(r"(?<![a-z0-9])(\d{3,4})p(?![a-z0-9])", re.IGNORECASE)


def max_height() -> int:
    """Calidad más alta que se sirve (0 = sin tope)."""
    try:
        return max(0, int(os.environ.get("STREAM_PROXY_MAX_HEIGHT") or _DEFAULT_MAX))
    except ValueError:
        return _DEFAULT_MAX


def _seconds(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name) or default))
    except ValueError:
        return default


def link_grace() -> float:
    """Espera por un enlace mejor dentro del mismo proveedor (0 = ninguna)."""
    return _seconds("STREAM_QUALITY_LINK_GRACE_SEC", 0.8)


def chain_grace() -> float:
    """Espera por un proveedor mejor cuando el primero no llega al tope (0 = ninguna)."""
    return _seconds("STREAM_QUALITY_GRACE_SEC", 1.5)


def step(width: Any, height: Any) -> int:
    """Escalón de una resolución real: 1920x800 (cine) es 1080p, no «800p»."""
    try:
        size = max(int(height or 0), round(int(width or 0) * 9 / 16))
    except (TypeError, ValueError):
        return 0
    if size <= 0:
        return 0
    return next((rung for rung in LADDER if size >= rung * 0.9), LADDER[-1])


def playlist_heights(text: str) -> Tuple[int, ...]:
    """Calidades que declara un master HLS, de mejor a peor."""
    return tuple(sorted({step(w, h) for w, h in _RESOLUTION.findall(text or "")} - {0}, reverse=True))


def label_height(text: Any) -> int:
    """Calidad escrita en una etiqueta o en una URL («1080p», «4K»); 0 si no la dice."""
    value = str(text or "")
    if re.search(r"(?<![a-z0-9])(?:4k|uhd)(?![a-z0-9])", value, re.IGNORECASE):
        return 2160
    return max((step(0, found) for found in _LABEL.findall(value)), default=0)


def declared_height(value: Any) -> int:
    """Lo que dice el proveedor de un enlace: 1080, «1080», «1080p», «4K»…"""
    text = str(value or "").strip()
    return step(0, text) if text.isdigit() else label_height(text)


def best_height(heights: Iterable[int]) -> int:
    """La que se verá de verdad: la mejor que cabe en el tope o, si ninguna cabe, la menor."""
    known = [int(h) for h in heights if h]
    limit = max_height()
    fits = [h for h in known if not limit or h <= limit]
    return max(fits) if fits else min(known, default=0)


def rank(height: Any) -> int:
    """Nota para ordenar: 1080p arriba y bajando; lo desconocido tras 480p; lo que pasa del tope, al final."""
    height = int(height or 0)
    if not height:
        return _UNKNOWN_RANK
    limit = max_height()
    return _OVER_RANK if limit and height > limit else height


def is_top(height: Any) -> bool:
    """¿Ya es lo mejor que se puede servir? Entonces no hay nada que esperar."""
    limit = max_height()
    return rank(height) >= (limit or LADDER[0])


# Lo que se leyó en la cabecera de un MP4 (ver `content_guard`).
_MEASURED: "OrderedDict[str, int]" = OrderedDict()
_MEASURED_LOCK = threading.Lock()


def remember(url: str, height: int) -> None:
    if not height:
        return
    with _MEASURED_LOCK:
        _MEASURED[url] = height
        _MEASURED.move_to_end(url)
        while len(_MEASURED) > 1000:
            _MEASURED.popitem(last=False)


def measured(url: str) -> int:
    with _MEASURED_LOCK:
        return _MEASURED.get(url, 0)


def expected(url: str, declared: Optional[Dict[str, Any]] = None) -> int:
    """Lo que se sabe de un enlace antes de abrirlo."""
    return declared_height((declared or {}).get(url)) or measured(url) or label_height(url)


def sort_links(urls: Iterable[str], declared: Optional[Dict[str, Any]] = None) -> List[str]:
    """De mejor a peor calidad; a igual calidad se respeta el orden del proveedor."""
    return sorted(urls, key=lambda url: -rank(expected(url, declared)))


class LinkPick:
    """El mejor enlace de un proveedor entre los que se van comprobando.

    Deja de esperar en cuanto ninguno de los que faltan puede superarlo.
    """

    def __init__(self, urls: Iterable[str], declared: Optional[Dict[str, Any]] = None):
        self._waiting = {url: expected(url, declared) for url in urls}
        self._alive: Dict[str, int] = {}
        self._levels = 0
        self._until: Optional[float] = None
        self.url: Optional[str] = None
        self.height = 0

    def seen(self, url: str, ok: bool, heights: Iterable[int] = ()) -> None:
        hint = self._waiting.pop(url, 0)
        if not ok:
            return
        height = self._alive[url] = best_height(heights) or measured(url) or hint
        if self.url is None:
            self._until = time.monotonic() + link_grace()
        if self.url is None or rank(height) > rank(self.height):
            self.url, self.height, self._levels = url, height, len(tuple(heights))

    def done(self) -> bool:
        if self.url is None:
            return False
        if is_top(self.height) or time.monotonic() >= self._until:
            return True
        return not any(not hint or rank(hint) > rank(self.height) for hint in self._waiting.values())

    def options(self) -> List[Dict[str, Any]]:
        """Las otras calidades del mismo video que van en enlaces aparte, de mejor a peor.

        Nada si el elegido ya trae varias en su lista (el reproductor las ve solo)
        o si no se sabe la suya. Los comprobados van antes que los que solo se declaran.
        """
        if not self.height or self._levels > 1:
            return []
        limit = max_height()
        host = urlsplit(self.url).hostname
        found: Dict[int, str] = {}
        rows = [(url, height, 0) for url, height in self._alive.items()]
        rows += [(url, height, 1 if urlsplit(url).hostname == host else 2) for url, height in self._waiting.items()]
        for url, height, _ in sorted(rows, key=lambda row: row[2]):
            if height and height != self.height and (not limit or height <= limit):
                found.setdefault(height, url)
        return [{"height": height, "url": found[height]} for height in sorted(found, reverse=True)]


def with_options(streams: Iterable[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """Las fuentes y, detrás, sus otras calidades: el orden en que se firman para el reproductor."""
    streams = list(streams)
    return [*streams, *(option for item in streams for option in item.get("qualities") or ())][:limit]


class Shortlist:
    """Retiene un momento al primer proveedor si no llega al tope, por si otro trae más calidad.

    Solo cuenta para la fuente principal: la de reserva sale en cuanto aparece.
    `items` son pares (orden, altura, dato); el `orden` manda en los empates.
    """

    def __init__(self, grace: Optional[float] = None):
        self._grace = chain_grace() if grace is None else grace
        self._items: list = []
        self._until: Optional[float] = None
        self._open = False

    def add(self, order: Any, height: int, item: Any, *, weak: bool = False) -> None:
        """`weak`: idioma sin verificar o subtitulado; va detrás de todo lo demás."""
        if self._until is None:
            self._until = time.monotonic() + self._grace
        self._items.append(((weak, -rank(height), order), height, item))

    def wait(self) -> Optional[float]:
        """Segundos que quedan de espera; None si no hay nada retenido."""
        return max(0.0, self._until - time.monotonic()) if self._items and not self._open else None

    def release(self, more_coming: bool = True) -> list:
        """Lo que ya se puede ofrecer, de mejor a peor."""
        if not self._items:
            return []
        self._items.sort(key=lambda entry: entry[0])
        (weak, _, _), height, _ = self._items[0]
        # Lo débil ya esperó su turno en la cadena: si es lo mejor que hay, sale sin más espera.
        if more_coming and not self._open and self.wait() > 0 and not weak and not is_top(height):
            return []
        self._open = True
        ready, self._items = [item for _, _, item in self._items], []
        return ready
