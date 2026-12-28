"""
Provider ES-MX: PelisPlusHD — películas y series latinas.

Flujo verificado (live 2026-12):
  1) Título vía TMDB (es-MX) o title_hint
  2) Slugify → /serie/{slug} o /pelicula/{slug}
  3) Fallback búsqueda /search?s= si el slug directo falla
  4) TV: AJAX /serie/{slug}/episodio/{S}/{E} (payload data.html)
  5) Ficha → embeds (Embed69, StreamWish, VidHide, VOE, …)
  6) embed69.resolve_embed_url o hosters.resolve_hoster_url → m3u8

Dominio activo: pelisplushd.bz (los .la/.mx/.to están muertos o con Cloudflare)
"""
from __future__ import annotations

import re
import time
import unicodedata
from html import unescape
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin, urlparse

from streams.title_match import (
    ficha_matches,
    pick_search_result,
    search_queries,
    titles_for,
)

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get
from streams.providers.hosters import resolve_embeds

_BASES = (
    "https://pelisplushd.bz",
)
_TIMEOUT = 18
_HDR = {"Accept-Encoding": "gzip, deflate"}
# Tiempo máximo (s) probando variantes de título; se comprueba entre peticiones.
_SEARCH_BUDGET = 12.0

# Hosters que suelen devolver HLS limpio en este sitio
_HOSTER_RE = re.compile(
    r"""["'](https?://(?:
        (?:www\.)?(?:streamwish|flaswish|strwish|hlswish|swishsrv)\.[a-z.]+/
        |(?:www\.)?(?:vidhide|vidhidepro|vidhideplus|filelions|morencius)\.[a-z.]+/
        |(?:www\.)?(?:voe|voe-unblock|voeunblock)\.[a-z.]+/
        |(?:www\.)?(?:filemoon|kerapoxy|bysekoze)\.[a-z.]+/
        |(?:www\.)?(?:fastream)\.[a-z.]+/
        |(?:www\.)?(?:streamtape|streamta)\.[a-z.]+/
        |(?:www\.)?(?:uqload)\.[a-z.]+/
        |(?:www\.)?(?:dood|doodstream)\.[a-z.]+/
    )[^"'\s]+)["']""",
    re.I | re.X,
)


def _slugify(title: str) -> str:
    """Normaliza título a slug estilo PelisPlus (sin año)."""
    t = unicodedata.normalize("NFKD", title)
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = t.lower()
    t = re.sub(r"[^a-z0-9\s-]", "", t)
    t = re.sub(r"[\s_]+", "-", t.strip())
    t = re.sub(r"-+", "-", t).strip("-")
    # quitar año al final si queda
    t = re.sub(r"-\d{4}$", "", t)
    return t


def _fetch(url: str, ref: str = "") -> str:
    h = browser_headers(**_HDR)
    if ref:
        h["Referer"] = ref
    r = get(url, headers=h, timeout=_TIMEOUT)
    if getattr(r, "status_code", 0) >= 400:
        return ""
    return unescape(getattr(r, "text", None) or "")


def _page_looks_valid(html: str, kind: str) -> bool:
    if not html or len(html) < 800:
        return False
    low = html.lower()
    if "no encontrada" in low or ("404" in low and "not found" in low):
        return False
    if kind == "serie":
        return "temporada" in low or "capitulo" in low or "/serie/" in low
    return "videoplayer" in low or "tbvideonv" in low or "voe" in low or "streamwish" in low


