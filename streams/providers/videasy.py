"""
Provider EN: Videasy — API por TMDB id con respuesta cifrada y varios servidores.

  GET {VIDEASY_BASE}/{server}/sources-with-title?title=…&mediaType=movie|tv
      &tmdbId=…&imdbId=…&year=…[&seasonId=…&episodeId=…]
  -> blob base64url ("mvm1" + JSON) cifrado con un keystream derivado de la
     semilla que publica el player. `_decrypt` lo abre sin navegador.

Cada servidor (cdn, mb-flix, 1movies, superflix, lamovie, cuevana) devuelve sus
propias fuentes y todas exigen `Referer: https://player.videasy.net/`.

Estado (dic-2026): `api.videasy.net` responde 403 de Cloudflare a la IP de la VM
y el player redirige a `player.videasy.to`, que no resuelve. Por eso es
experimental (`STREAM_EXPERIMENTAL_PROVIDERS=videasy`): el día que levanten el
bloqueo, este archivo ya resuelve.
"""
from __future__ import annotations

import base64
import json
import os
from contextlib import closing
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from streams import http_client

from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery

_BASE = "https://api.videasy.net"
_ORIGIN = "https://player.videasy.net"
_TIMEOUT = 14.0
_SERVERS = ("mb-flix", "cdn", "1movies", "superflix", "lamovie", "cuevana")
_MAGIC = b"mvm1"
_HASH_TABLE = (
    1116352408, 1899447441, 3049323471, 3921009573, 961987163, 1508970993, 2453635748,
    2870763221, 3624381080, 310598401, 607225278, 1426881987, 1925078388, 2162078206,
    2614888103, 3248222580,
)
_M32 = 0xFFFFFFFF


