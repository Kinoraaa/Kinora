"""
Provider ES-MX: CineCalidad — películas HD/4K (Latino).

Flujo verificado (live):
  1) Título vía TMDB (es-MX) o title_hint
  2) GET /?s=query → /ver-pelicula/slug/
  3) Página película → data-option="https://vimeos.net/embed-..."
  4) hosters.resolve_hoster_url → m3u8

Dominios: cinecalidad.am / www.cinecalidad.am
"""
from __future__ import annotations

import os
import re
import time
from html import unescape
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin, urlparse

from streams.title_match import (
    ficha_matches,
    pick_search_result,
    score_query_against_slug,
    search_queries,
    titles_for,
)

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get
from streams.providers.henaojara import with_iframes
from streams.providers.hosters import resolve_embeds_ex
from streams.validate import validate_stream

_BASES = (
    "https://www.cinecalidad.am",
    "https://cinecalidad.am",
)
_TIMEOUT = 18
_HDR = {"Accept-Encoding": "gzip, deflate"}
# Tiempo máximo (s) probando variantes de título; se comprueba entre peticiones.
_SEARCH_BUDGET = 12.0


def _fetch(url: str, ref: str = "") -> str:
    h = browser_headers(**_HDR)
    if ref:
        h["Referer"] = ref
    r = get(url, headers=h, timeout=_TIMEOUT)
    if getattr(r, "status_code", 0) >= 400:
        return ""
    return unescape(getattr(r, "text", None) or "")


def _slugify(title: str) -> str:
    t = title.lower().strip()
    t = re.sub(r"[áàäâ]", "a", t)
    t = re.sub(r"[éèëê]", "e", t)
    t = re.sub(r"[íìïî]", "i", t)
    t = re.sub(r"[óòöô]", "o", t)
    t = re.sub(r"[úùüû]", "u", t)
    t = re.sub(r"ñ", "n", t)
    t = re.sub(r"[^a-z0-9]+", "-", t)
    return t.strip("-")


def _search_movie(titles: List[str], kind: str = "ver-pelicula") -> Optional[str]:
    """Ficha para cualquiera de las variantes de título (ver titles_for).

    `kind`: "ver-pelicula" o "ver-serie" (las series viven en /ver-serie/<slug>/).
    """
    queries = search_queries(titles)
    deadline = time.monotonic() + _SEARCH_BUDGET
    live_base = None
    for base in _BASES:
        # www y sin www son el mismo sitio: el segundo solo si el primero no responde.
        # Repetir las 4 búsquedas en ambos llevaba el proveedor a ~15 s y, con
        # carga, a superar su límite (la búsqueda acababa en "tiempo agotado").
        if live_base:
            break
        for q in queries:
            if time.monotonic() > deadline:
                break
            html = _fetch(f"{base}/?s={quote(q.strip())}", ref=base + "/")
            if not html:
                continue
            live_base = base
            links = re.findall(
                rf'href=["\'](https?://[^"\']+/{kind}/[^"\']+)["\']',
                html,
                re.I,
            )
            links += re.findall(rf'href=["\'](/{kind}/[^"\']+)["\']', html, re.I)
            if not links:
                continue
            norm = []
            for u in links:
                if u.startswith("/"):
                    u = urljoin(base + "/", u)
                norm.append(u)
            # Se valida contra TODAS las variantes, no solo la buscada.
            best = pick_search_result(titles, norm, min_score=1)
            if best:
                print(f"[CINECALIDAD] search hit {best}", flush=True)
                return best.rstrip("/") + "/"
            print(f"[CINECALIDAD] search reject (no title match) q={q!r}", flush=True)
    # fallback: direct slug, con cada variante
    year = getattr(titles, "year", None)
    slugs: List[str] = []
    for t in list(titles)[:4]:
        s = _slugify(t)
        if s and s not in slugs:
            slugs.append(s)
    for slug in slugs:
        for base in [live_base] if live_base else _BASES:
            # Todo dentro del mismo presupuesto: el proveedor tiene 16 s en total.
            if time.monotonic() > deadline:
                return None
            for candidate in (
                f"{base}/{kind}/{slug}/",
                f"{base}/{kind}/{slug}-online-gratis-en-cinecalidad/",
            ):
                html = _fetch(candidate, ref=base + "/")
                if html and "404" not in (re.findall(r"<title[^>]*>([^<]+)", html, re.I) or [""])[0].lower():
                    if "ver " in html.lower() or "playeroptionsul" in html.lower():
                        if any(
                            score_query_against_slug(t, candidate, year=year) >= 1
                            for t in titles
                        ):
                            return candidate
    return None


def _extract_embeds(page_html: str) -> List[str]:
    found: List[str] = []
    for m in re.finditer(r'data-option=["\'](https?://[^"\']+)["\']', page_html, re.I):
        u = m.group(1)
        if "youtube" in u.lower() or "trailer" in u.lower():
            continue
        found.append(u)
    for m in re.finditer(r'(?:src|data-src)=["\'](https?://[^"\']+)["\']', page_html, re.I):
        u = m.group(1)
        if any(x in u.lower() for x in ("vimeos", "voe", "streamwish", "vidhide", "uqload", "dood", "filemoon")):
            found.append(u)
    return list(dict.fromkeys(found))


