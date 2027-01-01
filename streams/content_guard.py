"""Descarta streams que no son el titulo pedido.

Algunos hosters (playlatinsrc / mixdrop sobre todo) devuelven a veces el
archivo de otra pelicula: el enlace responde 206 y el player lo reproduce, asi
que el usuario ve "Amelie" y en pantalla sale un film de los anos 60.

La senal barata y fiable que tenemos es la duracion: TMDB publica el metraje
del titulo y el mp4/HLS declara la suya. Si se separan mucho, el archivo no es
el que se pidio. Se aplica solo a peliculas: un episodio de serie puede durar
bastante menos que la media de TMDB sin ser otro contenido.

Si algo falla (sin clave de TMDB, CDN que no responde, formato raro) se deja
pasar el stream: el guardia nunca debe romper una reproduccion que funcionaba.
"""
from __future__ import annotations

import os
import re
import struct
import threading
import time
from typing import Dict, Optional, Tuple
from urllib.parse import urljoin

from streams import quality, tmdb_metadata
from streams.cancel import check as _cancel_check
from streams.http_client import get
from streams.stream_type import stream_type_for
from streams.validate import MAX_PLAYLIST_BYTES, read_playlist_body, stream_request_headers

# Diferencia tolerada entre duracion real y metraje de TMDB: creditos, montajes
# distintos y remasterizaciones mueven minutos, no medias horas.
_MIN_SLACK = 300.0
_SLACK_RATIO = 0.12

_VERDICT_CACHE: Dict[Tuple[str, str, str, str], Tuple[float, bool, str, Optional[float]]] = {}
_LOCK = threading.Lock()
_VERDICT_TTL = 600.0


def enabled() -> bool:
    return (os.environ.get("STREAM_CONTENT_GUARD") or "1").lower() not in (
        "0",
        "false",
        "no",
    )


def tmdb_runtime(tmdb_id: str, is_tv: bool = False) -> Optional[float]:
    """Metraje en segundos segun TMDB, o None si no se puede saber."""
    data = tmdb_metadata.details(tmdb_id, "tv" if is_tv else "movie")
    minutes = data.get("runtime")
    if not minutes:
        minutes = next(iter(data.get("episode_run_time") or ()), None)
    return float(minutes) * 60.0 if isinstance(minutes, (int, float)) and minutes > 0 else None


def _read_range(url: str, ref: str, start: int, end: int, timeout: float) -> bytes:
    """Bytes [start, end] del archivo, leyendo como mucho lo pedido.

    Con stream=True, curl_cffi deja `.content` vacio: hay que iterar el cuerpo.
    Por eso el guardia veia todos los mp4 como ILEGIBLE y los dejaba pasar.
    """
    h = stream_request_headers(url, ref)
    h["Range"] = f"bytes={start}-{end}"
    want = end - start + 1
    r = get(url, headers=h, timeout=timeout, stream=True)
    try:
        if getattr(r, "status_code", 0) not in (200, 206):
            return b""
        if getattr(r, "status_code", 0) == 200 and start > 0:
            # El CDN ignora Range: no descargar la pelicula entera.
            return b""
        buf = bytearray()
        for chunk in r.iter_content(chunk_size=65536):
            _cancel_check()
            if chunk:
                buf.extend(chunk)
                if len(buf) >= want:
                    break
        return bytes(buf[:want])
    finally:
        try:
            r.close()
        except Exception:
            pass


def _mvhd_duration(data: bytes) -> Optional[float]:
    idx = data.find(b"mvhd")
    if idx < 0 or len(data) < idx + 36:
        return None
    # 'mvhd' | version(1) + flags(3) | creation | modification | timescale | duration
    version = data[idx + 4]
    try:
        if version == 1:
            timescale, duration = struct.unpack(">IQ", data[idx + 24 : idx + 36])
        else:
            timescale, duration = struct.unpack(">II", data[idx + 16 : idx + 24])
    except struct.error:
        return None
    if not timescale:
        return None
    return float(duration) / float(timescale)


def _tkhd_height(data: bytes) -> int:
    """Calidad de la primera pista con imagen que salga en el comienzo de 'moov'."""
    idx = data.find(b"tkhd")
    while idx >= 0:
        # Ancho y alto (16.16) cierran la caja: 76 bytes tras la versión, 88 en la 1.
        at = idx + 4 + (88 if data[idx + 4:idx + 5] == b"\x01" else 76)
        if len(data) < at + 8:
            return 0
        width, height = (value >> 16 for value in struct.unpack(">II", data[at : at + 8]))
        if width and height:
            return quality.step(width, height)
        idx = data.find(b"tkhd", idx + 4)
    return 0


