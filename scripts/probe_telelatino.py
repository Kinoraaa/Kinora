"""Sonda de TeleLatino (portal «latinotvod») para decidir si entra en Kinora.

Reimplementa el flujo del plugin `xuper-plugin/kino-plugin-telelatino`:

  1) sesión anónima: `v3/snToken` (huella) → `v8/active` (userId/userToken)
  2) `v2/getFree` + `v9/getAuthInfo` (trial de 3 días del dispositivo)
  3) `searchResourceOrPerson` → contentId
  4) `v10/startPlayVOD` → pistas (mediaCode + license)
  5) `v15/getSlbInfo` → CDN de VOD con token firmado
  6) URL final `http://<cdn>/vod/<mediaCode>_media.mp4?<token>`

Cifrado distinto al de Xuper: X25519 (key_d = md5(shared||EDC005||pub)),
AES-128-CBC con key=iv=key_d y base64 de alfabeto permutado.

Estado (dic-2026): el portal responde y el CDN entrega archivo real (206
`video/MP2T`), pero **no entra en Kinora** todavía:

  • Todas las pistas son `h265` en contenedor `ts` progresivo (sin HLS ni
    MP4). Pedir `/vod/<code>_media.mp4` devuelve los mismos bytes TS con
    `Content-Type: video/mp4`, así que el navegador no lo demuxa.
  • La sesión es un dispositivo anónimo con trial de 3 días (`v2/getFree`);
    al vencer hay que activar otro dispositivo, como hace el plugin.
  • Los CDN con `sign_type=cs` contestan 403; sólo `goog`/`aws` sirven.
  • Cada temporada es una serie aparte en el portal ("Lupin Temp.3").

Uso:
    python scripts/probe_telelatino.py "Interestelar"
    python scripts/probe_telelatino.py "Lupin" --tv 1 1
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

HOST = "https://dcs.xifhzu.com"
HOST_SPARE = "https://dcs.dfhlnb.com"
APK = "com.spanish.latinotvod"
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
DEVICE = {
    "appLanguage": "en",
    "cpu": "arm64-v8a",
    "hardwareInfo": "qcom",
    "loginType": "3",
    "model": "Samsung Galaxy A54",
    "product": "a54xq",
    "apkVersion": APK_VER,
    "appId": APK,
    "portalCode": PORTAL_CODE,
    "sysVersion": SPKG_VER,
}
UA_CDN = "Ranger/4.9.4-17294ac0"
TIMEOUT = 20

REV = {ch: i for i, ch in enumerate(B64)}


def b64_enc(data: bytes) -> str:
    out = []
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


def b64_dec(text: str) -> bytes:
    s = text.rstrip("=")
    out = bytearray()
    acc = 0
    bits = 0
    for ch in s:
        acc = (acc << 6) | REV[ch]
        bits += 6
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xFF)
            acc &= (1 << bits) - 1
    return bytes(out)


def aes(key: bytes, data: bytes, *, encrypt: bool):
    op = Cipher(algorithms.AES(key), modes.CBC(key))
    return op.encryptor() if encrypt else op.decryptor()


def content_encrypt(plain: bytes, key: bytes) -> str:
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plain) + padder.finalize()
    enc = aes(key, b"", encrypt=True)
    return b64_enc(enc.update(padded) + enc.finalize())


def content_decrypt(blob: str, key: bytes) -> bytes:
    dec = aes(key, b"", encrypt=False)
    raw = dec.update(b64_dec(blob)) + dec.finalize()
    unpad = padding.PKCS7(128).unpadder()
    return unpad.update(raw) + unpad.finalize()


SESSION_PATH = Path(__file__).resolve().parents[1] / "data" / "telelatino_session.json"


def session_path() -> Path:
    override = (os.environ.get("TLTV_SESSION_FILE") or "").strip()
    return Path(override) if override else SESSION_PATH


class Session:
    def __init__(self) -> None:
        self.scalar = os.urandom(32)
        self.key = self._derive(self.scalar)
        self.sn = ""
        self.user_token = ""
        self.user_id = ""
        self.meta: Dict[str, Any] = {}

    @staticmethod
    def _derive(scalar: bytes) -> bytes:
        priv = X25519PrivateKey.from_private_bytes(scalar)
        pub = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        shared = priv.exchange(X25519PublicKey.from_public_bytes(EDC005))
        return hashlib.md5(shared + EDC005 + pub).digest()

    def cookies(self) -> str:
        pub = X25519PrivateKey.from_private_bytes(self.scalar).public_key().public_bytes(
            Encoding.Raw, PublicFormat.Raw
        )
        return f"d={content_encrypt(COOKIE_HEADERS.encode(), self.key)};s={b64_enc(bytes([0x6F, 0x31]) + pub)}"


def load_saved() -> Optional[Session]:
    """Dispositivo ya activado (scalar + tokens). Sin archivo → None."""
    try:
        raw = json.loads(session_path().read_text(encoding="utf-8"))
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
        sess.key = Session._derive(sess.scalar)
    except (ValueError, TypeError):
        return None
    sess.sn = str(raw.get("sn") or "")
    sess.user_id = str(raw.get("userId") or "")
    sess.user_token = token
    meta = raw.get("meta")
    sess.meta = meta if isinstance(meta, dict) else {}
    return sess


def save_saved(sess: Session) -> None:
    """Guarda el dispositivo para no crear uno nuevo en cada corrida."""
    path = session_path()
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
    try:  # secreto: solo el dueño
        os.chmod(path, 0o600)
    except OSError:
        pass


def _member_until(meta: Dict[str, Any]) -> Optional[float]:
    stamp = str((meta or {}).get("memberUntil") or "").strip()
    if len(stamp) < 19:
        return None
    try:
        return time.mktime(time.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None


def refresh(sess: Session) -> bool:
    """Renueva el token guardado. False = hay que activar otro dispositivo."""
    until = _member_until(sess.meta)
    if until is not None and time.time() >= until:
        print("    la prueba de 3 días terminó")
        return False
    try:
        data = call(sess, "v5/heartbeat", {}) or {}
    except Exception as exc:  # noqa: BLE001
        print(f"    heartbeat: {exc}")
        return False
    token = str(data.get("userToken") or "")
    if not token:
        return False
    sess.user_token = token
    sess.meta = {**sess.meta, "loginAt": sess.meta.get("loginAt") or time.time()}
    return True


def call(sess: Session, endpoint: str, bean: Optional[Dict[str, Any]] = None, *, authed: bool = True) -> Any:
    body: Dict[str, Any] = {**DEVICE, "sn": sess.sn, "deviceToken": "", "reserve1": ""}
    if authed:
        body.update({"userId": sess.user_id, "userToken": sess.user_token})
    body.update(bean or {})
    wire = content_encrypt(json.dumps(body, separators=(",", ":")).encode(), sess.key)
    headers = {
        "apk": APK,
        "apkVer": APK_VER,
        "spkgVer": SPKG_VER,
        "Content-type": "application/json;charset=utf-8",
        "Cache-Control": "no-store",
        "Cookie": sess.cookies(),
        "User-Agent": "okhttp/3.12.12",
    }
    last: Optional[Exception] = None
    for host in (HOST, HOST_SPARE):
        try:
            res = requests.post(f"{host}/api/portalCore/{endpoint}", data=wire.encode(), headers=headers, timeout=TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            print(f"  {endpoint}: {host} {type(exc).__name__}")
            last = exc
            continue
        text = (res.text or "").strip()
        if res.status_code >= 400 or not text or text[0] in "<!":
            print(f"  {endpoint}: {host} http {res.status_code} {text[:80]!r}")
            last = RuntimeError(f"http {res.status_code}")
            continue
        try:
            payload = json.loads(text)
        except ValueError:
            plain = content_decrypt(text, sess.key)
            if plain[:2] == b"\x1f\x8b":
                plain = gzip.decompress(plain)
            payload = json.loads(plain)
        code = str(payload.get("returnCode"))
        if code not in ("0", ""):
            raise RuntimeError(f"{endpoint} -> {code} {payload.get('errorMessage')}")
        data = payload.get("data")
        if isinstance(data, str) and data:
            data = json.loads(content_decrypt(data, sess.key))
        return data if data is not None else payload
    raise RuntimeError(f"{endpoint}: sin respuesta ({last})")


def activate(sess: Session) -> None:
    fp = {
        "sn": "",
        "androidId": os.urandom(8).hex(),
        "cpuId": os.urandom(8).hex(),
        "serialNumber": os.urandom(8).hex(),
        "etheMac": _mac(),
        "wifiMac": _mac(),
    }
    tok = call(sess, "v3/snToken", fp, authed=False) or {}
    sn_token = str(tok.get("snToken") or "")
    if not sn_token:
        raise RuntimeError("v3/snToken sin snToken")
    sess.sn = str(tok.get("sn") or hashlib.md5((sn_token + PWD_SALT).encode()).hexdigest()).lower()
    act = call(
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
    sess.user_token = str(act.get("userToken") or "")
    sess.user_id = str(act.get("userId") or "")
    print(f"  active: userId={sess.user_id} token={'sí' if sess.user_token else 'no'} free={act.get('getFreeAuthFlag')}")
    if not sess.user_token:
        raise RuntimeError("v8/active sin userToken")
    if str(act.get("getFreeAuthFlag")) == "yes":
        call(sess, "v2/getFree", {"portalCode": PORTAL_CODE})
        info = call(sess, "v9/getAuthInfo", {"type": "1", "lang": "en"}) or {}
        print(f"  trial: days={info.get('remainingDays')} auths={info.get('authInfoList')}")


def _mac() -> str:
    raw = os.urandom(6).hex()
    return ":".join(raw[i : i + 2] for i in range(0, 12, 2))


def search(sess: Session, query: str) -> List[Tuple[str, str, bool]]:
    data = call(sess, "searchResourceOrPerson", {"value": query, "type": "4", "pageNum": 1, "pageSize": 25}) or {}
    rows = ((data.get("resourceResult") or {}).get("resourceList")) or []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("contentId") or "")
        name = str(row.get("name") or "")
        series = str(row.get("programType") or "").lower() == "series" or str(row.get("type") or "") == "0"
        if not series and str(row.get("seriesFlag") or "") not in ("", "0"):
            series = True
        if cid and name:
            out.append((cid, name, series))
    return out


def play(sess: Session, content_id: str, series_id: str = "") -> Dict[str, Any]:
    return call(
        sess,
        "v10/startPlayVOD",
        {
            "authType": "",
            "columnId": 0,
            "contentId": content_id,
            "seriesContentId": series_id,
            "startTime": 0,
            "type": "1",
        },
    ) or {}


def slb(sess: Session) -> Dict[str, Any]:
    return call(
        sess,
        "v15/getSlbInfo",
        {
            "hasPay": "0",
            "userIdentity": "1",
            "type": "merge",
            "appVer": APK_VER,
            "lang": "en",
            "encMediaSupported": 1,
            "appParams": "",
            "pipFlag": "0",
            "deviceTag": "",
        },
    ) or {}


def variants(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for ep in (data.get("episodeList") or [])[:1]:
        for group in ep.get("totalMovieList") or []:
            for m in group.get("movieList") or []:
                license = ((m.get("licenseList") or [{}])[0] or {}).get("license") or ""
                out.append(
                    {
                        "mediaCode": m.get("contentId"),
                        "quality": m.get("quality") or group.get("quality"),
                        "encode": m.get("encodeFormat"),
                        "format": m.get("videoFormat"),
                        "license": license,
                    }
                )
    return out


def cdns(data: Dict[str, Any]) -> List[Dict[str, str]]:
    out = []
    for cdn in data.get("cdn_list") or []:
        if not isinstance(cdn, dict) or cdn.get("tag") != "vod":
            continue
        for entry in cdn.get("url_list") or []:
            if not isinstance(entry, dict):
                continue
            q = dict(
                part.split("=", 1) for part in str(entry.get("url") or "").split("&") if "=" in part
            )
            # `cs` necesita otra firma y responde 403: solo `goog` sirve tal cual.
            if not q.get("token") or q.get("sign_type") == "cs":
                continue
            for key in ("main_addr", "spared_addr"):
                host = str(q.get(key) or cdn.get(key) or "").replace("https://", "").replace("http://", "").rstrip("/")
                if host and host not in [c["host"] for c in out]:
                    out.append({"host": host, "auth": q})
    return [c for c in out if c["auth"].get("sign_type") == "goog"] + [
        c for c in out if c["auth"].get("sign_type") != "goog"
    ]


def cdn_url(media_code: str, auth: Dict[str, str], host: str, ext: str) -> str:
    qs = {
        "dev_id": auth.get("dev_id", ""),
        "user_id": auth.get("user_id", ""),
        "trans_id": auth.get("session_id", ""),
        "expired": auth.get("expired", ""),
        "app_id": APK,
        "app_ver": APK_VER,
        "host": host,
        "media_code": media_code,
        "auth_id": auth.get("auth_id") or f"{auth.get('user_id', '')}_{APK}__0",
        "client_ip": auth.get("client_ip", ""),
        "token": auth.get("token", ""),
    }
    query = "&".join(f"{quote(k)}={quote(str(v))}" for k, v in qs.items())
    return f"http://{host}/vod/{media_code}_media.{ext}?{query}"


def probe_media(url: str) -> None:
    for label, headers in (
        ("player", {"User-Agent": UA_CDN, "Range": "bytes=0-2047"}),
        ("limpio", {"Range": "bytes=0-2047"}),
    ):
        try:
            res = requests.get(url, headers=headers, timeout=TIMEOUT, stream=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  {label}: {type(exc).__name__}: {exc}")
            continue
        head = next(res.iter_content(4096), b"")
        res.close()
        print(
            f"  {label}: http {res.status_code} type={res.headers.get('Content-Type')} "
            f"len={res.headers.get('Content-Length')} first={head[:16]!r}"
        )


def main(argv: List[str]) -> int:
    force_new = "--new" in argv
    args = [arg for arg in argv if arg != "--new"]
    query = args[0] if args else "Interestelar"
    tv = len(args) >= 3 and args[1] == "--tv"
    season, episode = (int(args[2]), int(args[3])) if tv and len(args) >= 4 else (1, 1)
    sess = None if force_new else load_saved()
    if sess is not None:
        print(f"[1] sesión guardada: {session_path()}")
        if not refresh(sess):
            print("    se activa un dispositivo nuevo")
            sess = None
    else:
        print(f"[1] sesión anónima en {HOST}")
        sess = Session()
        activate(sess)
    save_saved(sess)
    print(f"[2] búsqueda: {query!r}")
    hits = search(sess, query)
    for cid, name, series in hits[:8]:
        print(f"    {cid} {'serie' if series else 'peli '} {name}")
    if not hits:
        print("sin resultados")
        return 1
    pick = hits[0]
    if tv:
        pick = next((h for h in hits if h[2]), pick)
    content_id, name, series = pick
    print(f"[3] ficha {content_id} {name} (serie={series})")
    target = content_id
    series_id = ""
    if tv:
        detail = call(sess, "v4/getItemData", {"contentId": content_id, "language": "en", "sortType": "", "type": "0"}) or {}
        asset = detail.get("assetData") or detail
        programs = [p for p in (asset.get("simpleProgramList") or []) if isinstance(p, dict)]
        print(f"    episodios={len(programs)}")
        match = next((p for p in programs if int(p.get("seriesNumber") or 0) == episode), None)
        if not match:
            print("sin episodio")
            return 1
        series_id = content_id
        target = str(match.get("contentId") or "")
    print(f"[4] play {target} (serie {series_id or '-'})")
    data = play(sess, target, series_id)
    variants_ = variants(data)
    subtitles = [s.get("language") for ep in (data.get("episodeList") or [])[:1] for s in ep.get("subtitleList") or []]
    print(f"    pistas={len(variants_)} subtítulos={subtitles}")
    for v in variants_[:6]:
        print(f"    {v['quality']} {v['encode']} {v['format']} code={v['mediaCode']} lic={bool(v['license'])}")
    if not variants_:
        print("sin fuentes (¿premium?)")
        return 1
    print("[5] getSlbInfo")
    slb_data = slb(sess)
    hosts = cdns(slb_data)
    for c in hosts:
        print(f"    cdn {c['host']} sign={c['auth'].get('sign_type')} ip={c['auth'].get('client_ip')}")
    if not hosts:
        print("sin CDN utilizable")
        return 1
    best = variants_[0]
    ext = "ts" if str(best.get("format") or "").lower() == "ts" else "mp4"
    print("[6] prueba del MP4")
    for c in hosts[:2]:
        url = cdn_url(str(best["mediaCode"]), c["auth"], c["host"], ext)
        print(f"    {url.split('?')[0]}")
        probe_media(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
