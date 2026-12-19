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
from contextlib import closing
from typing import Any, Dict, List

from streams import cancel, http_client
from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery

_API = "https://enc-dec.app/api"
_BASE = "https://api.meowtv.ru"
_ORIGIN = "https://meowtv.ru"
# "hindi" queda fuera: la cadena EN pide audio inglés.
_SERVERS = ("english", "acme", "dcloud", "tik")
_SERVERS_TO_TRY = 2
_TIMEOUT = 20.0
# Dos intentos de descifrado de 10 s caben en el lookup_timeout (26 s).
_DECRYPT_TIMEOUT = 10.0
_DECRYPT_TRIES = 2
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
            timeout=_DECRYPT_TIMEOUT,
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


def _server_stream(path: str, server: str) -> Dict[str, Any]:
    """{url, lang} de un servidor o {} si no da un stream en inglés.

    enc-dec.app a veces no contesta (dic-2026: ~1 de cada 3 descifrados se
    quedaba en el timeout de 20 s); se reintenta una vez con ticket nuevo,
    porque el ticket es de un solo uso.
    """
    for attempt in range(_DECRYPT_TRIES):
        cancel.check()
        ticket = _ticket()
        if not ticket:
            return {}
        headers = _headers()
        headers["X-Stream-Ticket"] = ticket
        try:
            response = http_client.get(f"{_BASE}{path}?s={server}", headers=headers, timeout=_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            print(f"[MEOWTV] {server} fail: {type(exc).__name__}", flush=True)
            return {}
        if response.status_code != 200:
            print(f"[MEOWTV] {server} HTTP {response.status_code}", flush=True)
            return {}
        try:
            data = response.json()
        except Exception:  # noqa: BLE001
            return {}
        result = _decrypt(data)
        if not result:
            continue  # descifrado caído: otro intento
        url = str(result.get("url") or "").strip()
        if not url.startswith("http"):
            return {}
        lang = str(result.get("language") or "").lower()
        if lang and "english" not in lang:
            print(f"[MEOWTV] {server}: idioma {lang}, no vale para la cadena EN", flush=True)
            return {}
        if any(mark in url.lower() for mark in _WRONG_AUDIO):
            print(f"[MEOWTV] {server}: audio {lang or '?'} en un archivo de otro idioma", flush=True)
            return {}
        return {"url": url, "lang": lang}
    return {}


def _resolve(tmdb: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[MEOWTV] resolve {label}", flush=True)
    path = (
        f"/streams/tv/{tmdb}/{int(season)}/{int(episode)}"
        if is_tv
        else f"/streams/movie/{tmdb}"
    )
    servers = _SERVERS[:_SERVERS_TO_TRY]
    # En paralelo: antes un descifrado colgado de "english" gastaba 20 s y el
    # siguiente servidor ya no cabía (o era hindi en series), y meowtv fallaba.
    found: Dict[str, Dict[str, Any]] = {}
    with closing(discovery.results(lambda srv: (srv, _server_stream(path, srv)), servers,
                                   limit=len(servers))) as results:
        for server, stream in results:
            if stream:
                found[server] = stream
    urls = list(dict.fromkeys(found[srv]["url"] for srv in servers if srv in found))
    if not urls:
        return empty_result("meowtv", error="meowtv_no_stream", ref_url=_ORIGIN + "/")
    print(f"[MEOWTV] OK servers={','.join(srv for srv in servers if srv in found)}", flush=True)
    return ok_result("meowtv", urls[0], stream_type="hls", candidates=urls, ref_url=_ORIGIN + "/", audio="en")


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
