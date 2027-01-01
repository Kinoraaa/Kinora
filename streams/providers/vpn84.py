"""
Provider EN: VPN84 (player.vpn84.xyz), el reproductor «Сineby» de OnlyFlix.

Flujo verificado (dic-2026):

  1) POST https://player.vpn84.xyz/r2/api/resolve  {"id": "tt…"}
     -> {"ok": true, "url": "https://v.vpn84.xyz/tt…/index.m3u8?b=…",
         "qualities": [{"label": "1080p", …}, {"label": "720p", …}]}
  2) El m3u8 sale sin Referer y con `application/vnd.apple.mpegurl`.

Solo resuelve por IMDb (`tt…`). El catálogo tiene películas: para series la
API devuelve una URL que contesta 404, así que no se ofrece para TV.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from streams import http_client
from streams.base import BaseProvider, empty_result, ok_result

_API = "https://player.vpn84.xyz/r2/api/resolve"
_EMBED = "https://player.vpn84.xyz/embed/"
_TIMEOUT = 15.0
_IMDB = re.compile(r"^tt\d{5,}$")


def _ua() -> str:
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    )


def _urls(payload: Any) -> List[str]:
    data = payload if isinstance(payload, dict) else {}
    if not data.get("ok"):
        return []
    out: List[str] = []
    main = str(data.get("url") or "").strip()
    if main.startswith("https://"):
        out.append(main)
    for item in data.get("qualities") or []:
        url = str((item or {}).get("url") or "").strip() if isinstance(item, dict) else ""
        if url.startswith("https://") and url not in out:
            out.append(url)
    return out


def _heights(payload: Any) -> Dict[str, Any]:
    """Calidad que declara cada enlace de `qualities`."""
    rows = payload.get("qualities") if isinstance(payload, dict) else None
    return {
        str(item.get("url") or "").strip(): item.get("quality") or item.get("label") or item.get("height")
        for item in rows or [] if isinstance(item, dict)
    }


def _resolve(imdb: str) -> Dict[str, Any]:
    if not _IMDB.fullmatch(imdb):
        return empty_result("vpn84", error="vpn84_needs_imdb", ref_url=_EMBED)
    try:
        response = http_client.post(
            _API,
            data=json.dumps({"id": imdb}).encode(),
            headers={
                "User-Agent": _ua(),
                "Content-Type": "application/json",
                "Origin": "https://player.vpn84.xyz",
                "Referer": "https://player.vpn84.xyz/",
            },
            timeout=_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[VPN84] resolve fail: {type(exc).__name__}", flush=True)
        return empty_result("vpn84", error="vpn84_request_failed", ref_url=_EMBED)
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return empty_result("vpn84", error="vpn84_bad_response", ref_url=_EMBED)
    urls = _urls(payload)
    if not urls:
        print(f"[VPN84] sin streams {imdb} status={getattr(response, 'status_code', '?')}", flush=True)
        return empty_result("vpn84", error="vpn84_no_stream", ref_url=_EMBED)
    print(f"[VPN84] OK {imdb} qualities={len(urls)}", flush=True)
    return ok_result(
        "vpn84",
        urls[0],
        stream_type="hls",
        candidates=urls,
        heights=_heights(payload),
        ref_url=_EMBED + imdb,
    )


class Vpn84Provider(BaseProvider):
    name = "vpn84"
    langs = ("en",)
    lookup_timeout = _TIMEOUT

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(str(content_id or "").strip())

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return empty_result(self.name, error="vpn84_movies_only", ref_url=_EMBED)
