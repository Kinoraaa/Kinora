"""
Provider EN anime: MegaPlay (megaplay.buzz) — sub y dub en HLS.

Flujo (muestra oficial de enc-dec.app, verificado dic-2026 desde local):

  1) TMDB → MyAnimeList: la base pública de enc-dec indexa las fichas de AnimeKai
     con `mal_id` (/db/kai/search?query=…). Se elige con `pick_search_result`.
  2) GET https://megaplay.buzz/stream/mal/{mal}/{ep}/{dub|sub}
     → `<title>File <id> - MegaPlay</title>`
  3) GET /stream/getSources?id={id}&platform=OTHER        -> {enc, tracks}
  4) POST https://enc-dec.app/api/dec-megaplay {text}     -> {file: master.m3u8}

El manifiesto vive en `fetch1.nexabloom.top` y valida con `Referer:
https://megaplay.buzz/`. Solo anime: Kinora pide TMDB y aquí el id de episodio es
el absoluto de MAL, así que se usa `episode` tal cual.
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Dict, List, Optional

from streams import http_client
from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import pick_search_result, titles_for

_API = "https://enc-dec.app/api"
_BASE = "https://megaplay.buzz"
_DB = "https://enc-dec.app/db/kai/search"
# La cadena EN pide audio inglés: dub primero, subtitulado después.
_VOICES = ("dub", "sub")
_TIMEOUT = 20.0
_CACHE_TTL = 1800.0

_FILE_ID = re.compile(r"<title>(?:File (\d+)|Error) - MegaPlay</title>")

_lock = threading.Lock()
_cache: Dict[str, Any] = {}  # query -> (instante, fichas)


def _ua() -> str:
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    )


def _headers() -> Dict[str, str]:
    return {
        "User-Agent": _ua(),
        "Referer": _BASE + "/",
        "Origin": _BASE,
        "X-Requested-With": "XMLHttpRequest",
    }


def _catalogue(query: str) -> List[Dict[str, Any]]:
    """Fichas de AnimeKai con mal_id para una consulta (cacheado)."""
    with _lock:
        hit = _cache.get(query)
        if hit and time.time() - hit[0] < _CACHE_TTL and hit[1]:
            return hit[1]
    try:
        response = http_client.get(
            f"{_DB}?query={query}", headers={"User-Agent": _ua()}, timeout=_TIMEOUT
        )
        raw = response.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[MEGAPLAY] db fail: {type(exc).__name__}", flush=True)
        return []
    items: List[Dict[str, Any]] = []
    for entry in raw if isinstance(raw, list) else []:
        info = (entry or {}).get("info") if isinstance(entry, dict) else None
        if not isinstance(info, dict) or not info.get("mal_id") or not info.get("kai_watch"):
            continue
        items.append(
            {
                "mal_id": str(info["mal_id"]),
                "url": f"https://animekai.to/{str(info['kai_watch']).strip()}",
                "title": info.get("title_en") or "",
            }
        )
    with _lock:
        _cache[query] = (time.time(), items)
    return items


def _norm(text: str) -> str:
    import re as _re
    import unicodedata

    plain = unicodedata.normalize("NFKD", text or "").casefold()
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return _re.sub(r"[^a-z0-9]+", " ", plain).strip()


def _mal_for(titles: List[str]) -> Optional[str]:
    from urllib.parse import quote

    for title in titles[:2]:
        items = _catalogue(quote(title))
        if not items:
            continue
        # La base duplica franquicias (…-2, II…). Se compara por variante en orden:
        # el título principal de TMDB manda sobre las variantes de la misma saga.
        for variant in titles:
            key = _norm(variant)
            for item in items:
                if _norm(item["title"]) == key:
                    return item["mal_id"]
        best = pick_search_result(titles, [item["url"] for item in items])
        if not best:
            continue
        for item in items:
            if item["url"] == best:
                return item["mal_id"]
    return None


def _stream(mal: str, episode: int, voice: str) -> str:
    """id interno → getSources → dec-megaplay → master.m3u8."""
    try:
        page = http_client.get(
            f"{_BASE}/stream/mal/{mal}/{int(episode)}/{voice}", headers=_headers(), timeout=_TIMEOUT
        ).text or ""
    except Exception as exc:  # noqa: BLE001
        print(f"[MEGAPLAY] {voice} page fail: {type(exc).__name__}", flush=True)
        return ""
    match = _FILE_ID.search(page)
    if not match:
        return ""
    try:
        payload = http_client.get(
            f"{_BASE}/stream/getSources?id={match.group(1)}&platform=OTHER",
            headers=_headers(),
            timeout=_TIMEOUT,
        ).json() or {}
    except Exception as exc:  # noqa: BLE001
        print(f"[MEGAPLAY] sources fail: {type(exc).__name__}", flush=True)
        return ""
    encrypted = payload.get("enc")
    if not encrypted:
        return ""
    try:
        decoded = http_client.post(
            f"{_API}/dec-megaplay",
            data=json.dumps({"text": encrypted}).encode(),
            headers={"User-Agent": _ua(), "Content-Type": "application/json"},
            timeout=_TIMEOUT,
        ).json() or {}
    except Exception as exc:  # noqa: BLE001
        print(f"[MEGAPLAY] dec fail: {type(exc).__name__}", flush=True)
        return ""
    result = decoded.get("result") if isinstance(decoded, dict) else None
    return str((result or {}).get("file") or "").strip() if isinstance(result, dict) else ""


def _resolve(
    content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1
) -> Dict[str, Any]:
    titles = [t for t in (titles_for(str(content_id), is_tv=is_tv) or []) if t]
    if not titles:
        return empty_result("megaplay", error="megaplay_needs_title", ref_url=_BASE + "/")
    print(f"[MEGAPLAY] resolve q={titles[:2]!r} s={season} e={episode}", flush=True)

    mal = _mal_for(titles)
    if not mal:
        return empty_result("megaplay", error="megaplay_not_found", ref_url=_BASE + "/")
    print(f"[MEGAPLAY] mal={mal}", flush=True)

    for voice in _VOICES:
        url = _stream(mal, episode, voice)
        if not url:
            continue
        print(f"[MEGAPLAY] OK voice={voice}", flush=True)
        return ok_result(
            "megaplay",
            url,
            stream_type="hls",
            candidates=[url],
            ref_url=_BASE + "/",
            audio="en" if voice == "dub" else "en-sub",
        )

    return empty_result("megaplay", error="megaplay_no_stream", ref_url=_BASE + "/")


class MegaPlayProvider(BaseProvider):
    name = "megaplay"
    langs = ("en",)
    lookup_timeout = 26.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        # MegaPlay solo tiene episodios: una película se pide como episodio 1.
        return _resolve(content_id, is_tv=False, episode=1)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
