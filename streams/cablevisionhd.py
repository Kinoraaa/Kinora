"""CablevisionHD para la sección TV de Kinora.

Portado del plugin Apache-2.0 `xuper-plugin/kino-plugin-cablevisionhd`
(dic-2026). La portada del sitio lista los canales; cada canal expone hasta
tres opciones de señal y cada opción se resuelve en el momento:

  1) `GET https://www.cablevisionhd.org/<slug>.php` → `const SOURCES = {1:"...", 2:"...", 3:"..."}`.
  2) Cada opción (`live/core.php?canal=...`) entrega un `<iframe>` al reproductor.
  3) El reproductor lleva el manifiesto HLS (`var src = "..."` o `playbackURL = atob("...")`).
  4) Se valida manifiesto + primer segmento con el `Referer` del reproductor.

El catálogo se guarda 10 minutos y se conserva la última copia si la portada
falla. Se excluyen los canales para adultos del sitio.
"""
from __future__ import annotations

import base64
import html
import re
import threading
import time
import unicodedata
from threading import BoundedSemaphore
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from streams import cancel, guarded_requests as requests, tv_health
from streams.hls_local import _host_ok

BASE = "https://www.cablevisionhd.org"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:101.0) Gecko/20100101 Firefox/101.0"
_TIMEOUT = 10
_CACHE_TTL = 600.0
_FAIL_TTL = 60.0
_RESOLVES = BoundedSemaphore(3)
_BINARY = (b"\x47", b"ID3")
_ADULT_SLUGS = frozenset({"venus-en-vivo", "play-boy-en-vivo"})

_CATEGORIES: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("sports", "Deportes", (
        "TUDN", "WWE", "Afizzionados", "Gol Peru", "Gol TV", "TNT SPORTS", "Fox Sports",
        "TYC Sports", "Movistar Deportes", "Movistar La Liga", "Movistar Liga De Campeones",
        "Dazn", "Bein", "Directv Sports", "Espn", "Fox Deportes", "Win Sports",
        "Claro Sports", "Sky Sports",
    )),
    ("entertainment", "Entretenimiento", (
        "Telefe", "El Trece", "Television Publica", "Telemundo", "Univision", "Pasiones",
        "Caracol", "RCN", "Latina", "America TV", "Willax", "ATV", "Las Estrellas",
        "Tl Novelas", "Galavision", "Azteca", "Canal 5", "Distrito Comedia", "Canal 13",
    )),
    ("news", "Noticias", (
        "Telemundo 51", "CNN", "Noticias", "NTN24", "DW", "Euronews", "France 24",
    )),
    ("movies", "Películas", (
        "Movistar Accion", "Movistar Drama", "Universal Channel", "TNT", "TNT Series",
        "Star Channel", "Star Action", "Star Series", "Cinemax", "Space", "Syfy",
        "Warner Channel", "Cinecanal", "FX", "AXN", "AMC", "Studio Universal",
        "Multipremier", "Golden", "Sony", "DHE", "NEXT HD", "HBO",
    )),
    ("kids", "Infantil", (
        "Cartoon Network", "Tooncast", "Cartoonito", "Disney", "Nick",
    )),
    ("education", "Documentales", (
        "Discovery", "History", "Animal Planet", "Nat Geo", "National Geographic",
    )),
    ("always", "24/7", ("24/7",)),
    ("otros", "Otros", ()),
]

_ANCHOR_RE = re.compile(
    r'<a\s[^>]*class="[^"]*\bchannel\b[^"]*"[^>]*>([\s\S]*?)</a>', re.I,
)
_SLUG_RE = re.compile(r"/([a-z0-9-]+-en-vivo)\.php(?:\?.*)?$", re.I)
_TITLE_RE = re.compile(
    r'<div[^>]*class="[^"]*\bchannel-name\b[^"]*"[^>]*>([\s\S]*?)</div>', re.I,
)
_IMG_RE = re.compile(r'<img[^>]*\bsrc="([^"]+)"', re.I)
_SOURCES_RE = re.compile(r"const\s+SOURCES\s*=\s*\{([\s\S]*?)\}")
_PAIR_RE = re.compile(r'(\d+)\s*:\s*"([^"]+)"')
_IFRAME_RE = re.compile(r'<iframe[^>]*\bsrc="([^"]+)"', re.I)
_DIRECT_RE = re.compile(r'\b(?:var|let|const)\s+src\s*=\s*["\']([^"\']+)["\']')
_B64_RE = re.compile(r'\bplaybackURL\s*=\s*atob\(\s*["\']([^"\']+)["\']\s*\)')
_HLS_RE = re.compile(r"https?://[^\"'\s<]+?\.m3u8(?:\?[^\"'\s<]*)?")

