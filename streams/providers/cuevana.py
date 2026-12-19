"""
Provider ES: Cuevana 3 (www3.cuevana3.is) — latino / castellano / subtitulado.

Flujo:
  1) Títulos TMDB → /search/<título> → /ver-pelicula/<slug> | /ver-serie/<slug>
     (`pick_search_result` contra todas las variantes, luego `_ficha_ok` con el <h1> y el año).
  2) Película: la ficha. Serie: /episodio/<slug>-temporada-S-episodio-E.
  3) Los servidores van agrupados por idioma: cada grupo empieza con
     <img src="/static/img/{latino|spanish|english}.png"> y trae
     data-tr / data-video con el embed del hoster (streamwish, vidhide, voe…).
     Solo se usa el grupo del audio pedido (no se mezclan idiomas).

Dic-2026: cuevana3.la sigue en re-sync y cuevana3o/ai/4 redirigen a
cuevana3y.lat, el dominio actual (puede responder 403 a clientes sin navegador).
www3.cuevana3.is queda como espejo de respaldo con el catálogo completo.
"""
from __future__ import annotations

import re
import time
from contextlib import closing
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin, urlparse

from streams import cancel
from streams.base import BaseProvider, empty_result, guess_stream_type, ok_result
from streams.concurrent_lookup import discovery
from streams.http_client import browser_headers, get as http_get
from streams.providers.hosters import resolve_hoster_url
from streams.title_match import (
    TitleVariants,
    pick_search_result,
    score_query_against_slug,
    search_queries,
    titles_for,
)

_BASE = "https://www3.cuevana3.is"
_BASES = ("https://cuevana3y.lat", _BASE)
_TIMEOUT = 8
_ENOUGH_EMBEDS = 3
_MAX_EMBEDS = 5
_MAX_CANDIDATES = 6
# Algún hoster (filemoon, streamtape) tarda 20 s: con lo resuelto hasta aquí basta.
_EMBED_BUDGET = 9.0

# Audio pedido → grupo de servidores de la ficha.
_GROUPS = {
    "es-MX": "latino",
    "es": "latino",
    "es-ES": "spanish",
    "sub": "english",
}
_GROUP_RE = re.compile(r'<img\s+src="/static/img/(latino|spanish|english)\.png"', re.I)
_EMBED_RE = re.compile(r'data-(?:tr|video)=["\'](https?://[^"\']+|//[^"\']+)["\']', re.I)
_HOSTER_ORDER = ("streamwish", "vidhide", "voe", "filemoon", "bysejikuar", "dood", "streamtape")


def _fetch(url: str, ref: str = "") -> str:
    try:
        origin = "https://" + (urlparse(url).netloc or urlparse(_BASE).netloc)
        response = http_get(
            url,
            headers=browser_headers(Referer=ref or origin + "/", **{"Accept-Language": "es-419,es;q=0.9"}),
            timeout=_TIMEOUT,
        )
        with closing(response):
            return (response.text or "") if response.status_code == 200 else ""
    except cancel.ChainCancelled:
        raise
    except Exception:  # noqa: BLE001
        return ""


def _embeds_by_group(html: str) -> Dict[str, List[str]]:
    """{grupo: [embeds]} según las cabeceras de idioma de la ficha."""
    marks = list(_GROUP_RE.finditer(html or ""))
    out: Dict[str, List[str]] = {}
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(html)
        block = html[mark.end():end]
        urls = out.setdefault(mark.group(1).lower(), [])
        for found in _EMBED_RE.finditer(block):
            url = found.group(1)
            url = "https:" + url if url.startswith("//") else url
            if url not in urls:
                urls.append(url)
    return out


def _rank(url: str) -> int:
    low = url.lower()
    for index, name in enumerate(_HOSTER_ORDER):
        if name in low:
            return index
    return len(_HOSTER_ORDER)


