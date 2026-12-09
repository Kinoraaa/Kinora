"""
Provider ES-anime: AnimeFLV (www3.animeflv.net y mirrors).

Prioridad latino: en el JSON `videos` prefieren claves LAT / Latino
antes que SUB / Castellano.

Flujo:
  TMDB id → título es-MX → /browse?q= → /anime/slug → /ver/slug-N
  → var videos = {...} → embeds → hosters.resolve_hoster_url
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin

from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import pick_search_result

_MIRRORS = [
    "https://www3.animeflv.net",
    "https://animeflv.net",
    # www.animeflv.net no resuelve DNS
]


def _get(url: str, ref: str) -> str:
    response = AnimeFlvProvider.get(url, headers={"Referer": ref})
    if response.status_code in (401, 403, 429) or response.status_code >= 500:
        raise RuntimeError(f"AnimeFLV HTTP {response.status_code}")
    return (response.text or "") if response.status_code == 200 else ""


def _search_slug(base: str, query: str, titles) -> Optional[str]:
    if not query:
        return None
    url = f"{base}/browse?q={quote(query)}"
    html = _get(url, base + "/")
    paths = re.findall(r"""href=["']((?:https?://[^/"']+)?/anime/[a-z0-9-]+)["']""", html, re.I)
    links = [urljoin(base + "/", path) for path in paths]
    links = [link for link in links if link.startswith(base + "/anime/")]
    return pick_search_result(titles, links)


def _episode_url(anime_url: str, episode: int) -> str:
    # /anime/foo → /ver/foo-1
    m = re.search(r"/anime/([a-z0-9\-]+)", anime_url, re.I)
    if not m:
        return anime_url
    slug = m.group(1)
    base = anime_url.split("/anime/")[0]
    return f"{base}/ver/{slug}-{int(episode)}"


def _parse_videos_json(html: str) -> List[Tuple[str, str, str]]:
    """Lista (lang_key, server_name, embed_url)."""
    out: List[Tuple[str, str, str]] = []
    m = re.search(r"var\s+videos\s*=\s*(\{.*?\});\s*", html, re.S)
    if not m:
        m = re.search(r"videos\s*=\s*(\{.*?\});\s*", html, re.S)
    if not m:
        # data-url embeds sueltos
        for em in re.finditer(
            r'(?:data-url|href)=["\'](https?://[^"\']+(?:embed|e)/[^"\']+)["\']',
            html,
            re.I,
        ):
            out.append(("SUB", "embed", em.group(1)))
        return out
    try:
        data = json.loads(m.group(1))
    except Exception:
        # a veces comillas simples
        try:
            blob = m.group(1).replace("'", '"')
            data = json.loads(blob)
        except Exception:
            return out
    if not isinstance(data, dict):
        return out
    for lang_key, servers in data.items():
        if not isinstance(servers, list):
            continue
        for srv in servers:
            if not isinstance(srv, dict):
                continue
            code = (srv.get("code") or srv.get("url") or srv.get("file") or "").strip()
            if not code.startswith("http"):
                continue
            name = (srv.get("server") or srv.get("title") or lang_key or "srv").strip()
            out.append((str(lang_key).upper(), name, code))
    return out


def _lang_rank(lang_key: str) -> int:
    k = (lang_key or "").upper()
    if any(x in k for x in ("LAT", "LATINO", "ES_LA", "ES-LA", "MX")):
        return 0
    if any(x in k for x in ("ESP", "CAST", "ES_ES", "ES-ES", "SUB")):
        return 1
    if "DUB" in k or "ENG" in k or "EN" == k:
        return 2
    return 3


def _resolve_embeds(embeds: List[Tuple[str, str, str]], ref: str) -> List[str]:
    from itertools import groupby
    from streams.providers.hosters import resolve_embeds

    def priority(item):
        return _lang_rank(item[0])

    for _, group in groupby(sorted(embeds, key=priority), key=priority):
        streams = resolve_embeds(
            (embed for _, _, embed in group), referer=ref,
            accept=lambda source: "test-streams.mux.dev" not in source.lower(),
        )
        if streams:
            return streams
    return []


def _resolve(
    content_id: str,
    *,
    is_tv: bool,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    cid = (content_id or "").strip()
    titles = AnimeFlvProvider.titles(cid, is_tv=is_tv, hint="" if AnimeFlvProvider.tmdb_id(cid) else cid)
    if not titles:
        return empty_result("animeflv", error="animeflv_needs_title")

    queries = [re.sub(r"\s*\(.*?\)\s*", " ", title).strip() for title in titles[:2]]

    print(f"[ANIMEFLV] resolve q={queries!r} ep={episode}", flush=True)

    for base in _MIRRORS:
        anime_url = None
        for q in queries:
            anime_url = _search_slug(base, q, titles)
            if anime_url:
                break
        if not anime_url:
            continue
        print(f"[ANIMEFLV] anime={anime_url}", flush=True)
        ep_url = _episode_url(anime_url, episode if is_tv else 1)
        html = _get(ep_url, anime_url)
        if not html:
            # a veces el ep 1 es el mismo slug-1 con otro patrón
            continue
        embeds = _parse_videos_json(html)
        if not embeds:
            print(f"[ANIMEFLV] no videos json in {ep_url}", flush=True)
            continue
        print(f"[ANIMEFLV] embeds={len(embeds)} langs={sorted({e[0] for e in embeds})}", flush=True)
        streams = _resolve_embeds(embeds, ep_url)
        if streams:
            st = "mp4" if streams[0].lower().split("?")[0].endswith(".mp4") else "hls"
            return ok_result(
                "animeflv",
                streams[0],
                stream_type=st,
                candidates=streams,
                ref_url=ep_url,
            )
        print(f"[ANIMEFLV] embeds sin stream resoluble", flush=True)

    return empty_result("animeflv", error="animeflv_no_stream", ref_url=_MIRRORS[0] + "/")


class AnimeFlvProvider(BaseProvider):
    name = "animeflv"
    langs = ("es", "es-MX", "es-ES")
    request_timeout = 3.5
    lookup_timeout = 4.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False, episode=1)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        # AnimeFLV suele numerar continuo por temporada publicada; usamos episode
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
