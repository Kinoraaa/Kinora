"""Provider ES (latino): TeleLatino VOD, portal «latinotvod».

Flujo (del plugin `xuper-plugin/kino-plugin-telelatino`, verificado con
`scripts/probe_telelatino.py`):

  1) `v3/snToken` (huella del aparato) → `v8/active` → `v2/getFree`
     El aparato queda con una prueba de 3 días: no hay cuentas compartidas.
  2) `searchResourceOrPerson` título → contentId (serie o película)
  3) `v4/getItemData`         serie: capítulos y temporadas hermanas
  4) `v10/startPlayVOD`       pistas (mediaCode + license) y subtítulos
  5) `v15/getSlbInfo`         CDN de VOD con token firmado
  6) URL final: `http://<cdn>/vod/<mediaCode>_media.ts?<token>`

Detalles que costaron tiempo:

  • Cifrado propio, distinto del de Xuper: X25519
    (`key_d = md5(shared||EDC005||pub)`), AES-128-CBC con key=iv=key_d y
    base64 de alfabeto permutado.
  • El CDN **solo habla HTTP** (443 no responde) y entrega MPEG-TS con H.265.
    Por eso el stream sale con `stream_type="ts"` y el player lo manda a
    mpegts.js; `validate.py` y `hls_local` aceptan `http://` únicamente para
    ese tipo.
  • Los CDN con `sign_type=cs` contestan 403: solo sirven `goog` y `aws`.
  • El token ata la IP que lo pidió: tiene que salir por el proxy de Kinora.
  • Cada temporada es otra serie en el portal («Lupin Temp.3»); el capítulo se
    busca por `seriesNumber` dentro de la temporada pedida.
"""
from __future__ import annotations

import calendar
import gzip
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from streams import http_client
from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import YEAR_TOLERANCE, score_query_against_slug
from streams.tmdb_metadata import details

HOSTS = ("https://dcs.xifhzu.com", "https://dcs.dfhlnb.com")
APP_ID = "com.spanish.latinotvod"
APK_VER = "54608"
SPKG_VER = "15"
PORTAL_CODE = "latinotvod"
PWD_SALT = "ntFT65w6itH!lHCPw7D=@qnsFC5adD28"
EDC005 = bytes.fromhex("edc005119b59a57f36fc3e045c9105f8c3582653c4546d557beb3a0d59c67735")
B64 = "jWB7YtC3n9iXbEkUcJl1VxF4STpQoOIaRmh2M-efAgLwPqGr6uyD5vNsdH_Kz0Z8"
COOKIE_HEADERS = (
    "Content-type: application/json;charset=utf-8\r\n"
    "apkVer: 70409\r\n"
    "spkgVer: 2023-03-07 12:22:37_31_12_\r\n"
    "apk: com.android.mgsandroid\r\n"
    "Cache-Control: no-store\r\n"
)
DEVICE: Dict[str, Any] = {
    "appLanguage": "en",
    "cpu": "arm64-v8a",
    "hardwareInfo": "qcom",
    "loginType": "3",
    "model": "Samsung Galaxy A54",
    "product": "a54xq",
    "apkVersion": APK_VER,
    "appId": APP_ID,
    "portalCode": PORTAL_CODE,
    "sysVersion": SPKG_VER,
}

_TIMEOUT = 12.0
_SEARCH_TTL = 1800.0
_PLAY_TTL = 90.0
_UA_PORTAL = "okhttp/3.12.12"
_SESSION_PATH = Path(__file__).resolve().parents[2] / "data" / "telelatino_session.json"

_REV = {ch: i for i, ch in enumerate(B64)}
_lock = threading.RLock()
_cache: Dict[str, Tuple[float, Any]] = {}
_session_cache: Dict[str, Any] = {"sess": None, "at": 0.0}


class PortalError(RuntimeError):
    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = str(code or "")


# ── Cifrado ───────────────────────────────────────────────────────

def _b64_enc(data: bytes) -> str:
    out: List[str] = []
    i = 0
    while i + 2 < len(data):
        n = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
        out.append(B64[(n >> 18) & 63] + B64[(n >> 12) & 63] + B64[(n >> 6) & 63] + B64[n & 63])
        i += 3
    rem = len(data) - i
    if rem == 1:
        n = data[i] << 16
        out.append(B64[(n >> 18) & 63] + B64[(n >> 12) & 63])
    elif rem == 2:
        n = (data[i] << 16) | (data[i + 1] << 8)
        out.append(B64[(n >> 18) & 63] + B64[(n >> 12) & 63] + B64[(n >> 6) & 63])
    return "".join(out)