def _ficha_ok(titles, html: str) -> bool:
    """¿La ficha es del título pedido? Mira el <h1> y el año junto a él.

    El <title> del sitio es genérico ("Cuevana 3 - Ver Películas…"), así que
    `ficha_matches` y el guardia del registro no pueden juzgarla: lo hace aquí.
    """
    start = (html or "").find("<h1")
    if start < 0:
        return False
    head = re.search(r"<h1[^>]*>(.*?)</h1>", html[start:], re.S)
    name = re.sub(r"<[^>]+>|\s+", " ", head.group(1) if head else "").strip()
    if not name:
        return False
    year = getattr(titles, "year", None)
    if year:
        near = re.sub(r"<[^>]+>", " ", html[start:start + 1500])
        years = {int(y) for y in re.findall(r"\b(19\d\d|20\d\d)\b", near)}
        if years and not any(abs(int(year) - y) <= 1 for y in years):
            return False
    return any(score_query_against_slug(v, name) >= 1 for v in titles if v)


def _find(titles, is_tv: bool) -> Optional[str]:
    kind = "/ver-serie/" if is_tv else "/ver-pelicula/"

    for base in _BASES:
        def search(query, base=base):
            html = _fetch(f"{base}/search/{quote(query)}", ref=base + "/")
            links = list(dict.fromkeys(
                urljoin(base, href)
                for href in re.findall(r'href="(/ver-(?:pelicula|serie)/[^"#?]+)"', html)
                if href.startswith(kind)
            ))
            return pick_search_result(titles, links) if links else None

        found = discovery.first(search, search_queries(titles, limit=3))
        if found:
            return found
    return None


def _resolve_page(page: str, html: Optional[str] = None) -> Dict[str, Any]:
    lang = cancel.audio_language.get()
    group = _GROUPS.get(lang)
    if not group:
        return empty_result("cuevana", error="cuevana_no_lang", ref_url=page)
    embeds = sorted(_embeds_by_group(_fetch(page) if html is None else html).get(group) or [], key=_rank)[:_MAX_EMBEDS]
    if not embeds:
        return empty_result("cuevana", error="cuevana_no_lang", ref_url=page)

    page_origin = "https://" + (urlparse(page).netloc or urlparse(_BASE).netloc) + "/"

    def try_embed(url):
        try:
            return url, resolve_hoster_url(url, referer=page_origin) or []
        except cancel.ChainCancelled:
            raise
        except Exception:  # noqa: BLE001
            return url, []

    # Junta varios servidores: si el primero está caído el registro valida el siguiente.
    resolved: Dict[str, List[str]] = {}
    deadline = time.monotonic() + _EMBED_BUDGET
    with closing(discovery.results(try_embed, embeds, limit=len(embeds), deadline=deadline)) as results:
        for url, streams in results:
            if streams:
                resolved[url] = streams
                if len(resolved) >= _ENOUGH_EMBEDS:
                    break
    ordered = [s for url in embeds for s in resolved.get(url, []) if s.startswith("http")]
    if not ordered:
        return empty_result("cuevana", error="no_stream", ref_url=page)
    kind = guess_stream_type(ordered[0])
    streams = list(dict.fromkeys(s for s in ordered if guess_stream_type(s) == kind))[:_MAX_CANDIDATES]
    print(f"[CUEVANA] OK lang={lang} {len(streams)} streams de {len(resolved)} servidores", flush=True)
    return ok_result("cuevana", streams[0], stream_type=kind, candidates=streams, ref_url=page)


def _resolve(content_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    if not _GROUPS.get(cancel.audio_language.get()):
        return empty_result("cuevana", error="cuevana_no_lang")
    # Todas las formas de llamar al título: el catálogo puede usar cualquiera.
    titles = titles_for(str(content_id), is_tv) or TitleVariants([content_id])
    ficha = _find(titles, is_tv)
    if not ficha:
        return empty_result("cuevana", error="not_in_catalog")
    html = _fetch(ficha)
    if not _ficha_ok(titles, html):
        return empty_result("cuevana", error="cuevana_mismatch", ref_url=ficha)
    if not is_tv:
        return _resolve_page(ficha, html)
    slug = ficha.rstrip("/").rsplit("/", 1)[-1]
    origin = "https://" + (urlparse(ficha).netloc or urlparse(_BASE).netloc)
    return _resolve_page(f"{origin}/episodio/{slug}-temporada-{int(season)}-episodio-{int(episode)}")


class CuevanaProvider(BaseProvider):
    name = "cuevana"
    langs = ("es", "es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
