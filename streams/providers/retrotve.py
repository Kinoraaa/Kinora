"""Provider ES-MX: RetroTVE (series y películas retro/clásicas).

Flujo DooPlay/WordPress:
  1) TMDB → títulos alternativos y año.
  2) GET /?s=<título> → ficha /serie/{slug}/ o /pelicula/{slug}/.
     La ficha publica el año: si no es el de TMDB (±1) es otra versión.
  3) Serie: la ficha enlaza cada episodio como /seriestv/{slug}-{t}x{e}/ o
     /seriestv/{slug}-temporada{t}-episodio{e}/.
  4) La ficha del episodio/película trae `?trembed=N&trid=ID&trtype=...`;
     se piden todos los N (0..5) porque algunos iframes vienen escapados.
  5) Cada `trembed` entrega un iframe hoster (SendVid, YourUpload, MEGA,
     Filemoon, VK...). Se resuelve con `hosters` y se valida con el Referer
     del embed; los hosters sin resolver se saltan.

Para Daria (TMDB 2131) el episodio 1x1 está en /seriestv/daria-1x1/ y sus
copias SendVid/YourUpload se resuelven a MP4 directo.
"""
from __future__ import annotations

import os
import re
import time
from html import unescape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery
from streams.providers.hosters import resolve_hoster_url
from streams.title_match import pick_search_result, search_queries, titles_for
from streams.validate import validate_stream

_BASE = "https://retrotve.com"
_TIMEOUT = 15
_SEARCH_BUDGET = 12.0
_EMBED_BUDGET = 16.0
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_SKIP_HOSTS = ("youtube.", "youtu.be", "mega.nz", "vkvideo.ru", "vk.com")
# SendVid responde un MP4 genérico de ~36 KB y 5 s ("This video is temporarily
# unavailable") cuando la copia ya no existe; no es el episodio.
_SENDVID_PLACEHOLDER_MAX = 64 * 1024


def _enabled() -> bool:
    return (os.environ.get("KINORA_RETROTVE_VOD_ENABLED") or "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _headers(ref: str = "") -> Dict[str, str]:
    headers = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.5",
    }
    if ref:
        headers["Referer"] = ref
    return headers


def _fetch(url: str, ref: str = "") -> str:
    cancel.check()
    try:
        from streams.http_client import get

        response = get(url, headers=_headers(ref), timeout=_TIMEOUT)
    except Exception:
        cancel.check()
        return ""
    if getattr(response, "status_code", 0) >= 400:
        return ""
    return unescape(getattr(response, "text", "") or "")


def _page_year(html: str) -> Optional[int]:
    match = re.search(r'class=["\'][^"\']*\bDate\b[^"\']*["\'][^>]*>\s*((?:19|20)\d{2})\b', html or "")
    return int(match.group(1)) if match else None


def _search_page(titles: Any, *, is_tv: bool) -> Optional[Tuple[str, str]]:
    """Busca por variantes de título y devuelve (ficha, html) de la que coincide."""
    year = getattr(titles, "year", None)
    seen: Dict[str, str] = {}
    kind = "serie" if is_tv else "pelicula"
    deadline = time.monotonic() + _SEARCH_BUDGET
    queries = search_queries(titles)[:4]
    for query in queries:
        if time.monotonic() > deadline:
            break
        html = _fetch(f"{_BASE}/?s={quote(query)}", ref=_BASE + "/")
        if not html:
            continue
        links: List[str] = []
        for match in re.finditer(r'href=["\']([^"\']+)["\']', html, re.I):
            href = unescape(match.group(1).replace("&#038;", "&")).strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            url = urljoin(_BASE + "/", href).split("#", 1)[0]
            parsed = urlparse(url)
            if parsed.netloc not in ("retrotve.com", "www.retrotve.com"):
                continue
            if f"/{kind}/" not in parsed.path.lower():
                continue
            if url not in links:
                links.append(url)
        if not links:
            continue
        # El slug casi nunca lleva el año: «/pelicula/dracula/» es la de 1974.
        while time.monotonic() <= deadline:
            best = pick_search_result(titles, links, min_score=1)
            if not best:
                break
            if best not in seen:
                seen[best] = _fetch(best, ref=_BASE + "/")
            found = _page_year(seen[best])
            if not (year and found and abs(found - int(year)) > 1):
                return best, seen[best]
            links.remove(best)
    return None


