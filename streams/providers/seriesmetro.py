"""
Provider ES-MX: SeriesMetro — series latinas / multi-idioma.

Flujo verificado (live):
  1) Título vía TMDB (es-MX)
  2) GET /?s=query → enlace /serie/slug/
  3) Página serie → /capitulo/{slug}-temporada-N-capitulo-M/
  4) Episode HTML → ?trembed=i&trid=ID&trtype=2
  5) trembed → iframe hoster (p.ej. fastream.to)
  6) hosters.resolve_hoster_url → m3u8

Dominios: seriesmetro.net / www3.seriesmetro.net
"""
from __future__ import annotations

import re
import time
from html import unescape
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin, urlparse

from streams.title_match import pick_search_result, search_queries, titles_for

from streams.audio import only_wanted
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get
from streams.providers.hosters import resolve_hoster_url
from streams.concurrent_lookup import discovery

_BASES = (
    "https://www3.seriesmetro.net",
    "https://seriesmetro.net",
    "https://www.seriesmetro.net",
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


def _search_serie(titles: List[str]) -> Optional[str]:
    """Ficha de la serie para cualquiera de las variantes de título (ver titles_for)."""
    queries = search_queries(titles)
    deadline = time.monotonic() + _SEARCH_BUDGET
    for base in _BASES:
        for q in queries:
            if time.monotonic() > deadline:
                break
            html = _fetch(f"{base}/?s={quote(q.strip())}", ref=base + "/")
            if not html:
                continue
            # Prefer /serie/ links matching words from title
            links = re.findall(
                r'href=["\'](https?://[^"\']+/serie/[^"\']+/?)["\']',
                html,
                re.I,
            )
            links += re.findall(r'href=["\'](/serie/[^"\']+/?)["\']', html, re.I)
            norm: List[str] = []
            for u in links:
                if u.startswith("/"):
                    u = urljoin(base + "/", u)
                norm.append(u.rstrip("/") + "/")
            if not norm:
                continue
            # Se valida contra TODAS las variantes, no solo la buscada.
            best = pick_search_result(titles, norm, min_score=1)
            if best:
                print(f"[SERIESMETRO] search hit {best}", flush=True)
                return best
            print(f"[SERIESMETRO] search reject (no title match) q={q!r}", flush=True)
    return None


def _episode_url(serie_url: str, season: int, episode: int) -> Optional[str]:
    html = _fetch(serie_url, ref=serie_url)
    if not html:
        return None
    # Pattern: ...-temporada-1-capitulo-1/
    pat = re.compile(
        rf'href=["\']([^"\']*temporada-{season}-capitulo-{episode}/?)["\']',
        re.I,
    )
    m = pat.search(html)
    if m:
        u = m.group(1)
        if u.startswith("/"):
            u = urljoin(serie_url, u)
        return u
    # Fallback looser
    for m in re.finditer(r'href=["\']([^"\']+/capitulo/[^"\']+)["\']', html, re.I):
        u = m.group(1)
        if f"temporada-{season}" in u.lower() and f"capitulo-{episode}" in u.lower():
            if u.startswith("/"):
                u = urljoin(serie_url, u)
            return u
    return None


def _trembed_urls(episode_html: str, base: str) -> List[str]:
    found: List[str] = []
    for m in re.finditer(
        r'(?:src|data-src)=["\']([^"\']*\?trembed=\d+[^"\']*)["\']',
        episode_html,
        re.I,
    ):
        u = unescape(m.group(1).replace("&#038;", "&").replace("&amp;", "&"))
        if u.startswith("/"):
            u = urljoin(base, u)
        found.append(u)
    # Also construct from trid if present
    trids = re.findall(r"trid=(\d+)", episode_html)
    if trids and not found:
        trid = trids[0]
        for i in range(6):
            found.append(f"{base}/?trembed={i}&trid={trid}&trtype=2")
    return list(dict.fromkeys(found))


def _wanted_trembeds(episode_html: str, trembeds: List[str]) -> List[str]:
    """Las opciones del audio pedido; la pestaña N rotula el reproductor `trembed=N`."""
    labels = {
        number: re.sub(r"<[^>]+>|Opci[oó]n|\d", " ", body)
        for number, body in re.findall(r'href="#options-(\d+)"[^>]*>(.*?)</a>', episode_html or "", re.S)
    }

    def label(url):
        number = re.search(r"trembed=(\d+)", url)
        return labels.get(number.group(1), "") if number else ""

    return only_wanted(trembeds, label)


def _embed_from_trembed(trembed_url: str, ref: str) -> Optional[str]:
    html = _fetch(trembed_url, ref=ref)
    if not html:
        return None
    for m in re.finditer(r'<iframe[^>]+src=["\']([^"\']+)["\']', html, re.I):
        u = unescape(m.group(1))
        if u.startswith("//"):
            u = "https:" + u
        if u.startswith("http") and "youtube" not in u.lower():
            return u
    for m in re.finditer(r'src=["\'](https?://[^"\']+)["\']', html, re.I):
        u = m.group(1)
        if "youtube" not in u.lower() and "cloudflare" not in u.lower():
            return u
    return None


def _resolve_tv(content_id: str, season: int, episode: int, title_hint: str = "") -> Dict[str, Any]:
    titles = titles_for(str(content_id), is_tv=True, hint=title_hint)
    if not titles:
        return empty_result(
            "seriesmetro",
            error="seriesmetro_needs_title",
            ref_url=_BASES[0] + "/",
        )
    print(
        f"[SERIESMETRO] resolve tv tmdb={content_id} S{season}E{episode} "
        f"q={titles[0]!r} variantes={len(titles)}",
        flush=True,
    )
    serie = _search_serie(titles)
    if not serie:
        print("[SERIESMETRO] search miss", flush=True)
        return empty_result("seriesmetro", error="not_in_catalog", ref_url=_BASES[0] + "/")
    print(f"[SERIESMETRO] serie={serie}", flush=True)
    ep_url = _episode_url(serie, season, episode)
    if not ep_url:
        return empty_result("seriesmetro", error="episode_not_found", ref_url=serie)
    print(f"[SERIESMETRO] episode={ep_url}", flush=True)
    ep_html = _fetch(ep_url, ref=serie)
    base = f"{urlparse(ep_url).scheme}://{urlparse(ep_url).netloc}"
    trembeds = _trembed_urls(ep_html, base)
    if not trembeds:
        return empty_result("seriesmetro", error="no_trembed", ref_url=ep_url)
    trembeds = _wanted_trembeds(ep_html, trembeds)
    if not trembeds:
        return empty_result("seriesmetro", error="seriesmetro_no_lang", ref_url=ep_url)
    ref = base + "/"

    def try_embed(tb):
        emb = _embed_from_trembed(tb, ref=ep_url)
        if not emb:
            return []
        print(f"[SERIESMETRO] embed={emb[:80]}", flush=True)
        return resolve_hoster_url(emb, referer=ref)

    candidates = discovery.first(try_embed, trembeds[:8])
    if not candidates:
        return empty_result("seriesmetro", error="hoster_empty", ref_url=ep_url)
    print(f"[SERIESMETRO] OK streams={len(candidates)}", flush=True)
    return ok_result(
        "seriesmetro",
        candidates[0],
        candidates=candidates,
        ref_url=ref,
    )


class SeriesMetroProvider(BaseProvider):
    name = "seriesmetro"
    langs = ("es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        # SeriesMetro es principalmente series; movies suelen no estar.
        return empty_result(
            self.name,
            error="seriesmetro_tv_only",
            ref_url=_BASES[0] + "/",
        )

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        try:
            return _resolve_tv(str(content_id), int(season or 1), int(episode or 1))
        except Exception as exc:  # noqa: BLE001
            print(f"[SERIESMETRO] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"seriesmetro_exc:{type(exc).__name__}")
