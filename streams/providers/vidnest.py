"""
Provider EN: VidNest (vidnest.fun) — API cifrada de promox.vidnest.fun.

  GET https://promox.vidnest.fun/{backend}/movie/{tmdb}?_n={nonce}
  GET https://promox.vidnest.fun/{backend}/tv/{tmdb}/{season}/{episode}?_n={nonce}

Respuesta: {"v": 2, "d": "<AES-GCM base64url>", "n": "<nonce>"}.
  - clave = SHA-256(f"{n}|{salt hardcodeada del player}")
  - IV    = primeros 12 bytes de `d`
  - resto = ciphertext AES-GCM sin AAD
`_n` es un nonce aleatorio de 16 bytes en base64url que el player añade a todas
las peticiones a promox; sin él la respuesta no viene cifrada.

Verificado desde casa (dic-2026, película 603 y serie 1399 S1E1): catflix,
beta, alfa y lamda devuelven HLS válido (`#EXTM3U`, variante y segmento 200).
filxer y gama solo sirven películas (gama entrega un MKV directo). zeta se
queda en 502, sigma en 404 y hexa publica el JSON de vidlink, no un stream.

No necesita navegador: todo el flujo (nonce + descifrado) se hace con
`cryptography`. Solo se usa el id TMDB numérico.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import Any, Dict, List, Tuple

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import get

_API = "https://promox.vidnest.fun"
_REF = "https://vidnest.fun/"
# Salt que publica el chunk del player (AES-GCM de `secureDecrypt`).
_SALT = "K3p8vQ2mX9rL5wZ0fN7bG1sH4tJ6dC9_y8S3wM1nQ5pL2"
_TIMEOUT = 7.0
_ATTEMPTS = 4

# (nombre, ruta) en orden de prueba. Los dos últimos solo aportan películas.
_BACKENDS = (
    ("catflix", "/yflix"),
    ("beta", "/flixhq"),
    ("alfa", "/primesrc"),
    ("lamda", "/ophim"),
    ("filxer", "/rogflix"),
    ("gama", "/vidzee"),
)


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _decrypt(payload: Dict[str, Any]) -> Any:
    raw = _unb64(str(payload.get("d") or ""))
    key = hashlib.sha256(f"{payload.get('n')}|{_SALT}".encode()).digest()
    plain = AESGCM(key).decrypt(raw[:12], raw[12:], None)
    text = plain.decode("utf-8")
    try:
        return json.loads(text)
    except ValueError:
        return text


def _fetch(route: str, tmdb: str, *, season: int = 1, episode: int = 1, is_tv: bool = False) -> Any:
    tail = f"/tv/{tmdb}/{int(season)}/{int(episode)}" if is_tv else f"/movie/{tmdb}"
    url = f"{_API}{route}{tail}?_n={_b64url(os.urandom(16))}"
    response = get(
        url,
        headers={"Referer": _REF, "Accept": "application/json, text/plain, */*"},
        timeout=_TIMEOUT,
    )
    if getattr(response, "status_code", 0) != 200:
        return None
    data = response.json()
    if isinstance(data, dict) and data.get("v") == 2 and data.get("d"):
        return _decrypt(data)
    return data


def _score(quality: str, stream_type: str) -> int:
    """Adaptativo primero, luego 1080/720/480/360; el HLS gana al MP4 directo."""
    q = (quality or "").lower()
    for height in (1080, 720, 480, 360, 240):
        if str(height) in q:
            return height + (1 if stream_type == "hls" else 0)
    return 1000 + (1 if stream_type == "hls" else 0)


def _streams(payload: Any) -> List[Tuple[int, str, str]]:
    """(score, url, tipo) de mejor a peor, sin repetir."""
    if not isinstance(payload, dict):
        return []
    entries = payload.get("streams")
    if not isinstance(entries, list) or not entries:
        entries = [payload] if payload.get("url") else []
    out: List[Tuple[int, str, str]] = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url.startswith("https://") or url in seen:
            continue
        seen.add(url)
        declared = str(entry.get("type") or "").lower()
        path = url.lower().split("?")[0]
        if declared == "mp4" or path.endswith((".mp4", ".mkv")):
            stream_type = "mp4"
        else:
            stream_type = "hls"
        out.append((_score(str(entry.get("quality") or ""), stream_type), url, stream_type))
    out.sort(key=lambda item: item[0], reverse=True)
    return out


def _resolve(tmdb: str, *, is_tv: bool = False, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[VIDNEST] resolve {label}", flush=True)
    error = "vidnest_no_streams"

    for name, route in _BACKENDS[:_ATTEMPTS]:
        cancel.check()
        try:
            payload = _fetch(route, tmdb, season=season, episode=episode, is_tv=is_tv)
        except Exception as exc:  # noqa: BLE001
            print(f"[VIDNEST] {name} fail: {type(exc).__name__}", flush=True)
            continue
        streams = _streams(payload)
        if not streams:
            detail = payload.get("detail") if isinstance(payload, dict) else ""
            error = f"vidnest_{name}_empty" if not detail else f"vidnest_{name}_error"
            continue
        best = streams[0]
        print(f"[VIDNEST] {name} OK {best[2]} streams={len(streams)}", flush=True)
        return ok_result(
            "vidnest",
            best[1],
            stream_type=best[2],
            candidates=[url for _, url, _ in streams],
            ref_url=_REF,
        )

    return empty_result("vidnest", error=error, ref_url=_REF)


class VidNestProvider(BaseProvider):
    name = "vidnest"
    langs = ("en",)
    # Cuatro backends como máximo: 4 × 7 s deja aire dentro del presupuesto.
    lookup_timeout = 26.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidnest_needs_tmdb", ref_url=_REF)
        return _resolve(tmdb)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidnest_needs_tmdb", ref_url=_REF)
        return _resolve(tmdb, is_tv=True, season=season, episode=episode)
