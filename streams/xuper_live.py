"""TV en vivo de XuperTV (portal «masnew»).

Flujo, verificado contra el portal (dic-2026):

  1) `getNextColumns` con `columnCode="masnew_live"`  → categorías (nombre y columnId).
  2) `v6/getLiveData` con ese columnId               → canales (channelCode, nombre, logo).
  3) `v4/startPlayLive` con `channelCode`            → `liveAddressList[].license`.
  4) `v15/getSlbInfo` con `liveCodeList=[channel]`   → CDN `tag='live'`, entrada `sign_type=cfl`.
  5) `GET http://<host>/live/<channelCode>.m3u8`      con headers `Content-Auth`
     (token + `sign2` fresca, ver `streams/xuper_sign.py`) y `Content-License`.

La lista de canales la da el portal: no hay nombres ni ids fijos. El único
constante es el código raíz `masnew_live`; el columnId del listado completo se
descubre en `getNextColumns`.

El token de `Content-Auth` caduca (unas 4 h) y va atado a la IP del servidor,
así que la sesión se renueva sola al resolver o cuando el getter de headers
detecta que venció. Los segmentos del CDN no piden cabeceras; la playlist sí.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from streams import portal, tv_groups
from streams.xuper_sign import now_moment_ms, sign_o3

_ROOT_CODE = "masnew_live"
_TIMEOUT = 20.0
_CATALOG_TTL = 600.0
_CATALOG_RETRY = 60.0
_SLB_TTL = 300.0
_CHANNEL_PAGE = 1000
_MAX_PAGES = 5
_COLUMN_PAGE = 30
_COLUMNS_TTL = 6 * 3600.0
_COLUMNS_RETRY = 900.0
_UA = portal.UA_CDN

_lock = threading.Lock()
_catalog_state: Dict[str, Any] = {"at": 0.0, "version": 0, "data": None, "retry": 0.0}
# Lo que dicen las columnas del portal de cada canal: {código: (grupo, país)}.
_columns: Dict[str, Any] = {"next": 0.0, "groups": {}, "running": False}
_slb_cache: Dict[str, Tuple[float, Dict[str, str]]] = {}


def _call(method: str, bean: Dict[str, Any]) -> Any:
    return portal.call(method, bean, timeout=_TIMEOUT)


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _host_only(value: str) -> str:
    """`http://host/v3/youshi/` → `host` (el CDN quiere solo el host en la ruta)."""
    host = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", _clean(value))
    return host.split("/", 1)[0].strip()


# --------------------------------------------------------------------------- #
# Catálogo
# --------------------------------------------------------------------------- #


def categories() -> List[Dict[str, Any]]:
    """Categorías del vivo; la primera suele ser `ChannelList` (todos)."""
    items: List[Any] = []
    for page in range(1, _MAX_PAGES + 1):
        data = _call(
            "getNextColumns",
            {"columnCode": _ROOT_CODE, "pageNum": page, "pageSize": _COLUMN_PAGE, "version": ""},
        ) or {}
        rows = data.get("recommendList") or []
        # Un portal que ignore la página devolvería siempre la misma.
        if rows and rows[0] in items:
            break
        items.extend(rows)
        if len(rows) < _COLUMN_PAGE:
            break
    out: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            column_id = int(item.get("columnId") or item.get("id"))
        except (TypeError, ValueError):
            continue
        name = _clean(item.get("name") or item.get("alias"))
        if name:
            out.append({"id": column_id, "name": name})
    return out


def _channel_list(column_id: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for page in range(1, _MAX_PAGES + 1):
        data = _call(
            "v6/getLiveData",
            {
                "columnId": int(column_id),
                "pageNum": page,
                "pageSize": _CHANNEL_PAGE,
                "dataVersion": "",
                "expireTimeStr": "",
            },
        ) or {}
        rows = [item for item in (data.get("channelList") or []) if isinstance(item, dict)]
        if rows and out and rows[0].get("channelCode") == out[0].get("channelCode"):
            break
        out.extend(rows)
        if len(rows) < _CHANNEL_PAGE:
            break
    return out


_COUNTRIES = {
    "venezuela": "VE", "colombia": "CO", "ecuador": "EC", "chile": "CL", "méxico": "MX", "perú": "PE",
    "bolivia": "BO", "uruguay": "UY", "paraguay": "PY", "panamá": "PA", "puerto rico": "PR",
    "españa": "ES", "costa rica": "CR", "estados unidos": "US", "argentina": "AR", "guatemala": "GT",
    "honduras": "HN", "el salvador": "SV", "nicaragua": "NI", "república dominicana": "DO", "cuba": "CU",
    "centroamérica": "",
}


def _column_kind(name: str) -> Optional[Tuple[str, str]]:
    """(grupo, país) de una columna del portal; None si no clasifica nada."""
    key = name.lower().strip()
    if key in _COUNTRIES:
        return "", _COUNTRIES[key]
    if key.endswith(" pass"):
        return "deportes", ""
    if key in ("channellist", "vivo gratis", "más popular", "full hd", "hd+(265)", "playback"):
        return None
    group = tv_groups.by_name(name)
    return (group, "") if group else None


def _load_columns(groups: List[Dict[str, Any]]) -> None:
    """Lee las columnas (unas 25 llamadas) en segundo plano y las guarda 6 h."""
    found: Dict[str, Tuple[str, Optional[str]]] = {}
    complete = True
    for group in groups:
        kind = _column_kind(group["name"])
        if kind is None:
            continue
        try:
            rows = _channel_list(group["id"])
        except Exception as exc:  # noqa: BLE001 - una columna caída no descarta las demás
            print(f"[xuper-live] columna {group['id']}: {type(exc).__name__}", flush=True)
            complete = False
            continue
        for item in rows:
            code = _clean(item.get("channelCode"))
            theme, country = found.get(code, ("", None))
            found[code] = (theme or kind[0], country or (kind[1] if not kind[0] else country))
    with _lock:
        if found:
            _columns["groups"] = {**_columns["groups"], **found}
            # El próximo pedido rearma el catálogo ya clasificado.
            _catalog_state["at"] = -_CATALOG_TTL
        _columns["next"] = time.monotonic() + (_COLUMNS_TTL if complete else _COLUMNS_RETRY)
        _columns["running"] = False


def _refresh_columns(groups: List[Dict[str, Any]]) -> None:
    with _lock:
        if _columns["running"] or time.monotonic() < _columns["next"]:
            return
        _columns["running"] = True
    threading.Thread(target=_load_columns, args=(groups,), daemon=True).start()


def _place(code: str, name: str) -> Tuple[str, str]:
    """(grupo, país) del canal: manda su nombre, luego el país y por último la columna.

    El portal mete en «Deportes» o «Cine y Series» a los canales nacionales que
    alguna vez dan un partido o una película (Caracol, América TV, Latina).
    """
    with _lock:
        theme, country = _columns["groups"].get(code, ("", None))
    group = tv_groups.by_name(name) or ("nacionales" if country is not None else theme) or "entretenimiento"
    return group, country or ""


def _catalog() -> Dict[str, Any]:
    """Catálogo en la forma que espera `/api/tv/catalog`."""
    groups = categories()
    root = next((group for group in groups if group["name"].lower() == "channellist"), None)
    root = root or (groups[0] if groups else {"id": 76182, "name": "ChannelList"})
    _refresh_columns(groups)
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    seen = set()
    for item in _channel_list(root["id"]):
        code = _clean(item.get("channelCode"))
        name = _clean(item.get("name") or item.get("alias"))
        if not code or not name or code in seen:
            continue
        seen.add(code)
        group, country = _place(code, name)
        grouped.setdefault(group, []).append(
            {
                "id": f"xu-{code}",
                "slug": f"xu-{code}",
                "name": name,
                "logo": _clean(item.get("posterUrl")),
                "language": "es",
                "type": "hls",
                "country": country,
            }
        )
    return {
        "categories": [
            {"id": group, "label": label, "channels": grouped[group]}
            for group, label in tv_groups.GROUPS.items()
            if group in grouped
        ]
    }


def catalog_snapshot() -> Tuple[Any, Dict[str, Any]]:
    """(versión, catálogo): la versión avanza en cada refresco correcto."""
    now = time.monotonic()
    with _lock:
        state = dict(_catalog_state)
        if state["data"] is not None and now - state["at"] < _CATALOG_TTL:
            return state["version"], state["data"]
        # Con el portal caído no se le pregunta en cada visita.
        if now < state["retry"]:
            return state["version"], state["data"] or {"categories": []}
    try:
        data = _catalog()
    except Exception as exc:  # noqa: BLE001 - portal caído: se conserva lo último
        print(f"[xuper-live] catálogo: {type(exc).__name__}: {str(exc)[:80]}", flush=True)
        with _lock:
            _catalog_state["retry"] = now + _CATALOG_RETRY
            return _catalog_state["version"], _catalog_state["data"] or {"categories": []}
    with _lock:
        _catalog_state.update({"at": now, "version": _catalog_state["version"] + 1, "data": data})
        return _catalog_state["version"], data


# --------------------------------------------------------------------------- #
# Reproducción
# --------------------------------------------------------------------------- #


def _address_of(play: Dict[str, Any]) -> Tuple[str, str]:
    """(playCode, license) de `liveAddressList`.

    `playCode` no siempre coincide con el `channelCode`: para algunos canales
    (p. ej. `cyx-NatGeoWildHD` → `cyx-A5D9472D…`) la URL del CDN usa el
    playCode y con el channelCode el CDN responde 401.
    """
    for address in play.get("liveAddressList") or []:
        if not isinstance(address, dict):
            continue
        license_value = _clean(address.get("license"))
        if license_value:
            return _clean(address.get("playCode")), license_value
    return "", ""


def _cdn_auth(channel_code: str) -> Dict[str, str]:
    """Entrada `cfl` del SLB para el canal: {auth, host, license?}. Cacheado 5 min."""
    now = time.monotonic()
    with _lock:
        hit = _slb_cache.get(channel_code)
        if hit and now - hit[0] < _SLB_TTL:
            return dict(hit[1])
    data = _call(
        "v15/getSlbInfo",
        {
            "hasPay": "0",
            "userIdentity": "1",
            "type": "merge",
            "appVer": portal.APK_VERSION,
            "lang": "es",
            "encMediaSupported": 1,
            "liveCodeList": [channel_code],
            "appParams": "",
            "reserve1": portal.FIXED_RESERVE1,
            "pipFlag": "0",
        },
    ) or {}
    for cdn in data.get("cdn_list") or []:
        if not isinstance(cdn, dict) or _clean(cdn.get("tag")) != "live":
            continue
        for entry in cdn.get("url_list") or []:
            if not isinstance(entry, dict):
                continue
            auth = _clean(entry.get("url"))
            if "sign_type=cfl" not in auth:
                continue
            host = _host_only(cdn.get("main_addr") or cdn.get("spared_addr") or "")
            if host:
                found = {"auth": auth, "host": host}
                with _lock:
                    _slb_cache[channel_code] = (time.monotonic(), found)
                return dict(found)
    raise portal.PortalError("getSlbInfo sin CDN live cfl", code="no_cdn")


def _strip_sign(auth: str) -> str:
    """Quita una firma previa para no duplicar parámetros."""
    return re.sub(r"[&?](?:sign2_method|instance|start_moment|sign2)=[^&]*", "", auth or "")


class _CdnSession:
    """Sesión del CDN: firma un `Content-Auth` fresco por petición."""

    def __init__(self, channel_code: str, media_code: str, url: str, auth: str, license_value: str) -> None:
        self.channel_code = channel_code
        self.media_code = media_code
        self.url = url
        self.license = license_value
        self._set_auth(auth)
        self._lock = threading.Lock()

    def _set_auth(self, auth: str) -> None:
        self.auth = _strip_sign(auth)
        match = re.search(r"[?&]token=([0-9A-Fa-f]{32})", self.auth)
        self.token = match[1] if match else ""
        expired = re.search(r"[?&]expired=(\d+)", self.auth)
        self.expires = int(expired[1]) if expired else 0

    def _refresh(self) -> None:
        """Renueva token y licencia del portal cuando el actual venció."""
        try:
            play = _call("v4/startPlayLive", {"channelCode": self.channel_code, "columnId": 0, "type": "1"}) or {}
            media_code, license_value = _address_of(play)
            cdn = _cdn_auth(self.channel_code)
        except Exception as exc:  # noqa: BLE001
            print(f"[xuper-live] refresco {self.channel_code}: {type(exc).__name__}", flush=True)
            return
        with self._lock:
            if license_value:
                self.license = license_value
            if media_code:
                self.media_code = media_code
            self._set_auth(cdn["auth"])

    def headers(self) -> Dict[str, str]:
        with self._lock:
            if not self.token or (self.expires and time.time() > self.expires - 120):
                refresh = True
            else:
                refresh = False
        if refresh:
            self._refresh()
        with self._lock:
            moment = now_moment_ms()
            content_auth = (
                f"{self.auth}&sign2_method=sign_o3&instance=0"
                f"&start_moment={moment}&sign2={sign_o3(self.token, moment)}"
            )
            return {
                "Content-Auth": content_auth,
                "Content-License": self.license,
                "User-Agent": _UA,
                "App": portal.APP_ID,
                "App-Version": portal.APK_VERSION,
                "X-Buffer": "0",
            }


def resolve(channel_slug: str) -> Optional[Dict[str, Any]]:
    """{url, ref, headers, allow_http} del canal, o None si no hay señal.

    `channel_slug` es el canal sin el prefijo `xu-` (el `channelCode` del portal).
    """
    code = _clean(channel_slug)
    if not code or len(code) > 160:
        return None
    try:
        play = _call("v4/startPlayLive", {"channelCode": code, "columnId": 0, "type": "1"}) or {}
        media_code, license_value = _address_of(play)
        cdn = _cdn_auth(code)
    except portal.PortalError as exc:
        print(f"[xuper-live] {code}: {exc}", flush=True)
        return None
    except Exception as exc:  # noqa: BLE001
        print(f"[xuper-live] {code}: {type(exc).__name__}", flush=True)
        return None
    if not license_value:
        print(f"[xuper-live] {code}: sin licencia", flush=True)
        return None
    media_code = media_code or code
    url = f"http://{cdn['host']}/live/{media_code}.m3u8"
    session = _CdnSession(code, media_code, url, cdn["auth"], license_value)
    print(f"[xuper-live] {code} ok cdn={cdn['host']} media={media_code}", flush=True)
    return {"url": url, "ref": "", "headers": session.headers, "allow_http": True}