def _b64_dec(text: str) -> bytes:
    out = bytearray()
    acc = 0
    bits = 0
    for ch in text.rstrip("="):
        acc = (acc << 6) | _REV[ch]
        bits += 6
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xFF)
            acc &= (1 << bits) - 1
    return bytes(out)


def _aes(key: bytes, encrypt: bool):
    return Cipher(algorithms.AES(key), modes.CBC(key)).encryptor() if encrypt else (
        Cipher(algorithms.AES(key), modes.CBC(key)).decryptor()
    )


def _encrypt(plain: bytes, key: bytes) -> str:
    padder = padding.PKCS7(128).padder()
    body = padder.update(plain) + padder.finalize()
    enc = _aes(key, True)
    return _b64_enc(enc.update(body) + enc.finalize())


def _decrypt(blob: str, key: bytes) -> bytes:
    dec = _aes(key, False)
    raw = dec.update(_b64_dec(blob)) + dec.finalize()
    unpad = padding.PKCS7(128).unpadder()
    return unpad.update(raw) + unpad.finalize()


def _derive_key(scalar: bytes) -> bytes:
    priv = X25519PrivateKey.from_private_bytes(scalar)
    pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    shared = priv.exchange(X25519PublicKey.from_public_bytes(EDC005))
    return hashlib.md5(shared + EDC005 + pub).digest()


class Session:
    """Aparato activado: scalar (X25519), sn y tokens del portal."""

    def __init__(self) -> None:
        self.scalar = os.urandom(32)
        self.key = _derive_key(self.scalar)
        self.sn = ""
        self.user_id = ""
        self.user_token = ""
        self.meta: Dict[str, Any] = {}
        self._cookies = ""

    def cookies(self) -> str:
        if not self._cookies:
            pub = X25519PrivateKey.from_private_bytes(self.scalar).public_key().public_bytes(
                Encoding.Raw, PublicFormat.Raw
            )
            mine = _b64_enc(bytes([0x6F, 0x31]) + pub)
            self._cookies = f"d={_encrypt(COOKIE_HEADERS.encode(), self.key)};s={mine}"
        return self._cookies


def _session_path() -> Path:
    override = (os.environ.get("TLTV_SESSION_FILE") or "").strip()
    return Path(override) if override else _SESSION_PATH


def _load_saved() -> Optional[Session]:
    try:
        raw = json.loads(_session_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    scalar = str(raw.get("scalar") or "")
    token = str(raw.get("userToken") or "")
    if len(scalar) != 64 or not token:
        return None
    try:
        sess = Session()
        sess.scalar = bytes.fromhex(scalar)
        sess.key = _derive_key(sess.scalar)
    except (ValueError, TypeError):
        return None
    sess.sn = str(raw.get("sn") or "")
    sess.user_id = str(raw.get("userId") or "")
    sess.user_token = token
    meta = raw.get("meta")
    sess.meta = meta if isinstance(meta, dict) else {}
    if "trialEnd" not in sess.meta:
        # Guardada por una versión anterior, sin el vencimiento bueno.
        sess.meta["trialEnd"] = _trial_end(None, sess.meta.get("remainingDays"), float(raw.get("at") or 0))
    return sess


def _save(sess: Session) -> None:
    path = _session_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "scalar": sess.scalar.hex(),
            "sn": sess.sn,
            "userId": sess.user_id,
            "userToken": sess.user_token,
            "meta": sess.meta,
            "at": int(time.time()),
        }
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError as exc:
        print(f"[TELELATINO] no se pudo guardar la sesión: {exc}", flush=True)


def _trial_end(auths: Any, days: Any, now: float) -> Optional[float]:
    """Cuándo termina la prueba (epoch UTC).

    Manda `expInvalidTime`; `invalidTime` es la hora del alta, y al tomarla por
    vencimiento se registraba un aparato nuevo cada cinco minutos.
    """
    ends = []
    for item in auths if isinstance(auths, list) else ():
        if not isinstance(item, dict) or str(item.get("status")) != "1":
            continue
        for field in ("expInvalidTime", "invalidTime"):
            try:
                ends.append(calendar.timegm(time.strptime(str(item.get(field) or "")[:19], "%Y-%m-%d %H:%M:%S")))
            except ValueError:
                continue
    if ends and max(ends) > now + 60:
        return float(max(ends))
    try:
        return now + int(days) * 86400 if int(days) > 0 else None
    except (TypeError, ValueError):
        return None


