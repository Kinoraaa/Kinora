"""Cliente del portal «masnew» que alimenta a XuperTV (3DES + sesión propia).

Protocolo reconstruido del service layer de XuperTV (`service/magis.js`) y
contrastado con el portal real:

  • POST https://<host>/api/portalCore/<método>, con el JSON cifrado en
    **3DES-EDE3/ECB + PKCS#7** y serializado como `hex(ascii(base64(cipher)))`.
    Los hosts rotan; el que responde se recuerda y el que falla se aparta.
  • La respuesta es `{returnCode, errorMessage, data}`. `returnCode` distinto de
    ""/"0" es error de portal: `portal200001` cuenta muerta, `portal100024`
    bloqueo regional (ver `SESSION_DEAD` / `GEO_BLOCKED`). Si `data` viene como
    string, va cifrado con el mismo esquema.
  • Sesión: `v3/snToken` (huella de dispositivo) → `v8/active` → userId/userToken.

La sesión se lee de `data/xuper_seeds.json` (o de `XUPER_SEEDS_FILE`) y el portal
la da por 8 h (`availableTime`). Para que no venza se manda `v5/heartbeat` mientras
haya uso; si aun así vence, se vuelve a entrar con la huella guardada del MISMO
aparato, que conserva la cuenta. Sin semilla no se crea nada, y una cuenta muerta
(`portal200001`) o un bloqueo regional se propagan tal cual. El portal admite una
sola sesión por aparato: no copiar la semilla a otro equipo, se cerrarían entre sí.
Para conseguir una la primera vez:

    python -m streams.portal activate     # escribe la semilla en data/
    python -m streams.portal status       # hosts vivos y si hay semilla
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives import padding as _padding
from cryptography.hazmat.primitives.ciphers import Cipher, modes

from streams import http_client

try:  # cryptography >= 43 movió 3DES a `decrepit`
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
except ImportError:  # pragma: no cover - versiones antiguas
    from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES

KEY_HEX = "db5ddfdb869cff5e1beffe1cd37fdadb4f7fdfcdde69dd5b"
HOSTS: List[str] = [
    "edastu.udigkkrc.com",
    "brkhzs.udigkkrc.com",
    "mptec.dhkrxuzcy.com",
    "ftmrmy.jdfey0cd.com",
    "fuxok.nguvmqhpk.com",
    "eajmnp.hcgv1dt8.com",
    "hinumz.a878kkoyc.com",
    "krdwvd.swcaw7qx.com",
    "osuhk.m3x8o50te.com",
    "oogoy.f30c96w8.com",
]
PORTAL_CODE = "masnew"
APP_ID = "com.android.msandroid"
APK_VERSION = "49920"
SPKG_VER = "2024-12-06 10:43:45_33_13_"
CLIENT_META_SALT = "213f24ac-14b7-4c03-a209-383ead1b014f"
SNTOKEN_SALT = "ntFT65w6itH!lHCPw7D=@qnsFC5adD28"
FIXED_MAC = "02:00:00:00:00:00"
FIXED_RESERVE1 = "583442714b345572434a4d5769637461545a735936413d3d"
FIXED_DRM_ID = "0iSGEyv2EqiS/nqI/I3hqdu12irw5Q3/uqrWvRFx9bM="
UA_PORTAL = "okhttp/3.12.12"
UA_CDN = "Ranger/4.9.4-17294ac0"
CONTENT_TYPE = "application/json;charset=utf-8"
SESSION_DEAD = frozenset(
    {"aaa100027", "aaa100028", "aaa100080", "aaa100082", "aaa100083", "portal200001"}
)
# Los `aaa…` son sesión vencida o cerrada desde otro sitio: se arreglan volviendo a entrar.
SESSION_EXPIRED = frozenset(code for code in SESSION_DEAD if code.startswith("aaa"))
GEO_BLOCKED = "portal100024"
_TIMEOUT = 20.0
_HOST_COOLDOWN = 300.0
_SESSION_TTL = 1800.0
_BEAT_EVERY = 600.0
_LOGIN_RETRY = 300.0

DEVICE_FIXED: Dict[str, Any] = {
    "loginType": "2",
    "appLanguage": "en",
    "hardwareInfo": "ranchu",
    "model": "sdk_gphone64_arm64",
    "product": "sdk_gphone64_arm64",
    "cpu": "arm64-v8a",
    "B29": "",
    "reserve1": FIXED_RESERVE1,
    "deviceToken": "",
    "drmId": FIXED_DRM_ID,
    "sdkVer": 33,
}
FINGERPRINT_FIXED: Dict[str, str] = {
    "board": "goldfish_arm64",
    "brand": "google",
    "cpuAbi": "arm64-v8a",
    "device": "emu64a",
    "diskInfo": "8GB",
    "display": "sdk_gphone64_arm64",
    "fingerprint": "google/sdk_gphone64_arm64/emu64a:14/UE1A.230829.036/11228894:user/release-keys",
    "hardware": "ranchu",
    "host": "abfarm",
    "manufacturer": "Google",
    "ramSize": "4GB",
    "romSize": "8GB",
    "tags": "release-keys",
    "verId": "",
}

_lock = threading.Lock()
_login_lock = threading.Lock()
_state: Dict[str, Any] = {
    "host": "", "dead": {}, "session": None, "session_at": 0.0, "seed_file": None,
    "login_at": None, "beat_at": None,
}


class PortalError(RuntimeError):
    """Fallo del portal; `code` lleva el returnCode cuando lo hay."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = str(code or "")


