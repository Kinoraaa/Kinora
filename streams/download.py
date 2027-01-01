"""
Descarga del contenido que se está reproduciendo — /api/download.

El reproductor manda el mismo query firmado de /api/hls, así que el backend
vuelve a verificar la firma: solo se puede descargar algo que ya se sirvió y
el endpoint no se convierte en un proxy abierto.

  - MP4/WebM directos: se reenvía el cuerpo con Content-Disposition.
  - HLS: se arma un único archivo concatenando los segmentos (MPEG-TS, o MP4
    si la lista usa fMP4). Lo abren VLC, MPV, Smart TV y la mayoría de
    reproductores. Si la lista va cifrada con AES-128 se descifra segmento a
    segmento.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse

import requests

from streams.hls_local import (
    _UA,
    _host_ok,
    _is_playlist_url,
    _referer_for,
    _session_for,
    fetch_media,
)
from streams.playback_access import keep_alive, open_media

_CHUNK = 64 * 1024
_MAX_BYTES = int(os.environ.get("DOWNLOAD_MAX_BYTES", str(4 * 1024**3)))
_MAX_SEGMENTS = int(os.environ.get("DOWNLOAD_MAX_SEGMENTS", "6000"))
_PLAYLIST_LIMIT = 2 * 1024 * 1024

_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', re.I)
_UNSAFE = re.compile(r"[^\wÀ-ÿ\u0400-\u04FF\u0600-\u06FF\u0900-\u097F .()\-]+", re.UNICODE)


def _json(handler: Any, code: int, payload: Dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except Exception:
        pass


def _clean_name(raw: str) -> str:
    name = _UNSAFE.sub("", (raw or "").strip())
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:110] or "kinora"


def _ascii_name(name: str) -> str:
    out = name.encode("ascii", "ignore").decode("ascii").strip(" .")
    return out or "kinora"


def _headers_for(url: str, ref: str) -> Dict[str, str]:
    host = (urlparse(url).hostname or "").lower()
    ref_final = _referer_for(host, ref)
    headers = {
        "User-Agent": _UA,
        "Accept": "*/*",
        "Accept-Language": "es-419,es;q=0.9,en;q=0.8",
        "Referer": ref_final,
    }
    try:
        p = urlparse(ref_final)
        headers["Origin"] = f"{p.scheme}://{p.netloc}"
    except Exception:
        pass
    return headers


def _attrs(line: str) -> Dict[str, str]:
    return {k.upper(): v.strip().strip('"') for k, v in _ATTR_RE.findall(line)}


def _get_text(sess: requests.Session, url: str, headers: Dict[str, str]) -> Optional[str]:
    try:
        with fetch_media(sess.get, url, headers=headers, stream=True) as r:
            if r.status_code != 200:
                return None
            body = bytearray()
            for chunk in r.iter_content(chunk_size=_CHUNK):
                body.extend(chunk)
                if len(body) > _PLAYLIST_LIMIT:
                    return None
            return body.decode("utf-8", errors="replace")
    except Exception:
        return None


def _pick_variant(text: str, base: str) -> Optional[str]:
    """Master playlist → variante de mayor bitrate."""
    lines = text.splitlines()
    best: Optional[Tuple[int, str]] = None
    for i, line in enumerate(lines):
        if not line.strip().upper().startswith("#EXT-X-STREAM-INF"):
            continue
        try:
            bw = int(_attrs(line).get("BANDWIDTH", "0"))
        except ValueError:
            bw = 0
        for nxt in lines[i + 1 :]:
            s = nxt.strip()
            if not s:
                continue
            if s.startswith("#"):
                break
            uri = urljoin(base, s)
            if best is None or bw > best[0]:
                best = (bw, uri)
            break
    return best[1] if best else None


def _key_bytes(sess: requests.Session, uri: str, headers: Dict[str, str]) -> Optional[bytes]:
    try:
        with fetch_media(sess.get, uri, headers=headers, stream=True) as r:
            if r.status_code == 200:
                key = r.raw.read(17, decode_content=True)
                if len(key) == 16:
                    return key
    except Exception:
        return None
    return None


def _iv_of(attrs: Dict[str, str], seq: int) -> bytes:
    raw = (attrs.get("IV") or "").strip()
    if raw.lower().startswith("0x") and len(raw) >= 34:
        try:
            return bytes.fromhex(raw[2:34])
        except ValueError:
            pass
    return seq.to_bytes(16, "big")


def _decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    out = dec.update(data) + dec.finalize()
    if out:
        pad = out[-1]
        if 0 < pad <= 16 and out[-pad:] == bytes([pad]) * pad:
            out = out[: -pad]
    return out


def _plan(text: str, base: str, sess: requests.Session, headers: Dict[str, str]):
    """Playlist de media → (segmentos, init_map, ext, cifrado)."""
    segments: List[Dict[str, Any]] = []
    init_map: Optional[str] = None
    seq = 0
    if "#EXT-X-MEDIA-SEQUENCE:" in text.upper():
        try:
            line = next(
                l for l in text.splitlines() if l.upper().startswith("#EXT-X-MEDIA-SEQUENCE:")
            )
            seq = int(line.split(":", 1)[1].strip() or 0)
        except Exception:
            seq = 0

    key: Optional[bytes] = None
    key_attrs: Dict[str, str] = {}
    encrypted = False
    fmp4 = False

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.upper().startswith("#EXT-X-KEY:"):
            attrs = _attrs(s)
            method = (attrs.get("METHOD") or "").upper()
            if method == "AES-128" and attrs.get("URI"):
                key_uri = urljoin(base, attrs["URI"])
                key = _key_bytes(sess, key_uri, headers)
                key_attrs = attrs
                encrypted = True
                if key is None:
                    return None, None, "ts", True
            elif method in ("NONE", ""):
                key = None
                key_attrs = {}
            else:
                # SAMPLE-AES / DRM: no se puede recomponer un archivo limpio.
                return None, None, "ts", True
            continue
        if s.upper().startswith("#EXT-X-MAP:"):
            attrs = _attrs(s)
            if attrs.get("URI"):
                init_map = urljoin(base, attrs["URI"])
                fmp4 = True
            continue
        if s.startswith("#"):
            continue
        uri = urljoin(base, s)
        if uri.lower().split("?")[0].endswith((".m4s", ".mp4", ".m4v")):
            fmp4 = True
        segments.append({"url": uri, "key": key, "iv": _iv_of(key_attrs, seq) if key else None})
        seq += 1

    return segments, init_map, ("mp4" if fmp4 else "ts"), encrypted


def _fetch_bytes(
    sess: requests.Session, url: str, headers: Dict[str, str], tries: int = 3
) -> Optional[bytes]:
    for attempt in range(tries):
        try:
            with fetch_media(sess.get, url, headers=headers) as r:
                if r.status_code in (200, 206):
                    return r.content
        except Exception:
            pass
        time.sleep(0.35 * (attempt + 1))
    return None


def handle_download(handler: Any, query: Dict[str, str]) -> None:
    parsed, status = open_media(handler, query, download=True)
    if status == 429:
        return handler.send_rate_limited(retry=5)
    if parsed is None:
        return _json(handler, 403, {"ok": False, "error": "playback_expired"})
    url, ref, _, *_ = parsed
    grant = query.get("p", "")
    ok, reason = _host_ok(url)
    if not ok:
        return _json(handler, 403, {"ok": False, "error": reason})

    host = (urlparse(url).hostname or "").lower()
    with _session_for(host) as session:
        return _download_media(handler, query, session, url, ref, grant)


def _download_media(handler, query, sess, url, ref, grant):
    headers = _headers_for(url, ref)
    check_only = (query.get("check") or "").lower() in ("1", "true", "yes")
    name = _clean_name(query.get("name") or "")

    try:
        if _is_playlist_url(url):
            text = _get_text(sess, url, headers)
            if not text:
                return _json(handler, 502, {"ok": False, "error": "playlist_unavailable"})
            if "#EXT-X-STREAM-INF" in text.upper():
                variant = _pick_variant(text, url)
                if not variant:
                    return _json(handler, 502, {"ok": False, "error": "no_variant"})
                url = variant
                text = _get_text(sess, url, headers)
                if not text:
                    return _json(handler, 502, {"ok": False, "error": "playlist_unavailable"})

            segments, init_map, ext, encrypted = _plan(text, url, sess, headers)
            if segments is None:
                return _json(
                    handler,
                    409,
                    {"ok": False, "error": "encrypted", "error_class": "drm"},
                )
            if not segments:
                return _json(handler, 502, {"ok": False, "error": "no_segments"})

            if check_only:
                return _json(
                    handler,
                    200,
                    {"ok": True, "kind": ext, "segments": len(segments), "encrypted": encrypted},
                )

            filename = f"{name}.{ext}"
            handler.send_response(200)
            handler.send_header("Content-Type", "video/mp4" if ext == "mp4" else "video/mp2t")
            handler.send_header(
                "Content-Disposition",
                f"attachment; filename=\"{_ascii_name(filename)}\"; "
                f"filename*=UTF-8''{quote(filename)}",
            )
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.close_connection = True

            written = 0
            try:
                if init_map:
                    chunk = _fetch_bytes(sess, init_map, headers)
                    if chunk:
                        handler.wfile.write(chunk)
                        written += len(chunk)
                renew_at = time.monotonic() + 30
                for seg in segments[:_MAX_SEGMENTS]:
                    now = time.monotonic()
                    if now >= renew_at:
                        if handler._ip_ban_reject() or not keep_alive(grant, download=True):
                            break
                        renew_at = now + 30
                    if written >= _MAX_BYTES:
                        print("[download] tope de tamaño alcanzado", flush=True)
                        break
                    body = _fetch_bytes(sess, seg["url"], headers)
                    if body is None:
                        print("[download] segmento perdido, se corta", flush=True)
                        break
                    if seg["key"]:
                        body = _decrypt(body, seg["key"], seg["iv"])
                    handler.wfile.write(body)
                    written += len(body)
            except (BrokenPipeError, ConnectionResetError):
                # El usuario canceló: nada que hacer.
                pass
            except Exception as exc:  # noqa: BLE001
                print(f"[download] corte: {type(exc).__name__}: {exc}", flush=True)
            return

        # Archivo directo (mp4/webm/mkv…).
        if check_only:
            return _json(handler, 200, {"ok": True, "kind": "file"})

        with fetch_media(sess.get, url, headers=headers, stream=True, validated=True) as upstream:
            if upstream.status_code not in (200, 206):
                return _json(handler, 502, {"ok": False, "error": f"upstream_{upstream.status_code}"})

            ctype = (upstream.headers.get("Content-Type") or "video/mp4").lower()
            # Solo el MPEG-TS admite http (ver `stream_type`): como .mp4 no abre en muchos reproductores.
            ext = "webm" if "webm" in ctype else "ts" if "mp2t" in ctype or url.startswith("http://") else "mp4"
            filename = f"{name}.{ext}"
            handler.send_response(200)
            handler.send_header("Content-Type", ctype if ctype.startswith("video/") else "video/mp4")
            handler.send_header(
                "Content-Disposition",
                f"attachment; filename=\"{_ascii_name(filename)}\"; "
                f"filename*=UTF-8''{quote(filename)}",
            )
            length = upstream.headers.get("Content-Length")
            if length and length.isdigit():
                handler.send_header("Content-Length", length)
            else:
                handler.send_header("Connection", "close")
                handler.close_connection = True
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()

            written = 0
            renew_at = time.monotonic() + 30
            try:
                for chunk in upstream.iter_content(chunk_size=_CHUNK):
                    if not chunk:
                        continue
                    now = time.monotonic()
                    if now >= renew_at:
                        if handler._ip_ban_reject() or not keep_alive(grant, download=True):
                            break
                        renew_at = now + 30
                    handler.wfile.write(chunk)
                    written += len(chunk)
                    if written >= _MAX_BYTES:
                        break
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
    except Exception as exc:  # noqa: BLE001
        print(f"[download] EXCEPTION {type(exc).__name__}: {exc}", flush=True)
        return _json(handler, 500, {"ok": False, "error": "download_failed"})
