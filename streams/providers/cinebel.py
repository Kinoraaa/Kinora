"""Provider ES-MX: CineBel (cinebel.cc), tema Dooplayx.

Las fichas /movies/ y /tvshows/ están protegidas por Cloudflare desde la VM,
pero el buscador (/?s=...), su RSS (feed=rss2) y admin-ajax responden 200.
Flujo verificado (live):
  1) RSS de búsqueda: /?s=<q>&feed=rss2 (movies/tvshows) → enlace + post id (guid p=)
  2) admin-ajax doo_player_ajax&post=<id>&nume=N&type=movie|tv → iframe 11231data
  3) El iframe expone configId, videoHash, ABP_PROOF y la clave X-CB-App-Key
  4) GET /get_video_config.php?id=...&abp=...&r=... → /video.php?token=... (HLS)
  5) Episodios: RSS con post_type=episodes (paginado) → slug <serie>-<S>x<E>.
"""
from __future__ import annotations

import base64
import html
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlparse

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get, post
from streams.title_match import pick_search_result, search_queries, titles_for
from streams.validate import validate_stream

_BASE = "https://cinebel.cc"
_TIMEOUT = 15
_BUDGET = 14.0


def _headers(**extra: str) -> Dict[str, str]:
    h = browser_headers()
    h.update(extra)
    return h


def _feed_items(query: str, post_type: str = "", page: int = 0) -> List[Tuple[str, str, str]]:
    """Ítems RSS del buscador: (título, enlace, post_id)."""
    params = f"s={quote(query)}"
    if post_type:
        params += f"&post_type={post_type}"
    if page:
        params += f"&paged={page}"
    try:
        r = get(f"{_BASE}/?{params}&feed=rss2", headers=_headers(), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEBEL] feed error: {type(exc).__name__}: {exc}", flush=True)
        return []
    if getattr(r, "status_code", 0) >= 400:
        return []
    text = getattr(r, "text", None) or ""
    out: List[Tuple[str, str, str]] = []
    for item in re.findall(r"<item>(.*?)</item>", text, re.S):
        title_m = re.search(r"<title>(.*?)</title>", item, re.S)
        link_m = re.search(r"<link>(.*?)</link>", item, re.S)
        guid_m = re.search(r"<guid[^>]*>(.*?)</guid>", item, re.S)
        title = html.unescape(title_m.group(1) if title_m else "").strip()
        link = html.unescape(link_m.group(1) if link_m else "").strip()
        guid = html.unescape(guid_m.group(1) if guid_m else "")
        pid_m = re.search(r"[?&]p=(\d+)", guid)
        out.append((title, link, pid_m.group(1) if pid_m else ""))
    return out


def _find_title(titles, kind: str, year=None) -> Optional[Tuple[str, str]]:
    """Busca en RSS de movies/tvshows y devuelve (enlace, post_id)."""
    for query in search_queries(titles, limit=3):
        items = _feed_items(query)
        slug_to_link = {
            urlparse(link).path.rstrip("/").rsplit("/", 1)[-1]: (link, pid)
            for _, link, pid in items
            if f"/{kind}/" in link and pid
        }
        if not slug_to_link:
            continue
        # Solo el slug: el prefijo /movies/ o /tvshows/ cuenta como token extra.
        best_slug = pick_search_result(
            titles, list(slug_to_link), min_score=1, year=year
        )
        if best_slug and best_slug in slug_to_link:
            link, pid = slug_to_link[best_slug]
            print(f"[CINEBEL] {kind} hit {link} id={pid}", flush=True)
            return link.rstrip("/") + "/", pid
    return None


def _episode_id(titles, series_slug: str, season: int, episode: int) -> Optional[str]:
    """Busca el episodio pedido en el RSS de episodios (paginado)."""
    expected = f"/episodes/{series_slug}-{int(season)}x{int(episode)}/"
    deadline = time.monotonic() + _BUDGET
    for query in search_queries(titles, limit=2):
        for page in range(1, 12):
            if time.monotonic() > deadline:
                return None
            items = _feed_items(query, post_type="episodes", page=page)
            if not items:
                break
            for _, link, pid in items:
                if pid and urlparse(link).path.rstrip("/") + "/" == expected:
                    print(f"[CINEBEL] episode hit {link} id={pid}", flush=True)
                    return pid
            if len(items) < 10:
                break
    return None