# --------------------------------------------------------------------------- #
# Cifrado
# --------------------------------------------------------------------------- #


def _cipher() -> Cipher:
    return Cipher(TripleDES(bytes.fromhex(KEY_HEX)), modes.ECB())


def encrypt_body(text: str) -> str:
    """JSON → 3DES-EDE3/ECB → base64 → hex (como `encryptBody` del cliente)."""
    padder = _padding.PKCS7(64).padder()
    padded = padder.update(text.encode("utf-8")) + padder.finalize()
    enc = _cipher().encryptor()
    raw = enc.update(padded) + enc.finalize()
    return base64.b64encode(raw).decode("ascii").encode("ascii").hex()


def decrypt_blob(blob: str) -> str:
    """Respuesta `data` cifrada → JSON en claro (como `decryptBlob`)."""
    b64 = bytes.fromhex(blob or "").decode("ascii")
    dec = _cipher().decryptor()
    raw = dec.update(base64.b64decode(b64)) + dec.finalize()
    unpad = _padding.PKCS7(64).unpadder()
    return (unpad.update(raw) + unpad.finalize()).decode("utf-8")


# --------------------------------------------------------------------------- #
# Semilla (configuración propia, sin rotación)
# --------------------------------------------------------------------------- #


def seed_path() -> Path:
    override = (os.environ.get("XUPER_SEEDS_FILE") or "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "data" / "xuper_seeds.json"


def load_seed() -> Optional[Dict[str, Any]]:
    """Lee la semilla configurada. Solo se usa la primera: no hay rotación."""
    path = seed_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(raw, dict):
        for key in ("seed", "seeds"):
            if key in raw:
                raw = raw[key]
                break
    if isinstance(raw, list):
        raw = raw[0] if raw else None
    if not isinstance(raw, dict):
        return None
    seed = {
        "sn": str(raw.get("sn") or "").strip(),
        "userToken": str(raw.get("userToken") or raw.get("token") or "").strip(),
        "userId": str(raw.get("userId") or "").strip(),
        "device": raw["device"] if isinstance(raw.get("device"), dict) else {},
    }
    return seed if seed["userToken"] else None


def save_seed(seed: Dict[str, Any]) -> Path:
    path = seed_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "sn": str(seed.get("sn") or ""),
        "userId": str(seed.get("userId") or ""),
        "userToken": str(seed.get("userToken") or ""),
        "device": dict(seed.get("device") or {}),
        "at": int(seed.get("at") or time.time()),
    }
    # Se escribe aparte y se cambia de golpe: el servidor puede estar leyéndola.
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    try:  # permisos de secreto donde el sistema lo permita
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)
    return path


def current_session(*, refresh: bool = False) -> Dict[str, Any]:
    """Semilla activa en memoria (TTL corto). Sin semilla → `xuper_needs_seed`."""
    with _lock:
        cached = _state.get("session")
        # Tras un `--activate` el archivo cambia: se usa enseguida, sin reiniciar el servidor.
        try:
            seed_file = seed_path().stat().st_mtime_ns
        except OSError:
            seed_file = None
        if seed_file != _state.get("seed_file"):
            refresh = True
        fresh = cached and time.time() - float(_state.get("session_at") or 0) < _SESSION_TTL
        if cached and fresh and not refresh:
            return dict(cached)
        seed = load_seed()
        if not seed:
            raise PortalError(
                f"falta la semilla ({seed_path()}); ejecuta `python -m streams.portal activate`",
                code="needs_seed",
            )
        _state["session"] = seed
        _state["seed_file"] = seed_file
        _state["session_at"] = time.time()
        return dict(seed)


# --------------------------------------------------------------------------- #
# Hosts
# --------------------------------------------------------------------------- #


