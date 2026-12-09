"""
Provider EN: VidZee — m3u8 en claro con e=0 (sin WASM).

  GET https://core.vidzee.wtf/streams/movie/{tmdb}?s={server}&e=0
  GET https://core.vidzee.wtf/streams/tv/{tmdb}/{s}/{e}?s={server}&e=0
  Referer/Origin: https://player.vidzee.wtf/
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery

_API = "https://core.vidzee.wtf"
_PLAYER = "https://player.vidzee.wtf"
_SERVERS = ("dcloud", "tik", "ipcloud")
_TIMEOUT = 14


def _headers() -> Dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/137.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Referer": f"{_PLAYER}/",
        "Origin": _PLAYER,
    }


def _resolve(
    tmdb: str,
    *,
    season: Optional[int] = None,
    episode: Optional[int] = None,
) -> Dict[str, Any]:
    is_tv = season is not None
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[VIDZEE] resolve {label}")

    def try_server(sr: str) -> Optional[str]:
        if is_tv:
            path = f"/streams/tv/{tmdb}/{int(season)}/{int(episode)}"
        else:
            path = f"/streams/movie/{tmdb}"
        url = f"{_API}{path}?s={sr}&e=0"
        try:
            r = requests.get(url, headers=_headers(), timeout=_TIMEOUT)
            if r.status_code != 200:
                return None
            data = r.json()
            u = (data.get("url") or "").strip()
            return u if u.startswith("http") else None
        except Exception as exc:  # noqa: BLE001
            print(f"[VIDZEE] {sr} fail: {exc}", flush=True)
            return None

    primary = discovery.first(try_server, _SERVERS)
    if not primary:
        return empty_result("vidzee", error="vidzee_no_streams", ref_url=_PLAYER + "/")

    return ok_result(
        "vidzee",
        primary,
        stream_type="hls",
        candidates=[primary],
        ref_url=_PLAYER + "/",
    )


class VidZeeProvider(BaseProvider):
    name = "vidzee"
    langs = ("en",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidzee_needs_tmdb", ref_url=_PLAYER + "/")
        return _resolve(tmdb)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidzee_needs_tmdb", ref_url=_PLAYER + "/")
        return _resolve(tmdb, season=season, episode=episode)
