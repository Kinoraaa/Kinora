"""Deportes en vivo de Nuvio Live Sports para la sección TV.

El addon Stremio de https://nuviosports.xyz arma su respuesta con un segmento
base64url de configuración en la URL:

  GET {base}/catalog/tv/nuvio_sports_live.json  → {"metas": [...]}
  GET {base}/stream/tv/nuvio_sport_<id>.json    → {"streams": [{"url": ...}]}

El catálogo se pide por categorías; cada página trae 100 elementos y se pide
con `/skip=N` hasta agotarla. Las copias de cada evento se ordenan por idioma
preferido y puntuación. Antes de devolver una copia se comprueba que su
manifiesto empiece por #EXTM3U. Si un canal se vuelve a abrir en menos de 2
minutos, la copia servida se marca mala durante 10 minutos y se usa la siguiente.
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from streams import cancel, guarded_requests as requests, tv_health
from streams.hls_local import _host_ok

HOST = "https://nuviosports.xyz"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 12
_VALIDATE_TIMEOUT = 6
_PAGE = 100
_MAX_SKIP = 1000
_FRESH_TTL = 120
_RETRY_WINDOW = 120
_BAD_COPY_TTL = 600
_MAX_WORKERS = 5
_MAX_COPIES = 6
_COPY_BATCH = 3
_REF_RE = re.compile(r"^nuvio_sport_[\w.-]+$")
_CATALOG_PREFIX = "Nuvio Sports"

# (id, catálogo, etiqueta, deporte). Los que no tienen deporte siempre salen.
_CATEGORIES: Tuple[Tuple[str, str, str, Optional[str]], ...] = (
    ("live", "nuvio_sports_live", "En vivo ahora", None),
    ("upcoming", "nuvio_sports_upcoming", "Próximos", None),
    ("football", "nuvio_sports_football", "Fútbol", "football"),
    ("basketball", "nuvio_sports_basketball", "Baloncesto", "basketball"),
    ("tennis", "nuvio_sports_tennis", "Tenis", "tennis"),
    ("motorsport", "nuvio_sports_motorsport", "Motor", "motorsport"),
    ("mma", "nuvio_sports_mma", "MMA", "mma"),
    ("baseball", "nuvio_sports_baseball", "Béisbol", "baseball"),
    ("hockey", "nuvio_sports_hockey", "Hockey", "hockey"),
    ("rugby", "nuvio_sports_rugby", "Rugby", "rugby"),
    ("americanfootball", "nuvio_sports_american_football", "Fútbol americano", "americanfootball"),
    ("golf", "nuvio_sports_golf", "Golf", "golf"),
    ("cricket", "nuvio_sports_cricket", "Críquet", "cricket"),
    ("college", "nuvio_sports_college", "Deporte universitario", "college"),
    ("other", "nuvio_sports_other", "Otros deportes", "other"),
    ("networks", "nuvio_sports_networks", "TV deportiva 24/7", None),
)

_catalog_lock = threading.Lock()
_catalog_build_lock = threading.Lock()
_catalog_state: Dict[str, Any] = {"at": 0.0, "version": 0, "data": None}
_try_lock = threading.Lock()
_tries: Dict[str, Dict[str, Any]] = {}
_resolves = threading.BoundedSemaphore(3)


class _HttpError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _flag(name: str, default: str = "0") -> bool:
    raw = os.environ.get(name)
    return (default if raw is None else raw).strip().lower() not in (
        "0", "false", "no", "off",
    )


def _picked_sports() -> Optional[List[str]]:
    value = _env("KINORA_NUVIO_SPORTS_SPORTS", "all").lower()
    value = re.sub(r"[\s_]+", "", value)
    if not value or value == "all":
        return None
    return [part for part in value.split(",") if part]


def _selected_categories() -> List[Tuple[str, str, str, Optional[str]]]:
    picked = _picked_sports()
    networks = _flag("KINORA_NUVIO_SPORTS_NETWORKS_ENABLED", "0")
    return [
        cat for cat in _CATEGORIES
        if (cat[0] != "networks" or networks)
        and (not cat[3] or not picked or cat[3] in picked)
    ]


def _base_url() -> str:
    sports = _env("KINORA_NUVIO_SPORTS_SPORTS", "all").lower()
    sports = re.sub(r"[\s_]+", "", sports) or "all"
    config: Dict[str, Any] = {
        "timezone": _env("KINORA_NUVIO_SPORTS_TIMEZONE", "UTC") or "UTC",
        "languages": _env("KINORA_NUVIO_SPORTS_LANGUAGES", "Spanish") or "Spanish",
        "replayFilter": "disabled",
        "webStreams": "disabled",
        "sports": sports,
    }
    teams = _env("KINORA_NUVIO_SPORTS_TEAMS")
    if teams:
        config["teams"] = teams
    raw = json.dumps(config, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{HOST}/{encoded}"


def _fetch_json(path: str, timeout: int) -> Dict[str, Any]:
    url = _base_url() + path
    with requests.Session() as session:
        response = session.get(
            url,
            headers={"Accept": "application/json", "User-Agent": _UA},
            timeout=timeout,
        )
        if response.status_code != 200:
            raise _HttpError(response.status_code)
        try:
            data = response.json()
        except ValueError as exc:
            raise ValueError("json") from exc
    if not isinstance(data, dict):
        raise ValueError("json")
    return data


def _get_json(path: str, budgets: Tuple[int, ...]) -> Optional[Dict[str, Any]]:
    last: Optional[BaseException] = None
    for budget in budgets:
        cancel.check()
        try:
            return _fetch_json(path, budget)
        except cancel.ChainCancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            last = exc
            status = getattr(exc, "status", None)
            if status is not None and status < 500 and status != 429:
                break
    print(f"[nuvio-sports] fallo {path}: {type(last).__name__}", flush=True)
    return None


def _clean_title(value: str) -> str:
    text = re.sub(r"^[^\w]+", "", str(value or ""), flags=re.UNICODE).strip()
    return text[:120]


def _channel_of(meta: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    ref = str(meta.get("id") or "").strip()
    if not _REF_RE.fullmatch(ref):
        return None
    name = _clean_title(meta.get("name") or ref)
    if not name:
        return None
    logo = ""
    for key in ("logo", "poster"):
        value = meta.get(key)
        if isinstance(value, str) and value.startswith("https://"):
            logo = value
            break
    return {
        "id": f"ns-{ref}",
        "slug": f"ns-{ref}",
        "name": name,
        "logo": logo,
        "language": "es",
        "type": "hls",
    }


def _load_category(cat: Tuple[str, str, str, Optional[str]]) -> Optional[List[Dict[str, Any]]]:
    _cid, catalog, _label, _sport = cat
    metas: List[Dict[str, Any]] = []
    skip = 0
    while True:
        cancel.check()
        suffix = f"/skip={skip}" if skip else ""
        data = _get_json(f"/catalog/tv/{catalog}{suffix}.json", (8, 8))
        if data is None:
            return None
        page = data.get("metas")
        if not isinstance(page, list):
            page = []
        metas.extend(item for item in page if isinstance(item, dict))
        if len(page) < _PAGE or skip + _PAGE >= _MAX_SKIP:
            break
        skip += _PAGE
    return metas


def _build_catalog() -> Tuple[List[Dict[str, Any]], bool]:
    cats = _selected_categories()
    if not cats:
        return [], True
    with ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, len(cats))) as pool:
        loaded = list(pool.map(_load_category, cats))
    categories: List[Dict[str, Any]] = []
    complete = True
    # Un canal va a una sola categoría para no repetirlo en el feed.
    seen = set()
    for cat, metas in zip(cats, loaded):
        if metas is None:
            complete = False
            continue
        channels: List[Dict[str, Any]] = []
        for meta in metas:
            channel = _channel_of(meta)
            if channel and channel["id"] not in seen:
                seen.add(channel["id"])
                channels.append(channel)
        if channels:
            categories.append({
                "id": f"ns-{cat[0]}",
                "label": f"{_CATALOG_PREFIX} · {cat[2]}",
                "channels": channels,
            })
    return categories, complete


def catalog_snapshot() -> Tuple[Any, Dict[str, Any]]:
    now = time.monotonic()
    with _catalog_lock:
        state = dict(_catalog_state)
        if state["data"] is not None and now - state["at"] < _FRESH_TTL:
            return state["version"], state["data"]
    with _catalog_build_lock:
        with _catalog_lock:
            state = dict(_catalog_state)
            if state["data"] is not None and now - state["at"] < _FRESH_TTL:
                return state["version"], state["data"]
        try:
            categories, complete = _build_catalog()
        except (OSError, ValueError, requests.RequestException, cancel.ChainCancelled) as exc:
            print(f"[nuvio-sports] catálogo: {type(exc).__name__}", flush=True)
            categories, complete = [], False
        with _catalog_lock:
            old = _catalog_state
            if not complete and old["data"] is not None:
                old["at"] = now
                return old["version"], old["data"]
            data = {"categories": categories}
            if data == old["data"]:
                old["at"] = now
                return old["version"], data
            if old["data"] is None and not complete and not categories:
                old["at"] = now
                return 0, data
            version = old["version"] + 1
            _catalog_state.update(at=now, version=version, data=data)
            return version, data


def _language_rank(stream: Dict[str, Any], wanted: List[str]) -> int:
    lang = str(stream.get("language") or "").strip().lower()
    try:
        return wanted.index(lang)
    except ValueError:
        return len(wanted)


def _ordered_streams(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = payload.get("streams")
    if not isinstance(raw, list):
        return []
    wanted = [
        part.strip().lower()
        for part in _env("KINORA_NUVIO_SPORTS_LANGUAGES", "Spanish").split(",")
        if part.strip()
    ]
    streams = [
        (index, stream)
        for index, stream in enumerate(raw)
        if isinstance(stream, dict)
        and isinstance(stream.get("url"), str)
        and re.match(r"^https?://", stream["url"].strip())
    ]
    def order(pair: Tuple[int, Dict[str, Any]]) -> Tuple[int, float, int]:
        index, stream = pair
        try:
            score = float(stream.get("score") or 0)
        except (TypeError, ValueError):
            score = 0.0
        return (_language_rank(stream, wanted), -score, index)

    return [stream for _index, stream in sorted(streams, key=order)]


def _request_headers(stream: Dict[str, Any]) -> Dict[str, str]:
    hints = stream.get("behaviorHints")
    if not isinstance(hints, dict):
        return {}
    proxy = hints.get("proxyHeaders")
    if not isinstance(proxy, dict):
        return {}
    request = proxy.get("request")
    if not isinstance(request, dict):
        return {}
    lowered = {str(key).lower(): value for key, value in request.items()}
    headers: Dict[str, str] = {}
    for key in ("Referer", "Origin", "User-Agent"):
        value = lowered.get(key.lower())
        if isinstance(value, str) and value.strip():
            headers[key] = value.strip()
    return headers


def _choose_stream(ref: str, ordered: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _try_lock:
        state = _tries.get(ref) or {}
        bad = [
            item for item in (state.get("bad") or [])
            if now - float(item.get("t") or 0) < _BAD_COPY_TTL
        ]
        last_url = str(state.get("url") or "")
        last_at = float(state.get("t") or 0)
        if last_url and now - last_at < _RETRY_WINDOW:
            if not any(item.get("url") == last_url for item in bad):
                bad.append({"t": now, "url": last_url})
        bad_urls = {str(item.get("url") or "") for item in bad}
        fresh = [stream for stream in ordered if stream["url"] not in bad_urls]
        reset = False
        if not fresh:
            bad = []
            reset = True
            fresh = list(ordered)
    chosen = fresh[0]
    with _try_lock:
        _tries[ref] = {
            "t": now,
            "url": chosen["url"],
            "bad": ([] if reset else bad)[-8:],
        }
    return chosen


def _mark_bad(ref: str, url: str) -> None:
    now = time.time()
    with _try_lock:
        state = _tries.get(ref) or {}
        bad = [
            item for item in (state.get("bad") or [])
            if now - float(item.get("t") or 0) < _BAD_COPY_TTL
        ]
        if not any(item.get("url") == url for item in bad):
            bad.append({"t": now, "url": url})
        _tries[ref] = {"t": 0.0, "url": "", "bad": bad[-8:]}


def _stream_playable(stream: Dict[str, Any]) -> bool:
    """Comprueba que la copia elegida entregue un manifiesto HLS vivo."""
    url = stream["url"]
    if not _host_ok(url, catalog=True)[0]:
        return False
    headers = {"User-Agent": _UA, "Accept": "*/*"}
    headers.update(_request_headers(stream))
    try:
        with requests.Session() as session:
            response = session.get(url, headers=headers, timeout=_VALIDATE_TIMEOUT, stream=True)
            try:
                if response.status_code not in (200, 206):
                    return False
                chunk = next(response.iter_content(chunk_size=1024), b"")
                return chunk.startswith(b"#EXTM3U")
            finally:
                response.close()
    except cancel.ChainCancelled:
        raise
    except (OSError, ValueError, requests.RequestException):
        return False


def _first_playable(ref: str, streams: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """La copia mejor ordenada que responda, comprobándolas de tres en tres."""
    for start in range(0, len(streams), _COPY_BATCH):
        cancel.check()
        batch = streams[start:start + _COPY_BATCH]
        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            alive = list(pool.map(_stream_playable, batch))
        for stream, ok in zip(batch, alive):
            if ok:
                with _try_lock:
                    state = _tries.get(ref) or {}
                    _tries[ref] = {"t": time.time(), "url": stream["url"], "bad": state.get("bad") or []}
                return stream
            _mark_bad(ref, stream["url"])
    return None


def resolve(slug: str) -> Optional[Dict[str, Any]]:
    key = str(slug or "").strip()
    if key.startswith("ns-"):
        key = key[3:]
    if not _REF_RE.fullmatch(key):
        return None
    if not tv_health.acquire(_resolves):
        return None
    try:
        data = _get_json(f"/stream/tv/{key}.json", (12, 6))
        if data is None:
            print(f"[nuvio-sports] {key} sin respuesta", flush=True)
            return None
        ordered = _ordered_streams(data)
        if not ordered:
            print(f"[nuvio-sports] {key} sin señal", flush=True)
            return None
        chosen = None
        # Muchas copias están caídas en el servidor de Nuvio (503 o sin respuesta,
        # 6 s cada una): tras la preferida se comprueban varias a la vez.
        candidate = _choose_stream(key, ordered)
        if _stream_playable(candidate):
            chosen = candidate
        else:
            _mark_bad(key, candidate["url"])
            rest = [stream for stream in ordered if stream["url"] != candidate["url"]][:_MAX_COPIES]
            chosen = _first_playable(key, rest)
        if chosen is None:
            print(f"[nuvio-sports] {key} sin señal", flush=True)
            return None
        headers = _request_headers(chosen)
        result: Dict[str, Any] = {
            "url": chosen["url"],
            "ref": headers.get("Referer", ""),
        }
        if headers:
            result["headers"] = headers
        print(f"[nuvio-sports] {key} ok", flush=True)
        return result
    except (OSError, ValueError, requests.RequestException, cancel.ChainCancelled) as exc:
        print(f"[nuvio-sports] {key} fallo {type(exc).__name__}", flush=True)
        return None
    finally:
        _resolves.release()
