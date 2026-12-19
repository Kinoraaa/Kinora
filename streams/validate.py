"""
Validación de streams antes de devolverlos al player.

- Manifiesto HLS debe empezar por #EXTM3U
- Descarta señuelos (1–2 segmentos muy cortos)
- MP4: HEAD/Range bytes=0-1 debe responder 200/206
"""
from __future__ import annotations

import os
import re
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from streams.cancel import check as _cancel_check
from streams.concurrent_lookup import probes
from streams.http_client import browser_headers, get

# Errores tipados
ERR_DEAD = "dead_file"
ERR_DECOY = "decoy_playlist"
ERR_NOT_M3U = "not_m3u8"
ERR_BLOCKED = "ProviderBlocked"
ERR_DOWN = "ProviderDown"
ERR_TIMEOUT = "ProviderDown"
ERR_NO_CORS_HINT = "needs_proxy"  # informativo


@dataclass
class MediaProbe:
    duration: Optional[float] = None
    hls_checked: bool = False


def _ref_headers(ref: str) -> dict:
    h = browser_headers(Accept="*/*")
    if ref:
        h["Referer"] = ref
        try:
            p = urlparse(ref)
            h["Origin"] = f"{p.scheme}://{p.netloc}"
        except Exception:
            pass
    return h


# ── Salud por host (circuito) ─────────────────────────────────────
# Un host que devuelve 403/5xx/timeout 3 veces seguidas se considera caído
# durante HOST_DOWN_TTL y se evita sin gastar latencia. Sustituye al
# health-check persistido por una versión en memoria (no hay BD en el proyecto).
_HOST_DOWN_TTL = float(os.environ.get("STREAM_HOST_DOWN_TTL", "600"))
_HOST_FAILS: Dict[str, Tuple[int, float]] = {}
_HOST_LOCK = threading.Lock()


