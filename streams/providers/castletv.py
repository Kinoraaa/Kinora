"""
Provider EN: CastleTV (API de la app Android «Castle», api.hlowb.com).

Portado de TMDB-Embed-API (`providers/castletv.js`, MIT, © 2025 Inside4ndroid).

Flujo:
  1) GET  /v0.1/system/getSecurityKey/1                 -> clave (base64)
  2) GET  /film-api/v1.1.0/movie/searchByKeyword        -> filas cifradas
  3) GET  /film-api/v1.9.9/movie?movieId=…              -> ficha (temporadas, episodios, pistas)
  4) POST /film-api/v2.0.1/movie/getVideo2              -> videoUrl / videos[] por idioma

Las respuestas van en AES-128-CBC con clave = IV = (clave base64 decodificada +
"T!BgJB")[:16]. Los ids de 16+ dígitos se pasan a texto antes de `json.loads`
para que no pierdan precisión (mismo truco que el original).

Diferencias con el original: el título se valida contra todas las variantes de
TMDB (`titles_for` + `pick_search_result`) en vez de quedarse con la primera
fila, y solo se sirve la pista **inglesa**: muchos títulos solo traen hindi o
tamil (Oppenheimer, dic-2026) y no deben salir como audio inglés.

Verificado desde la VM (dic-2026): playlists m3u8 en img1.*.com con 206.
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, urljoin

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from streams import http_client
from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import pick_search_result

_BASE = "https://api.hlowb.com"
_PKG = "com.external.castle"
_CHANNEL = "IndiaA"
_CLIENT = "1"
_LANG = "en-US"
_APK_SIGN = "ED0955EB04E67A1D9F3305B95454FED485261475"
_HEADERS = {
    "User-Agent": "okhttp/4.9.3",
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": _BASE,
}
_TIMEOUT = 12.0
_KEY_TTL = 600.0
_SERIES, _MOVIE = 1, 2  # `movieType` de Castle
_BIG_INT = re.compile(r"([:{\[,]\s*)(\d{16,})")
_key_lock = threading.Lock()
_key_cache: Dict[str, Any] = {"value": "", "at": 0.0}


def decrypt(cipher_text: str, security_key: str) -> Any:
    key = (base64.b64decode(security_key) + b"T!BgJB")[:16].ljust(16, b"\0")
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key)).decryptor()
    raw = decryptor.update(base64.b64decode(cipher_text)) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    text = (unpadder.update(raw) + unpadder.finalize()).decode("utf-8")
    return json.loads(_BIG_INT.sub(r'\1"\2"', text))


def _unwrap(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict) and isinstance(obj.get("data"), dict):
        return obj["data"]
    return obj if isinstance(obj, dict) else {}


def _cipher(response) -> str:
    text = (response.text or "").strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        return text
    if isinstance(parsed, dict) and isinstance(parsed.get("data"), str):
        return parsed["data"].strip()
    return text


def _query(**extra: Any) -> str:
    return urlencode({"channel": _CHANNEL, "clientType": _CLIENT, "lang": _LANG, **extra})


def _security_key(force: bool = False) -> str:
    with _key_lock:
        if not force and _key_cache["value"] and time.monotonic() - _key_cache["at"] < _KEY_TTL:
            return _key_cache["value"]
    response = http_client.get(
        f"{_BASE}/v0.1/system/getSecurityKey/1?{_query()}", headers=_HEADERS, timeout=_TIMEOUT,
    )
    data = response.json() if response.status_code == 200 else {}
    value = str(data.get("data") or "") if isinstance(data, dict) and data.get("code") == 200 else ""
    if value:
        with _key_lock:
            _key_cache.update(value=value, at=time.monotonic())
    return value


def _get(path: str, key: str, **params: Any) -> Dict[str, Any]:
    response = http_client.get(f"{_BASE}{path}?{_query(**params)}", headers=_HEADERS, timeout=_TIMEOUT)
    if response.status_code != 200:
        raise ValueError(f"http_{response.status_code}")
    return _unwrap(decrypt(_cipher(response), key))


def _video(key: str, movie_id: str, episode_id: str, language_id: str, resolution: int) -> Dict[str, Any]:
    body = {
        "mode": "1", "appMarket": "GuanWang", "clientType": _CLIENT, "woolUser": "false",
        "apkSignKey": _APK_SIGN, "androidVersion": "13", "movieId": movie_id, "episodeId": episode_id,
        "languageId": language_id, "isNewUser": "true", "resolution": str(resolution), "packageName": _PKG,
    }
    response = http_client.post(
        f"{_BASE}/film-api/v2.0.1/movie/getVideo2?{_query(packageName=_PKG)}",
        data=json.dumps(body).encode(),
        headers={**_HEADERS, "Content-Type": "application/json"},
        timeout=_TIMEOUT,
    )
    if response.status_code != 200:
        raise ValueError(f"http_{response.status_code}")
    return _unwrap(decrypt(_cipher(response), key))


def _year(row: Dict[str, Any]) -> Optional[int]:
    try:
        return datetime.fromtimestamp(int(row.get("publishTime")) / 1000, tz=timezone.utc).year
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def pick_row(rows: List[Dict[str, Any]], titles, *, is_tv: bool) -> Optional[Dict[str, Any]]:
    """Fila de Castle que corresponde al título de TMDB (tipo correcto y año ±1 en películas).

    En series `publishTime` es el de la temporada más reciente, así que no se usa.
    """
    wanted = _SERIES if is_tv else _MOVIE
    by_slug = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("movieType") != wanted or not row.get("id"):
            continue
        name = BaseProvider.slug(str(row.get("title") or ""))
        year = None if is_tv else _year(row)
        if name:
            by_slug.setdefault(f"/{name}" + (f"-{year}" if year else ""), row)
    year = None if is_tv else getattr(titles, "year", None)
    best = pick_search_result(titles, list(by_slug), year=year) if by_slug else None
    return by_slug.get(best) if best else None


def _english_track(episode: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for track in episode.get("tracks") or []:
        if isinstance(track, dict) and str(track.get("abbreviate") or "").lower() == "en" and track.get("languageId"):
            return track
    return None


# Tipos de flujo de audio en la PMT de MPEG-TS (MP3, AAC, AC-3, E-AC-3…).
_TS_AUDIO = {0x03, 0x04, 0x0F, 0x11, 0x81, 0x87}
_TS_PACKET = 188


def ts_audio_languages(data: bytes) -> Optional[List[str]]:
    """Idiomas de las pistas de audio, en el orden de la PMT (el que suena primero).

    None si no es MPEG-TS o no aparece la PMT. "und" = pista sin etiqueta.
    """
    if len(data) < _TS_PACKET or data[0] != 0x47:
        return None
    pmt_pid = None
    for offset in range(0, len(data) - _TS_PACKET + 1, _TS_PACKET):
        packet = data[offset:offset + _TS_PACKET]
        if packet[0] != 0x47 or not packet[1] & 0x40:
            continue
        pid = ((packet[1] & 0x1F) << 8) | packet[2]
        start = 4 + (1 + packet[4] if (packet[3] >> 4) & 0x2 else 0)
        if start >= _TS_PACKET:
            continue
        section = packet[start + 1 + packet[start]:]
        if len(section) < 12:
            continue
        end = min(len(section), 3 + (((section[1] & 0x0F) << 8) | section[2]) - 4)
        if pid == 0 and section[0] == 0x00:
            for i in range(8, end - 3, 4):
                if (section[i] << 8) | section[i + 1]:
                    pmt_pid = ((section[i + 2] & 0x1F) << 8) | section[i + 3]
                    break
        elif pid == pmt_pid and section[0] == 0x02:
            langs = []
            i = 12 + (((section[10] & 0x0F) << 8) | section[11])
            while i + 5 <= end:
                stream_type = section[i]
                info_len = ((section[i + 3] & 0x0F) << 8) | section[i + 4]
                descriptors = section[i + 5:i + 5 + info_len]
                lang, ac3, j = "und", False, 0
                while j + 2 <= len(descriptors):
                    tag, size = descriptors[j], descriptors[j + 1]
                    if tag == 0x0A and size >= 3:
                        lang = descriptors[j + 2:j + 5].decode("latin-1").lower()
                    ac3 = ac3 or tag in (0x6A, 0x7A)
                    j += 2 + size
                if stream_type in _TS_AUDIO or (stream_type == 0x06 and ac3):
                    langs.append(lang)
                i += 5 + info_len
            return langs
    return None


def _first_audio(playlist_url: str) -> Optional[List[str]]:
    """Lee la PMT del primer segmento (unos KB) para saber qué audio suena primero."""
    try:
        url = playlist_url
        for _ in range(2):  # master → variante → segmento
            body = http_client.get(url, headers={"User-Agent": _HEADERS["User-Agent"]}, timeout=_TIMEOUT).text or ""
            line = next((l.strip() for l in body.splitlines() if l.strip() and not l.startswith("#")), "")
            if not line:
                return None
            url = urljoin(url, line)
            if "#EXT-X-STREAM-INF" not in body:
                break
        response = http_client.get(
            url, headers={"User-Agent": _HEADERS["User-Agent"], "Range": f"bytes=0-{_TS_PACKET * 400 - 1}"},
            timeout=_TIMEOUT,
        )
        return ts_audio_languages(response.content[:_TS_PACKET * 400])
    except Exception as exc:  # noqa: BLE001 - sin comprobación no se sirve
        print(f"[CASTLETV] audio check fail: {type(exc).__name__}", flush=True)
        return None


def english_audio(langs: Optional[List[str]], *, individual: bool) -> bool:
    """El navegador reproduce la primera pista: tiene que ser inglés.

    Sin etiqueta ("und") solo se acepta si el video es exclusivo de la pista
    inglesa; en los compartidos Castle mezcla hindi + inglés (Breaking Bad).
    """
    if not langs:
        return False
    first = langs[0]
    return first in ("eng", "en") or (first == "und" and individual and len(langs) == 1)


def _urls(data: Dict[str, Any]) -> List[str]:
    found = [str(v.get("url") or "") for v in data.get("videos") or [] if isinstance(v, dict)]
    found.append(str(data.get("videoUrl") or ""))
    out: List[str] = []
    for url in found:
        if url.startswith("https://") and url not in out:
            out.append(url)
    return out


def _resolve(tmdb: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[CASTLETV] resolve {label}", flush=True)
    titles = BaseProvider.titles(tmdb, is_tv=is_tv)
    if not titles:
        return empty_result("castletv", error="castletv_needs_title")
    try:
        key = _security_key()
        if not key:
            return empty_result("castletv", error="castletv_key")
        rows: List[Dict[str, Any]] = []
        # Castle cataloga con el título original/inglés: va primero.
        queries = dict.fromkeys(t for t in (getattr(titles, "original_title", ""), *titles) if t)
        for query in list(queries)[:3]:
            found = _get("/film-api/v1.1.0/movie/searchByKeyword", key, keyword=query, mode=1,
                         packageName=_PKG, page=1, size=30).get("rows") or []
            rows.extend(found)
            row = pick_row(rows, titles, is_tv=is_tv)
            if row:
                break
        else:
            row = None
        if not row:
            return empty_result("castletv", error="castletv_not_found")
        movie_id = str(row["id"])
        details = _get("/film-api/v1.9.9/movie", key, movieId=movie_id, packageName=_PKG)
        if is_tv:
            entry = next((s for s in details.get("seasons") or [] if isinstance(s, dict) and s.get("number") == season), None)
            if not entry or not entry.get("movieId"):
                return empty_result("castletv", error="castletv_no_season")
            if str(entry["movieId"]) != movie_id:
                movie_id = str(entry["movieId"])
                details = _get("/film-api/v1.9.9/movie", key, movieId=movie_id, packageName=_PKG)
        episodes = [e for e in details.get("episodes") or [] if isinstance(e, dict) and e.get("id")]
        chosen = next((e for e in episodes if e.get("number") == episode), None) if is_tv else (episodes or [None])[0]
        if not chosen:
            return empty_result("castletv", error="castletv_no_episode")
        track = _english_track(chosen)
        if not track:
            return empty_result("castletv", error="castletv_no_english")
        urls: List[str] = []
        for resolution in (3, 2):  # 1080p y 720p; el proxy ya recorta a 1080p
            for url in _urls(_video(key, movie_id, str(chosen["id"]), str(track["languageId"]), resolution)):
                if url not in urls:
                    urls.append(url)
            if urls:
                break
    except (ValueError, KeyError, TypeError) as exc:
        print(f"[CASTLETV] fail: {type(exc).__name__}: {str(exc)[:60]}", flush=True)
        return empty_result("castletv", error="castletv_api")
    if not urls:
        return empty_result("castletv", error="castletv_no_stream")
    langs = _first_audio(urls[0])
    if not english_audio(langs, individual=track.get("existIndividualVideo") is True):
        print(f"[CASTLETV] audio no inglés primero: {langs}", flush=True)
        return empty_result("castletv", error="castletv_audio_not_english")
    print(f"[CASTLETV] OK streams={len(urls)}", flush=True)
    return ok_result("castletv", urls[0], stream_type="hls", candidates=urls, lang="en")


class CastleTvProvider(BaseProvider):
    name = "castletv"
    langs = ("en",)
    lookup_timeout = 20.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="castletv_needs_tmdb")
        return _resolve(tmdb, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="castletv_needs_tmdb")
        return _resolve(tmdb, is_tv=True, season=season, episode=episode)
