"""
Provider EN: Hexa (hexa.su, alias flixer.su) — por TMDB, con PoW y API cifrada.

Flujo (sample oficial de enc-dec.app):

  1) POST https://cap.hexa.su/15d2cf0395/challenge        -> reto PoW
  2) POST {api}/enc-hexa {challenge_data}                 -> solución
  3) POST https://cap.hexa.su/15d2cf0395/redeem           -> {token} (20 usos)
  4) GET  {images}/api/tmdb/movie|tv/{tmdb}[/season/s/episode]/images
     con X-Cap-Token + X-Api-Key (32 bytes hex al azar) + X-Fingerprint-Lite
  5) POST {api}/dec-hexa {text, key}                      -> {sources: [{server, url}]}

Verificado desde la VM (dic-2026): el primer servidor entrega `master.m3u8`
con 206 `application/x-mpegurl`. El token se cachea porque vale 20 llamadas.
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, List, Optional

from streams import http_client

from streams.base import BaseProvider, empty_result, ok_result

_BASE = "https://hexa.su"
_IMAGES = "https://theemoviedb.hexa.su"
_CAP = "https://cap.hexa.su/15d2cf0395"
_ENCDEC = "https://enc-dec.app/api"
_FINGERPRINT = "e9136c41504646444"
_TIMEOUT = 24.0
_TOKEN_USES = 18          # el token real vale 20; se renueva antes
_TOKEN_TTL = 600.0
_token_lock = threading.Lock()
_token_cache: Dict[str, Any] = {"value": "", "at": 0.0, "uses": 0}


def _ua() -> str:
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    )


def _post_json(url: str, payload: Any, headers: Optional[Dict[str, str]] = None) -> Any:
    hdr = {"User-Agent": _ua(), "Content-Type": "application/json"}
    hdr.update(headers or {})
    try:
        response = http_client.post(
            url, data=json.dumps(payload).encode(), headers=hdr, timeout=_TIMEOUT
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[HEXA] post {url.rsplit('/', 1)[-1]} fail: {type(exc).__name__}", flush=True)
        return None
    try:
        return response.json()
    except Exception:  # noqa: BLE001
        return None


def _solve() -> str:
    """Reto PoW → token de capacidad. Cadena de tres POST."""
    cap_headers = {
        "User-Agent": _ua(),
        "origin": _BASE,
        "referer": _BASE + "/",
        "accept-language": "en-US,en;q=0.9",
    }
    try:
        response = http_client.post(
            f"{_CAP}/challenge", data=b"", headers=cap_headers, timeout=_TIMEOUT
        )
        challenge = response.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[HEXA] challenge fail: {type(exc).__name__}", flush=True)
        return ""
    solved = _post_json(f"{_ENCDEC}/enc-hexa", {"challenge_data": challenge})
    if not isinstance(solved, dict) or str(solved.get("status")) != "200":
        print(f"[HEXA] enc-hexa: {str((solved or {}).get('error'))[:80]}", flush=True)
        return ""
    redeem = _post_json(f"{_CAP}/redeem", solved.get("result") or {}, cap_headers)
    return str((redeem or {}).get("token") or "") if isinstance(redeem, dict) else ""


def _token(force: bool = False) -> str:
    with _token_lock:
        now = time.time()
        cached = _token_cache["value"]
        if not force and cached and _token_cache["uses"] < _TOKEN_USES and now - _token_cache["at"] < _TOKEN_TTL:
            _token_cache["uses"] += 1
            return cached
    fresh = _solve()
    if not fresh:
        return ""
    with _token_lock:
        _token_cache.update(value=fresh, at=time.time(), uses=1)
    return fresh


def _images_path(tmdb: str, is_tv: bool, season: int, episode: int) -> str:
    if is_tv:
        return f"/api/tmdb/tv/{tmdb}/season/{int(season)}/episode/{int(episode)}/images"
    return f"/api/tmdb/movie/{tmdb}/images"


def _sources(payload: Any) -> List[str]:
    data = payload if isinstance(payload, dict) else {}
    out: List[str] = []
    for source in data.get("sources") or []:
        url = str((source or {}).get("url") or "").strip() if isinstance(source, dict) else ""
        if url.startswith("http") and url not in out:
            out.append(url)
    return out


def _resolve(
    tmdb: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[HEXA] resolve {label}", flush=True)
    path = _images_path(tmdb, is_tv, season, episode)
    urls: List[str] = []
    for attempt in (1, 2):
        token = _token(force=attempt == 2)
        if not token:
            return empty_result("hexa", error="hexa_token", ref_url=_BASE + "/")
        key = os.urandom(32).hex()
        try:
            response = http_client.get(
                _IMAGES + path,
                headers={
                    "User-Agent": _ua(),
                    "Referer": _BASE + "/",
                    "Accept": "text/plain",
                    "X-Fingerprint-Lite": _FINGERPRINT,
                    "X-Cap-Token": token,
                    "X-Api-Key": key,
                },
                timeout=_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[HEXA] images fail: {type(exc).__name__}", flush=True)
            return empty_result("hexa", error="hexa_images", ref_url=_BASE + "/")
        body = response.text or ""
        if response.status_code != 200 or not body:
            # Token gastado o caducado: con uno nuevo se reintenta una vez.
            if attempt == 1:
                continue
            return empty_result("hexa", error=f"hexa_http_{response.status_code}", ref_url=_BASE + "/")
        decrypted = _post_json(f"{_ENCDEC}/dec-hexa", {"text": body, "key": key})
        if not isinstance(decrypted, dict) or str(decrypted.get("status")) != "200":
            if attempt == 1:
                continue
            print(f"[HEXA] dec: {str((decrypted or {}).get('error'))[:80]}", flush=True)
            return empty_result("hexa", error="hexa_decode", ref_url=_BASE + "/")
        urls = _sources(decrypted.get("result"))
        if urls:
            break

    if not urls:
        return empty_result("hexa", error="hexa_no_streams", ref_url=_BASE + "/")
    print(f"[HEXA] OK streams={len(urls)}", flush=True)
    return ok_result(
        "hexa",
        urls[0],
        stream_type="hls",
        candidates=urls,
        ref_url=_BASE + "/",
    )


class HexaProvider(BaseProvider):
    name = "hexa"
    langs = ("en",)
    lookup_timeout = _TIMEOUT

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="hexa_needs_tmdb", ref_url=_BASE + "/")
        return _resolve(tmdb)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="hexa_needs_tmdb", ref_url=_BASE + "/")
        return _resolve(tmdb, is_tv=True, season=season, episode=episode)