def _headers() -> Dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/137.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, */*; q=0.01",
        "Referer": f"{_ORIGIN}/",
        "Origin": _ORIGIN,
    }


# ── Cifrado de semilla (porte de player.videasy.net) ─────────────
def _mul32(a: int, b: int) -> int:
    return (a * b) & _M32


def _rotl32(x: int, n: int) -> int:
    x &= _M32
    n &= 31
    return x if n == 0 else ((x << n) | (x >> (32 - n))) & _M32


def _hash32(x: int) -> int:
    x &= _M32
    x ^= x >> 16
    x = _mul32(x, 2246822507)
    x ^= x >> 13
    x = _mul32(x, 3266489909)
    x ^= x >> 16
    return x & _M32


def _fnv1a(text: str) -> int:
    h = 2166136261
    for char in text:
        h = _mul32(h ^ ord(char), 16777619)
    return _hash32(h)


def _init_stream(seed: str, second_key: int):
    slots: Dict[int, int] = {}
    a = _hash32(_fnv1a(seed) ^ _hash32((int(second_key) & _M32) ^ 2654435769))
    for i in range(8):
        # i*(i+1) siempre es par: la rama de HASH_TABLE nunca se ejecuta.
        if (i * (i + 1)) & 1 == 0:
            index = a % 61
            a = _rotl32((a + 2654435769) & _M32, 7 + (7 & i))
            slots[index] = (a ^ _hash32(a)) & _M32
            a = _hash32((a + index) & _M32)
        else:
            slots[i] = _HASH_TABLE[15 & i]
    return slots, _hash32(2779096485 ^ a)


def _next_byte(slots: Dict[int, int], acc: int, counter: int):
    n = acc % 61
    mask = _M32 if n in slots else 0
    value = slots.get(n, 0)
    x = (value ^ _mul32(2654435769, counter + 1)) & _M32
    y = ((acc ^ x) | (acc & x & mask)) & _M32
    acc = _hash32((_rotl32((y + acc) & _M32, 31 & n) ^ _rotl32(acc, 31 & ((n * 7) & _M32))) + 2654435769)
    slots[n] = acc
    return acc


def _keystream(seed: str, second_key: int, length: int) -> bytes:
    slots, acc = _init_stream(seed, second_key)
    out = bytearray()
    counter = 0
    while len(out) < length:
        value = _next_byte(slots, acc, counter)
        acc = value
        counter += 1
        out.extend((value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF, (value >> 24) & 0xFF))
    return bytes(out[:length])


def _decrypt(payload: str, seed: str, tmdb_id: str) -> str:
    """Blob base64url → JSON en claro. Lanza ValueError si la semilla no abre."""
    text = (payload or "").strip()
    if not text:
        raise ValueError("empty payload")
    padded = text.replace("-", "+").replace("_", "/")
    padded += "=" * (-len(padded) % 4)
    try:
        data = base64.b64decode(padded, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("bad base64") from exc
    stream = _keystream(seed, int(tmdb_id), len(data))
    plain = bytes(a ^ b for a, b in zip(data, stream))
    if plain[:4] != _MAGIC:
        raise ValueError("invalid encrypted payload")
    return plain[4:].decode("utf-8", "replace")


# ── Resolución ──────────────────────────────────────────────────
def _sources(payload: Any) -> List[Dict[str, str]]:
    data = payload if isinstance(payload, dict) else {}
    out = []
    for source in data.get("sources") or []:
        if not isinstance(source, dict):
            continue
        url = str(source.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        out.append({"url": url, "quality": str(source.get("quality") or ""), "type": str(source.get("type") or "")})
    return out


def _stream_type(url: str, hint: str) -> str:
    low = f"{hint} {url}".lower()
    return "hls" if ("hls" in low or "m3u8" in low) else "mp4"


def _seed(tmdb_id: str) -> str:
    url = (os.environ.get("VIDEASY_SEED_URL") or "https://api.speedracelight.com/seed").strip()
    try:
        response = http_client.get(f"{url}?mediaId={tmdb_id}", headers=_headers(), timeout=_TIMEOUT)
        if response.status_code != 200:
            return ""
        data = response.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[VIDEASY] seed fail: {type(exc).__name__}", flush=True)
        return ""
    return str((data or {}).get("seed") or "") if isinstance(data, dict) else ""


def _decode(blob: str, seed: str, tmdb_id: str) -> Optional[Dict[str, Any]]:
    if seed:
        try:
            return json.loads(_decrypt(blob, seed, tmdb_id))
        except (ValueError, json.JSONDecodeError):
            pass
    # Sin semilla propia, el mismo blob lo abre el descifrador público.
    try:
        response = http_client.post(
            "https://enc-dec.app/api/dec-videasy",
            data=json.dumps({"text": blob, "id": str(tmdb_id), "seed": seed}).encode(),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=_TIMEOUT,
        )
        data = response.json() if response.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return None
    if isinstance(data, dict) and str(data.get("result") or "").strip():
        try:
            return json.loads(data["result"])
        except json.JSONDecodeError:
            return None
    return None


def _meta(content_id: str, is_tv: bool) -> Dict[str, str]:
    try:
        from streams import tmdb_metadata

        data = tmdb_metadata.details(content_id, "tv" if is_tv else "movie")
    except Exception:  # noqa: BLE001
        return {}
    date = str(data.get("release_date") or data.get("first_air_date") or "")
    return {
        "title": str(data.get("title") or data.get("name") or ""),
        "year": date[:4],
        "imdb": str(data.get("imdb_id") or ""),
    }


def _query(base: str, server: str, tmdb_id: str, meta: Dict[str, str], *, is_tv: bool,
           season: int, episode: int, seed: str) -> Optional[Dict[str, Any]]:
    params = {
        "title": meta.get("title") or "",
        "mediaType": "TV Series" if is_tv else "Movie",
        "year": meta.get("year") or "",
        "tmdbId": tmdb_id,
        "imdbId": meta.get("imdb") or "",
        "enc": "2",
        "seed": seed,
    }
    if is_tv:
        params["seasonId"] = str(int(season))
        params["episodeId"] = str(int(episode))
    query = "&".join(f"{key}={quote(str(value or ''), safe='')}" for key, value in params.items())
    url = f"{base.rstrip('/')}/{server}/sources-with-title?{query}"
    try:
        response = http_client.get(url, headers=_headers(), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[VIDEASY] {server} fail: {type(exc).__name__}", flush=True)
        return None
    if response.status_code != 200:
        print(f"[VIDEASY] {server} http {response.status_code}", flush=True)
        return None
    blob = (response.text or "").strip()
    if len(blob) < 20 or blob.startswith("<"):
        return None
    return _decode(blob, seed, tmdb_id)


def _resolve(content_id: str, *, is_tv: bool, season: int, episode: int) -> Dict[str, Any]:
    tmdb = BaseProvider.tmdb_id(content_id)
    if not tmdb:
        return empty_result("videasy", error="videasy_needs_tmdb")
    meta = _meta(tmdb, is_tv)
    if not meta.get("title"):
        return empty_result("videasy", error="videasy_tmdb_fail")
    seed = os.environ.get("VIDEASY_SEED", "").strip() or _seed(tmdb)
    if not seed:
        return empty_result("videasy", error="videasy_no_seed", ref_url=f"{_ORIGIN}/")
    base = (os.environ.get("VIDEASY_BASE") or _BASE).strip()

    def try_server(server: str) -> Optional[List[Dict[str, str]]]:
        payload = _query(base, server, tmdb, meta, is_tv=is_tv, season=season,
                         episode=episode, seed=seed)
        sources = _sources(payload)
        return sources or None

    # Los servidores se suman en paralelo: cada uno trae sus propias fuentes.
    urls: List[str] = []
    primary: Optional[Dict[str, str]] = None
    with closing(discovery.results(try_server, _SERVERS, limit=3)) as results:
        for sources in results:
            for item in sources or ():
                if item["url"] not in urls:
                    urls.append(item["url"])
            primary = primary or (sources[0] if sources else None)
    if not primary or not urls:
        return empty_result("videasy", error="videasy_no_streams", ref_url=f"{_ORIGIN}/")
    print(f"[VIDEASY] OK n={len(urls)} type={_stream_type(primary['url'], primary['type'])}", flush=True)
    return ok_result(
        "videasy",
        primary["url"],
        stream_type=_stream_type(primary["url"], primary["type"]),
        candidates=urls,
        ref_url=f"{_ORIGIN}/",
    )


class VideasyProvider(BaseProvider):
    name = "videasy"
    langs = ("en",)

    def __init__(self) -> None:
        self.lookup_timeout = 20.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False, season=1, episode=1)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=int(season), episode=int(episode))
