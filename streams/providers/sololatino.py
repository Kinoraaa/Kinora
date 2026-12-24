"""
Provider ES: SoloLatino (sololatino.net) y mirrors DooPlay antiguos.

El sitio migró de DooPlay a una SPA Laravel con API JSON (2026):
  1) GET  /api/search/suggest?q=...  → [{type,title,year,poster,url}]
  2) GET  ficha                      → botones con data-player-token
     · película: /pelicula/{slug}
     · serie:    /serie/{slug}/temporada-{s}/episodio-{e}
  3) GET  /sanctum/csrf-cookie       → cookie XSRF-TOKEN
     POST /api/player-url {"t": token}
     cabecera X-SL-Render = sha256("{t}:{minuto}:sololatino_render_shield_2026")[:16]
  4) El embed devuelto (embed69, pelisserieshoy, xupalace, streamwish...) se
     resuelve con el módulo hosters; si es embed69 se delega en su provider
     (Anubis + dataLink), que devuelve HLS directo.

Los mirrors viejos (seriesmetro/tioplus) siguen en DooPlay: se conserva el
flujo legado (?s= + admin-ajax doo_player_ajax) como respaldo.
"""
from __future__ import annotations

import hashlib
import re
import time
from functools import partial
from html import unescape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse

from streams import guarded_requests as requests

from streams import cancel as _cancel
from streams.concurrent_lookup import discovery
from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import (
    page_matches_titles,
    pick_search_result,
    search_queries,
    titles_for,
)
from streams.validate import validate_candidates

_CO_MOVIE_MIRROR = "https://sololatino.co"
_MIRRORS = [
    "https://sololatino.net",
    "https://www.sololatino.net",
    "https://www.seriesmetro.net",
    "https://seriesmetro.net",
]
_TIMEOUT = 6
_RENDER_SALT = "sololatino_render_shield_2026"
# Tokens que se prueban como máximo por ficha (servidores: latino, sub, etc.).
_MAX_TOKENS = 6


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/137.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-419,es;q=0.9,en;q=0.5",
    }
    if ref:
        h["Referer"] = ref
    return h


def _json_headers(ref: str = "") -> Dict[str, str]:
    h = _headers(ref)
    h.update({"Accept": "application/json"})
    return h


