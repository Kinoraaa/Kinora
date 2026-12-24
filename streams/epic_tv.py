"""Epic TV (Cinebetix) para la sección TV de Kinora.

Mismo flujo que el plugin Epic+ TV de Kino:

  1) Agenda pública:   GET  https://cinebetix.com/deportes/eventos.json
  2) Canales:          POST https://cinebetix.com/api/channels
                       → data.liveColumnList (columnas con liveAddressList)
  3) Reproducción:     playUrl de cada canal; caduca (~5 min), así que se pide
                       al abrir el canal y se valida manifiesto + primer segmento.

La API de canales exige la cookie `bx_web` que Cinebetix entrega tras su
verificación Turnstile, y además huella TLS/UA de Chrome de escritorio: por eso
las peticiones usan `streams.http_client` (curl_cffi con UA Chrome de escritorio),
no `requests` plano. Kinora lee la cookie de `data/epic_cookie.txt` (o de
`KINORA_EPIC_COOKIE_FILE`, y como respaldo de `KINORA_EPIC_COOKIE`), aceptando
el valor de `bx_web` o la cabecera Cookie completa (p. ej. `bx_web=...;
bx_humano=...`, que guarda `scripts/epic_cookie_sync.py`). El archivo se recarga solo
al cambiar, sin reiniciar el servidor; si Cinebetix rechaza la cookie se marca
como vencida y se avisa una vez en el log. Sin cookie el proveedor no aporta
canales; la agenda sigue siendo pública pero se resuelve contra esos canales.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import unicodedata
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urljoin, urlsplit

from streams import cancel, http_client, tv_health
from streams.hls_local import _host_ok

BASE = "https://cinebetix.com"
CHANNELS_PATH = "/api/channels"
AGENDA_PATH = "/deportes/eventos.json"
_UA = http_client.UA
_TIMEOUT = 10
_CATALOG_TTL = 300.0
_CHANNELS_TTL = 30.0
_AGENDA_TTL = 300.0
_MONITOR_TICK = 30.0
_DEFAULT_CHECK_TTL = 300.0
_MAX_EVENTS = 40
_RESOLVES = BoundedSemaphore(3)
_BINARY = (b"\x47", b"ID3")
_SUFFIX_RE = re.compile(r"\b(fhd|uhd|hd|sd|4k|respaldo)\b")

_lock = threading.Lock()
_catalog_state: Dict[str, Any] = {"at": 0.0, "version": 0, "data": None}
_channels_state: Dict[str, Any] = {"at": 0.0, "columns": []}
_agenda_state: Dict[str, Any] = {"at": 0.0, "events": None}
_cookie_state: Dict[str, Any] = {
    "key": None, "header": "", "source": "", "updated_at": 0.0,
}
_status_state: Dict[str, Any] = {
    "state": "", "message": "", "source": "", "configured": False,
    "updated_at": 0.0, "checked_at": 0.0, "last_ok_at": 0.0,
}
_monitor_started = False


def enabled() -> bool:
    flag = (os.environ.get("KINORA_EPIC_TV_ENABLED") or "1").strip().lower()
    return flag not in ("0", "false", "no", "off")


def cookie_path() -> Path:
    """Archivo de cookie recargable en caliente; por defecto data/epic_cookie.txt."""
    raw = (os.environ.get("KINORA_EPIC_COOKIE_FILE") or "").strip()
    path = Path(raw) if raw else Path("data") / "epic_cookie.txt"
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / path
    return path


def _missing_message() -> str:
    return f"Guarda el valor de bx_web en {cookie_path()}"


def _normalize_cookie(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    raw = raw.lstrip("\ufeff").strip()
    if not raw:
        return ""
    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1].strip()
    if not raw or len(raw) > 4096 or "\r" in raw or "\n" in raw:
        return ""
    if not re.match(r"^[A-Za-z0-9_.-]+=", raw):
        raw = "bx_web=" + raw
    return raw


def _env_cookie() -> str:
    raw = (
        os.environ.get("KINORA_EPIC_COOKIE")
        or os.environ.get("KINORA_EPIC_TV_COOKIE")
        or ""
    )
    return _normalize_cookie(raw)


def _cookie_snapshot() -> Dict[str, Any]:
    """Lee archivo/env y recarga catálogos si la cookie cambió."""
    path = cookie_path()
    try:
        stat = path.stat()
    except OSError:
        stat = None
    file_header = ""
    if stat is not None and stat.st_size <= 8192:
        try:
            file_header = _normalize_cookie(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            file_header = ""
    if file_header:
        header, source = file_header, "file"
        key = ("file", str(path), stat.st_mtime_ns, stat.st_size)
        updated_at = float(stat.st_mtime)
    else:
        env_header = _env_cookie()
        if env_header:
            header, source, key, updated_at = env_header, "env", "env", 0.0
        else:
            header, source, key, updated_at = "", "", "missing", 0.0
    with _lock:
        previous = _cookie_state
        changed = previous["key"] is not None and (
            previous["header"] != header or previous["source"] != source
        )
        previous.update(key=key, header=header, source=source, updated_at=updated_at)
        if changed:
            _channels_state.update(at=0.0, columns=[])
            _catalog_state.update(at=0.0, data=None)
            _status_state.update(
                state="unknown", message="", source=source,
                configured=bool(header), updated_at=updated_at, checked_at=0.0,
            )
        else:
            _status_state.update(
                source=source, configured=bool(header), updated_at=updated_at,
            )
        snapshot = {
            "header": previous["header"], "source": previous["source"],
            "updated_at": previous["updated_at"], "key": previous["key"],
        }
    if changed and header:
        print("[epic-tv] cookie recargada; se validará sin reiniciar", flush=True)
    return snapshot


def _set_status(state: str, message: str = "", *, checked: bool = False) -> None:
    now = time.time()
    with _lock:
        previous_state = _status_state.get("state") or ""
        previous_message = _status_state.get("message") or ""
        _status_state.update(
            state=state, message=message,
            source=_cookie_state.get("source") or "",
            configured=bool(_cookie_state.get("header")),
            updated_at=_cookie_state.get("updated_at") or 0.0,
        )
        if checked or state in ("ok", "expired", "unavailable"):
            _status_state["checked_at"] = now
        if state == "ok":
            _status_state["last_ok_at"] = now
    changed = state != previous_state or (state == "expired" and message != previous_message)
    if not changed or not enabled():
        return
    if state == "ok":
        print(f"[epic-tv] cookie bx_web válida ({message or 'canales disponibles'})", flush=True)
    elif state == "expired":
        print(
            f"[epic-tv] AVISO: cookie bx_web vencida o rechazada ({message or 'sin detalle'}). "
            f"Guarda una nueva en {cookie_path()}; se recarga sin reiniciar.",
            flush=True,
        )
    elif state == "missing":
        print(
            f"[epic-tv] AVISO: falta cookie bx_web. {_missing_message()}; "
            "se recarga sin reiniciar.",
            flush=True,
        )
    elif state == "unavailable":
        print(
            f"[epic-tv] no se pudo validar la cookie bx_web ({message or 'sin conexión'}); "
            "se reintentará.",
            flush=True,
        )


def cookie() -> str:
    """Cookie del sitio; acepta el valor de bx_web o la cabecera Cookie completa."""
    header = _cookie_snapshot()["header"]
    if not header and enabled():
        _set_status("missing", _missing_message())
    return header


def status() -> Dict[str, Any]:
    """Estado público del proveedor (sin valor de cookie) para logs y admin."""
    is_enabled = enabled()
    if not is_enabled:
        with _lock:
            _status_state.update(state="disabled", message="KINORA_EPIC_TV_ENABLED=0")
    else:
        if not _cookie_snapshot()["header"]:
            _set_status("missing", _missing_message())
    with _lock:
        return {
            "enabled": is_enabled,
            "configured": bool(_cookie_state.get("header")),
            "state": _status_state.get("state") or ("missing" if is_enabled else "disabled"),
            "message": _status_state.get("message") or "",
            "source": _cookie_state.get("source") or "",
            "file": str(cookie_path()),
            "updated_at": float(_status_state.get("updated_at") or 0.0),
            "checked_at": float(_status_state.get("checked_at") or 0.0),
            "last_ok_at": float(_status_state.get("last_ok_at") or 0.0),
        }


def _slug(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:80]


def _channel_key(value: Any) -> str:
    """Normaliza nombres de canal como el plugin: sin acentos, + → plus, sin HD/SD ni ceros."""
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    text = text.replace("+", "plus")
    text = _SUFFIX_RE.sub(" ", text)
    text = re.sub(r"\b0+(?=\d)", "", text)
    return re.sub(r"[^a-z0-9]", "", text)


def _logo(value: Any) -> str:
    url = str(value or "").strip()
    if url.startswith("/"):
        url = BASE + url
    return url if url.startswith("https://") else ""


def _load_events() -> Optional[List[Dict[str, Any]]]:
    now = time.monotonic()
    with _lock:
        if _agenda_state["events"] is not None and now - _agenda_state["at"] < _AGENDA_TTL:
            return _agenda_state["events"]
    try:
        data = _api_json("GET", AGENDA_PATH)
    except (Exception, cancel.ChainCancelled):
        data = None
    events = data.get("eventos") if isinstance(data, dict) else None
    if not isinstance(events, list):
        print("[epic-tv] agenda sin eventos", flush=True)
        with _lock:
            return _agenda_state["events"]
    events = [event for event in events if isinstance(event, dict)]
    with _lock:
        _agenda_state.update(at=time.monotonic(), events=events)
    return events


def _fetch(
    _session,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    method: str = "GET",
    data: Optional[bytes] = None,
    limit: int = 2_000_000,
    timeout: float = _TIMEOUT,
    redirects: int = 3,
    return_status: bool = False,
) -> Any:
    """GET/POST con tope de saltos y validación anti-SSRF del host.

    Usa `http_client` (curl_cffi + UA Chrome de escritorio) en lugar del
    `session` recibido: el borde de Cinebetix rechaza requests plano con 401.
    """
    status = 0
    for _hop in range(redirects + 1):
        cancel.check()
        if not _host_ok(url, catalog=True)[0]:
            return (0, b"") if return_status else b""
        if method.upper() == "POST":
            response = http_client.post(
                url, data=data, headers=headers or {}, timeout=timeout, allow_redirects=False,
            )
        else:
            response = http_client.get(
                url, headers=headers or {}, timeout=timeout, allow_redirects=False,
            )
        try:
            status = int(response.status_code)
            if status in (301, 302, 303, 307, 308):
                target = urljoin(url, response.headers.get("Location") or "")
                if not target or target == url:
                    return (status, b"") if return_status else b""
                url = target
                continue
            if status not in (200, 206):
                return (status, b"") if return_status else b""
            result = bytes(response.content[:limit])
            return (status, result) if return_status else result
        finally:
            response.close()
    return (status, b"") if return_status else b""


def _app_headers(*, json_body: bool = False) -> Dict[str, str]:
    # El borde devuelve 403 HTML sin Sec-Fetch-* (cliente que no parece navegador)
    # antes de mirar la cookie; con cabeceras de XHR real la API responde 401
    # HUMAN_VERIFICATION_REQUIRED si el pase bx_web vencio.
    headers = {
        "Accept": "application/json",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
        "User-Agent": _UA,
        "Referer": BASE + "/",
        "Origin": BASE,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    if json_body:
        headers["Content-Type"] = "application/json; charset=utf-8"
    ck = cookie()
    if ck:
        headers["Cookie"] = ck
    return headers


def _api_json_result(
    method: str, path: str, body: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Any]:
    url = path if path.startswith("https://") else BASE + path
    payload = json.dumps(body or {}).encode("utf-8") if body is not None else None
    try:
        status, raw = _fetch(
            None, url, headers=_app_headers(json_body=body is not None),
            method=method, data=payload, return_status=True,
        )
    except (Exception, cancel.ChainCancelled):
        return 0, None
    if not raw:
        return status, None
    try:
        return status, json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return status, None


def _api_json(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
    return _api_json_result(method, path, body)[1]


def _columns(ttl: float = _CHANNELS_TTL) -> List[Dict[str, Any]]:
    """Columnas de canales de /api/channels; se conserva la última copia si falla."""
    now = time.monotonic()
    with _lock:
        if _channels_state["columns"] and now - _channels_state["at"] < ttl:
            return list(_channels_state["columns"])
    if not cookie():
        _set_status("missing", _missing_message())
        with _lock:
            return list(_channels_state["columns"])
    try:
        result = _api_json_result("POST", CHANNELS_PATH, {})
        status, data = result if isinstance(result, tuple) and len(result) == 2 else (0, None)
    except (Exception, cancel.ChainCancelled):
        status, data = 0, None
    payload = data.get("data") if isinstance(data, dict) else None
    columns = payload.get("liveColumnList") if isinstance(payload, dict) else None
    if isinstance(columns, list):
        with _lock:
            _channels_state.update(at=time.monotonic(), columns=columns)
        _set_status("ok", f"{len(columns)} columnas", checked=True)
        return columns
    if status == 403:
        # 403 del borde WAF (IP marcada o cliente sin Sec-Fetch-*), no de la cookie.
        _set_status("unavailable", "HTTP 403: Cinebetix bloquea a este servidor, no es la cookie", checked=True)
    elif status == 401:
        _set_status("expired", f"HTTP {status}", checked=True)
    elif status == 200:
        _set_status("expired", "respuesta sin liveColumnList", checked=True)
    elif status == 0:
        _set_status("unavailable", "sin respuesta de Cinebetix", checked=True)
    else:
        _set_status("unavailable", f"HTTP {status}", checked=True)
    with _lock:
        return list(_channels_state["columns"])


def _playable(session, url: str, headers: Dict[str, str]) -> str:
    """Manifiesto vivo + primer segmento: devuelve la URL que se puede servir."""
    blob = _fetch(session, url, headers=headers, limit=512_000, timeout=6)
    if not blob.startswith(b"#EXTM3U"):
        return ""
    text = blob.decode("utf-8", "replace")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return ""
    media_url = url
    if "#EXT-X-STREAM-INF:" in text:
        media_url = urljoin(url, lines[0])
        blob = _fetch(session, media_url, headers=headers, limit=512_000, timeout=6)
        if not blob.startswith(b"#EXTM3U"):
            return ""
        text = blob.decode("utf-8", "replace")
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            return ""
    if "#EXTINF:" not in text or "#EXT-X-KEY:" in text:
        return ""
    segment = urljoin(media_url, lines[-1])
    chunk = _fetch(session, segment, headers={**headers, "Range": "bytes=0-1023"}, limit=1024, timeout=6)
    if not chunk:
        return ""
    if chunk.startswith(_BINARY) or chunk[4:8] in (b"styp", b"moof", b"ftyp", b"mdat", b"sidx"):
        return url
    return ""


def _stream_url(raw_url: Any) -> str:
    url = str(raw_url or "").strip()
    if url.startswith("/"):
        url = BASE + url
    if not url.startswith("https://") or not _host_ok(url, catalog=True)[0]:
        return ""
    return url


def _stream_headers(url: str) -> Dict[str, str]:
    if not url.startswith(BASE + "/"):
        return {}
    headers = {
        "Accept": "*/*",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
        "User-Agent": _UA,
        "Referer": BASE + "/",
        "Origin": BASE,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    ck = cookie()
    if ck:
        headers["Cookie"] = ck
    return headers


def _play(channel: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    url = _stream_url(channel.get("playUrl"))
    if not url:
        return None
    headers = _stream_headers(url)
    try:
        winner = _playable(None, url, headers)
    except (Exception, cancel.ChainCancelled):
        winner = ""
    if not winner:
        print(f"[epic-tv] canal sin señal: {urlsplit(url).hostname or '?'}", flush=True)
        return None
    print(f"[epic-tv] ok {urlsplit(url).hostname or '?'}", flush=True)
    return {"url": winner, "ref": "", "headers": headers}


def _event_links(event: Dict[str, Any]) -> List[str]:
    names: List[str] = []
    for link in event.get("enlaces") or []:
        if not isinstance(link, dict):
            continue
        stream_param = ""
        web = str(link.get("web") or "")
        if web:
            try:
                stream_param = (parse_qs(urlsplit(web).query).get("stream") or [""])[0]
            except ValueError:
                stream_param = ""
        for value in (link.get("canal"), link.get("nombre"), stream_param):
            if value:
                names.append(str(value))
    return names


def _match_channel(columns: List[Dict[str, Any]], names: List[str]) -> Optional[Dict[str, Any]]:
    entries: List[Tuple[str, Dict[str, Any]]] = []
    for column in columns or []:
        if not isinstance(column, dict):
            continue
        for channel in column.get("liveAddressList") or []:
            if not isinstance(channel, dict) or not channel.get("webPlayable") or not channel.get("playUrl"):
                continue
            entries.append((_channel_key(channel.get("channelName")), channel))
    keys = [key for key in (_channel_key(name) for name in names) if len(key) >= 3]
    for key in keys:
        for name, channel in entries:
            if name == key:
                return channel
    for key in keys:
        for name, channel in entries:
            index = name.find(key)
            if index < 0:
                continue
            if re.match(r"^(\d|plus)", name[index + len(key):]):
                continue
            return channel
    return None


def build_catalog(columns: List[Dict[str, Any]], events: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Convierte columnas + agenda en las categorías que espera `/api/tv/catalog`."""
    categories: List[Dict[str, Any]] = []
    for column in columns or []:
        if not isinstance(column, dict):
            continue
        column_name = str(column.get("columnName") or "").strip()
        cat_id = _slug(column_name) or "canales"
        channels: List[Dict[str, Any]] = []
        seen = set()
        for channel in column.get("liveAddressList") or []:
            if not isinstance(channel, dict) or not channel.get("webPlayable") or not channel.get("playUrl"):
                continue
            code = str(channel.get("channelCode") or "").strip()
            name = str(channel.get("channelName") or "").strip()
            if not code or not name or code.lower() in seen:
                continue
            seen.add(code.lower())
            slug = f"epic-{cat_id}-{_slug(code) or _slug(name)}"
            channels.append({
                "id": slug,
                "slug": slug,
                "name": name,
                "logo": _logo(channel.get("logoUrl")),
                "language": "es",
                "epic_slug": code,
            })
        if channels:
            categories.append({"id": f"epic-{cat_id}", "label": column_name or "Epic TV", "channels": channels})

    event_channels: List[Dict[str, Any]] = []
    for event in (events or [])[:_MAX_EVENTS]:
        if not isinstance(event, dict) or not event.get("enlaces"):
            continue
        event_id = str(event.get("id") or "").strip()
        if not event_id:
            continue
        title = " vs ".join(
            part for part in (str(event.get("local") or "").strip(), str(event.get("visitante") or "").strip()) if part
        ) or str(event.get("liga") or event.get("deporte") or "Evento").strip()
        slug = f"epic-ev-{_slug(event_id)}"
        event_channels.append({
            "id": slug,
            "slug": slug,
            "name": title[:120],
            "logo": "",
            "language": "es",
            "epic_slug": f"evt:{event_id}",
        })
    if event_channels:
        categories.insert(0, {"id": "epic-eventos", "label": "Partidos de hoy", "channels": event_channels})
    return {"categories": categories}