def _host_order() -> List[str]:
    now = time.time()
    with _lock:
        preferred = str(_state.get("host") or "")
        dead = dict(_state.get("dead") or {})
    alive = [h for h in [preferred] + HOSTS if h and h not in dead]
    alive = list(dict.fromkeys(h for h in alive if now - float(dead.get(h, 0) or 0) > _HOST_COOLDOWN or h not in dead))
    return alive or ([preferred] if preferred else []) + [h for h in HOSTS if h != preferred]


def _mark_host(host: str, *, dead: bool) -> None:
    with _lock:
        if dead:
            _state["dead"] = {**(_state.get("dead") or {}), host: time.time()}
        else:
            _state["host"] = host
            dead_map = dict(_state.get("dead") or {})
            dead_map.pop(host, None)
            _state["dead"] = dead_map


def _headers() -> Dict[str, str]:
    trace = str(uuid.uuid4())
    meta = hashlib.md5((trace + CLIENT_META_SALT).encode("utf-8")).hexdigest()
    return {
        "apk": APP_ID,
        "apkVer": APK_VERSION,
        "spkgVer": SPKG_VER,
        "X-Request-Trace": trace,
        "X-Client-Meta": meta,
        "User-Agent": UA_PORTAL,
        "Content-Type": CONTENT_TYPE,
        "Accept": "application/json",
    }


