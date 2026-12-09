"""
Provider ES: Cuevana 4 / cuevana3ai.lat — MP4 progresivo directo.

El player SSR mete el stream en <video src="…/vod-movie/v1/{slug}.mp4?d=…&q=1080&title=…">.
Sin token, sin IP-binding, accept-ranges: bytes (seek 206 OK).

Flujo:
  1) Títulos TMDB (es / original / en)
  2) Probar /peliculas/{slug} hasta que el HTML traiga vod-movie
  3) Extraer <video src> (y candidatos q=1080/720/480)
  4) HEAD opcional: content-type video/mp4

Solo películas por ahora: series requieren login en el player.
Idioma: ficha ES del sitio (castellano / latino según catálogo).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional
from urllib.parse import quote, unquote, urljoin

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get as http_get
from streams.title_match import titles_for

# El dominio rota: cuevana3ai.lat y cuevana-4.com hacen 301 a cuevana3o.lat,
# que es el que tiene el catálogo y los MP4 de vod-movie. Se pide el actual
# primero para no pagar el salto en cada búsqueda.
_BASES = (
    "https://cuevana3o.lat",
    "https://cuevana3ai.lat",
    "https://cuevana-4.com",  # 301 → cuevana3o.lat
)
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 14
_QUALITIES = ("1080", "720", "480")


def _slugify(title: str) -> str:
    s = unicodedata.normalize("NFKD", title or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[''`]", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def _headers(ref: str = "") -> Dict[str, str]:
    extra: Dict[str, str] = {}
    if ref:
        extra["Referer"] = ref
    return browser_headers(**extra)


def _extract_vod_urls(html: str, base: str) -> List[str]:
    found: List[str] = []
    # <video src="...vod-movie...">
    for m in re.finditer(
        r'<video[^>]+src=["\']([^"\']*vod-movie/v1/[^"\']+)["\']',
        html,
        re.I,
    ):
        u = m.group(1).replace("&amp;", "&")
        if u.startswith("/"):
            u = urljoin(base + "/", u.lstrip("/"))
        if u not in found:
            found.append(u)
    # any absolute/relative vod-movie in page
    for m in re.finditer(r'(?:https://[^"\'\s]+)?/vod-movie/v1/[^\s"\'<>]+', html):
        u = m.group(0).replace("&amp;", "&")
        if u.startswith("/"):
            u = urljoin(base + "/", u.lstrip("/"))
        elif not u.startswith("http"):
            u = urljoin(base + "/", u)
        if u not in found:
            found.append(u)
    return found


def _expand_qualities(url: str) -> List[str]:
    """Prefer 1080 → 720 → 480 variants of the same vod URL."""
    out: List[str] = []
    m = re.search(r"([?&])q=(\d+)", url)
    if not m:
        return [url]
    for q in _QUALITIES:
        u = re.sub(r"([?&])q=\d+", rf"\1q={q}", url, count=1)
        if u not in out:
            out.append(u)
    if url not in out:
        out.insert(0, url)
    return out


def _probe_ok(url: str, ref: str) -> bool:
    try:
        r = http_get(
            url,
            headers={**_headers(ref), "Range": "bytes=0-1"},
            timeout=10,
        )
        if r.status_code not in (200, 206):
            return False
        ct = (r.headers.get("content-type") or "").lower()
        return "video" in ct or "octet-stream" in ct or "mp4" in ct
    except Exception:
        return False


def _page_has_film(html: str) -> bool:
    if "vod-movie/v1/" in html:
        return True
    if re.search(r'<video[^>]+src=["\'][^"\']+', html, re.I):
        return True
    return False


def _resolve_movie(content_id: str) -> Dict[str, Any]:
    tmdb = BaseProvider.tmdb_id(content_id)
    if not tmdb:
        return empty_result("cuevana4", error="cuevana4_needs_tmdb")
    # Latino, castellano, original, en y alternativos de TMDB (antes solo 3 idiomas).
    titles = titles_for(tmdb, is_tv=False)
    if not titles:
        return empty_result("cuevana4", error="cuevana4_needs_title")

    print(
        f"[CUEVANA4] resolve movie tmdb={tmdb} q={titles[0]!r} variantes={len(titles)}",
        flush=True,
    )

    # Primero el slug exacto de cada variante; las versiones sin artículo van
    # después para que no desplacen a variantes distintas dentro del tope.
    slugs: List[str] = []
    stripped: List[str] = []
    for t in titles:
        s = _slugify(t)
        if s and s not in slugs:
            slugs.append(s)
        for art in ("el-", "la-", "los-", "las-", "the-", "un-", "una-"):
            if s.startswith(art):
                alt = s[len(art) :]
                if alt and alt not in slugs and alt not in stripped:
                    stripped.append(alt)
    slugs += stripped

    page_url = ""
    vods: List[str] = []
    for base in _BASES:
        for slug in slugs[:10]:
            url = f"{base}/peliculas/{slug}"
            try:
                r = http_get(url, headers=_headers(base + "/"), timeout=_TIMEOUT)
            except Exception as exc:  # noqa: BLE001
                print(f"[CUEVANA4] page fail {url}: {exc}", flush=True)
                continue
            body = getattr(r, "text", "") or ""
            if r.status_code != 200 or len(body) < 5000:
                continue
            if not _page_has_film(body):
                continue
            found = _extract_vod_urls(body, base)
            if not found:
                continue
            page_url = str(getattr(r, "url", url) or url)
            vods = found
            print(f"[CUEVANA4] hit slug={slug} n={len(vods)}", flush=True)
            break
        if vods:
            break

    if not vods:
        return empty_result("cuevana4", error="cuevana4_not_found")

    # Expand qualities, prefer higher first
    candidates: List[str] = []
    for v in vods:
        for u in _expand_qualities(v):
            if u not in candidates:
                candidates.append(u)

    # Probe first few until one is video/*
    primary = None
    ref = page_url or _BASES[0] + "/"
    for u in candidates[:6]:
        if _probe_ok(u, ref):
            primary = u
            break
    if not primary:
        # Still return first extracted URL — page had it in <video src>
        primary = candidates[0]

    print(f"[CUEVANA4] OK {primary[:100]}", flush=True)
    return ok_result(
        "cuevana4",
        primary,
        stream_type="mp4",
        candidates=candidates,
        ref_url=page_url or _BASES[0] + "/",
    )


class Cuevana4Provider(BaseProvider):
    name = "cuevana4"
    langs = ("es", "es-MX", "es-ES")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve_movie(content_id)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        # Episodes require logged-in player on this mirror; avoid synthetic MP4s.
        return empty_result("cuevana4", error="cuevana4_movie_only")
