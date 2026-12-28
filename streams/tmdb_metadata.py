"""Ficha TMDB compartida por títulos, detección de anime y guardia de metraje."""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future, TimeoutError

from streams import cancel, guarded_requests
from streams.http_client import connect_timeout

_CACHE: dict = {}
_PENDING: dict = {}
_LOCK = threading.Lock()


def api_key() -> str:
    return (os.environ.get("TMDB_API_KEY") or os.environ.get("TMDB_KEY") or "").strip()


def _fetch(kind: str, cid: str, key: str) -> dict:
    headers = {"Accept": "application/json"}
    params = {"language": "es-MX", "append_to_response": "translations,alternative_titles"}
    if kind == "tv":
        params["append_to_response"] += ",external_ids"
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    budget = cancel.request_timeout(6)
    connect = min(connect_timeout(), budget / 2)
    with guarded_requests.get(
        f"https://api.themoviedb.org/3/{kind}/{cid}", headers=headers, params=params,
        timeout=(connect, budget - connect),
    ) as response:
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict) or data.get("success") is False:
        return {}
    fields = (
        "title", "name", "original_title", "original_name", "release_date", "first_air_date",
        "genres", "original_language", "runtime", "episode_run_time", "imdb_id", "alternative_titles",
        "origin_country", "production_countries",
    )
    result = {field: data[field] for field in fields if field in data}
    if kind == "tv":
        result["imdb_id"] = (data.get("external_ids") or {}).get("imdb_id") or result.get("imdb_id")
        # [temporada, estreno]: distingue series que se llaman igual (Batman 1966 y 2004).
        result["season_dates"] = [
            [row.get("season_number"), row.get("air_date") or ""] for row in data.get("seasons") or []
        ]
    result["translations"] = [
        (
            f"{row.get('iso_639_1', '')}-{row.get('iso_3166_1', '')}",
            (row.get("data") or {}).get("title") or (row.get("data") or {}).get("name"),
        )
        for row in (data.get("translations") or {}).get("translations", [])
    ]
    return result


def seed(kind: str, tmdb_id: str, data) -> None:
    """Guarda una ficha ya consultada (el motor local no tiene clave de TMDB)."""
    if isinstance(data, dict) and data:
        with _LOCK:
            if len(_CACHE) >= 500:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[(kind, str(tmdb_id))] = (time.monotonic() + 12 * 3600, data)


def details(tmdb_id: str, kind: str) -> dict:
    cid = str(tmdb_id or "").strip()
    key = api_key()
    if not cid.isascii() or not cid.isdecimal():
        return {}
    budget = cancel.request_timeout(6)
    cache_key = (kind, cid)
    with _LOCK:
        hit = _CACHE.get(cache_key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        if not key:
            return {}
        pending = _PENDING.get(cache_key)
        leader = pending is None
        if leader:
            pending = _PENDING[cache_key] = Future()
    if not leader:
        try:
            data = pending.result(timeout=budget)
        except TimeoutError:
            data = {}
        cancel.check()
        return data

    data = {}
    try:
        try:
            data = _fetch(kind, cid, key)
        except Exception:
            cancel.check()
        with _LOCK:
            if len(_CACHE) >= 500:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[cache_key] = (time.monotonic() + (12 * 3600 if data else 15), data)
        return data
    finally:
        pending.set_result(data)
        with _LOCK:
            _PENDING.pop(cache_key, None)