# ── Transporte ────────────────────────────────────────────────────

def _call(sess: Session, endpoint: str, bean: Optional[Dict[str, Any]] = None, *, authed: bool = True) -> Any:
    body: Dict[str, Any] = {**DEVICE, "sn": sess.sn, "deviceToken": "", "reserve1": ""}
    if authed:
        body.update({"userId": sess.user_id, "userToken": sess.user_token})
    body.update(bean or {})
    wire = _encrypt(json.dumps(body, separators=(",", ":")).encode(), sess.key)
    headers = {
        "apk": APP_ID,
        "apkVer": APK_VER,
        "spkgVer": SPKG_VER,
        "Content-type": "application/json;charset=utf-8",
        "Cache-Control": "no-store",
        "Cookie": sess.cookies(),
        "User-Agent": _UA_PORTAL,
    }
    last: Optional[BaseException] = None
    for host in HOSTS:
        try:
            response = http_client.post(
                f"{host}/api/portalCore/{endpoint}",
                data=wire.encode(),
                headers=headers,
                timeout=_TIMEOUT,
            )
        except Exception as exc:  # noqa: BLE001 - red: se prueba el host de respaldo
            last = exc
            continue
        code = getattr(response, "status_code", 0)
        text = (getattr(response, "text", "") or "").strip()
        if code != 200 or not text or text[0] in "<!":
            last = PortalError(f"{endpoint}: http {code}", code=f"http{code}")
            continue
        try:
            payload = json.loads(text)
        except ValueError:
            try:
                plain = _decrypt(text, sess.key)
                if plain[:2] == b"\x1f\x8b":
                    plain = gzip.decompress(plain)
                payload = json.loads(plain)
            except Exception as exc:  # noqa: BLE001
                last = PortalError(f"{endpoint}: respuesta no descifrable", code="decode")
                last.__cause__ = exc
                continue
        if not isinstance(payload, dict):
            last = PortalError(f"{endpoint}: respuesta inesperada", code="decode")
            continue
        code_str = str(payload.get("returnCode") if payload.get("returnCode") is not None else "")
        if code_str not in ("", "0"):
            message = str(payload.get("errorMessage") or "").strip()
            raise PortalError(f"{endpoint}: {code_str} {message}".strip(), code=code_str)
        data = payload.get("data")
        if isinstance(data, str) and data:
            data = json.loads(_decrypt(data, sess.key))
        return data if data is not None else payload
    raise PortalError(f"{endpoint}: el portal no respondió ({last})", code="transport")


def _mac() -> str:
    raw = os.urandom(6).hex()
    return ":".join(raw[i : i + 2] for i in range(0, 12, 2))


def _activate() -> Session:
    sess = Session()
    fingerprint = {
        "sn": "",
        "androidId": os.urandom(8).hex(),
        "cpuId": os.urandom(8).hex(),
        "serialNumber": os.urandom(8).hex(),
        "etheMac": _mac(),
        "wifiMac": _mac(),
    }
    token_data = _call(sess, "v3/snToken", fingerprint, authed=False) or {}
    sn_token = str(token_data.get("snToken") or "")
    if not sn_token:
        raise PortalError("v3/snToken sin snToken", code="no_sntoken")
    sess.sn = str(token_data.get("sn") or hashlib.md5((sn_token + PWD_SALT).encode()).hexdigest()).lower()
    active = _call(
        sess,
        "v8/active",
        {
            "snToken": sn_token,
            "authVersion": "",
            "authCode": "",
            "preCode": "",
            "macAddr": _mac(),
            "reserve1": "",
            "openNum": 4,
            "channel": "default",
            "matadata": "",
            "signdata": "",
            "sn": sess.sn,
        },
        authed=False,
    ) or {}
    sess.user_token = str(active.get("userToken") or "")
    sess.user_id = str(active.get("userId") or "")
    meta: Dict[str, Any] = {}
    if str(active.get("getFreeAuthFlag")) == "yes":
        try:
            _call(sess, "v2/getFree", {"portalCode": PORTAL_CODE})
            info = _call(sess, "v9/getAuthInfo", {"type": "1", "lang": "en"}) or {}
            auths = info.get("authInfoList")
            if isinstance(auths, str):
                auths = json.loads(auths or "[]")
            days = info.get("remainingDays")
            meta = {"trialEnd": _trial_end(auths, days, time.time()), "remainingDays": days}
        except PortalError as exc:
            print(f"[TELELATINO] trial: {exc}", flush=True)
    if not sess.user_token:
        raise PortalError("v8/active sin sesión", code="no_session")
    sess.meta = meta
    print(
        f"[TELELATINO] dispositivo nuevo user={sess.user_id} trial={meta.get('remainingDays')}",
        flush=True,
    )
    _save(sess)
    return sess