def _resolve_from_page(page_url: str, content_id: str = "") -> Dict[str, Any]:
    html = _fetch(page_url, ref=page_url)
    if not html:
        return empty_result("cinecalidad", error="page_empty", ref_url=page_url)
    # El slug "amelie" es el mismo para la película de 2001 y la de 2025: solo
    # el título de la ficha dice cuál es. Sin esto, 194 abría la de 2025.
    if content_id and not ficha_matches(
        content_id, False, html, provider="cinecalidad", page_url=page_url
    ):
        return empty_result("cinecalidad", error="title_mismatch", ref_url=page_url)
    embeds = _extract_embeds(html)
    if not embeds:
        return empty_result("cinecalidad", error="no_embeds", ref_url=page_url)
    print(f"[CINECALIDAD] embeds={len(embeds)} first={embeds[0][:70]}", flush=True)
    base_ref = f"{urlparse(page_url).scheme}://{urlparse(page_url).netloc}/"
    candidates, source_headers = resolve_embeds_ex(embeds[:8], referer=base_ref)
    source_ref = "https://vimeos.net/" if source_headers else base_ref
    if not candidates:
        # vimeos pide una verificación que solo pasa el navegador del usuario.
        return with_iframes(empty_result("cinecalidad", error="hoster_empty", ref_url=page_url), embeds, base_ref)
    # prefer m3u8 and first that validates
    m3u8s = [c for c in candidates if ".m3u8" in c.lower()]
    ordered = m3u8s + [c for c in candidates if c not in m3u8s]
    best = ordered[0]
    for c in ordered:
        ok, _ = validate_stream(c, ref=source_ref, headers=source_headers)
        if ok:
            best = c
            break
    print(f"[CINECALIDAD] OK streams={len(candidates)} best={best[:70]}", flush=True)
    return ok_result(
        "cinecalidad",
        best,
        candidates=ordered,
        ref_url=source_ref,
        stream_headers=source_headers,
    )


def _resolve_movie(content_id: str, title_hint: str = "") -> Dict[str, Any]:
    titles = titles_for(str(content_id), is_tv=False, hint=title_hint)
    if not titles:
        return empty_result(
            "cinecalidad",
            error="cinecalidad_needs_title",
            ref_url=_BASES[0] + "/",
        )
    print(
        f"[CINECALIDAD] resolve movie tmdb={content_id} q={titles[0]!r} variantes={len(titles)}",
        flush=True,
    )
    page = _search_movie(titles)
    if not page:
        print("[CINECALIDAD] search miss", flush=True)
        return empty_result("cinecalidad", error="not_in_catalog", ref_url=_BASES[0] + "/")
    print(f"[CINECALIDAD] movie={page}", flush=True)
    return _resolve_from_page(page, content_id=str(content_id))


def episode_url(series_html: str, season: int, episode: int) -> Optional[str]:
    """/ver-el-episodio/<slug>-<T>x<E>/ del episodio pedido, si la ficha lo enlaza."""
    wanted = f"-{int(season)}x{int(episode)}/"
    pattern = r'href=["\'](https?://[^"\']+/ver-el-episodio/[a-z0-9-]+/)["\']'
    for link in re.findall(pattern, series_html or "", re.I):
        if link.endswith(wanted):
            return link
    return None


def _resolve_tv(content_id: str, season: int, episode: int, title_hint: str = "") -> Dict[str, Any]:
    """Series: /ver-serie/<slug>/ enlaza /ver-el-episodio/<slug>-<T>x<E>/."""
    titles = titles_for(str(content_id), is_tv=True, hint=title_hint)
    if not titles:
        return empty_result("cinecalidad", error="cinecalidad_needs_title", ref_url=_BASES[0] + "/")
    page = _search_movie(titles, kind="ver-serie")
    if not page:
        return empty_result("cinecalidad", error="not_in_catalog", ref_url=_BASES[0] + "/")
    html = _fetch(page, ref=page)
    if not html:
        return empty_result("cinecalidad", error="page_empty", ref_url=page)
    if not ficha_matches(content_id, True, html, provider="cinecalidad", page_url=page):
        return empty_result("cinecalidad", error="title_mismatch", ref_url=page)
    ep_url = episode_url(html, season, episode)
    if not ep_url:
        return empty_result("cinecalidad", error="episode_not_found", ref_url=page)
    print(f"[CINECALIDAD] serie={page} ep={ep_url}", flush=True)
    return _resolve_from_page(ep_url)


class CineCalidadProvider(BaseProvider):
    name = "cinecalidad"
    # El sitio no dice el audio de cada enlace: solo se usa para latino.
    langs = ("es-MX",)

    def resolve_movie(self, content_id: str, title_hint: str = "") -> Dict[str, Any]:
        try:
            return _resolve_movie(str(content_id), title_hint=title_hint or "")
        except Exception as exc:  # noqa: BLE001
            print(f"[CINECALIDAD] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"cinecalidad_exc:{type(exc).__name__}")

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1, title_hint: str = ""
    ) -> Dict[str, Any]:
        try:
            return _resolve_tv(str(content_id), int(season or 1), int(episode or 1), title_hint=title_hint or "")
        except Exception as exc:  # noqa: BLE001
            print(f"[CINECALIDAD] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"cinecalidad_exc:{type(exc).__name__}")
