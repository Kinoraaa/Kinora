"""
Provider ES: Cuevana (cuevana3) — latino / sub.

Estrategia:
  1) Obtener título TMDB
  2) Búsqueda /peliculas/?s= o /?s=
  3) Parseo de .btn con data-tr o enlaces de reproductores
  4) Resolución vía hosters (StreamWish, VidHide, Filemoon, VOE, Fembed)
"""
from __future__ import annotations

import base64
import re
import time
from contextlib import closing
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery
from streams.providers.hosters import resolve_embeds
from streams.title_match import (
    TitleVariants,
    ficha_matches,
    pick_search_result,
    search_queries,
    titles_for,
)

# cuevana3.ch está aparcado (redirige a /lander) y cuevana.biz no resuelve.
# El dominio vivo es cuevana3.la, pero su catálogo está re-sincronizándose tras
# el cambio de dominio: el player ya no viene en el HTML sino de
# /wp-json/ryusaki-sync/v1 (players por TMDB id). Mientras dure el re-sync
# /recovery-status responde inProgress y no hay embeds: se corta al instante
# en vez de gastar el presupuesto de búsqueda.
_MIRRORS = [
    "https://cuevana3.la",
]
_RECOVERY_API = "https://cuevana3.la/wp-json/ryusaki-sync/v1/recovery-status"
_TIMEOUT = 5
# Tiempo máximo probando variantes de título en el buscador (todos los mirrors).
_SEARCH_BUDGET = 9.0

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-419,es;q=0.9,en;q=0.5",
    }
    if ref:
        h["Referer"] = ref
    return h


def _extract_embeds(html: str, base_url: str) -> List[str]:
    """Parseo de data-tr de los .btn o enlaces de reproductores."""
    embeds: List[str] = []
    # 1. data-tr en .btn o elementos similares
    for m in re.finditer(r'class=["\'][^"\']*\bbtn\b[^"\']*["\'][^>]*data-tr=["\']([^"\']+)["\']', html, re.I):
        tr = m.group(1).strip()
        if tr.startswith("http"):
            embeds.append(tr)
        elif tr.startswith("//"):
            embeds.append("https:" + tr)
        else:
            try:
                dec = base64.b64decode(tr).decode("utf-8", errors="ignore").strip()
                if dec.startswith("http"):
                    embeds.append(dec)
            except Exception:
                pass

    # 2. Otros data-src o iframes
    for m in re.finditer(r'(?:data-src|data-video|src)=["\']([^"\']+)["\']', html, re.I):
        u = m.group(1).strip()
        if any(h in u.lower() for h in ("streamwish", "vidhide", "filemoon", "voe", "fembed", "feurl", "dood")):
            if u.startswith("//"):
                u = "https:" + u
            elif u.startswith("/"):
                u = urljoin(base_url, u)
            embeds.append(u)

    return list(dict.fromkeys(embeds))


def _sync_pending(sess: requests.Session, is_tv: bool) -> bool:
    """True si el catálogo del sitio está en re-sync (sin players todavía)."""
    try:
        r = sess.get(
            _RECOVERY_API,
            params={
                "type": "episode" if is_tv else "movie",
                "tmdb_id": "550",
                "season": "1",
                "episode": "1",
            },
            timeout=3,
        )
        if r.status_code != 200:
            return False
        data = (r.json() or {}).get("data") or {}
        return bool(data.get("inProgress"))
    except Exception:
        return False


def _resolve(content_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    # Todas las formas de llamar al título (latino, castellano, original, alternativos):
    # el catálogo puede tenerlo indexado con cualquiera de ellas.
    titles = titles_for(str(content_id), is_tv) or TitleVariants([content_id])
    queries = search_queries(titles)
    headers = _headers()
    with requests.Session() as sess:
        sess.headers.update(headers)
        if _sync_pending(sess, is_tv):
            print("[CUEVANA] recovery inProgress: sin players aún", flush=True)
            return empty_result("cuevana", error="cuevana_sync_pending", ref_url=_MIRRORS[0] + "/")
        cookies = sess.cookies.copy()
    deadline = time.monotonic() + _SEARCH_BUDGET
    search_paths = [
        (base, f"{base}{route}?s={quote(query)}")
        for index, query in enumerate(queries)
        for base in _MIRRORS
        for route in (("/peliculas/", "/") if index == 0 else ("/",))
    ]

    def search(entry):
        base, url = entry
        try:
            with requests.Session() as session:
                session.cookies.update(cookies)
                response = session.get(url, headers=headers, timeout=_TIMEOUT)
                if response.status_code != 200:
                    return None
                links = {}
                for match in re.finditer(r'href=["\']([^"\']*(?:pelicula|serie|episodio)/[^"\']+)["\']', response.text, re.I):
                    href = match[1]
                    if "wp-" not in href:
                        links[urljoin(base, href)] = None
                    if len(links) >= 40:
                        break
                url = pick_search_result(titles, list(links)) if links else None
                return (base, url, session.cookies.copy()) if url else None
        except requests.RequestException:
            return None

    visited = set()
    with closing(discovery.results(search, search_paths, deadline=deadline)) as matches:
        for match in matches:
            if not match:
                continue
            base, post_url, search_cookies = match
            if post_url in visited:
                continue
            visited.add(post_url)
            try:
                with requests.Session() as session:
                    session.cookies.update(search_cookies)
                    response = session.get(post_url, headers=_headers(base + "/"), timeout=_TIMEOUT)
                if response.status_code != 200 or not ficha_matches(
                    str(content_id), is_tv, response.text, provider="cuevana", page_url=post_url,
                ):
                    continue
                streams = resolve_embeds(_extract_embeds(response.text, post_url), referer=post_url)
                if streams:
                    return ok_result("cuevana", streams[0], candidates=streams, ref_url=post_url)
            except requests.RequestException:
                continue

    return empty_result("cuevana", error="no_stream")


class CuevanaProvider(BaseProvider):
    name = "cuevana"
    langs = ("es", "es-MX", "sub")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