def _slugify(title: str) -> str:
    s = (title or "").lower().strip()
    s = re.sub(r"[áàäâ]", "a", s)
    s = re.sub(r"[éèëê]", "e", s)
    s = re.sub(r"[íìïî]", "i", s)
    s = re.sub(r"[óòöô]", "o", s)
    s = re.sub(r"[úùüû]", "u", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def _base_query(query: str) -> str:
    """Quita el sufijo "7x01" / "temporada 2 capitulo 3" para buscar la ficha."""
    return re.sub(
        r"\s+(?:temporada\s+\d+\s+)?(?:capitulo|capítulo)\s+\d+.*$|\s+\d+x\d+.*$",
        "",
        query or "",
        flags=re.I,
    ).strip()


# --- API nueva (Laravel + JSON) ---------------------------------------------


def _api_search(
    sess: requests.Session,
    base: str,
    titles: Any,
    is_tv: bool,
) -> Optional[str]:
    """Busca el título en /api/search/suggest y devuelve la url de la ficha."""
    want = {"series", "serie", "tv"} if is_tv else {"movie", "pelicula", "película"}
    for q in search_queries(titles)[:4]:
        _cancel.check()
        try:
            r = sess.get(
                f"{base}/api/search/suggest",
                params={"q": q},
                headers=_json_headers(base + "/"),
                timeout=_TIMEOUT,
            )
            if r.status_code == 403:
                return None  # el sitio nos bloquea: insistir con otro título solo pierde tiempo
            if r.status_code != 200:
                continue
            items = r.json() or []
        except requests.ConnectionError:
            return None
        except Exception:
            continue
        urls: List[str] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            typ = str(it.get("type") or "").lower()
            url = str(it.get("url") or "")
            if not url or (typ and typ not in want):
                continue
            if url not in urls:
                urls.append(url)
        if not urls:
            continue
        best = pick_search_result(titles, urls, min_score=1)
        if best:
            return best
    return None


def _episode_url(serie_url: str, season: int, episode: int) -> str:
    base = (serie_url or "").rstrip("/")
    return f"{base}/temporada-{int(season)}/episodio-{int(episode)}"


def _player_tokens(html: str) -> List[str]:
    toks = re.findall(r'data-player-token="([^"]+)"', html or "")
    return list(dict.fromkeys(toks))


def _sanctum(sess: requests.Session, base: str, page_url: str, html: str) -> Dict[str, str]:
    """Cabeceras CSRF de Laravel (cookie XSRF-TOKEN + meta csrf-token)."""
    headers: Dict[str, str] = {}
    try:
        sess.get(base + "/sanctum/csrf-cookie", headers=_headers(page_url), timeout=_TIMEOUT)
    except Exception:
        pass
    xsrf = sess.cookies.get("XSRF-TOKEN")
    if xsrf:
        headers["X-XSRF-TOKEN"] = requests.utils.unquote(xsrf)
    meta = re.search(r'<meta name="csrf-token" content="([^"]+)"', html or "")
    if meta:
        headers["X-CSRF-TOKEN"] = meta.group(1)
    return headers


def _render_shield(token: str, minute_offset: int = 0) -> str:
    minute = int(time.time() // 60) + minute_offset
    raw = f"{token}:{minute}:{_RENDER_SALT}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _player_url(
    sess: requests.Session,
    base: str,
    page_url: str,
    token: str,
    csrf: Dict[str, str],
) -> Optional[str]:
    """POST /api/player-url → embed del servidor (iframe o m3u8 directo)."""
    # El minuto del reto puede ir desfasado respecto al servidor: probar ±1.
    for offset in (0, -1, 1):
        _cancel.check()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Referer": page_url,
            "Origin": base,
            **_json_headers(page_url),
            **csrf,
            "X-SL-Render": _render_shield(token, offset),
        }
        headers.pop("Accept-Language", None)
        try:
            r = sess.post(
                f"{base}/api/player-url",
                json={"t": token},
                headers=headers,
                timeout=_TIMEOUT,
            )
        except Exception:
            continue
        if r.status_code != 200:
            continue
        try:
            j = r.json() or {}
        except Exception:
            continue
        url = j.get("url")
        if url:
            return str(url).replace("\\/", "/")
    return None


def _embed_to_stream(url: str, ref: str, is_tv: bool = False) -> Optional[Dict[str, Any]]:
    """Convierte el embed del servidor en stream reproducible."""
    from streams.providers.hosters_scrape_extra import PELISSER_HOST, https_url, resolve_pelisser_proxy

    parsed = https_url(url)
    if parsed and parsed.hostname == PELISSER_HOST:
        streams = resolve_pelisser_proxy(url, referer=ref)
        if streams:
            return {"stream_url": streams[0], "stream_type": "hls",
                    "candidates": streams, "ref_url": url if parsed.path.startswith("/f/") else ref}
        return None
    low = (url or "").lower()
    if ".m3u8" in low or low.endswith(".mp4"):
        return {
            "stream_url": url,
            "stream_type": "mp4" if ".mp4" in low else "hls",
            "candidates": [url],
            "ref_url": ref,
        }
    # embed69 cambió a Anubis + dataLink: su provider lo resuelve (HLS directo).
    if "embed69." in low:
        m = re.search(r"/f/(tt\d+)(?:-(\d+)x(\d+))?", url)
        if m:
            try:
                from streams.providers.embed69 import Embed69Provider

                prov = Embed69Provider()
                if m.group(2) and m.group(3):
                    res = prov.resolve_tv(m.group(1), int(m.group(2)), int(m.group(3)))
                else:
                    res = prov.resolve_movie(m.group(1))
                if res.get("stream_url") and not res.get("error"):
                    print(f"[SOLOLATINO] embed69 → {res.get('stream_url')[:70]}", flush=True)
                    return {
                        "stream_url": res["stream_url"],
                        "stream_type": res.get("stream_type") or "hls",
                        "candidates": res.get("candidates") or [res["stream_url"]],
                        "ref_url": res.get("ref_url") or ref,
                    }
            except Exception as exc:  # noqa: BLE001
                print(f"[SOLOLATINO] embed69 fail: {exc}", flush=True)
    try:
        from streams.providers.hosters import resolve_hoster_url

        streams = resolve_hoster_url(url, referer=ref)
        if streams:
            head = streams[0].lower().split("?")[0]
            return {
                "stream_url": streams[0],
                "stream_type": "mp4" if head.endswith(".mp4") else "hls",
                "candidates": streams,
                "ref_url": ref,
            }
    except Exception as exc:  # noqa: BLE001
        print(f"[SOLOLATINO] hoster resolve error: {exc}", flush=True)
    return None