def _find_content_url(titles: List[str], is_tv: bool) -> Optional[str]:
    """Ficha del catálogo para cualquiera de las variantes de título.

    `titles`: latino, castellano, original, alternativos (ver titles_for).
    """
    slugs: List[str] = []
    for t in list(titles)[:4]:
        s = _slugify(t)
        if s and s not in slugs:
            slugs.append(s)
    if not slugs:
        return None
    kind = "serie" if is_tv else "pelicula"
    queries = search_queries(titles)
    deadline = time.monotonic() + _SEARCH_BUDGET
    for base in _BASES:
        # 1) slug directo, con cada variante
        for slug in slugs:
            if time.monotonic() > deadline:
                break
            direct = f"{base}/{kind}/{slug}"
            html = _fetch(direct, ref=base + "/")
            if _page_looks_valid(html, kind):
                return direct
        # 2) búsqueda, con cada variante; el resultado se valida contra todas
        for q in queries:
            if time.monotonic() > deadline:
                break
            search = _fetch(f"{base}/search?s={quote(q.strip())}", ref=base + "/")
            if not search:
                continue
            # links /serie/ o /pelicula/
            pat = rf'href=["\']((?:https?://[^"\']+)?/{kind}/[^"\']+)["\']'
            links = re.findall(pat, search, re.I)
            norm = []
            for u in links:
                if u.startswith("/"):
                    u = urljoin(base + "/", u)
                norm.append(u.rstrip("/"))
            best = pick_search_result(titles, norm, min_score=1)
            if best:
                return best
    return None