def _refresh(sess: Session) -> bool:
    """Renueva el token guardado. False = hay que activar otro dispositivo."""
    until = sess.meta.get("trialEnd")
    if isinstance(until, (int, float)) and time.time() >= until:
        print("[TELELATINO] la prueba de 3 días terminó", flush=True)
        return False
    try:
        data = _call(sess, "v5/heartbeat", {}) or {}
    except PortalError as exc:
        print(f"[TELELATINO] heartbeat: {exc}", flush=True)
        return False
    token = str(data.get("userToken") or "")
    if not token:
        return False
    if token != sess.user_token:
        sess.user_token = token
        # En disco también: tras un reinicio el token viejo obligaba a otro aparato.
        _save(sess)
    return True


def _session(*, refresh: bool = False) -> Session:
    """Sesión del aparato (archivo, luego memoria). Activa uno si no hay."""
    with _lock:
        now = time.monotonic()
        cached = _session_cache.get("sess")
        if cached is not None and not refresh and now - float(_session_cache.get("at") or 0) < 300:
            return cached
        sess = cached or _load_saved()
        if sess is None or refresh or not _refresh(sess):
            sess = _activate()
        _session_cache["sess"] = sess
        _session_cache["at"] = now
        return sess


def _cached(key: str, ttl: float, factory):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = factory()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


# ── Catálogo ──────────────────────────────────────────────────────

def _search(titles, *, is_tv: bool) -> List[Tuple[str, str, str]]:
    """(contentId, nombre, estreno) del portal para las variantes del título."""
    variants = [t for t in titles if t]
    if not variants:
        return []
    sess = _session()
    found: List[Tuple[str, str, str]] = []
    for query in variants[:3]:
        try:
            data = _call(
                sess,
                "searchResourceOrPerson",
                {"value": query, "type": "4", "pageNum": 1, "pageSize": 25},
            ) or {}
        except PortalError as exc:
            print(f"[TELELATINO] search {query!r}: {exc}", flush=True)
            continue
        rows = ((data.get("resourceResult") or {}).get("resourceList")) or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            content_id = str(row.get("contentId") or "").strip()
            name = str(row.get("name") or "").strip()
            if not content_id or not name:
                continue
            series = str(row.get("programType") or "").lower() == "series" or str(row.get("type") or "") == "0"
            if bool(series) != bool(is_tv):
                continue
            row_found = (content_id, name, str(row.get("releaseTime") or ""))
            if row_found not in found:
                found.append(row_found)
        if found:
            break
    print(f"[TELELATINO] search is_tv={is_tv} candidatos={len(found)}", flush=True)
    return found


# El portal a veces remata con un punto: «La que se avecina T17.»
_SEASON_SUFFIX = re.compile(r"[\s:,-]*\b(?:temp(?:orada)?\.?|t)\s*(\d{1,2})[\s.]*$", re.I)


def _season_of(name: str) -> Optional[int]:
    """Temporada que anuncia el nombre del portal («Lupin Temp.3», «Breaking Bad T5»)."""
    match = _SEASON_SUFFIX.search(name or "")
    if not match:
        return None
    try:
        value = int(match.group(1))
    except ValueError:
        return None
    return value if 1 <= value <= 60 else None


def _year(stamp: Any) -> Optional[int]:
    match = re.match(r"\s*((?:19|20)\d{2})\b", str(stamp or ""))
    return int(match.group(1)) if match else None