def _device(session: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    device = dict(DEVICE_FIXED)
    device["apkVersion"] = APK_VERSION
    device["sysVersion"] = SPKG_VER
    device["appId"] = APP_ID
    device["sn"] = str((session or {}).get("sn") or "")
    return device


# --------------------------------------------------------------------------- #
# Llamadas
# --------------------------------------------------------------------------- #


def call(
    method: str,
    bean: Optional[Dict[str, Any]] = None,
    *,
    session: Optional[Dict[str, Any]] = None,
    base_fields: bool = True,
    timeout: float = _TIMEOUT,
) -> Any:
    """Llama al portal. Con la semilla guardada, además, cuida que la sesión siga viva."""
    if session is not None or not base_fields:
        return _send(method, bean, session=session, base_fields=base_fields, timeout=timeout)
    active = current_session()
    try:
        data = _send(method, bean, session=active, timeout=timeout)
    except PortalError as exc:
        if exc.code not in SESSION_EXPIRED:
            raise
        active = _login_again(active, exc)
        data = _send(method, bean, session=active, timeout=timeout)
    _keep_alive(active)
    return data


def _login_again(expired: Dict[str, Any], cause: PortalError) -> Dict[str, Any]:
    """Vuelve a entrar con el mismo aparato y guarda la sesión nueva."""
    with _login_lock:
        seed = current_session(refresh=True)
        if seed["userToken"] != expired["userToken"]:
            return seed  # otro hilo ya entró mientras esperábamos
        last = _state.get("login_at")
        if last is not None and time.monotonic() - last < _LOGIN_RETRY:
            raise cause
        _state["login_at"] = time.monotonic()
        try:
            fresh = activate(device=seed.get("device"))
        except PortalError as exc:
            print(f"[XUPER] sesión vencida ({cause.code}); no se pudo volver a entrar: {exc}", flush=True)
            raise
        save_seed(fresh)
        same = "misma cuenta" if fresh["userId"] == seed["userId"] else "cuenta nueva"
        print(f"[XUPER] sesión vencida ({cause.code}); se volvió a entrar, {same}", flush=True)
        _state["beat_at"] = time.monotonic()
        return current_session(refresh=True)


def _keep_alive(session: Dict[str, Any]) -> None:
    """Late en segundo plano, como la app, para que la sesión no llegue a vencer."""
    now = time.monotonic()
    with _lock:
        last = _state.get("beat_at")
        if last is not None and now - last < _BEAT_EVERY:
            return
        _state["beat_at"] = now
    threading.Thread(target=_beat, args=(session,), daemon=True).start()


def _beat(session: Dict[str, Any]) -> None:
    try:
        data = _send("v5/heartbeat", {}, session=session)
        token = str((data or {}).get("userToken") or "").strip()
        if not token or token == session["userToken"]:
            return
        with _login_lock:
            seed = current_session(refresh=True)
            if seed["userToken"] == session["userToken"]:
                save_seed({**seed, "userToken": token})
    except Exception as exc:  # noqa: BLE001 - si venció, la próxima llamada vuelve a entrar
        print(f"[XUPER] latido: {type(exc).__name__} {getattr(exc, 'code', '')}", flush=True)


def _send(
    method: str,
    bean: Optional[Dict[str, Any]] = None,
    *,
    session: Optional[Dict[str, Any]] = None,
    base_fields: bool = True,
    timeout: float = _TIMEOUT,
) -> Any:
    """POST cifrado a `<host>/api/portalCore/<method>`; devuelve `data` ya en claro."""
    active = session
    payload: Dict[str, Any] = {}
    if base_fields:
        active = active or current_session()
        payload["portalCode"] = PORTAL_CODE
        payload["userId"] = str(active.get("userId") or "")
        payload["userToken"] = str(active.get("userToken") or "")
    payload.update(_device(active))
    payload.update(bean or {})
    body = encrypt_body(json.dumps(payload, separators=(",", ":"), ensure_ascii=False)).encode("ascii")

    last: Optional[BaseException] = None
    for host in _host_order():
        url = f"https://{host}/api/portalCore/{method}"
        try:
            response = http_client.post(url, data=body, headers=_headers(), timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - red: se prueba otro host
            print(f"[XUPER] {method}: {host} {type(exc).__name__}", flush=True)
            last = exc
            _mark_host(host, dead=True)
            continue
        if response.status_code != 200:
            print(f"[XUPER] {method}: {host} http {response.status_code}", flush=True)
            last = PortalError(f"{method}: http {response.status_code}")
            _mark_host(host, dead=True)
            continue
        try:
            raw = response.json()
        except ValueError:
            last = PortalError(f"{method}: respuesta no JSON ({response.status_code})")
            continue
        if not isinstance(raw, dict):
            last = PortalError(f"{method}: respuesta inesperada")
            continue
        _mark_host(host, dead=False)
        code = str(raw.get("returnCode") if raw.get("returnCode") is not None else "")
        if code not in ("", "0"):
            message = f"{method} -> {code} {str(raw.get('errorMessage') or '').strip()}".strip()
            raise PortalError(message, code=code)
        data = raw.get("data")
        if isinstance(data, str) and data:
            try:
                return json.loads(decrypt_blob(data))
            except Exception as exc:  # noqa: BLE001
                raise PortalError(f"{method}: no se pudo descifrar la respuesta") from exc
        return data if data is not None else raw
    reason = f"{type(last).__name__}: {last}" if last else "sin hosts disponibles"
    raise PortalError(f"{method}: el portal no respondió ({reason})") from last


def activate(*, device: Optional[Dict[str, str]] = None, timeout: float = _TIMEOUT) -> Dict[str, Any]:
    """Entra con `device` (misma cuenta) o, si no hay, con un aparato nuevo. Devuelve la semilla."""
    device = dict(device or {}) or {
        "androidId": _random_hex(8),
        "cpuId": _random_hex(8),
        "serialNumber": _random_hex(8),
        "etheMac": _random_mac(),
        "gatewayMac": _random_mac(),
        "wifiMac": _random_mac(),
    }
    fingerprint: Dict[str, str] = {**FINGERPRINT_FIXED, **device}
    token_data = call("v3/snToken", fingerprint, base_fields=False, timeout=timeout) or {}
    sn_token = str(token_data.get("snToken") or "").strip()
    if not sn_token:
        raise PortalError("v3/snToken no devolvió snToken")
    sn = str(token_data.get("sn") or "").strip().lower()
    if not sn:
        sn = hashlib.md5((sn_token + SNTOKEN_SALT).encode("utf-8")).hexdigest()
    # El cliente fija `session.sn` antes de activar: ese `sn` viaja en el device
    # dict y sin él el portal contesta returnCode 1 ("请求参数异常").
    active = call(
        "v8/active",
        {
            "snToken": sn_token,
            "authVersion": "",
            "authCode": "",
            "preCode": "",
            "macAddr": FIXED_MAC,
            "reserve1": "",
            "openNum": 4,
            "channel": "default",
            "matadata": "",
            "signdata": "",
        },
        session={"sn": sn},
        base_fields=False,
        timeout=timeout,
    ) or {}
    user_id = str(active.get("userId") or "").strip()
    user_token = str(active.get("userToken") or "").strip()
    if not user_token:
        raise PortalError("v8/active no activó el dispositivo")
    return {"sn": sn, "userId": user_id, "userToken": user_token, "device": device, "at": int(time.time())}


def _random_hex(size: int) -> str:
    return os.urandom(size).hex()


def _random_mac() -> str:
    raw = _random_hex(6)
    return ":".join(raw[i : i + 2] for i in range(0, 12, 2))


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = (args[0] if args else "status").strip().lower()
    if command == "activate":
        try:
            seed = activate(device=(load_seed() or {}).get("device"))
        except PortalError as exc:
            print(f"ERROR {exc}")
            return 1
        path = save_seed(seed)
        print(f"semilla guardada en {path} (sn=…{seed['sn'][-4:]}, token no se imprime)")
        return 0
    if command == "status":
        seed = load_seed()
        print(f"semilla: {'sí' if seed else 'no'} ({seed_path()})")
        print(f"hosts: {', '.join(_host_order()[:3])}…")
        return 0
    print("uso: python -m streams.portal [activate|status]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