_lock = threading.Lock()
_catalog_state: Dict[str, Any] = {"at": 0.0, "fail_at": None, "version": 0, "data": None}


def _fold(value: Any) -> str:
    text = html.unescape(str(value or "")).lower()
    text = unicodedata.normalize("NFD", text)
    return "".join(char for char in text if unicodedata.category(char) != "Mn")


def _decode(value: Any) -> str:
    text = html.unescape(str(value or ""))
    return re.sub(r"<[^>]+>", "", text).strip()


def _fetch(
    session,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    *,
    limit: int,
    timeout: float = _TIMEOUT,
    redirects: int = 2,
) -> bytes:
    for _hop in range(redirects + 1):
        cancel.check()
        if not _host_ok(url, catalog=True)[0]:
            return b""
        response = session.get(
            url, headers=headers or {}, timeout=timeout, stream=True, allow_redirects=False,
        )
        try:
            if response.status_code in (301, 302, 303, 307, 308):
                target = urljoin(url, response.headers.get("Location") or "")
                if not target or target == url:
                    return b""
                url = target
                continue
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
    return b""


def _parse_channels(markup: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen = set()
    for match in _ANCHOR_RE.finditer(markup or ""):
        anchor, inner = match.group(0), match.group(1)
        href = (re.search(r'href="([^"]+)"', anchor) or [None, ""])[1]
        slug_match = _SLUG_RE.search(href or "")
        if not slug_match:
            continue
        slug = slug_match.group(1).lower()
        if slug in seen or slug in _ADULT_SLUGS:
            continue
        name = _decode((_TITLE_RE.search(inner) or [None, ""])[1])
        if not name:
            continue
        img = (_IMG_RE.search(inner) or [None, ""])[1]
        logo = urljoin(BASE + "/", html.unescape(img)) if img else ""
        seen.add(slug)
        out.append({"slug": slug, "name": name[:120], "logo": logo if logo.startswith("https://") else ""})
    return out


def _categories_of(name: str) -> List[str]:
    key = _fold(name)
    return [
        category_id
        for category_id, _label, names in _CATEGORIES
        if category_id != "otros" and any(_fold(term) in key for term in names)
    ]


def _build_catalog(channels: List[Dict[str, str]]) -> Dict[str, Any]:
    grouped: Dict[str, List[Dict[str, Any]]] = {cid: [] for cid, _label, _names in _CATEGORIES}
    for channel in channels:
        entry = {
            "id": f"cvh-{channel['slug']}",
            "slug": f"cvh-{channel['slug']}",
            "name": channel["name"],
            "logo": channel.get("logo") or "",
            "language": "es",
            "type": "hls",
        }
        categories = _categories_of(channel["name"])
        # Un canal va a una sola categoría para no repetirlo en el feed.
        grouped[categories[0] if categories else "otros"].append(entry)
    output: List[Dict[str, Any]] = []
    for category_id, label, _names in _CATEGORIES:
        channels_in_group = grouped.get(category_id) or []
        if channels_in_group:
            output.append({
                "id": f"cvh-{category_id}",
                "label": f"CablevisionHD · {label}",
                "channels": channels_in_group,
            })
    return {"categories": output}


def _home_channels(session) -> List[Dict[str, str]]:
    markup = _fetch(
        session, BASE + "/", {"User-Agent": _UA, "Referer": BASE + "/"},
        limit=1_500_000, timeout=10,
    )
    return _parse_channels(markup.decode("utf-8", "replace")) if markup else []


def catalog_snapshot() -> Tuple[Any, Dict[str, Any]]:
    now = time.monotonic()
    with _lock:
        state = dict(_catalog_state)
        if state["data"] is not None and now - state["at"] < _CACHE_TTL:
            return state["version"], state["data"]
        # Con el sitio caído no se repite la espera en cada visita a la TV.
        if state["fail_at"] is not None and now - state["fail_at"] < _FAIL_TTL:
            return state["version"], state["data"] or {"categories": []}
    try:
        with requests.Session() as session:
            channels = _home_channels(session)
        if not channels:
            raise ValueError("portada sin canales")
        data = _build_catalog(channels)
    except (OSError, ValueError, requests.RequestException, cancel.ChainCancelled) as exc:
        print(f"[cablevisionhd] catálogo: {type(exc).__name__}", flush=True)
        with _lock:
            _catalog_state["fail_at"] = time.monotonic()
            if _catalog_state["data"] is not None:
                return _catalog_state["version"], _catalog_state["data"]
            return 0, {"categories": []}
    with _lock:
        if data == _catalog_state["data"]:
            _catalog_state.update(at=now, fail_at=None)
            return _catalog_state["version"], data
        version = _catalog_state["version"] + 1
        _catalog_state.update(at=now, fail_at=None, version=version, data=data)
        return version, data


def _parse_options(markup: str) -> List[str]:
    block = (_SOURCES_RE.search(markup or "") or [None, ""])[1]
    pairs: List[Tuple[int, str]] = []
    for number, raw in _PAIR_RE.findall(block):
        url = urljoin(BASE + "/", raw.replace("\\/", "/"))
        if url not in [item for _n, item in pairs]:
            pairs.append((int(number), url))
    pairs.sort(key=lambda item: item[0])
    return [url for _number, url in pairs]


def _parse_iframe(markup: str) -> str:
    match = _IFRAME_RE.search(markup or "")
    if not match:
        return ""
    return html.unescape(match.group(1)).strip()


def _parse_playlist(markup: str) -> str:
    text = markup or ""
    direct = _DIRECT_RE.search(text)
    if direct:
        return direct.group(1).replace("\\/", "/").replace("\\:", ":")
    encoded = _B64_RE.search(text)
    if encoded:
        try:
            return base64.b64decode(encoded.group(1)).decode("utf-8", "replace")
        except (ValueError, TypeError):
            pass
    fallback = _HLS_RE.search(text.replace("\\/", "/"))
    return fallback.group(0) if fallback else ""


def _playable(session, url: str, headers: Dict[str, str]) -> str:
    blob = _fetch(session, url, headers, limit=512_000, timeout=6)
    if not blob.startswith(b"#EXTM3U"):
        return ""
    text = blob.decode("utf-8", "replace")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return ""
    media_url = url
    if "#EXT-X-STREAM-INF:" in text:
        media_url = urljoin(url, lines[0])
        blob = _fetch(session, media_url, headers, limit=512_000, timeout=6)
        if not blob.startswith(b"#EXTM3U"):
            return ""
        text = blob.decode("utf-8", "replace")
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            return ""
    if "#EXTINF:" not in text or "#EXT-X-KEY:" in text:
        return ""
    segment = urljoin(media_url, lines[-1])
    chunk = _fetch(session, segment, {**headers, "Range": "bytes=0-1023"}, limit=1024, timeout=6)
    if not chunk:
        return ""
    if chunk.startswith(_BINARY) or chunk[4:8] in (b"styp", b"moof", b"ftyp", b"mdat", b"sidx"):
        return url
    return ""


def _stream_from_option(session, option_url: str, channel_url: str) -> Optional[Tuple[str, Dict[str, str]]]:
    core = _fetch(
        session, option_url, {"User-Agent": _UA, "Referer": channel_url},
        limit=400_000, timeout=8,
    )
    if not core:
        return None
    iframe_path = _parse_iframe(core.decode("utf-8", "replace"))
    if not iframe_path:
        return None
    iframe_url = urljoin(option_url, iframe_path)
    player = _fetch(
        session, iframe_url, {"User-Agent": _UA, "Referer": option_url},
        limit=2_000_000, timeout=10,
    )
    if not player:
        return None
    url = _parse_playlist(player.decode("utf-8", "replace"))
    if not url.startswith("https://") or not _host_ok(url, catalog=True)[0]:
        return None
    parts = urlsplit(iframe_url)
    headers = {"User-Agent": _UA, "Referer": f"{parts.scheme}://{parts.netloc}/"}
    if not _playable(session, url, headers):
        return None
    return url, headers


def resolve(slug: str) -> Optional[Dict[str, Any]]:
    key = str(slug or "").strip().lower()
    if key.startswith("cvh-"):
        key = key[4:]
    if (
        not re.fullmatch(r"[a-z0-9-]{1,120}-en-vivo", key)
        or key in _ADULT_SLUGS
        or not tv_health.acquire(_RESOLVES)
    ):
        return None
    try:
        channel_url = f"{BASE}/{key}.php"
        with requests.Session() as session:
            page = _fetch(
                session, channel_url, {"User-Agent": _UA, "Referer": BASE + "/"},
                limit=1_500_000, timeout=10,
            )
            if not page:
                print(f"[cablevisionhd] {key} sin ficha", flush=True)
                return None
            options = _parse_options(page.decode("utf-8", "replace"))
            for option in options[:3]:
                result = _stream_from_option(session, option, channel_url)
                if result:
                    url, headers = result
                    print(f"[cablevisionhd] {key} ok", flush=True)
                    return {"url": url, "ref": "", "headers": headers}
        print(f"[cablevisionhd] {key} sin señal", flush=True)
        return None
    except (OSError, ValueError, requests.RequestException, cancel.ChainCancelled):
        print(f"[cablevisionhd] {key} sin señal", flush=True)
        return None
    finally:
        _RESOLVES.release()
