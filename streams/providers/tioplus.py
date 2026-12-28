"""
Provider ES: TioPlus — castellano / sub.

Estrategia:
  1) Búsqueda por título TMDB en tioplus (?s=)
  2) Extracción de embed tapecontent (streamtape) y hosters
  3) Resolución a stream directo / HLS / MP4
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin

from streams import guarded_requests as requests

from streams.audio import wanted
from streams.base import BaseProvider, empty_result, ok_result
from streams.providers.hosters import resolve_hoster_url
from streams.title_match import (
    TitleVariants,
    ficha_matches,
    pick_search_result,
    search_queries,
    titles_for,
)

_MIRRORS = [
    "https://tioplus.cc",
]
_TIMEOUT = 12
# Tiempo máximo probando variantes de título en el buscador (todos los mirrors).
_SEARCH_BUDGET = 10.0

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.5",
    }
    if ref:
        h["Referer"] = ref
    return h


def _extract_tapecontent(html: str, base_url: str) -> List[str]:
    """Extrae enlaces de tapecontent / streamtape y hosters asociados."""
    embeds: List[str] = []
    # 1. tapecontent / streamtape embeds
    for m in re.finditer(r'(https?://(?:tapecontent\.net|streamtape\.com)/[e|v]/[A-Za-z0-9]+)', html, re.I):
        embeds.append(m.group(1))

    # 2. Otros hosters o iframes
    for m in re.finditer(r'<iframe[^>]+src=["\']([^"\']+)["\']', html, re.I):
        src = m.group(1)
        if any(x in src.lower() for x in ("tapecontent", "streamtape", "streamwish", "vidhide", "filemoon", "voe")):
            if src.startswith("//"):
                src = "https:" + src
            elif src.startswith("/"):
                src = urljoin(base_url, src)
            embeds.append(src)

    return list(dict.fromkeys(embeds))


def _resolve_tapecontent_direct(url: str, referer: str = "") -> Optional[str]:
    """Resuelve token directo de tapecontent/streamtape si está disponible en HTML."""
    try:
        s = requests.Session()
        s.headers.update(_headers(referer))
        r = s.get(url, timeout=_TIMEOUT)
        if r.status_code == 200:
            m = re.search(r'id=["\']robotlink["\'][^>]*>([^<]+)<', r.text)
            if m:
                token = m.group(1).strip()
                if token.startswith("//"):
                    return "https:" + token
                if token.startswith("http"):
                    return token
    except Exception:
        pass
    return None


def _dooplay_embeds(base: str, html: str, page_url: str) -> List[str]:
    """Opciones DooPlay (data-post/nume/type) → embed por admin-ajax."""
    options = []
    for tag in re.findall(r"<li[^>]*dooplay_player_option[^>]*>", html or "", re.I):
        if "trailer" in tag.lower():
            continue
        post = re.search(r"data-post=['\"](\d+)['\"]", tag, re.I)
        nume = re.search(r"data-nume=['\"]([^'\"]+)['\"]", tag, re.I)
        kind = re.search(r"data-type=['\"]([^'\"]+)['\"]", tag, re.I)
        if post and nume and kind:
            options.append((post.group(1), nume.group(1), kind.group(1)))
    embeds: List[str] = []
    for post, nume, kind in options[:6]:
        try:
            r = requests.post(
                f"{base}/wp-admin/admin-ajax.php",
                data={"action": "doo_player_ajax", "post": post, "nume": nume, "type": kind},
                headers=_headers(page_url),
                timeout=_TIMEOUT,
            )
            data = r.json() if r.status_code == 200 else {}
        except Exception:  # noqa: BLE001
            continue
        embed = str((data or {}).get("embed_url") or "").strip()
        if embed.startswith("http") and embed not in embeds:
            embeds.append(embed)
    return embeds


def _resolve(content_id: str, is_tv: bool = False, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    # Todas las formas de llamar al título (latino, castellano, original, alternativos).
    titles = titles_for(str(content_id), is_tv) or TitleVariants([content_id])
    queries = search_queries(titles)
    sess = requests.Session()
    sess.headers.update(_headers())
    deadline = time.monotonic() + _SEARCH_BUDGET

    for base in _MIRRORS:
        post_url = None
        for q in queries:
            if post_url or time.monotonic() > deadline:
                break
            try:
                r = sess.get(f"{base}/?s={quote(q)}", timeout=_TIMEOUT)
                if r.status_code == 200:
                    # El primer enlace del buscador puede ser otra película.
                    links = []
                    for m in re.finditer(r'href=["\']([^"\']*(?:pelicula|series?|episodio)/[^"\']+)["\']', r.text, re.I):
                        href = m.group(1)
                        if "wp-" in href:
                            continue
                        full = urljoin(base, href)
                        if full not in links:
                            links.append(full)
                        if len(links) >= 40:
                            break
                    if links:
                        # Se valida contra TODAS las variantes, no solo la buscada.
                        post_url = pick_search_result(titles, links)
            except Exception:
                continue

        if not post_url:
            continue

        try:
            r = sess.get(post_url, headers=_headers(base + "/"), timeout=_TIMEOUT)
            if r.status_code != 200:
                continue
            if not ficha_matches(
                str(content_id), is_tv, r.text, provider="tioplus", page_url=post_url
            ):
                continue

            embeds = _dooplay_embeds(base, r.text, post_url) + _extract_tapecontent(r.text, post_url)
            for emb in embeds:
                # Solo embed69 separa los idiomas; lo demás del sitio es latino.
                if "embed69.org" not in emb and wanted() != "es-MX":
                    continue
                # El único server de tioplus.cc suele ser embed69: se resuelve ahí.
                if "embed69.org" in emb:
                    from streams.providers.embed69 import resolve_embed_url

                    direct = resolve_embed_url(emb)
                    if direct:
                        direct["provider"] = direct["source"] = "tioplus"
                        direct["ref_url"] = post_url
                        return direct
                # 1. Probar extracción tapecontent directo
                if "tapecontent" in emb or "streamtape" in emb:
                    direct = _resolve_tapecontent_direct(emb, referer=post_url)
                    if direct:
                        return ok_result("tioplus", direct, stream_type="mp4", ref_url=post_url)

                # 2. Hosters generales
                streams = resolve_hoster_url(emb, referer=post_url)
                if streams:
                    return ok_result("tioplus", streams[0], candidates=streams, ref_url=post_url)
        except Exception:
            continue

    return empty_result("tioplus", error="no_stream")


class TioPlusProvider(BaseProvider):
    name = "tioplus"
    langs = ("es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