def _episode_html(serie_url: str, season: int, episode: int) -> tuple[str, str]:
    """Devuelve (html de la ficha de serie, html del episodio vía AJAX)."""
    base = serie_url.rstrip("/")
    serie_html = _fetch(base, ref=base)
    if not serie_html:
        return "", ""
    endpoint = f"{base}/episodio"
    tag = re.search(r"<[^>]*id=[\"']episode-area[\"'][^>]*>", serie_html, re.I)
    m = re.search(r"data-endpoint=[\"']([^\"']+)[\"']", tag.group(0), re.I) if tag else None
    if m:
        endpoint = unescape(m.group(1)).rstrip("/")
    h = browser_headers(**_HDR, Referer=base)
    h.update({"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
    r = get(f"{endpoint}/{int(season)}/{int(episode)}", headers=h, timeout=_TIMEOUT)
    if getattr(r, "status_code", 0) >= 400:
        return serie_html, ""
    try:
        data = r.json()
    except Exception:  # noqa: BLE001
        return serie_html, ""
    if not isinstance(data, dict) or not data.get("success"):
        return serie_html, ""
    html = (data.get("data") or {}).get("html") if isinstance(data.get("data"), dict) else ""
    return serie_html, unescape(html or "")


def _extract_embeds(html: str) -> List[str]:
    found: List[str] = []
    for m in _HOSTER_RE.finditer(html):
        u = m.group(1).replace("&amp;", "&")
        if u not in found:
            found.append(u)
    for m in re.finditer(r"https?://(?:www\.)?embed69\.org/f/[A-Za-z0-9_-]+/?", html, re.I):
        u = m.group(0).replace("&amp;", "&")
        if u not in found:
            found.append(u)
    # iframe src genérico
    for m in re.finditer(r'<iframe[^>]+src=["\'](https?://[^"\']+)["\']', html, re.I):
        u = m.group(1)
        if any(
            x in u.lower()
            for x in (
                "voe",
                "streamwish",
                "flaswish",
                "vidhide",
                "filemoon",
                "fastream",
                "streamtape",
                "uqload",
                "dood",
                "embed69",
            )
        ):
            if u not in found:
                found.append(u)
    return found


def _resolve_html(html: str, page_url: str) -> Dict[str, Any]:
    embeds = _extract_embeds(html)
    if not embeds:
        return empty_result("pelisplus", error="no_embeds", ref_url=page_url)
    print(f"[PELISPLUS] embeds={len(embeds)} first={embeds[0][:70]}", flush=True)
    for emb in embeds:
        if "embed69.org" in emb:
            from streams.providers.embed69 import resolve_embed_url

            direct = resolve_embed_url(emb)
            if direct:
                direct["provider"] = direct["source"] = "pelisplus"
                direct["ref_url"] = page_url
                return direct
    base_ref = f"{urlparse(page_url).scheme}://{urlparse(page_url).netloc}/"
    candidates = resolve_embeds(embeds[:8], referer=base_ref)
    if not candidates:
        return empty_result("pelisplus", error="hoster_empty", ref_url=page_url)
    # Prefer real HLS (.m3u8) over .txt / alternate playlists
    candidates.sort(
        key=lambda u: (
            0 if ".m3u8" in u.lower() else 1,
            0 if "master.m3u8" in u.lower() else 1,
        )
    )
    # Pick first candidate that still responds (CDN mirrors rot fast)
    from streams.validate import validate_stream

    best = None
    valid: List[str] = []
    for s in candidates:
        ok, _ = validate_stream(s, ref=base_ref)
        if ok:
            valid.append(s)
            if best is None:
                best = s
    if not best:
        print(f"[PELISPLUS] validation_failed n={len(candidates)}", flush=True)
        return empty_result("pelisplus", error="validation_failed", ref_url=page_url)
    print(f"[PELISPLUS] OK streams={len(valid)}/{len(candidates)} best={best[:70]}", flush=True)
    return ok_result(
        "pelisplus",
        best,
        candidates=valid or candidates,
        # La ficha (no la raíz) permite comprobar título/año antes de reproducir.
        ref_url=page_url,
    )


def _resolve_from_page(
    page_url: str, ref: str = "", content_id: str = "", is_tv: bool = False
) -> Dict[str, Any]:
    html = _fetch(page_url, ref=ref or page_url)
    if not html:
        return empty_result("pelisplus", error="page_empty", ref_url=page_url)
    # La ficha manda: el slug puede existir y ser de otra película del catálogo.
    if content_id and not ficha_matches(
        content_id, is_tv, html, provider="pelisplus", page_url=page_url
    ):
        return empty_result("pelisplus", error="title_mismatch", ref_url=page_url)
    return _resolve_html(html, page_url)


def _resolve_tv(
    content_id: str, season: int, episode: int, title_hint: str = ""
) -> Dict[str, Any]:
    titles = titles_for(str(content_id), is_tv=True, hint=title_hint)
    if not titles:
        return empty_result(
            "pelisplus",
            error="pelisplus_needs_title",
            ref_url=_BASES[0] + "/",
        )
    print(
        f"[PELISPLUS] resolve tv tmdb={content_id} S{season}E{episode} "
        f"q={titles[0]!r} variantes={len(titles)}",
        flush=True,
    )
    serie = _find_content_url(titles, is_tv=True)
    if not serie:
        print("[PELISPLUS] serie search miss", flush=True)
        return empty_result("pelisplus", error="not_in_catalog", ref_url=_BASES[0] + "/")
    print(f"[PELISPLUS] serie={serie}", flush=True)
    serie_html, ep_html = _episode_html(serie, season, episode)
    if not serie_html or not ep_html:
        print("[PELISPLUS] episode empty", flush=True)
        return empty_result("pelisplus", error="page_empty", ref_url=serie)
    if not ficha_matches(str(content_id), True, serie_html, provider="pelisplus", page_url=serie):
        return empty_result("pelisplus", error="title_mismatch", ref_url=serie)
    return _resolve_html(ep_html, serie)


def _resolve_movie(content_id: str, title_hint: str = "") -> Dict[str, Any]:
    titles = titles_for(str(content_id), is_tv=False, hint=title_hint)
    if not titles:
        return empty_result(
            "pelisplus",
            error="pelisplus_needs_title",
            ref_url=_BASES[0] + "/",
        )
    print(
        f"[PELISPLUS] resolve movie tmdb={content_id} q={titles[0]!r} variantes={len(titles)}",
        flush=True,
    )
    page = _find_content_url(titles, is_tv=False)
    if not page:
        print("[PELISPLUS] movie search miss", flush=True)
        return empty_result("pelisplus", error="not_in_catalog", ref_url=_BASES[0] + "/")
    print(f"[PELISPLUS] movie={page}", flush=True)
    return _resolve_from_page(
        page, ref=_BASES[0] + "/", content_id=str(content_id), is_tv=False
    )


class PelisPlusProvider(BaseProvider):
    name = "pelisplus"
    # El sitio no dice el audio de cada enlace: solo se usa para latino.
    langs = ("es-MX",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        try:
            return _resolve_movie(str(content_id))
        except Exception as exc:  # noqa: BLE001
            print(f"[PELISPLUS] movie exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"pelisplus_exc:{type(exc).__name__}")

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        try:
            return _resolve_tv(str(content_id), int(season or 1), int(episode or 1))
        except Exception as exc:  # noqa: BLE001
            print(f"[PELISPLUS] tv exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"pelisplus_exc:{type(exc).__name__}")
