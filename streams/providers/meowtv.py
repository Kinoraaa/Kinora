"""
Provider EN: MeowTV (api.meowtv.ru) — servidores propios en HLS, por TMDB.

Flujo (muestra oficial de enc-dec.app, verificado dic-2026 desde local):

  1) POST https://api.meowtv.ru/streams/ticket      -> {ticket}  (un solo uso)
  2) GET  /streams/tv/{tmdb}/{s}/{e}?s={server}  ó  /streams/movie/{tmdb}?s={server}
     con X-Stream-Ticket                            -> JSON cifrado
  3) POST https://enc-dec.app/api/dec-meowtv {data} -> {language, url, headers}

El ticket es de un solo uso: cada servidor necesita uno nuevo. La URL devuelta es
un `master.m3u8` de `img1.fcxmb.com` que valida con `Referer: https://meowtv.ru/`.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

from streams import http_client
from streams.base import BaseProvider, empty_result, ok_result

_API = "https://enc-dec.app/api"
_BASE = "https://api.meowtv.ru"
_ORIGIN = "https://meowtv.ru"
# "hindi" queda fuera: la cadena EN pide audio inglés.
_SERVERS = ("english", "acme", "dcloud", "tik")
_SERVERS_TO_TRY = 2
_TIMEOUT = 20.0
# El CDN a veces etiqueta el archivo con el audio real: si el nombre delata otro
# idioma, no sirve para la cadena EN aunque `language` diga "English".
_WRONG_AUDIO = (
    "hindi", "tamil", "telugu", "kannada", "malayalam", "bengali",
    "urdu", "spanish", "latino", "french", "portuguese", "dublado",
    "castellano", "german",
)


def _ua() -> str:
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    )


def _headers() -> Dict[str, str]:
    return {
        "User-Agent": _ua(),
        "Origin": _ORIGIN,
        "Referer": _ORIGIN + "/",
    }


def _ticket() -> str:
    try:
        response = http_client.post(f"{_BASE}/streams/ticket", headers=_headers(), timeout=_TIMEOUT)
        return str((response.json() or {}).get("ticket") or "")
    except Exception as exc:  # noqa: BLE001
        print(f"[MEOWTV] ticket fail: {type(exc).__name__}", flush=True)
        return ""


def _decrypt(data: Any) -> Dict[str, Any]:
    try:
        response = http_client.post(
            f"{_API}/dec-meowtv",
            data=json.dumps({"data": data}).encode(),
            headers={"User-Agent": _ua(), "Content-Type": "application/json"},
            timeout=_TIMEOUT,
        )
        payload = response.json() or {}
    except Exception as exc:  # noqa: BLE001
        print(f"[MEOWTV] dec fail: {type(exc).__name__}", flush=True)
        return {}
    if str(payload.get("status")) != "200":
        print(f"[MEOWTV] dec: {str(payload.get('error'))[:80]}", flush=True)
        return {}
    result = payload.get("result")
    return result if isinstance(result, dict) else {}


def _resolve(tmdb: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[MEOWTV] resolve {label}", flush=True)
    path = (
        f"/streams/tv/{tmdb}/{int(season)}/{int(episode)}"
        if is_tv
        else f"/streams/movie/{tmdb}"
    )

    for server in _SERVERS[:_SERVERS_TO_TRY]:
        ticket = _ticket()
        if not ticket:
            return empty_result("meowtv", error="meowtv_ticket", ref_url=_ORIGIN + "/")
        headers = _headers()
        headers["X-Stream-Ticket"] = ticket
        try:
            response = http_client.get(
                f"{_BASE}{path}?s={server}", headers=headers, timeout=_TIMEOUT
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[MEOWTV] {server} fail: {type(exc).__name__}", flush=True)
            continue
        if response.status_code != 200:
            print(f"[MEOWTV] {server} HTTP {response.status_code}", flush=True)
            continue
        try:
            data = response.json()
        except Exception:  # noqa: BLE001
            continue

        result = _decrypt(data)
        url = str(result.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        lang = str(result.get("language") or "").lower()
        if lang and "english" not in lang:
            print(f"[MEOWTV] {server}: idioma {lang}, no vale para la cadena EN", flush=True)
            continue
        if any(mark in url.lower() for mark in _WRONG_AUDIO):
            print(f"[MEOWTV] {server}: audio {lang or '?'} en un archivo de otro idioma", flush=True)
            continue
        print(f"[MEOWTV] OK server={server} lang={lang or '?'}", flush=True)
        return ok_result(
            "meowtv",
            url,
            stream_type="hls",
            candidates=[url],
            ref_url=_ORIGIN + "/",
            audio="en" if (not lang or "english" in lang) else lang,
        )

    return empty_result("meowtv", error="meowtv_no_stream", ref_url=_ORIGIN + "/")


class MeowTvProvider(BaseProvider):
    name = "meowtv"
    langs = ("en",)
    lookup_timeout = 26.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="meowtv_needs_tmdb", ref_url=_ORIGIN + "/")
        return _resolve(tmdb, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="meowtv_needs_tmdb", ref_url=_ORIGIN + "/")
        return _resolve(tmdb, is_tv=True, season=season, episode=episode)