def _resolve_embed(pid: str, kind: str, referer: str) -> Dict[str, Any]:
    """admin-ajax → iframe 11231data → get_video_config → HLS."""
    embed_wrap = ""
    for nume in (1, 2, 3):
        try:
            r = post(
                f"{_BASE}/wp-admin/admin-ajax.php",
                data=f"action=doo_player_ajax&post={pid}&nume={nume}&type={kind}",
                headers=_headers(
                    **{
                        "Content-Type": "application/x-www-form-urlencoded",
                        "X-Requested-With": "XMLHttpRequest",
                        "Referer": referer,
                    }
                ),
                timeout=_TIMEOUT,
            )
            data = r.json() if getattr(r, "status_code", 0) < 400 else {}
        except Exception as exc:  # noqa: BLE001
            print(f"[CINEBEL] ajax {kind} nume={nume}: {type(exc).__name__}", flush=True)
            continue
        embed_wrap = str(data.get("embed_url") or "")
        if embed_wrap:
            break
    if not embed_wrap:
        return empty_result("cinebel", error="cinebel_no_embed", ref_url=referer)

    parsed = urlparse(embed_wrap)
    u_param = unquote(parsed.query.split("u=", 1)[1]) if "u=" in parsed.query else ""
    if not u_param:
        return empty_result("cinebel", error="cinebel_bad_embed", ref_url=embed_wrap)
    try:
        inner = base64.b64decode(u_param + "===").decode("utf-8", "ignore").strip()
    except Exception:  # noqa: BLE001
        return empty_result("cinebel", error="cinebel_bad_embed", ref_url=embed_wrap)
    if not inner.startswith("http"):
        return empty_result("cinebel", error="cinebel_bad_embed", ref_url=embed_wrap)

    try:
        page = get(inner, headers=_headers(Referer=_BASE + "/"), timeout=_TIMEOUT)
        embed_html = getattr(page, "text", None) or ""
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEBEL] embed error: {type(exc).__name__}", flush=True)
        return empty_result("cinebel", error="cinebel_embed_error", ref_url=inner)

    def _val(name: str) -> str:
        m = re.search(name + r'\s*=\s*"([0-9a-f]{16,})"', embed_html)
        return m.group(1) if m else ""

    config_id, abp = _val("configId"), _val("ABP_PROOF")
    key_m = re.search(r'var K\s*=\s*"([0-9a-f]+)"', embed_html) or re.search(
        r'X-CB-App-Key["\']?\s*[:=]\s*["\']([0-9a-f]+)', embed_html
    )
    app_key = key_m.group(1) if key_m else ""
    if not (config_id and abp and app_key):
        return empty_result("cinebel", error="cinebel_config_missing", ref_url=inner)

    cfg_url = (
        f"{_BASE}/get_video_config.php?id={config_id}&abp={abp}"
        f"&r={int(time.time() * 1000)}"
    )
    try:
        cfg = get(
            cfg_url,
            headers=_headers(
                **{
                    "X-CB-App-Key": app_key,
                    "Referer": inner,
                    "Origin": _BASE,
                }
            ),
            timeout=_TIMEOUT,
        )
        payload = cfg.json() if getattr(cfg, "status_code", 0) < 400 else {}
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEBEL] config error: {type(exc).__name__}", flush=True)
        return empty_result("cinebel", error="cinebel_config_error", ref_url=inner)

    candidates: List[str] = []
    stream_type = "hls"
    source_lists = list(payload.get("sources") or []) + list(payload.get("fallback") or [])
    for src in source_lists:
        if not isinstance(src, dict):
            continue
        f = str(src.get("file") or "")
        if not f:
            continue
        if f.startswith("/"):
            f = _BASE + f
        if f.startswith("http") and f not in candidates:
            candidates.append(f)
            if not candidates[:-1] and str(src.get("type") or "").lower() not in (
                "hls",
                "application/x-mpegurl",
                "",
            ):
                stream_type = "mp4"
    if not candidates:
        return empty_result("cinebel", error="cinebel_no_sources", ref_url=inner)

    headers = {"Referer": inner}
    best = candidates[0]
    for cand in candidates:
        try:
            ok, _ = validate_stream(cand, ref=inner, headers=headers)
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            best = cand
            break
    print(f"[CINEBEL] OK streams={len(candidates)} best={best[:70]}", flush=True)
    return ok_result(
        "cinebel",
        best,
        stream_type=stream_type,
        candidates=candidates,
        ref_url=inner,
        stream_headers=headers,
    )


def _resolve_movie(content_id: str, title_hint: str = "") -> Dict[str, Any]:
    title_obj = titles_for(str(content_id), is_tv=False, hint=title_hint)
    titles = list(title_obj)
    if not titles:
        return empty_result("cinebel", error="cinebel_needs_title", ref_url=_BASE + "/")
    found = _find_title(titles, "movies", year=getattr(title_obj, "year", None))
    if not found:
        return empty_result("cinebel", error="not_in_catalog", ref_url=_BASE + "/")
    page_url, pid = found
    return _resolve_embed(pid, "movie", page_url)


def _resolve_tv(
    content_id: str, season: int = 1, episode: int = 1, title_hint: str = ""
) -> Dict[str, Any]:
    title_obj = titles_for(str(content_id), is_tv=True, hint=title_hint)
    titles = list(title_obj)
    if not titles:
        return empty_result("cinebel", error="cinebel_needs_title", ref_url=_BASE + "/")
    series = _find_title(titles, "tvshows", year=getattr(title_obj, "year", None))
    if not series:
        return empty_result("cinebel", error="not_in_catalog", ref_url=_BASE + "/")
    series_url, _series_id = series
    slug = urlparse(series_url).path.rstrip("/").rsplit("/", 1)[-1]
    pid = _episode_id(titles, slug, season, episode)
    if not pid:
        return empty_result("cinebel", error="episode_not_found", ref_url=series_url)
    ep_url = f"{_BASE}/episodes/{slug}-{int(season)}x{int(episode)}/"
    return _resolve_embed(pid, "tv", ep_url)


class CineBelProvider(BaseProvider):
    name = "cinebel"
    # El sitio no dice el audio de cada enlace: solo se usa para latino.
    langs = ("es-MX",)

    def resolve_movie(self, content_id: str, title_hint: str = "") -> Dict[str, Any]:
        try:
            return _resolve_movie(str(content_id), title_hint=title_hint or "")
        except Exception as exc:  # noqa: BLE001
            print(f"[CINEBEL] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"cinebel_exc:{type(exc).__name__}")

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1, title_hint: str = ""
    ) -> Dict[str, Any]:
        try:
            return _resolve_tv(
                str(content_id),
                int(season or 1),
                int(episode or 1),
                title_hint=title_hint or "",
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[CINEBEL] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"cinebel_exc:{type(exc).__name__}")