def _try_api(
    sess: requests.Session,
    base: str,
    titles: Any,
    is_tv: bool,
    season: int,
    episode: int,
) -> Optional[Dict[str, Any]]:
    ficha = _api_search(sess, base, titles, is_tv)
    if not ficha:
        return None
    page_url = _episode_url(ficha, season, episode) if is_tv else ficha
    public_episode = is_tv and base == _CO_MOVIE_MIRROR
    if public_episode and urlparse(page_url).netloc != urlparse(base).netloc:
        return None
    try:
        page = sess.get(
            page_url, headers=_headers(base + "/"), timeout=_TIMEOUT,
            **({"allow_redirects": False} if public_episode else {}),
        )
    except Exception:
        return None
    if page.status_code != 200:
        return None
    if page_matches_titles(titles, page.text or "") is False:
        print(f"[SOLOLATINO] ficha de otro título: {page_url[:90]}", flush=True)
        return None

    def embeds():
        if public_episode:
            from streams.providers.hosters_scrape_extra import PELISSER_HOST, https_url

            for value in re.findall(r"""<iframe\b[^>]*\bsrc=["']([^"']+)["']""", page.text, re.I):
                url = urljoin(page_url, unescape(value))
                parsed = https_url(url)
                if parsed and parsed.hostname == PELISSER_HOST:
                    yield url
            return

        tokens = _player_tokens(page.text)
        if tokens:
            csrf = _sanctum(sess, base, page_url, page.text)
            for token in tokens[:_MAX_TOKENS]:
                yield _player_url(sess, base, page_url, token, csrf)

    for embed in embeds():
        if not embed:
            continue
        got = _embed_to_stream(embed, page_url, is_tv)
        if got:
            candidates = validate_candidates(
                got["candidates"], stream_type=got["stream_type"], ref=got["ref_url"], timeout=_TIMEOUT
            )
            if not candidates:
                continue
            got["stream_url"] = candidates[0]
            got["candidates"] = candidates
            print(f"[SOLOLATINO] OK api {urlparse(base).netloc} embed={embed[:60]}", flush=True)
            return ok_result(
                "sololatino",
                got["stream_url"],
                stream_type=got.get("stream_type"),
                candidates=got.get("candidates") or [got["stream_url"]],
                ref_url=got.get("ref_url") or page_url,
            )
    return None


# --- Flujo legado DooPlay (mirrors viejos) ----------------------------------