def _episode_url(series_url: str, html: str, season: int, episode: int) -> Optional[str]:
    tokens = (
        f"{int(season)}x{int(episode)}",
        f"{int(season)}x{int(episode):02d}",
        f"temporada{int(season)}-episodio{int(episode)}",
    )
    for match in re.finditer(r'href=["\']([^"\']+)["\']', html or "", re.I):
        href = unescape(match.group(1).replace("&#038;", "&")).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        url = urljoin(series_url, href).split("#", 1)[0]
        parsed = urlparse(url)
        if parsed.netloc not in ("retrotve.com", "www.retrotve.com"):
            continue
        path = parsed.path.rstrip("/")
        if any(path.endswith("-" + token) or path.endswith("/" + token) for token in tokens):
            return url.rstrip("/") + "/"
    # Respaldo: el tema usa /seriestv/{slug}-{s}x{e}/.
    slug = urlparse(series_url).path.strip("/").split("/")[-1]
    if slug:
        for path in (
            f"/seriestv/{slug}-{int(season)}x{int(episode)}/",
            f"/episodio/{slug}-{int(season)}x{int(episode)}/",
        ):
            candidate = _BASE + path
            page = _fetch(candidate, ref=series_url)
            if page and ("trid=" in page or "trembed=" in page):
                return candidate
    return None


def _trembed_urls(html: str, base: str) -> List[str]:
    """URLs `?trembed=N&trid=...` del episodio, incluidas las escapadas."""
    text = unescape(unescape(html or ""))
    found: List[str] = []
    for match in re.finditer(r'(?:src|data-src)=["\']([^"\']*trembed=\d+[^"\']*)["\']', text, re.I):
        url = unescape(match.group(1).replace("&#038;", "&")).strip()
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            url = urljoin(base + "/", url)
        if url.startswith("http") and url not in found:
            found.append(url)
    trid_match = re.search(r"trid=(\d+)", text)
    if trid_match:
        trid = trid_match.group(1)
        trtype_match = re.search(r"trtype=(\d+)", text)
        trtype = trtype_match.group(1) if trtype_match else "2"
        indices = sorted({int(value) for value in re.findall(r"trembed=(\d+)", text)})
        if not indices:
            indices = [0]
        for index in indices[:6]:
            url = f"{base}/?trembed={index}&trid={trid}&trtype={trtype}"
            if url not in found:
                found.append(url)
    return found


def _embed_from_trembed(trembed_url: str, ref: str) -> Optional[str]:
    html = _fetch(trembed_url, ref=ref)
    if not html:
        return None
    for match in re.finditer(r'<iframe[^>]+src=["\']([^"\']+)["\']', html, re.I):
        url = unescape(match.group(1).replace("&#038;", "&")).strip()
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            url = urljoin(trembed_url, url)
        if not url.startswith("http"):
            continue
        if any(skip in url.lower() for skip in _SKIP_HOSTS):
            continue
        return url
    for match in re.finditer(r'src=["\'](https?://[^"\']+)["\']', html, re.I):
        url = unescape(match.group(1)).strip()
        if any(skip in url.lower() for skip in _SKIP_HOSTS):
            continue
        if "cloudflare" not in url.lower():
            return url
    return None


