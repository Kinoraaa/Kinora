"""Provider PT-BR: BRFlix (brflix.lat) — catálogo por TMDB con doblaje brasileño.

Flujo (reconstruido de `app.js` del sitio, implementación propia):

  1) GET `/` → cookie de sesión `brflix_pv` (vale ~12 h; se reutiliza en caché).
  2) GET `/zeus-resolve?mediaType=movie|tv&tmdbId=<id>[&season=S&episode=E]`
     con la cookie y `X-Brflix-Enc: 1`. La respuesta trae `{enc: true,
     payload: "<iv>:<tag>:<cipher>"}` (AES-256-GCM; clave pública del cliente).
  3) Del JSON descifrado se leen `candidates[]`; cada uno ya trae `rawUrl`
     (URL directa del CDN) o `url` (`/dynamic-proxy/...`, que se reconstruye).
  4) Solo se devuelven las copias con `dubbed: true` (audio en portugués).
     El MP4 de Titan llega como `http://` y se sube a `https://`.

Notas:
  - `srv224.com/zpWZ...` no es un servidor de video: es el tag VAST de AdEra.
  - Echo (`*.9ljp.com`) sirve el manifiesto directo, pero sus segmentos `.ts`
    dan 403 sin firmar; se entrega por `/dynamic-proxy/` de BRFlix (funciona
    sin cookie) y va detrás de los CDN directos (Pulse, Nova, Titan).
  - El servidor `BRFLIX Spark` usa `/embedplayer-proxy/` con segmentos
    ofuscados por la propia web; no da URL directa y se descarta.
  - `zeus-resolve` sin cookie contesta 403 «Sessão inválida».
"""
from __future__ import annotations

import base64
import json
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result

_BASE = "https://brflix.lat"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 15.0
# Clave pública que el cliente web usa para descifrar las respuestas de stream.
_ENC_KEY_HEX = "4f9c2d1e8a7b6c5d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0a1b2c3d"
_COOKIE_TTL = 6 * 3600.0

_cookie_lock = threading.Lock()
_cookie_cache: Dict[str, Any] = {"value": "", "at": 0.0}

_HTTP_UPGRADE_HOSTS = ("cdn.giripocapia.lat",)
# Su directo no sirve segmentos; el proxy de BRFlix sí (y no pide cookie).
_PROXY_ONLY_HOSTS = ("9ljp.com",)


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.5",
    }
    if ref:
        h["Referer"] = ref
    return h


def _decrypt_payload(payload: str) -> Optional[Dict[str, Any]]:
    """AES-256-GCM: `ivB64:tagB64:cipherB64` (el cliente arma cipher+tag)."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        iv_b64, tag_b64, cipher_b64 = str(payload).split(":", 2)
        iv = base64.b64decode(iv_b64)
        tag = base64.b64decode(tag_b64)
        cipher = base64.b64decode(cipher_b64)
        key = bytes.fromhex(_ENC_KEY_HEX)
        plain = AESGCM(key).decrypt(iv, cipher + tag, None)
        data = json.loads(plain.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001
        print(f"[BRFLIX] decrypt fail: {type(exc).__name__}", flush=True)
        return None


def _cookie(refresh: bool = False) -> str:
    """Cookie `brflix_pv` de la home, cacheada unas horas."""
    now = time.time()
    with _cookie_lock:
        if not refresh and _cookie_cache["value"] and now - _cookie_cache["at"] < _COOKIE_TTL:
            return str(_cookie_cache["value"])
    try:
        r = requests.get(_BASE + "/", headers=_headers(), timeout=_TIMEOUT)
        value = str((getattr(r, "cookies", None) or {}).get("brflix_pv") or "")
        if r.status_code == 200 and value:
            with _cookie_lock:
                _cookie_cache.update(value=f"brflix_pv={value}", at=now)
            return f"brflix_pv={value}"
        print(f"[BRFLIX] cookie fail http={r.status_code}", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[BRFLIX] cookie fail: {type(exc).__name__}", flush=True)
    return ""


def _secure_url(url: str) -> str:
    """Sube a https los CDN que también sirven por TLS (evita mixed content)."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme == "http" and (host in _HTTP_UPGRADE_HOSTS or host.endswith(".workers.dev")):
            return urlunsplit(("https", parts.netloc, parts.path, parts.query, parts.fragment))
    except ValueError:
        pass
    return url


def _direct_url(value: Any) -> str:
    """URL directa del CDN: `rawUrl` o `/dynamic-proxy/<host>/<path>` reconstruido."""
    url = str(value or "").strip()
    if not url:
        return ""
    if url.startswith("/dynamic-proxy/"):
        rest = url[len("/dynamic-proxy/") :]
        scheme = "https"
        if rest.startswith("http__"):
            scheme, rest = "http", rest[len("http__") :]
        elif rest.startswith("https__"):
            rest = rest[len("https__") :]
        host, _sep, path = rest.partition("/")
        if not host:
            return ""
        host = host.replace("__port__", ":")
        url = f"{scheme}://{host}/{path}" if path else f"{scheme}://{host}"
    elif url.startswith("/"):
        # `/embedplayer-proxy/...` (Spark) depende del proxy del sitio.
        return ""
    if not url.startswith(("http://", "https://")):
        return ""
    return _secure_url(url)


