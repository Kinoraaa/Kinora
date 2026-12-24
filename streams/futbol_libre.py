"""Canales deportivos en vivo de Fútbol Libre para la sección TV.

No hay catálogo que scrapear: la lista es fija (ESPN, Fox Sports, DSports, TUDN,
Telemundo…) y lo que cambia es el enlace de cada canal, que se resuelve en el
momento de abrir. Se reutilizan los dos reproductores que responden por HTTP
normal (sept-2026, probado desde la VM):

  • la18hd  https://la18hd.su/vivo/canal.php?stream=<id>   → `"src":"<m3u8>"`
  • streamtp https://streamtp99a.sbs/global1.php?stream=<id> → `playbackURL="…"`

Los otros tres del plugin original no sirven aquí: `tvf90` entrega la dirección
pero su CDN (`*.ftlly.com`) contesta 403, `streamxhd` descifra bien y su host
(`khala.futlivhd.com`) no conecta, y `futbol-libre.app` no responde.

El enlace caduca (token en el query), así que no se guarda: cada /api/tv/play
lo vuelve a pedir. La URL se sirve por `/api/hls` como el resto de la TV.
"""
from __future__ import annotations

import re
from threading import BoundedSemaphore
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from streams import cancel, guarded_requests as requests, tv_health
from streams.hls_local import _host_ok

LA18 = "https://la18hd.su/vivo/canal.php?stream={}"
STREAMTP = "https://streamtp99a.sbs/global1.php?stream={}"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 6
_RESOLVES = BoundedSemaphore(3)
_SRC_RE = re.compile(r'"src"\s*:\s*"([^"]+)"')
_PLAYBACK_RE = re.compile(r'playbackURL\s*=\s*"([^"]+)"')
_CDNPEER_RE = re.compile(r'cdnpeer\.clappr\([^,]+,\s*\{[^}]*?"src"\s*:\s*"([^"]+)"', re.S)
_BINARY = (b"\x47", b"ID3")

# (slug, nombre, id del reproductor)
CHANNELS: List[tuple] = [
    ("espn", "ESPN", "espn"),
    ("espn2", "ESPN 2", "espn2"),
    ("espn3", "ESPN 3", "espn3"),
    ("espnmx", "ESPN México", "espnmx"),
    ("espn2mx", "ESPN 2 México", "espn2mx"),
    ("espn3mx", "ESPN 3 México", "espn3mx"),
    ("fox-sports", "Fox Sports", "foxsports"),
    ("fox-sports-2", "Fox Sports 2", "foxsports2"),
    ("fox-sports-3", "Fox Sports 3", "foxsports3"),
    ("fox-sports-mx", "Fox Sports México", "foxsportsmx"),
    ("fox-sports-2-mx", "Fox Sports 2 México", "foxsports2mx"),
    ("fox-sports-3-mx", "Fox Sports 3 México", "foxsports3mx"),
    ("fox-sports-premium", "Fox Sports Premium", "foxsportspremium"),
    ("dsports", "DSports", "dsports"),
    ("dsports-2", "DSports 2", "dsports2"),
    ("dsports-plus", "DSports Plus", "dsportsplus"),
    ("tudn-mx", "TUDN México", "tudn_mx"),
    ("telemundo", "Telemundo", "telemundo"),
    ("liga-1-max", "Liga 1 MAX", "liga1max"),
]
_BY_SLUG = {slug: stream for slug, _name, stream in CHANNELS}


def catalog() -> Dict[str, Any]:
    """Catálogo en la forma que espera `/api/tv/catalog` (sin red)."""
    return {
        "categories": [
            {
                "id": "deportes",
                "label": "Deportes",
                "channels": [
                    {
                        "id": f"fl-{slug}",
                        "slug": f"fl-{slug}",
                        "name": name,
                        "logo": "",
                        "language": "es",
                    }
                    for slug, name, _stream in CHANNELS
                ],
            }
        ]
    }


def catalog_snapshot():
    """Tupla (versión, catálogo) como Pluto/TV Plus; la lista es fija."""
    return (1.0, catalog())


def _clean(value: str) -> str:
    return (value or "").replace("\\/", "/").strip()


def _url_from(markup: str) -> str:
    for pattern in (_CDNPEER_RE, _PLAYBACK_RE, _SRC_RE):
        match = pattern.search(markup or "")
        if match:
            url = _clean(match.group(1))
            if url.startswith("https://") and _host_ok(url, catalog=True)[0]:
                return url
    return ""


def _read(session, url: str, headers: Optional[Dict[str, str]] = None, *, limit: int) -> bytes:
    cancel.check()
    if not _host_ok(url, catalog=True)[0]:
        return b""
    response = session.get(url, headers=headers or {}, timeout=_TIMEOUT, stream=True, allow_redirects=False)
    try:
        if response.status_code not in (200, 206):
            return b""
        body = bytearray()
        for chunk in response.iter_content(chunk_size=16384):
            cancel.check()
            body.extend(chunk)
            if len(body) >= limit:
                break
        return bytes(body[:limit])
    finally:
        response.close()


def _playable(session, url: str) -> str:
    """Manifiesto vivo + primer segmento: devuelve la URL que hay que servir."""
    headers = {"User-Agent": _UA, "Accept": "*/*"}
    blob = _read(session, url, headers, limit=512_000)
    if not blob.startswith(b"#EXTM3U"):
        return ""
    text = blob.decode("utf-8", "replace")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return ""
    master = "#EXT-X-STREAM-INF:" in text
    media_url = url
    if master:
        media_url = urljoin(url, lines[0])
        blob = _read(session, media_url, headers, limit=512_000)
        if not blob.startswith(b"#EXTM3U"):
            return ""
        text = blob.decode("utf-8", "replace")
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            return ""
    if "#EXTINF:" not in text or "#EXT-X-KEY:" in text:
        return ""
    segment = urljoin(media_url, lines[-1])
    chunk = _read(session, segment, {**headers, "Range": "bytes=0-1023"}, limit=1024)
    if not chunk:
        return ""
    if chunk.startswith(_BINARY) or chunk[4:8] in (b"styp", b"moof", b"ftyp", b"mdat", b"sidx"):
        return url
    return ""


def resolve(slug: str) -> Optional[Dict[str, str]]:
    """{url} del canal, probando la18 y luego streamtp. None si no hay señal."""
    stream = _BY_SLUG.get(str(slug or "").strip())
    if not stream or not tv_health.acquire(_RESOLVES):
        return None
    try:
        with requests.Session() as session:
            for template, headers in (
                (LA18, {"Sec-Fetch-Dest": "iframe"}),
                (STREAMTP, {}),
            ):
                page = template.format(stream)
                markup = _read(session, page, {"User-Agent": _UA, **headers}, limit=400_000)
                if not markup:
                    continue
                url = _url_from(markup.decode("utf-8", "replace"))
                if not url:
                    continue
                if playable := _playable(session, url):
                    print(f"[futbol-libre] {slug} ok {url.split('?')[0]}", flush=True)
                    return {"url": playable, "ref": ""}
        print(f"[futbol-libre] {slug} sin señal", flush=True)
        return None
    except (OSError, requests.RequestException, cancel.ChainCancelled):
        return None
    finally:
        _RESOLVES.release()
