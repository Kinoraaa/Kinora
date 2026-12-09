"""Pluto TV por país (México, Argentina y España) con su guía de programación.

Fuente: el índice público de i.mjh.nz (`PlutoTV/.channels.json`), que lista
los canales de cada región con logo, categoría y las próximas ~11 horas de
programación. Pluto es TV gratuita con anuncios y su señal funciona desde la
VM; los segmentos salen de `*.plutotv.net` con CORS abierto, así que el proxy
solo reescribe las playlists (ver `hls_local._direct_segment`).

El catálogo se refresca en segundo plano cada pocas horas y se guarda en disco
para que un reinicio (cada despliegue) no deje la sección vacía.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
import unicodedata
import uuid
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import urlencode, urlsplit

import requests

SOURCE = "https://i.mjh.nz/PlutoTV/.channels.json"
CACHE_FILE = Path(__file__).resolve().parents[1] / "data" / "pluto-channels.json"
# La región "cl" del índice trae canales en inglés: solo regiones en español.
REGIONS = (("mx", "MX"), ("ar", "AR"), ("es", "ES"))
_PARAMS = (
    "advertisingId=channel&appName=rokuchannel&appVersion=1.0&bmodel=bm1&channel_id=channel&content=channel"
    "&content_rating=ROKU_ADS_CONTENT_RATING&content_type=livefeed&coppa=false&deviceDNT=1&deviceId=channel"
    "&deviceMake=rokuChannel&deviceModel=web&deviceType=rokuChannel&deviceVersion=1.0&embedPartner=rokuChannel"
    "&genre=ROKU_ADS_CONTENT_GENRE&is_lat=1&platform=web&rdid=channel&studio_id=viacom&tags=ROKU_CONTENT_TAGS"
)
_STITCH = "https://service-stitcher.clusters.pluto.tv/v1/stitch/embed/hls/channel/{id}/master.m3u8?" + _PARAMS
_CHANNEL_ID = re.compile(r"[0-9a-f]{24}")
_MAX_BYTES = 12 * 1024 * 1024
_REFRESH_SECONDS = 3 * 3600
_RETRY_SECONDS = 600
_MAX_PROGRAMMES = 24

# Categorías de Pluto → categorías de Kinora (las que no están van a Entretenimiento).
_GROUPS = {
    "películas": "cine", "cine": "cine",
    "series": "series", "policiacas": "series", "crimen y misterio": "series", "drama": "series",
    "kids": "caricaturas", "infantil": "caricaturas", "teen": "caricaturas",
    "anime & gaming": "anime", "anime": "anime",
    "deportes": "deportes",
    "novelas": "novelas",
    "música": "musica", "mtv en pluto tv": "musica",
    "noticias": "noticias",
    "curiosidad": "cultura", "investigación": "cultura", "cultura": "cultura",
}
_LABELS = {
    "cine": "Cine", "series": "Series", "caricaturas": "Caricaturas", "anime": "Anime y gaming",
    "deportes": "Deportes", "novelas": "Novelas", "musica": "Música", "noticias": "Noticias",
    "cultura": "Cultura y educación", "entretenimiento": "Entretenimiento",
}

_LOCK = Lock()
_snapshot = None  # (versión, catálogo, programación por canal)
_known = None  # ids de canal que Pluto aún publica en alguna región (None = desconocido)
_refreshing = False
_refresh_at = 0.0


def enabled() -> bool:
    return (os.environ.get("KINORA_PLUTO_ENABLED") or "1").strip().lower() not in ("0", "false", "no", "off")


def _slug(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:80]


def _logo(value) -> str:
    logo = str(value or "").strip()
    return logo if logo.startswith("https://") else ""


def _number(entry) -> int:
    """Número de canal de Pluto, para conservar su orden en la guía."""
    value = str((entry or {}).get("chno") or "") if isinstance(entry, dict) else ""
    return int(value) if value.isdigit() else 1_000_000


def _programmes(raw) -> list:
    slots = []
    for slot in raw or []:
        if isinstance(slot, list) and len(slot) == 2 and type(slot[0]) is int and isinstance(slot[1], str):
            title = slot[1].strip()
            if title:
                slots.append((slot[0], title[:160]))
    return sorted(slots)[:_MAX_PROGRAMMES]


def build(raw: dict) -> tuple:
    """Convierte el índice en (catálogo de Kinora, programación por id de canal)."""
    regions = raw.get("regions") if isinstance(raw, dict) else None
    if not isinstance(regions, dict):
        raise ValueError("índice de Pluto TV sin regiones")
    groups = {}
    guide = {}
    seen_ids = set()
    seen_slugs = set()
    for region, country in REGIONS:
        channels = (regions.get(region) or {}).get("channels") or {}
        for cid, entry in sorted(channels.items(), key=lambda item: _number(item[1])):
            if cid in seen_ids or not _CHANNEL_ID.fullmatch(str(cid)) or not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            slug = _slug(name)
            if not name or not slug or slug in seen_slugs:
                continue
            seen_ids.add(cid)
            seen_slugs.add(slug)
            group_id = _GROUPS.get(str(entry.get("group") or "").strip().casefold(), "entretenimiento")
            group = groups.setdefault(group_id, {"id": group_id, "label": _LABELS[group_id], "channels": []})
            group["channels"].append({
                "id": f"pluto-{cid}",
                "slug": slug,
                "name": name,
                "logo": _logo(entry.get("logo")),
                "url": _STITCH.format(id=cid),
                "type": "hls",
                "tags": ["Pluto TV"],
                "country": country,
                "language": "es",
            })
            guide[f"pluto-{cid}"] = _programmes(entry.get("programs"))
    if not seen_ids:
        raise ValueError("índice de Pluto TV sin canales en español")
    return {"categories": list(groups.values())}, guide


def _all_ids(raw: dict):
    """Ids de todas las regiones del índice (no solo las de habla hispana)."""
    ids = set()
    for region in ((raw or {}).get("regions") or {}).values():
        channels = region.get("channels") if isinstance(region, dict) else None
        if isinstance(channels, dict):
            ids.update(cid for cid in channels if isinstance(cid, str) and _CHANNEL_ID.fullmatch(cid))
    return frozenset(ids) if len(ids) >= 100 else None  # índice parcial: no se descarta nada


_GONE_TTL = 6 * 3600
_GONE_BATCH = 40
_gone = frozenset()
_gone_checked = {}  # id → momento de la última respuesta definitiva (200 o 404)
_checking = False


def _check_gone(ids) -> None:
    global _gone, _checking
    found, cleared, checked = set(), set(), {}
    try:
        for cid in ids:
            url = stitch_url(_STITCH.format(id=cid))
            if not url:
                break  # sin sesión de Pluto no se puede confirmar nada
            try:
                response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=(4, 8))
            except requests.RequestException:
                continue
            with response:
                status = response.status_code
            if status in (200, 404):
                (found if status == 404 else cleared).add(cid)
                checked[cid] = time.monotonic()
    finally:
        with _LOCK:
            _gone = frozenset((_gone - cleared) | found)
            _gone_checked.update(checked)
            _checking = False
        if found:
            print(f"[pluto] canales eliminados por Pluto: {len(found)}", flush=True)


def gone_ids(candidates) -> frozenset:
    """Canales de Pluto que ya no existen, entre los `candidates` del catálogo fijo.

    El índice de i.mjh.nz no cubre todas las regiones (p. ej. Colombia), así que
    faltar en él no basta: esos ids se comprueban en segundo plano contra Pluto y
    solo un 404 los marca como eliminados.
    """
    global _checking
    if not enabled():
        return frozenset()
    if _snapshot is None:
        _load_disk()
    now = time.monotonic()
    with _LOCK:
        known, gone = _known, _gone
        if known is None:
            return gone
        pending = [
            cid for cid in dict.fromkeys(candidates)
            if cid not in known and (cid not in _gone_checked or now - _gone_checked[cid] >= _GONE_TTL)
        ][:_GONE_BATCH]
        start = bool(pending) and not _checking
        if start:
            _checking = True
    if start:
        try:
            Thread(target=_check_gone, args=(pending,), name="pluto-gone", daemon=True).start()
        except RuntimeError:
            with _LOCK:
                _checking = False
    return frozenset(cid for cid in gone if cid not in known)


def _download() -> dict:
    response = requests.get(SOURCE, headers={"User-Agent": "Kinora-TV/1.0"}, timeout=(5, 25), stream=True)
    with response:
        response.raise_for_status()
        chunks, total = [], 0
        for chunk in response.iter_content(256 * 1024):
            total += len(chunk)
            if total > _MAX_BYTES:
                raise ValueError("índice de Pluto TV demasiado grande")
            chunks.append(chunk)
    return json.loads(b"".join(chunks))


def _save(raw: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=CACHE_FILE.parent, prefix=".pluto-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(raw, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, CACHE_FILE)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _load_disk() -> None:
    global _snapshot, _known
    try:
        raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        catalog, guide = build(raw)
        version = CACHE_FILE.stat().st_mtime_ns
    except (OSError, ValueError):
        return
    with _LOCK:
        if _snapshot is None:
            _snapshot = (version, catalog, guide)
            _known = _all_ids(raw)


def _refresh() -> None:
    global _snapshot, _known, _refreshing, _refresh_at
    fresh = known = None
    try:
        raw = _download()
        fresh = build(raw)
        known = _all_ids(raw)
        _save(raw)
    except (OSError, ValueError, requests.RequestException) as exc:
        print(f"[pluto] índice no disponible: {type(exc).__name__}", flush=True)
    finally:
        with _LOCK:
            now = time.monotonic()
            if fresh:
                _snapshot = (time.time_ns(), *fresh)
                _known = known
            _refresh_at = now + (_REFRESH_SECONDS if fresh else _RETRY_SECONDS)
            _refreshing = False


def refresh_catalog() -> None:
    """Pide actualizar sin esperar a la red ni duplicar el trabajo."""
    global _refreshing
    if not enabled():
        return
    if _snapshot is None:
        _load_disk()
    with _LOCK:
        if _refreshing or time.monotonic() < _refresh_at:
            return
        _refreshing = True
    try:
        Thread(target=_refresh, name="pluto-catalog", daemon=True).start()
    except RuntimeError:
        with _LOCK:
            _refreshing = False


def catalog_snapshot():
    """(versión, catálogo) o None si aún no hay datos."""
    if not enabled():
        return None
    if _snapshot is None:
        _load_disk()
    with _LOCK:
        return (_snapshot[0], _snapshot[1]) if _snapshot else None


_BOOT = "https://boot.pluto.tv/v4/start"
# Plantilla "embed" de Roku que usan el catálogo fijo y `build`: Pluto ya solo
# devuelve con ella una pantalla de cierre ("n'est plus disponible…").
_LEGACY_STITCH = re.compile(
    r"https://service-stitcher\.clusters\.pluto\.tv/v1/stitch/embed/hls/channel/([0-9a-f]{24})/master\.m3u8(?:\?[^#\s]*)?"
)
_SESSION_LOCK = Lock()
_session = None  # (renovar_en, base del stitcher, stitcherParams, sessionToken)
_session_retry_at = 0.0
_CLIENT_ID = str(uuid.uuid4())


def _boot_session() -> tuple:
    """Sesión anónima de la web de Pluto (el mismo arranque que hace pluto.tv)."""
    params = {
        "appName": "web", "appVersion": "9.0.0", "deviceVersion": "120.0.0", "deviceModel": "web",
        "deviceMake": "chrome", "deviceType": "web", "clientID": _CLIENT_ID, "clientModelNumber": "1.0.0",
        "serverSideAds": "false",
    }
    response = requests.get(_BOOT, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=(4, 8))
    response.raise_for_status()
    data = response.json()
    base = str((data.get("servers") or {}).get("stitcher") or "").rstrip("/")
    stitch, token = str(data.get("stitcherParams") or ""), str(data.get("sessionToken") or "")
    host = (urlsplit(base).hostname or "").lower()
    if urlsplit(base).scheme != "https" or not host.endswith(".pluto.tv") or not stitch or not token:
        raise ValueError("arranque de Pluto TV incompleto")
    try:
        ttl = int(data.get("refreshInSec") or 3600)
    except (TypeError, ValueError):
        ttl = 3600
    return time.monotonic() + min(max(ttl, 600), 6 * 3600) * 0.8, base, stitch, token


def stitch_url(url: str):
    """URL vigente para una señal con la plantilla antigua; None si no aplica o falla."""
    global _session, _session_retry_at
    match = _LEGACY_STITCH.fullmatch(url or "")
    if not match:
        return None
    with _SESSION_LOCK:
        now = time.monotonic()
        if (_session is None or now >= _session[0]) and now >= _session_retry_at:
            try:
                _session = _boot_session()
            except (OSError, ValueError, requests.RequestException) as exc:
                print(f"[pluto] sesión no disponible: {type(exc).__name__}", flush=True)
                _session_retry_at = now + 30
        session = _session
    if session is None:
        return None
    _, base, stitch, token = session
    query = urlencode({"jwt": token, "masterJWTPassthrough": "true"})
    return f"{base}/v2/stitch/hls/channel/{match[1]}/master.m3u8?{stitch}&{query}"


def programmes(channel_id: str) -> list:
    """[(inicio, fin, título)] de un canal de Pluto, con el fin inferido del siguiente."""
    with _LOCK:
        slots = list((_snapshot[2] if _snapshot else {}).get(channel_id) or [])
    return [
        (start, slots[index + 1][0] if index + 1 < len(slots) else None, title)
        for index, (start, title) in enumerate(slots)
    ]