def catalog_snapshot() -> Tuple[Any, Dict[str, Any]]:
    """(versión, catálogo) como Pluto/TV Plus; vacío sin cookie o sin datos."""
    if not enabled() or not cookie():
        return (0, {"categories": []})
    now = time.monotonic()
    with _lock:
        cached = _catalog_state["data"]
        if cached is not None and now - _catalog_state["at"] < _CATALOG_TTL:
            return _catalog_state["version"], cached
    columns = _columns(ttl=_CATALOG_TTL)
    events = _load_events() if columns else []
    catalog = build_catalog(columns, events)
    with _lock:
        if not catalog["categories"] and _catalog_state["data"] is not None:
            return _catalog_state["version"], _catalog_state["data"]
        if catalog == _catalog_state["data"]:
            _catalog_state["at"] = time.monotonic()
            return _catalog_state["version"], catalog
        _catalog_state.update(
            at=time.monotonic(), version=_catalog_state["version"] + 1, data=catalog,
        )
        return _catalog_state["version"], catalog


def _resolve_channel(code: str) -> Optional[Dict[str, Any]]:
    wanted = str(code or "").strip()
    if not wanted:
        return None
    for column in _columns():
        if not isinstance(column, dict):
            continue
        for channel in column.get("liveAddressList") or []:
            if (
                isinstance(channel, dict)
                and str(channel.get("channelCode") or "").strip() == wanted
                and channel.get("webPlayable") and channel.get("playUrl")
            ):
                return _play(channel)
    return None