def _mp4_duration(url: str, ref: str, timeout: float) -> Optional[float]:
    """Recorre las cajas de primer nivel hasta 'moov' y lee su 'mvhd'.

    'moov' puede ir al principio (faststart) o detras del 'mdat' (al final);
    saltando de caja en caja se llega en pocas peticiones pequenas.
    """
    deadline = time.time() + timeout * 2
    try:
        pos = 0
        for _ in range(12):
            left = deadline - time.time()
            if left <= 0:
                return None
            head = _read_range(url, ref, pos, pos + 15, min(timeout, left))
            if len(head) < 8:
                return None
            size, kind = struct.unpack(">I4s", head[:8])
            header = 8
            if size == 1:
                if len(head) < 16:
                    return None
                size = struct.unpack(">Q", head[8:16])[0]
                header = 16
            if kind == b"moov":
                # mvhd es el primer hijo de moov: basta con leer su comienzo.
                body = _read_range(url, ref, pos, pos + header + 511, min(timeout, left))
                # La resolución suele ir en esos mismos bytes: no cuesta otra petición.
                quality.remember(url, _tkhd_height(body))
                return _mvhd_duration(body)
            if size < header:
                return None
            pos += size
    except Exception:
        return None
    return None


def _read_playlist(url: str, headers: dict, timeout: float) -> str:
    """Texto de la playlist; "" si no lo es o pasa del tope, sin leer el resto."""
    r = get(url, headers=headers, timeout=timeout, stream=True)
    try:
        text = read_playlist_body(r)
        return "" if len(text) >= MAX_PLAYLIST_BYTES else text
    finally:
        try:
            r.close()
        except Exception:
            pass


def _hls_duration(url: str, ref: str, timeout: float) -> Optional[float]:
    h = stream_request_headers(url, ref)

    def _fetch(target: str) -> str:
        try:
            return _read_playlist(target, h, timeout)
        except Exception:
            return ""

    playlist = _fetch(url)
    if not playlist.lstrip().startswith("#EXTM3U"):
        return None
    if "#EXTINF" not in playlist:
        # Master: la duracion esta en la primera variante.
        for line in playlist.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                playlist = _fetch(urljoin(url, line))
                break
    durs = [float(x) for x in re.findall(r"#EXTINF:([\d.]+)", playlist)]
    if not durs:
        return None
    return float(sum(durs))


def tmdb_imdb(cid: str) -> str:
    """IMDb (tt…) de una película según TMDB; "" si no se sabe."""
    return str(tmdb_metadata.details(cid, "movie").get("imdb_id") or "")


def probe_duration(
    url: str, stream_type: str = "hls", ref: str = "", timeout: float = 8
) -> Optional[float]:
    st = stream_type_for(url, stream_type)
    if st == "mp4":
        return _mp4_duration(url, ref, timeout)
    if st in ("hls", "m3u8") or ".m3u8" in url.lower():
        return _hls_duration(url, ref, timeout)
    return None


def measure_mp4(url: str, ref: str = "", timeout: float = 1.5) -> int:
    """Calidad de un MP4 que nadie declara; 0 si no se pudo leer a tiempo."""
    if not quality.measured(url):
        _mp4_duration(url, ref, timeout)
    return quality.measured(url)


def duration_matches(found: Optional[float], runtime: Optional[float]) -> bool:
    """True si el archivo puede ser el titulo (o si no hay datos para juzgar)."""
    if not runtime or runtime <= 0:
        return True
    if not found or found <= 0:
        return True
    slack = max(_MIN_SLACK, runtime * _SLACK_RATIO)
    return abs(found - runtime) <= slack


def check_stream(
    url: str,
    stream_type: str = "hls",
    ref: str = "",
    tmdb_id: str = "",
    is_tv: bool = False,
    validated_duration: Optional[float] = None,
    hls_checked: bool = False,
) -> Tuple[bool, str, Optional[float]]:
    """(ok, motivo, duracion_detectada). ok=True si no se puede comprobar."""
    if not enabled() or is_tv or not url:
        return True, "skip", None
    _cancel_check()
    now = time.time()
    cache_key = (url, tmdb_id, stream_type, ref)
    with _LOCK:
        hit = _VERDICT_CACHE.get(cache_key)
    if hit and now - hit[0] < _VERDICT_TTL:
        return hit[1], hit[2], hit[3]

    runtime = tmdb_runtime(tmdb_id, is_tv=False)
    if not runtime:
        why = "sin TMDB_API_KEY" if not tmdb_metadata.api_key() else "TMDB no respondio"
        print(f"[guard] tmdb={tmdb_id} sin metraje ({why}): se deja pasar {url[:60]}", flush=True)
        return True, "no_runtime", None
    found = validated_duration if hls_checked or validated_duration is not None else probe_duration(url, stream_type, ref)
    ok = duration_matches(found, runtime)
    reason = "ok" if ok else "wrong_file"
    if found is None:
        reason = "no_duration"
    print(
        f"[guard] tmdb={tmdb_id} tmdb={runtime:.0f}s archivo="
        f"{('%.0fs' % found) if found else 'ILEGIBLE'} -> "
        f"{'pasa' if ok else 'DESCARTADO'} ({reason}) {url[:60]}",
        flush=True,
    )
    with _LOCK:
        if len(_VERDICT_CACHE) > 1000:
            _VERDICT_CACHE.clear()
        _VERDICT_CACHE[cache_key] = (now, ok, reason, found)
    return ok, reason, found