def _proxy_only(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == name or host.endswith("." + name) for name in _PROXY_ONLY_HOSTS)


def _entry_url(entry: Dict[str, Any]) -> Tuple[str, bool]:
    """(url, usa_proxy) de una copia: CDN directo o proxy de BRFlix."""
    raw = _direct_url(entry.get("rawUrl"))
    relative = str(entry.get("url") or "").strip()
    if raw and not _proxy_only(raw):
        return raw, False
    if relative.startswith("/dynamic-proxy/"):
        rebuilt = _direct_url(relative)
        if rebuilt and not _proxy_only(rebuilt):
            return rebuilt, False
        return _BASE + relative, True
    if raw:
        return raw, False
    if relative.startswith(("http://", "https://")):
        return _secure_url(relative), False
    return "", False


def _collect_candidates(data: Dict[str, Any]) -> List[Dict[str, str]]:
    """Copias dobladas (dubbed): primero los CDN directos, luego el proxy."""
    entries = data.get("candidates") or []
    if not entries and data.get("url"):
        entries = [data]
    direct: List[Dict[str, str]] = []
    proxied: List[Dict[str, str]] = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if not entry.get("dubbed") or entry.get("isCam") or entry.get("suspectedCam"):
            continue
        url, via_proxy = _entry_url(entry)
        if not url or url in seen:
            continue
        kind = str(entry.get("type") or "").strip().lower()
        if kind not in ("hls", "mp4"):
            kind = "mp4" if ".mp4" in url.split("?", 1)[0].lower() else "hls"
        seen.add(url)
        item = {
            "url": url,
            "type": kind,
            "quality": str(entry.get("quality") or entry.get("height") or ""),
            "provider": str(entry.get("provider") or ""),
        }
        (proxied if via_proxy else direct).append(item)
    return direct + proxied


def _api(params: Dict[str, str], ref: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Llama a `/zeus-resolve`; si la sesión caducó, renueva la cookie una vez."""
    last = "brflix_request_failed"
    for attempt in range(2):
        cookie = _cookie(refresh=attempt > 0)
        if not cookie:
            last = "brflix_session"
            continue
        headers = _headers(ref)
        headers.update(
            {
                "Accept": "application/json, text/plain, */*",
                "Cookie": cookie,
                "X-Brflix-Enc": "1",
            }
        )
        try:
            r = requests.get(f"{_BASE}/zeus-resolve", params=params, headers=headers, timeout=_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            print(f"[BRFLIX] GET fail: {type(exc).__name__}", flush=True)
            last = "brflix_request_failed"
            continue
        if r.status_code == 403:
            last = "brflix_session"
            continue
        if r.status_code != 200:
            last = f"brflix_http_{r.status_code}"
            continue
        try:
            body = r.json()
        except Exception:  # noqa: BLE001
            last = "brflix_bad_json"
            continue
        if not isinstance(body, dict):
            last = "brflix_bad_json"
            continue
        if body.get("enc") and body.get("payload"):
            data = _decrypt_payload(str(body["payload"]))
            if not isinstance(data, dict):
                last = "brflix_decrypt_failed"
                continue
            return data, None
        return body, None
    return None, last


def _resolve(
    tmdb: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    tmdb = str(tmdb or "").strip()
    if not tmdb.isdigit():
        return empty_result("brflix", error="brflix_needs_tmdb")
    params = {"mediaType": "tv" if is_tv else "movie", "tmdbId": tmdb}
    if is_tv:
        params["season"] = str(int(season or 1))
        params["episode"] = str(int(episode or 1))
    ref = f"{_BASE}/{'serie' if is_tv else 'filme'}/{tmdb}"
    data, err = _api(params, ref)
    if err:
        print(f"[BRFLIX] tmdb={tmdb} err={err}", flush=True)
        return empty_result("brflix", error=err)
    if not data or not data.get("ok"):
        message = str((data or {}).get("error") or "").lower()
        if "sess" in message:
            return empty_result("brflix", error="brflix_session")
        print(f"[BRFLIX] no stream tmdb={tmdb} msg={message[:60]}", flush=True)
        return empty_result("brflix", error="brflix_no_source")
    candidates = _collect_candidates(data)
    if not candidates:
        print(f"[BRFLIX] no dubbed tmdb={tmdb} is_tv={is_tv}", flush=True)
        return empty_result("brflix", error="brflix_no_dub")
    top = candidates[0]
    urls = [item["url"] for item in candidates]
    print(
        f"[BRFLIX] OK tmdb={tmdb} S{season}E{episode} n={len(urls)} "
        f"top={top['provider']} {top['type']} {top['quality']}",
        flush=True,
    )
    return ok_result(
        "brflix",
        top["url"],
        stream_type=top["type"],
        candidates=urls,
        ref_url=f"{_BASE}/",
        quality=top["quality"],
        audio="pt-BR",
        audio_by_url=dict.fromkeys(urls, "pt-BR"),
        heights={item["url"]: item["quality"] for item in candidates},
    )


class BrflixProvider(BaseProvider):
    name = "brflix"
    langs = ("pt-BR",)
    lookup_timeout = 20.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=int(season or 1), episode=int(episode or 1))
