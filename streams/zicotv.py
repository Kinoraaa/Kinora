"""Canales deportivos en vivo de ZicoTV para la sección TV.

ZicoTV no publica un `.m3u8` fijo: el enlace se genera con la sesión del propio
sitio. El flujo (probado desde aquí, dic-2026) es:

  1. `GET  https://bp.zicotv.cc/api/player/<pid>`  → la página lleva
     `ZT_RENEW = {"url": "/api/player/<pid>/renew?expires=…&signature=…"}`.
  2. `POST` a esa URL firmada → `{"sources": [{"url": "https://sN.zicotv.cc/…/index.m3u8?token=…",
     "premium": false}, …]}`.
  3. Se reproduce el primer `.m3u8` que no sea premium y que conteste de verdad.

La firma autoriza el POST sola (sin cookie ni token aparte). Cada CDN lleva su
token, así que la URL caduca y se pide en cada `/api/tv/play`, como Fútbol Libre.

De los 37 canales del catálogo original, 21 respondían al probarlo (los demás dan
404 en el CDN); solo se declaran esos. Además se añaden los partidos del día con
stream propio que publica `/api/events`, en la categoría «Partidos de hoy».

El panel `SuperTV` (API Xtream) no se usa: de sus 41 cuentas solo una responde y
es un catálogo compartido de 29 000 canales; queda como sonda en
`tools/supertv_probe.py`.
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from streams import cancel, guarded_requests as requests, tv_health
from streams.hls_local import _host_ok

BASE = "https://bp.zicotv.cc"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 12
_RESOLVES = threading.BoundedSemaphore(3)
_RENEW_RE = re.compile(r"ZT_RENEW\s*=\s*(\{.*?\})\s*;", re.S)
_PAGE_RE = re.compile(r'data-page="([^"]*)"')
_PID_RE = re.compile(r"/api/player/(\d+)")
_BINARY = (b"\x47", b"ID3")

# (slug, nombre, id del reproductor). Solo los que respondieron al probarlos.
CHANNELS: List[Tuple[str, str, str]] = [
    ("dazn-laliga", "DAZN LaLiga", "1"),
    ("dazn-1", "DAZN 1", "2"),
    ("dazn-2", "DAZN 2", "3"),
    ("laliga-tv-bar", "LaLiga TV Bar", "4"),
    ("movistar-liga-campeones", "Movistar Liga de Campeones", "6"),
    ("movistar-liga-campeones-4", "Movistar Liga de Campeones 4", "7"),
    ("movistar-vamos", "Movistar #Vamos", "9"),
    ("espn-deportes", "ESPN Deportes", "10"),
    ("dazn-f1", "DAZN F1", "11"),
    ("laliga-tv-hypermotion", "LaLiga TV Hypermotion", "12"),
    ("sky-sports-main-event", "Sky Sports Main Event", "13"),
    ("dazn-laliga-2", "DAZN LaLiga 2", "15"),
    ("movistar-deportes", "Movistar Deportes", "19"),
    ("eurosport-1", "Eurosport 1", "23"),
    ("laliga-tv-hypermotion-2", "LaLiga TV Hypermotion 2", "24"),
    ("nba-1", "NBA 1", "25"),
    ("movistar-plus", "Movistar Plus+", "28"),
    ("multichampions", "Multichampions", "32"),
    ("eurosport-2", "Eurosport 2", "36"),
    ("dazn-4", "DAZN 4", "37"),
    ("movistar-laliga-4", "Movistar LaLiga 4", "39"),
]
_BY_SLUG = {slug: pid for slug, _name, pid in CHANNELS}

# Partidos del día con stream propio: se cachean 10 min y la versión del catálogo
# cambia con el mismo paso, para que el feed no quede con la lista vieja.
_EVENTS_TTL = 600
_events_lock = threading.Lock()
_events_cache: Dict[str, Any] = {"at": 0.0, "items": []}


def _clean(value: str) -> str:
    return (value or "").replace("\\/", "/").strip()


def _fetch(
    session, url: str, headers: Dict[str, str], *, method: str = "GET", limit: int, redirects: int = 3
) -> bytes:
    """GET/POST con un tope de saltos: la ficha de un partido contesta 302 a otro dominio."""
    for _hop in range(redirects + 1):
        cancel.check()
        if not _host_ok(url, catalog=True)[0]:
            return b""
        response = session.request(method, url, headers=headers, timeout=_TIMEOUT, stream=True, allow_redirects=False)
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


def _playable(session, url: str) -> str:
    """Manifiesto vivo + primer segmento: devuelve la URL que hay que servir."""
    headers = {"User-Agent": _UA, "Accept": "*/*", "Referer": BASE + "/"}
    blob = _fetch(session, url, headers, limit=512_000)
    if not blob.startswith(b"#EXTM3U"):
        return ""
    text = blob.decode("utf-8", "replace")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return ""
    media_url = url
    if "#EXT-X-STREAM-INF:" in text:
        media_url = urljoin(url, lines[0])
        blob = _fetch(session, media_url, headers, limit=512_000)
        if not blob.startswith(b"#EXTM3U"):
            return ""
        text = blob.decode("utf-8", "replace")
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            return ""
    if "#EXTINF:" not in text or "#EXT-X-KEY:" in text:
        return ""
    segment = urljoin(media_url, lines[-1])
    chunk = _fetch(session, segment, {**headers, "Range": "bytes=0-1023"}, limit=1024)
    if not chunk:
        return ""
    if chunk.startswith(_BINARY) or chunk[4:8] in (b"styp", b"moof", b"ftyp", b"mdat", b"sidx"):
        return url
    return ""


def _sources(session, pid: str) -> List[str]:
    """Pide la URL firmada del reproductor y devuelve sus `.m3u8` (sin premium primero)."""
    headers = {"User-Agent": _UA, "Referer": BASE + "/", "Accept": "*/*"}
    page = _fetch(session, f"{BASE}/api/player/{pid}", headers, limit=400_000)
    if not page:
        return []
    match = _RENEW_RE.search(page.decode("utf-8", "replace"))
    if not match:
        return []
    try:
        renew = _clean(str(json.loads(match.group(1)).get("url") or ""))
    except ValueError:
        return []
    if not renew:
        return []
    body = _fetch(
        session,
        urljoin(BASE + "/", renew),
        {**headers, "Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        method="POST",
        limit=200_000,
    )
    if not body:
        return []
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return []
    links = []
    for item in data.get("sources") or []:
        if not isinstance(item, dict):
            continue
        url = _clean(str(item.get("url") or ""))
        if url.startswith("https://") and ".m3u8" in url.lower():
            links.append((1 if item.get("premium") else 0, url))
    links.sort(key=lambda pair: pair[0])
    return [url for _rank, url in links]


def _mint(session, pid: str) -> str:
    for url in _sources(session, pid)[:4]:
        if not _host_ok(url, catalog=True)[0]:
            continue
        if playable := _playable(session, url):
            return playable
    return ""


def _event_pid(session, event_id: str) -> str:
    page = _fetch(session, f"{BASE}/events/{event_id}", {"User-Agent": _UA, "Referer": BASE + "/"}, limit=500_000)
    if not page:
        return ""
    match = _PAGE_RE.search(page.decode("utf-8", "replace"))
    if not match:
        return ""
    raw = (
        match.group(1)
        .replace("&quot;", '"')
        .replace("&#0?39;", "'")
        .replace("&apos;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )
    try:
        props = json.loads(raw).get("props") or {}
    except ValueError:
        return ""
    own = [item for item in (props.get("ownStreams") or []) if isinstance(item, dict) and item.get("player_url")]
    own.sort(key=lambda item: 1 if item.get("is_premium") else 0)
    for item in own:
        found = _PID_RE.search(_clean(str(item.get("player_url"))))
        if found:
            return found[1]
    return ""


def _events() -> List[Dict[str, str]]:
    """Partidos del día con stream propio: [{id, title, start}], cacheados 10 min."""
    now = time.monotonic()
    with _events_lock:
        if _events_cache["items"] and now - _events_cache["at"] < _EVENTS_TTL:
            return _events_cache["items"]
    items: List[Dict[str, str]] = []
    try:
        with requests.Session() as session:
            body = _fetch(
                session,
                f"{BASE}/api/events",
                {"User-Agent": _UA, "Referer": BASE + "/", "Accept": "application/json"},
                limit=2_000_000,
            )
        data = json.loads(body.decode("utf-8", "replace")) if body else None
        found: List[Dict[str, Any]] = []

        def walk(node):
            if isinstance(node, list):
                for child in node:
                    walk(child)
            elif isinstance(node, dict):
                if "has_own_stream" in node:
                    found.append(node)
                else:
                    for child in node.values():
                        walk(child)

        walk(data)
        for event in found:
            if not event.get("has_own_stream") or event.get("id") is None:
                continue
            title = str(event.get("title") or event.get("id")).strip()
            if not title:
                continue
            items.append({"id": str(event["id"]), "title": title[:90], "start": str(event.get("start_time") or "")})
    except (OSError, ValueError, requests.RequestException, cancel.ChainCancelled):
        items = _events_cache["items"]
    with _events_lock:
        _events_cache["at"] = time.monotonic()
        _events_cache["items"] = items
    return items


def catalog() -> Dict[str, Any]:
    """Catálogo en la forma que espera `/api/tv/catalog`."""
    categories = [
        {
            "id": "deportes",
            "label": "Deportes",
            "channels": [
                {"id": f"zc-{slug}", "slug": f"zc-{slug}", "name": name, "logo": "", "language": "es"}
                for slug, name, _pid in CHANNELS
            ],
        }
    ]
    events = _events()
    if events:
        categories.append(
            {
                "id": "partidos",
                "label": "Partidos de hoy",
                "channels": [
                    {
                        "id": f"zc-ev-{event['id']}",
                        "slug": f"zc-ev-{event['id']}",
                        "name": event["title"],
                        "logo": "",
                        "language": "es",
                    }
                    for event in events
                ],
            }
        )
    return {"categories": categories}


def catalog_snapshot():
    """(versión, catálogo): la versión avanza con la caché de los partidos."""
    version = float(int(time.time() // _EVENTS_TTL))
    return (version, catalog())


def resolve(slug: str) -> Optional[Dict[str, str]]:
    """{url} del canal o del partido. None si no hay señal."""
    key = str(slug or "").strip()
    if not (key in _BY_SLUG or key.startswith("ev-")):
        return None
    if not tv_health.acquire(_RESOLVES):
        return None
    try:
        with requests.Session() as session:
            pid = _BY_SLUG.get(key) or _event_pid(session, key[3:])
            if not pid:
                print(f"[zicotv] {key} sin reproductor", flush=True)
                return None
            if playable := _mint(session, pid):
                print(f"[zicotv] {key} ok", flush=True)
                return {"url": playable, "ref": ""}
        print(f"[zicotv] {key} sin señal", flush=True)
        return None
    except (OSError, requests.RequestException, cancel.ChainCancelled) as exc:
        print(f"[zicotv] {key} fallo {type(exc).__name__}", flush=True)
        return None
    finally:
        _RESOLVES.release()