def _same_release(stamp: Any, *years: Optional[int], tolerance: int = YEAR_TOLERANCE) -> bool:
    """¿La fecha del portal cuadra con alguno de los años de TMDB (±1)?

    Sin fecha en un lado no hay con qué comparar y decide el título.
    """
    released, known = _year(stamp), [year for year in years if year]
    return not released or not known or any(abs(released - year) <= tolerance for year in known)


def _season_years(tmdb: str, season: int, show_year: Optional[int]) -> Tuple[Optional[int], ...]:
    """Años que valen para la temporada: el suyo y el de la serie.

    El portal fecha algunas temporadas con el estreno de la serie («The Batman»
    T1 a T5, todas en 2004).
    """
    for row in details(tmdb, "tv").get("season_dates") or ():
        if isinstance(row, (list, tuple)) and len(row) == 2 and row[0] == int(season) and _year(row[1]):
            return _year(row[1]), show_year
    # Sin fecha de la temporada solo se puede juzgar la primera.
    return (show_year,) if int(season) == 1 else ()


def _show_confirmed(
    numbers: Dict[str, int], candidates: List[Tuple[str, str, str]], tmdb: str,
) -> bool:
    """¿Otra temporada de la misma serie sí cuadra con TMDB?

    El portal fecha mal alguna suelta (LazyTown T1 en 2009, con la T2 en 2006):
    si una hermana coincide en número y año, la serie es la que se busca.
    """
    for content_id, _name, released in candidates:
        years = _season_years(tmdb, numbers[content_id], None) if content_id in numbers else ()
        if _year(released) and any(years) and _same_release(released, *years):
            return True
    return False


def _rank(
    candidates: List[Tuple[str, str, str]], titles, *, season: Optional[int] = None,
    years: Tuple[Optional[int], ...] = (),
) -> List[Tuple[int, str, str]]:
    """(score, contentId, nombre) probando todas las variantes del título.

    En series (`season`) cada temporada es una ficha aparte: la pedida va primero
    y las demás solo sirven para llegar a ella. La fecha descarta lo que se llama
    igual pero es otra obra.
    """
    year = getattr(titles, "year", None)
    variants = [t for t in titles if t]
    ranked: List[Tuple[int, int, str, str]] = []
    for content_id, name, released in candidates:
        # «Hechizada T3» se compara como «Hechizada»: la temporada no es parte del título.
        bare = name if season is None else _SEASON_SUFFIX.sub("", name) or name
        best = 0
        for title in variants:
            try:
                best = max(best, score_query_against_slug(title, bare, year=year))
            except Exception:  # noqa: BLE001
                continue
        if best <= 0:
            continue
        same = season is None or (_season_of(name) or 1) == int(season)
        # Con palabras de más puede ser la secuela del año siguiente («Equestria
        # Girls - Rainbow Rocks»): ahí el año tiene que ser el mismo.
        extra_words = best % 10 != 0
        if same and not _same_release(released, *years, tolerance=0 if extra_words else YEAR_TOLERANCE):
            continue
        ranked.append((int(same), best, content_id, name))
    ranked.sort(key=lambda item: (-item[0], -item[1]))
    return [(score, content_id, name) for _same, score, content_id, name in ranked]


def _detail(sess: Session, content_id: str, kind: str = "0") -> Dict[str, Any]:
    data = _call(
        sess,
        "v4/getItemData",
        {"contentId": content_id, "language": "en", "sortType": "", "type": kind},
    ) or {}
    return data


def _asset(detail: Dict[str, Any]) -> Dict[str, Any]:
    return detail.get("assetData") if isinstance(detail.get("assetData"), dict) else detail


def _season_series(
    detail: Dict[str, Any], series_id: str, name: str, season: int,
) -> Tuple[Optional[str], Dict[str, Any], Dict[str, int]]:
    """(contentId de la temporada pedida, asset, {contentId: temporada} de la serie).

    Cada temporada es otra serie. Si la pedida no está, el id es None: antes se
    devolvía la que hubiera y «Los Simpson» 38x7 daba el capítulo 7 de la T37.
    """
    asset = _asset(detail)
    numbers: Dict[str, int] = {}
    for entry in asset.get("sameSeasonSeriesList") or []:
        if not isinstance(entry, dict):
            continue
        try:
            number = int(entry.get("seasonNumber") or 0)
        except (TypeError, ValueError):
            continue
        sid = str(entry.get("contentId") or "").strip()
        if sid:
            numbers[sid] = number
    own = _season_of(name) or numbers.get(series_id) or 1
    if own == int(season):
        return series_id, asset, numbers
    for sid, number in numbers.items():
        if number == int(season) and sid != series_id:
            return sid, _asset(_detail(_session(), sid, "0")), numbers
    return None, {}, numbers