def _legacy_find_post_url(
    sess: requests.Session,
    base: str,
    query: str,
    titles: Optional[List[str]] = None,
    direct_slug: bool = True,
) -> Optional[str]:
    search = f"{base}/?s={quote(query)}"
    try:
        r = sess.get(search, headers=_headers(base + "/"), timeout=_TIMEOUT)
        if r.status_code != 200:
            return None
        links: List[str] = []
        for pat in [
            r'href=["\']([^"\']+/(?:pelicula|movies?|series?|episodio)[^"\']+)["\']',
            r'href=["\']([^"\']+/[^"\']+)["\'][^>]*>\s*' + re.escape(_base_query(query)[:20]),
        ]:
            for m in re.finditer(pat, r.text, re.I):
                href = m.group(1)
                if "wp-" in href or "feed" in href:
                    continue
                u = urljoin(base + "/", href)
                if u not in links:
                    links.append(u)

        # Antes se devolvía el primer enlace: "Amélie" abría Love Me Tender.
        # Ahora se puntúa cada resultado por título (y se ignoran temporadas).
        best = pick_search_result(titles or [_base_query(query), query], links, min_score=1)
        if best:
            return best

        if not direct_slug:
            return None
        slug = _slugify(_base_query(query))
        for path in (f"/pelicula/{slug}/", f"/movies/{slug}/", f"/serie/{slug}/"):
            u = base + path
            rr = sess.get(u, headers=_headers(base + "/"), timeout=10, allow_redirects=True)
            if rr.status_code == 200 and len(rr.text) > 5000 and "404" not in rr.text[:200].lower():
                return rr.url
    except Exception:
        return None
    return None


def _legacy_player_options(html: str) -> List[Tuple[str, str, str]]:
    opts = []
    for m in re.finditer(
        r'data-type=["\']([^"\']+)["\'][^>]*data-post=["\'](\d+)["\'][^>]*data-nume=["\']([^"\']+)["\']',
        html,
        re.I,
    ):
        opts.append((m.group(1), m.group(2), m.group(3)))
    if not opts:
        for m in re.finditer(
            r'data-post=["\'](\d+)["\'][^>]*data-type=["\']([^"\']+)["\'][^>]*data-nume=["\']([^"\']+)["\']',
            html,
            re.I,
        ):
            opts.append((m.group(2), m.group(1), m.group(3)))
    return opts


