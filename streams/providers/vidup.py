"""
Provider EN: VidUp (vidup.to) — mismo flujo «stage» que vidfast/vidcore.

  GET {base}/movie/{tmdb}/  |  {base}/tv/{tmdb}/{s}/{e}/  → token del player
  enc-vidup stage1 → POST → enc-vidup stage2 → POST servidor → dec-vidup

Verificado desde la VM (dic-2026): devuelve 3 servidores y el primero entrega
`master.m3u8` con 200 `application/vnd.apple.mpegurl` vía
`moon.goldenkite.top`. Por eso va en la cadena EN sin flag experimental.
"""
from __future__ import annotations

from typing import Any, Dict

from streams.base import BaseProvider, empty_result, ok_result
from streams.providers import vidstage

_BASE = "https://vidup.to"
_TAG = "vidup"
_TIMEOUT = 22.0


def _resolve(
    tmdb: str,
    *,
    season: int = 1,
    episode: int = 1,
    is_tv: bool = False,
) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[VIDUP] resolve {label}", flush=True)
    urls, error = vidstage.fetch(
        _BASE, _TAG, tmdb, is_tv=is_tv, season=season, episode=episode
    )
    if not urls:
        return empty_result("vidup", error=error or "vidup_no_streams", ref_url=_BASE + "/")
    return ok_result(
        "vidup",
        urls[0],
        stream_type="hls",
        candidates=urls,
        ref_url=_BASE + "/",
    )


class VidUpProvider(BaseProvider):
    name = "vidup"
    langs = ("en",)
    lookup_timeout = _TIMEOUT

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidup_needs_tmdb", ref_url=_BASE + "/")
        return _resolve(tmdb)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidup_needs_tmdb", ref_url=_BASE + "/")
        return _resolve(tmdb, season=season, episode=episode, is_tv=True)