def _host_key(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def host_is_down(url: str) -> bool:
    h = _host_key(url)
    if not h:
        return False
    with _HOST_LOCK:
        fails, until = _HOST_FAILS.get(h, (0, 0.0))
        if until and until > time.time():
            return True
        if until:
            _HOST_FAILS.pop(h, None)
    return False


def _mark_host(url: str, ok: bool) -> None:
    h = _host_key(url)
    if not h:
        return
    with _HOST_LOCK:
        if ok:
            _HOST_FAILS.pop(h, None)
            return
        fails = _HOST_FAILS.get(h, (0, 0.0))[0] + 1
        until = time.time() + _HOST_DOWN_TTL if fails >= 3 else 0.0
        _HOST_FAILS[h] = (fails, until)
        if until:
            print(f"[validate] host DOWN {h} {int(_HOST_DOWN_TTL)}s", flush=True)



# Hosts / URLs que NUNCA son contenido real (demos de CDN, placeholders)
_BAD_STREAM_MARKERS = (
    "test-streams.mux.dev",
    "mux.dev/x36",
    "teststream",
    "example.com",
    "example.org",
    "example.net",
    "placeholder",
    "about:blank",
    "127.0.0.1",
    "localhost",
    "0.0.0.0",
    # hosts que en la VM salen "OK" y luego 403 / dead
    "onlinecoachingacademy.site",
    "brightpathsignals.com",
    "bcdn.hakunaymatata.com",
    "dustyroseapothecary.space",
)


def is_bad_stream_url(url: str, stream_type: str = "") -> bool:
    u = (url or "").lower()
    # MPEG-TS progresivo por HTTP simple (TeleLatino): su CDN no tiene TLS.
    # Solo se abre la puerta a ese tipo; el resto sigue exigiendo https.
    if u.startswith("http://") and (stream_type or "").lower() == "ts":
        return any(m in u for m in _BAD_STREAM_MARKERS)
    if not u.startswith("https://"):
        return True
    return any(m in u for m in _BAD_STREAM_MARKERS)


def _auto_ref_for_stream(url: str, ref: str = "") -> str:
    """CDN que exige Referer del propio hoster: forzar siempre.

    Si pasamos referer de monoschinos/animeav1, mp4upload responde 403.
    """
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if "mp4upload" in host:
        return "https://www.mp4upload.com/"
    if any(x in host for x in ("streamwish", "swishsrv", "streamhg", "ahvsh")):
        return "https://streamwish.to/"
    if any(x in host for x in ("filemoon", "bysekoze")):
        return "https://filemoon.sx/"
    if "mixdrop" in host or "mxdcontent" in host:
        return "https://mixdrop.ag/"
    if "voe" in host:
        return "https://voe.sx/"
    if any(x in host for x in ("luluvdo", "luluvid", "lulustream")):
        return "https://luluvdo.com/"
    return ref or ""


def validate_stream(
    url: str,
    *,
    stream_type: str = "hls",
    ref: str = "",
    timeout: float = 6,
    probe: Optional[MediaProbe] = None,
    headers: Optional[dict] = None,
) -> Tuple[bool, Optional[str]]:

    """
    Realiza probe de verificación real (2 bytes) antes de devolver la URL al front.
    Returns (ok, error_code).
    """
    _cancel_check()
    st = (stream_type or "hls").lower()
    plain_http = st == "ts" and (url or "").startswith("http://")
    if not url or not (url.startswith("https://") or plain_http):
        return False, ERR_DEAD
    if is_bad_stream_url(url, st):
        return False, ERR_DECOY
    if host_is_down(url):
        return False, ERR_DOWN

    ref = _auto_ref_for_stream(url, ref)
    request_headers = _ref_headers(ref)
    if isinstance(headers, dict):
        request_headers.update({k: v for k, v in headers.items() if isinstance(k, str) and isinstance(v, str) and v})

    try:
        if st == "mp4" or url.lower().split("?")[0].endswith(".mp4"):
            return _validate_mp4(url, request_headers, timeout)
        if st == "ts" or url.lower().split("?")[0].endswith(".ts"):
            return _validate_ts(url, request_headers, timeout)
        return _validate_hls(url, request_headers, timeout, probe)
    except Exception as exc:
        msg = str(exc).lower()
        if "timed out" in msg or "timeout" in msg:
            return False, ERR_DOWN
        if "403" in msg or "cloudflare" in msg or "just a moment" in msg:
            return False, ERR_BLOCKED
        return False, ERR_DEAD


def _probe_bytes(
    url: str, headers: dict, timeout: float, *, use_range: bool = True
) -> Tuple[bool, Optional[str]]:
    """Probe real GET con Range: bytes=0-1 y lectura acotada.

    stream=True es obligatorio: si el CDN ignora Range, con una GET normal se
    descarga el archivo entero antes de responder.

    Algunos CDN cortan la conexión si llega Range (Rumble, que sirve el segmento
    como trozo de un .tar con `r_range=` en el query: cinebel, dic-2026). El
    reproductor no manda Range en los segmentos HLS, así que se reintenta una
    vez sin él leyendo solo el primer trozo.
    """
    hdrs = dict(headers)
    if use_range:
        hdrs["Range"] = "bytes=0-1"
    r = None
    try:
        r = get(url, headers=hdrs, timeout=timeout, stream=True)
        code = getattr(r, "status_code", 0)
        if code in (200, 206):
            data = b""
            try:
                for chunk in r.iter_content(chunk_size=1024):
                    _cancel_check()
                    if chunk:
                        data = chunk[:2]
                        break
            except Exception:
                data = b""
            if data:
                _mark_host(url, True)
                return True, None
            return False, ERR_DEAD
        if code in (401, 403, 429):
            _mark_host(url, False)
            return False, ERR_BLOCKED
        if code >= 500:
            _mark_host(url, False)
            return False, ERR_DOWN
        return False, ERR_DEAD
    except Exception as exc:
        msg = str(exc).lower()
        if "timeout" in msg or "timed out" in msg:
            _mark_host(url, False)
            return False, ERR_DOWN
        retry_without_range = use_range
    finally:
        if r is not None:
            try:
                r.close()
            except Exception:
                pass
    if retry_without_range:
        return _probe_bytes(url, headers, timeout, use_range=False)
    return False, ERR_DEAD


def validate_candidates(
    urls: List[str],
    *,
    stream_type: str = "hls",
    ref: str = "",
    timeout: float = 6,
    workers: int = 4,
) -> List[str]:
    """Valida en paralelo y devuelve las URLs válidas en el orden original."""
    unique = [u for u in dict.fromkeys(urls or []) if u]
    if not unique:
        return []
    if len(unique) == 1:
        ok, _ = validate_stream(unique[0], stream_type=stream_type, ref=ref, timeout=timeout)
        return unique if ok else []

    def probe(url):
        try:
            ok, error = validate_stream(url, stream_type=stream_type, ref=ref, timeout=timeout)
        except Exception:
            ok, error = False, ERR_DEAD
        return url, ok, error

    valid = set()
    with closing(probes.results(probe, unique, limit=max(1, workers))) as results:
        for u, ok, verr in results:
            if ok:
                valid.add(u)
            else:
                print(f"[validate] discard {verr} {u[:70]}", flush=True)
    return [u for u in unique if u in valid]


def _validate_mp4(url: str, headers: dict, timeout: float) -> Tuple[bool, Optional[str]]:
    return _probe_bytes(url, headers, timeout)


def _validate_ts(url: str, headers: dict, timeout: float) -> Tuple[bool, Optional[str]]:
    """Archivo MPEG-TS progresivo: primer byte 0x47 (paquete TS de 188 B).

    Un HTML de error o un MP4 no empiezan por 0x47, así que sirve de guardia
    contra el archivo señuelo.
    """
    hdrs = dict(headers)
    hdrs["Range"] = "bytes=0-187"
    r = None
    try:
        r = get(url, headers=hdrs, timeout=timeout, stream=True)
        code = getattr(r, "status_code", 0)
        if code not in (200, 206):
            if code in (401, 403, 429):
                _mark_host(url, False)
                return False, ERR_BLOCKED
            if code >= 500:
                _mark_host(url, False)
                return False, ERR_DOWN
            _mark_host(url, False)
            return False, ERR_DEAD
        first = b""
        try:
            for chunk in r.iter_content(chunk_size=188):
                _cancel_check()
                if chunk:
                    first = chunk[:1]
                    break
        except Exception:
            first = b""
        if first != b"\x47":
            _mark_host(url, False)
            return False, ERR_DECOY
        _mark_host(url, True)
        return True, None
    except Exception as exc:
        msg = str(exc).lower()
        if "timeout" in msg or "timed out" in msg:
            _mark_host(url, False)
            return False, ERR_DOWN
        return False, ERR_DEAD
    finally:
        if r is not None:
            try:
                r.close()
            except Exception:
                pass


def _load_playlist(url: str, headers: dict, timeout: float) -> Tuple[str, str, Optional[str]]:
    try:
        with closing(get(url, headers=headers, timeout=timeout)) as r:
            code = getattr(r, "status_code", 0)
            playlist = getattr(r, "text", None) or ""
            final_url = getattr(r, "url", None)
    except Exception as exc:
        return "", url, ERR_DOWN if re.search("timeout|timed out", str(exc), re.I) else ERR_DEAD
    sample = playlist[:8000].lower()
    if code in (401, 403, 429) or "just a moment" in sample or "cf-browser" in sample:
        _mark_host(url, False)
        return "", url, ERR_BLOCKED
    if code >= 500:
        _mark_host(url, False)
        return "", url, ERR_DOWN
    if code >= 400:
        return "", url, ERR_DEAD
    if not playlist.lstrip().startswith("#EXTM3U"):
        return "", url, ERR_NOT_M3U
    return playlist, final_url if isinstance(final_url, str) and final_url else url, None


def _first_uri(playlist: str) -> str:
    """Primera URI real del manifiesto.

    Sin recortar a 8 KB: un master con muchos idiomas de audio (vixsrc en
    series trae ~35 #EXT-X-MEDIA) coloca la primera variante pasados los
    8700 caracteres y se leía como "no es m3u8".
    """
    return next((line for row in playlist.splitlines() if (line := row.strip())
                 and not line.startswith("#")), "")


def inherit_parent_query(child: str, parent: str) -> str:
    """Hereda el query del manifiesto padre si el hijo es ruta relativa sin él.

    Los CDN con token en la URL (vidsrc/ythd/hnembed, vixsrc) exigen
    `?token=…` también en las playlists hijas, que vienen como `/pl/<id>/<hash>`.
    urljoin descarta el query al resolver la ruta relativa y el CDN responde
    403. Solo se hereda dentro del mismo host para no filtrar el token.
    """
    if not parent:
        return child
    try:
        parent_parts = urlparse(parent)
        child_parts = urlparse(child)
    except ValueError:
        return child
    if (
        not parent_parts.query
        or child_parts.query
        or (parent_parts.hostname or "") != (child_parts.hostname or "")
        # OK.ru firma la variante en la ruta (/expires/…/sig/…); con el query del
        # master (`cmd=videoPlayerCdn`) el CDN devuelve otra vez el master.
        or "/sig/" in child_parts.path
    ):
        return child
    return child_parts._replace(query=parent_parts.query).geturl()


def _validate_hls(
    url: str, headers: dict, timeout: float, probe: Optional[MediaProbe] = None
) -> Tuple[bool, Optional[str]]:
    playlist, base_url, error = _load_playlist(url, headers, timeout)
    if error:
        return False, error
    uri = _first_uri(playlist)
    if not uri:
        return False, ERR_NOT_M3U

    target = inherit_parent_query(urljoin(base_url, uri), base_url)
    is_master = "#EXT-X-STREAM-INF:" in playlist
    if is_master:
        # El GET completo sustituye el Range de la variante y sirve al guardia de metraje.
        variant_url = target
        playlist, variant_base, error = _load_playlist(variant_url, headers, timeout)
        if error:
            return False, error
        segment = _first_uri(playlist)
        if not segment:
            return False, ERR_NOT_M3U
        # Sin esto un master pasaba aunque el video no arrancara: PelisPlus
        # (swishsrv → tiktokcdn) servía Intensamente 2 con los dos primeros
        # segmentos en 404 y el player se quedaba cargando antes de cambiar.
        target = inherit_parent_query(urljoin(variant_base, segment), variant_base)

    durations = [float(value) for value in re.findall(r"#EXTINF:(\d+(?:\.\d+)?)", playlist[:1_000_000])]
    if durations and len(durations) <= 2 and sum(durations) < 12:
        return False, ERR_DECOY
    if is_master and not durations and "#EXT-X-PART:" not in playlist:
        return False, ERR_NOT_M3U
    if is_master:
        _mark_host(variant_url, True)
    ok, error = _probe_bytes(target, headers, timeout)
    if not ok:
        return False, error
    if probe is not None:
        probe.hls_checked = True
        if durations and len(playlist) <= 1_000_000:
            probe.duration = sum(durations)

    _mark_host(url, True)
    return True, None