def _legacy_ajax_embed(
    sess: requests.Session, base: str, typ: str, post: str, nume: str
) -> Optional[str]:
    ajax = urljoin(base + "/", "/wp-admin/admin-ajax.php")
    try:
        r = sess.post(
            ajax,
            headers={
                **_headers(base + "/"),
                "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            },
            data={"action": "doo_player_ajax", "post": post, "nume": nume, "type": typ},
            timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return None
        try:
            j = r.json()
            emb = j.get("embed_url") or j.get("embed") or j.get("url")
            if emb:
                return emb.replace("\\/", "/")
        except Exception:
            pass
        m = re.search(r'(https?://[^"\'\s<>]+)', r.text)
        return m.group(1) if m else None
    except Exception:
        return None


def _try_legacy(
    sess: requests.Session,
    base: str,
    query: str,
    titles: Any,
    suffix: str,
) -> Optional[Dict[str, Any]]:
    post_url = None
    deadline = time.monotonic() + _TIMEOUT + 6
    queries = [f"{q}{suffix}" for q in search_queries(titles)] or [query]
    for qi, q in enumerate(queries):
        if time.monotonic() > deadline:
            break
        _cancel.check()
        post_url = _legacy_find_post_url(sess, base, q, titles, direct_slug=qi < 2)
        if post_url:
            break
    if not post_url:
        return None
    page = sess.get(post_url, headers=_headers(base + "/"), timeout=_TIMEOUT)
    if page.status_code != 200:
        return None
    if page_matches_titles(titles, page.text or "") is False:
        print(f"[SOLOLATINO] ficha de otro título: {post_url[:90]}", flush=True)
        return None
    for typ, post, nume in _legacy_player_options(page.text)[:8]:
        _cancel.check()
        emb = _legacy_ajax_embed(sess, base, typ, post, nume)
        if not emb:
            continue
        got = _embed_to_stream(urljoin(base + "/", emb), post_url)
        if got:
            print(f"[SOLOLATINO] OK ajax {urlparse(base).netloc} post={post}", flush=True)
            return ok_result(
                "sololatino",
                got["stream_url"],
                stream_type=got.get("stream_type"),
                candidates=got.get("candidates") or [got["stream_url"]],
                ref_url=got.get("ref_url") or post_url,
            )
    return None


def _try_mirror(
    base: str,
    query: str,
    titles: Any,
    is_tv: bool,
    season: int,
    episode: int,
    suffix: str,
) -> Optional[Dict[str, Any]]:
    sess = requests.Session()
    try:
        got = _try_api(sess, base, titles, is_tv, season, episode)
        if got:
            return got
        if base != _CO_MOVIE_MIRROR:
            return _try_legacy(sess, base, query, titles, suffix)
        return None
    except _cancel.ChainCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"[SOLOLATINO] {urlparse(base).netloc} fail: {exc}", flush=True)
        return None
    finally:
        try:
            sess.close()
        except Exception:
            pass


def _resolve_query(
    query: str,
    *,
    is_tv: bool = False,
    titles: Any = None,
    season: int = 1,
    episode: int = 1,
    suffix: str = "",
) -> Dict[str, Any]:
    """Carrera de mirrors: el primero que resuelve gana; el resto se cancela."""
    print(
        f"[SOLOLATINO] resolve q={query!r} tv={is_tv} variantes={len(titles or [])}",
        flush=True,
    )
    mirrors = [_CO_MOVIE_MIRROR, *_MIRRORS]
    lookup = partial(_try_mirror, query=query, titles=titles, is_tv=is_tv, season=season, episode=episode, suffix=suffix)
    result = discovery.first(lookup, mirrors, limit=4)
    return result or empty_result("sololatino", error="sololatino_no_media", ref_url=_MIRRORS[0] + "/")


def _seriesmetro_fallback(
    content_id: str, is_tv: bool, season: int = 1, episode: int = 1
) -> Optional[Dict[str, Any]]:
    """sololatino.net/.co están en Cloudflare 403; seriesmetro.net es mirror
    del mismo catálogo y su provider resuelve el tema nuevo www3."""
    try:
        from streams.providers.seriesmetro import SeriesMetroProvider

        sm = SeriesMetroProvider()
        if is_tv:
            res = sm.resolve_tv(str(content_id), int(season), int(episode))
        else:
            res = sm.resolve_movie(str(content_id))
        if res.get("stream_url"):
            return ok_result(
                "sololatino",
                res["stream_url"],
                stream_type=res.get("stream_type"),
                candidates=res.get("candidates") or [res["stream_url"]],
                ref_url=res.get("ref_url") or _MIRRORS[0] + "/",
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[SOLOLATINO] mirror seriesmetro fail: {type(exc).__name__}: {exc}", flush=True)
    return None


class SoloLatinoProvider(BaseProvider):
    name = "sololatino"
    langs = ("es",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        cid = (content_id or "").strip()
        mirror = _seriesmetro_fallback(cid, False)
        if mirror:
            return mirror
        titles = None
        title = None
        if cid.isdigit():
            titles = titles_for(cid, is_tv=False) or None
            title = titles[0] if titles else None
        if not title and not cid.startswith("tt") and not cid.isdigit():
            title = cid
        if not title:
            return empty_result(
                self.name, error="sololatino_needs_title", ref_url=_MIRRORS[0] + "/"
            )
        return _resolve_query(title, is_tv=False, titles=titles)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        cid = (content_id or "").strip()
        mirror = _seriesmetro_fallback(cid, True, season, episode)
        if mirror:
            return mirror
        titles = None
        title = None
        if cid.isdigit():
            titles = titles_for(cid, is_tv=True) or None
            title = titles[0] if titles else None
        if not title and not cid.startswith("tt") and not cid.isdigit():
            title = cid
        if not title:
            return empty_result(
                self.name, error="sololatino_needs_title", ref_url=_MIRRORS[0] + "/"
            )
        suffix = f" {season}x{episode:02d}"
        return _resolve_query(
            f"{title}{suffix}",
            is_tv=True,
            titles=titles,
            season=season,
            episode=episode,
            suffix=suffix,
        )