def _episode_id(asset: Dict[str, Any], episode: int) -> Optional[str]:
    programs = [p for p in (asset.get("simpleProgramList") or []) if isinstance(p, dict)]
    if not programs:
        return None
    numbered = False
    for entry in programs:
        number = str(entry.get("seriesNumber") or "").strip()
        if not number.isdigit():
            continue
        numbered = True
        if int(number) == int(episode):
            content_id = str(entry.get("contentId") or "").strip()
            if content_id:
                return content_id
    # La posición en la lista solo vale si el portal no numera los capítulos.
    if numbered:
        return None
    index = max(0, int(episode) - 1)
    if index < len(programs):
        return str(programs[index].get("contentId") or "").strip() or None
    return None


# ── Reproducción ──────────────────────────────────────────────────

def _variants(play: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for episode in (play.get("episodeList") or [])[:1]:
        for group in episode.get("totalMovieList") or []:
            for track in (group or {}).get("movieList") or []:
                if not isinstance(track, dict):
                    continue
                code = str(track.get("contentId") or "").strip()
                if not code:
                    continue
                license_value = ""
                for entry in track.get("licenseList") or []:
                    if isinstance(entry, dict) and str(entry.get("license") or "").strip():
                        license_value = str(entry["license"]).strip()
                        break
                out.append(
                    {
                        "code": code,
                        "quality": str(track.get("quality") or group.get("quality") or "").lower(),
                        "format": str(track.get("videoFormat") or "").lower(),
                        "license": license_value,
                    }
                )
    return out


def _rank_variants(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    heights = {"1080p": 1080, "720p": 720, "480p": 480, "360p": 360}
    return sorted(
        items,
        key=lambda item: (-heights.get(item["quality"], 0), 0 if item["format"] == "mp4" else 1),
    )


def _cdns(slb: Dict[str, Any]) -> List[Dict[str, str]]:
    """CDN de VOD utilizables: `goog` primero. `cs` necesita otra firma (403)."""
    out: List[Dict[str, str]] = []
    for cdn in slb.get("cdn_list") or []:
        if not isinstance(cdn, dict) or str(cdn.get("tag") or "") != "vod":
            continue
        for entry in cdn.get("url_list") or []:
            if not isinstance(entry, dict):
                continue
            query = str(entry.get("url") or "")
            auth = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
            if not auth.get("token") or auth.get("sign_type") == "cs":
                continue
            for key in ("main_addr", "spared_addr"):
                host = str(auth.get(key) or cdn.get(key) or "")
                host = host.replace("https://", "").replace("http://", "").rstrip("/")
                if host and host not in [item["host"] for item in out]:
                    out.append({"host": host, "auth": auth})
    return [item for item in out if item["auth"].get("sign_type") == "goog"] + [
        item for item in out if item["auth"].get("sign_type") != "goog"
    ]


def _cdn_url(code: str, cdn: Dict[str, str]) -> str:
    auth = cdn["auth"]
    host = cdn["host"]
    query = {
        "dev_id": auth.get("dev_id", ""),
        "user_id": auth.get("user_id", ""),
        "trans_id": auth.get("session_id", ""),
        "expired": auth.get("expired", ""),
        "app_id": APP_ID,
        "app_ver": APK_VER,
        "host": host,
        "media_code": code,
        "auth_id": auth.get("auth_id") or f"{auth.get('user_id', '')}_{APP_ID}__0",
        "client_ip": auth.get("client_ip", ""),
        "token": auth.get("token", ""),
    }
    tail = "&".join(f"{quote(str(k))}={quote(str(v))}" for k, v in query.items())
    return f"http://{host}/vod/{code}_media.ts?{tail}"


def _resolve(tmdb: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    key = f"tt:{tmdb}:{int(is_tv)}"
    # Tal cual, sin pasarlo a lista: ahí viaja el año de estreno.
    titles = _cached(key, _SEARCH_TTL, lambda: BaseProvider.titles(tmdb, is_tv=is_tv))
    if not titles:
        return empty_result("telelatino", error="telelatino_needs_title")
    candidates = _cached(key + ":search", _SEARCH_TTL, lambda: _search(titles, is_tv=is_tv))
    show_year = getattr(titles, "year", None)
    years = _season_years(tmdb, season, show_year) if is_tv else (show_year,)
    ranked = _rank(candidates, titles, season=season if is_tv else None, years=years)
    if not ranked:
        return empty_result("telelatino", error="telelatino_no_match")

    sess = _session()
    last_error = "telelatino_no_match"
    seen: set = set()
    tries = 0
    for _score, series_id, name in ranked:
        if series_id in seen:
            continue  # misma serie que una ya mirada
        if tries >= 3:
            break
        tries += 1
        play_series = series_id if is_tv else ""
        try:
            target = series_id
            if is_tv:
                found, asset, numbers = _season_series(
                    _detail(sess, series_id, "0"), series_id, name, season,
                )
                seen.update(numbers)
                if not found or not (
                    _same_release(asset.get("releaseTime"), *years)
                    or _show_confirmed(numbers, candidates, tmdb)
                ):
                    last_error = "telelatino_no_season"
                    continue
                play_series = found
                target = _episode_id(asset, episode) or ""
                if not target:
                    last_error = "telelatino_no_episode"
                    continue
            play_key = f"play:{target}:{play_series}"
            play = _cached(
                play_key,
                _PLAY_TTL,
                lambda t=target, s=play_series: _call(
                    sess,
                    "v10/startPlayVOD",
                    {
                        "authType": "",
                        "columnId": 0,
                        "contentId": t,
                        "seriesContentId": s,
                        "startTime": 0,
                        "type": "1",
                    },
                ) or {},
            )
        except PortalError as exc:
            print(f"[TELELATINO] {name}: {exc}", flush=True)
            last_error = f"telelatino_{exc.code or 'portal'}"
            continue

        variants = _rank_variants(_variants(play))
        if not variants:
            last_error = "telelatino_premium"
            continue
        try:
            slb = _cached("slb", 600.0, lambda: _call(sess, "v15/getSlbInfo", {
                "hasPay": "0",
                "userIdentity": "1",
                "type": "merge",
                "appVer": APK_VER,
                "lang": "en",
                "encMediaSupported": 1,
                "appParams": "",
                "pipFlag": "0",
                "deviceTag": "",
            }) or {})
        except PortalError as exc:
            print(f"[TELELATINO] slb: {exc}", flush=True)
            return empty_result("telelatino", error=f"telelatino_{exc.code or 'slb'}")
        cdns = _cdns(slb)
        if not cdns:
            return empty_result("telelatino", error="telelatino_no_cdn")

        heights: Dict[str, str] = {}
        for variant in variants[:2]:
            for cdn in cdns[:2]:
                heights.setdefault(_cdn_url(variant["code"], cdn), variant["quality"])
        urls = list(heights)
        if not urls:
            last_error = "telelatino_no_url"
            continue
        print(
            f"[TELELATINO] OK {name!r} S{season}E{episode} pistas={len(variants)} "
            f"cdns={len(cdns)} tipo=ts",
            flush=True,
        )
        return ok_result(
            "telelatino",
            urls[0],
            stream_type="ts",
            candidates=urls,
            ref_url="",
            quality=variants[0]["quality"],
            heights=heights,
            # Un navegador sin H.265 lo pondría en negro: el reproductor pasa a la siguiente fuente.
            codec="hevc",
            lang="es",
        )
    return empty_result("telelatino", error=last_error)


class TeleLatinoProvider(BaseProvider):
    name = "telelatino"
    langs = ("es",)
    lookup_timeout = 22.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="telelatino_needs_tmdb")
        try:
            return _resolve(tmdb, is_tv=False)
        except PortalError as exc:
            print(f"[TELELATINO] {exc}", flush=True)
            return empty_result(self.name, error=f"telelatino_{exc.code or 'portal'}")

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="telelatino_needs_tmdb")
        try:
            return _resolve(tmdb, is_tv=True, season=season, episode=episode)
        except PortalError as exc:
            print(f"[TELELATINO] {exc}", flush=True)
            return empty_result(self.name, error=f"telelatino_{exc.code or 'portal'}")