def _resolve_event(event_id: str) -> Optional[Dict[str, Any]]:
    wanted = str(event_id or "").strip()
    events = _load_events() or []
    event = next((item for item in events if str(item.get("id")) == wanted), None)
    if not event:
        return None
    channel = _match_channel(_columns(), _event_links(event))
    if not channel:
        print(f"[epic-tv] evento {wanted} sin canal", flush=True)
        return None
    return _play(channel)


def resolve(slug: str) -> Optional[Dict[str, Any]]:
    """{url, ref, headers} del canal (`<channelCode>`) o evento (`evt:<id>`)."""
    if not enabled() or not cookie():
        return None
    key = str(slug or "").strip()
    if not key or len(key) > 200:
        return None
    if not tv_health.acquire(_RESOLVES):
        return None
    try:
        if key.startswith("evt:"):
            return _resolve_event(key[4:])
        return _resolve_channel(key)
    except (Exception, cancel.ChainCancelled):
        print(f"[epic-tv] {key} sin señal", flush=True)
        return None
    finally:
        _RESOLVES.release()


def _check_ttl() -> float:
    raw = (os.environ.get("KINORA_EPIC_COOKIE_CHECK_TTL") or "").strip()
    if not raw:
        return _DEFAULT_CHECK_TTL
    try:
        return max(30.0, float(raw))
    except ValueError:
        return _DEFAULT_CHECK_TTL


def start_monitor() -> None:
    """Hilo daemon que recarga/valida la cookie aunque no haya visitas."""
    global _monitor_started
    with _lock:
        if _monitor_started:
            return
        _monitor_started = True
    threading.Thread(target=_monitor_loop, name="epic-tv-cookie", daemon=True).start()


def _monitor_loop() -> None:
    while True:
        try:
            if not enabled():
                _set_status("disabled", "KINORA_EPIC_TV_ENABLED=0")
            elif cookie():
                with _lock:
                    state = _status_state.get("state") or ""
                    checked = float(_status_state.get("checked_at") or 0.0)
                due = state in ("", "unknown") or time.time() - checked >= _check_ttl()
                if due:
                    _columns(ttl=0)
        except Exception as exc:  # noqa: BLE001
            print(f"[epic-tv] monitor: {type(exc).__name__}", flush=True)
        time.sleep(_MONITOR_TICK)