def _sendvid_placeholder(url: str, embed: str) -> bool:
    """Detecta el MP4 de relleno de SendVid sin descargar el video entero."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if host != "sendvid.com" and not host.endswith(".sendvid.com"):
        return False
    try:
        from curl_cffi import requests as creq

        headers = _headers(embed)
        headers.update({"Accept": "*/*", "Range": "bytes=0-1023"})
        response = creq.get(
            url, headers=headers, timeout=8, stream=True, impersonate="chrome131"
        )
    except Exception:
        return False
    try:
        total = 0
        match = re.search(r"/(\d+)\s*$", response.headers.get("Content-Range", ""))
        if match:
            total = int(match.group(1))
        elif getattr(response, "status_code", 0) == 200:
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
        return 0 < total <= _SENDVID_PLACEHOLDER_MAX
    finally:
        try:
            response.close()
        except Exception:
            pass


def _resolve_embed(embed: str, page_url: str) -> Optional[Dict[str, Any]]:
    """Resuelve y valida las copias de un embed con su propio Referer."""
    low = (embed or "").lower()
    if not low.startswith("http") or any(skip in low for skip in _SKIP_HOSTS):
        return None
    try:
        streams = resolve_hoster_url(embed, referer=embed)
    except Exception:
        return None
    if not streams:
        return None
    candidates: List[str] = []
    types: Dict[str, str] = {}
    for url in streams[:3]:
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        head = url.lower().split("?", 1)[0]
        stream_type = "mp4" if head.endswith(".mp4") else "hls"
        if stream_type == "mp4" and _sendvid_placeholder(url, embed):
            print("[RETROTVE] descarta placeholder sendvid", flush=True)
            continue
        ok, error = validate_stream(url, stream_type=stream_type, ref=embed, timeout=8)
        if ok:
            candidates.append(url)
            types[url] = stream_type
        else:
            print(f"[RETROTVE] descarta {error} {url[:70]}", flush=True)
    if not candidates:
        return None
    return {
        "stream_url": candidates[0],
        "stream_type": types.get(candidates[0], "mp4"),
        "candidates": candidates,
        "ref_url": embed,
    }


def _resolve_embeds(html: str, page_url: str) -> Optional[Dict[str, Any]]:
    base = f"{urlparse(page_url).scheme}://{urlparse(page_url).netloc}"
    trembeds = _trembed_urls(html, base)
    if not trembeds:
        return None
    deadline = time.monotonic() + _EMBED_BUDGET

    def try_trembed(trembed_url: str):
        if time.monotonic() > deadline:
            return None
        embed = _embed_from_trembed(trembed_url, ref=page_url)
        if not embed:
            return None
        print(f"[RETROTVE] embed={embed[:90]}", flush=True)
        got = _resolve_embed(embed, page_url)
        return got or None

    result = discovery.first(try_trembed, trembeds[:6])
    return result or None


def _resolve(content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    if not _enabled():
        return empty_result("retrotve", error="retrotve_disabled", ref_url=_BASE + "/")
    cid = str(content_id or "").strip()
    titles = titles_for(cid, is_tv=is_tv)
    if not titles:
        return empty_result("retrotve", error="retrotve_needs_title", ref_url=_BASE + "/")
    print(
        f"[RETROTVE] resolve tmdb={cid} tv={is_tv} S{season}E{episode} q={titles[0]!r}",
        flush=True,
    )
    match = _search_page(titles, is_tv=is_tv)
    if not match:
        print("[RETROTVE] search miss", flush=True)
        return empty_result("retrotve", error="not_in_catalog", ref_url=_BASE + "/")
    ficha, ficha_html = match
    print(f"[RETROTVE] ficha={ficha}", flush=True)
    if is_tv:
        ep_url = _episode_url(ficha, ficha_html, int(season or 1), int(episode or 1))
        if not ep_url:
            print("[RETROTVE] episode miss", flush=True)
            return empty_result("retrotve", error="episode_not_found", ref_url=ficha)
        print(f"[RETROTVE] episode={ep_url}", flush=True)
        page_url = ep_url
        html = _fetch(ep_url, ref=ficha)
    else:
        page_url = ficha
        html = ficha_html
    if not html:
        return empty_result("retrotve", error="retrotve_empty_page", ref_url=page_url)
    got = _resolve_embeds(html, page_url)
    if not got:
        return empty_result("retrotve", error="hoster_empty", ref_url=page_url)
    print(f"[RETROTVE] OK {got['stream_type']} ref={got['ref_url'][:80]}", flush=True)
    return ok_result(
        "retrotve",
        got["stream_url"],
        stream_type=got.get("stream_type"),
        candidates=got.get("candidates") or [got["stream_url"]],
        ref_url=got.get("ref_url") or page_url,
    )


class RetroTVEProvider(BaseProvider):
    name = "retrotve"
    langs = ("es", "es-MX")
    lookup_timeout = 20

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        try:
            return _resolve(str(content_id), is_tv=False)
        except Exception as exc:  # noqa: BLE001
            print(f"[RETROTVE] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"retrotve_exc:{type(exc).__name__}")

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        try:
            return _resolve(
                str(content_id), is_tv=True, season=int(season or 1), episode=int(episode or 1)
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[RETROTVE] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"retrotve_exc:{type(exc).__name__}")
