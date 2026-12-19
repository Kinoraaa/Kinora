"""
Flujo «stage» de enc-dec.app, compartido por vidfast / vidcore / vidup / nexa.

  1) GET {base}/movie/{tmdb}/   o   {base}/tv/{tmdb}/{s}/{e}/
     En el HTML (RSC de Next) viaja el token del reproductor como `"en":"…"`,
     escapado una o dos veces según el chunk.
  2) GET {api}/enc-{tag}?text=<token>&stage=1   ->  {stage1: url, token: csrf}
  3) POST <stage1>  con `X-CSRF-Token`           ->  blob cifrado
  4) GET {api}/enc-{tag}?text=<blob>&stage=2     ->  {servers, stream, token}
  5) POST <servers> -> POST {api}/dec-{tag}      ->  [{name, data}, …]
  6) POST {stream}/{data} -> dec-{tag}           ->  {url: m3u8}

El sitio no publica este protocolo; sólo enc-dec.app lo descifra, así que aquí
no se reimplementa criptografía: sin ese servicio el provider no funciona.

Si el sitio reordena sus rutas, el paso 3 devuelve `Route POST:/… not found` y
el flujo queda muerto hasta que enc-dec publique el nuevo (pasó en dic-2026 con
vidfast y vidcore). Por eso se distingue `route_changed` de «sin fuentes».
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from streams import http_client

API = "https://enc-dec.app/api"
_TIMEOUT = 18.0
_SERVERS_TO_TRY = 4

_TOKEN = re.compile(r'"(?:en|token)":"([^"\\]{8,})"')
_ROUTE_404 = re.compile(r"Route (?:POST|GET):[^\"]*not found", re.I)


def _ua() -> str:
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    )


def page_url(base: str, tmdb: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> str:
    base = base.rstrip("/")
    if is_tv:
        return f"{base}/tv/{tmdb}/{int(season)}/{int(episode)}/"
    return f"{base}/movie/{tmdb}/"


def _join(base: str, url: str) -> str:
    """El stage1/stage2 puede venir relativo (`/p/muh/…`): sin host da 404."""
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith(("http://", "https://")):
        return url
    return base.rstrip("/") + "/" + url.lstrip("/")


def route_not_found(text: str) -> bool:
    """El sitio contesta 404 con `{"message":"Route POST:/… not found"}`."""
    return bool(_ROUTE_404.search(text or ""))


def _unescape(text: str) -> str:
    """El RSC llega escapado dos veces (`\\"en\\":\\"…`)."""
    text = (text or "").replace('\\\\"', '"')
    return text.replace('\\"', '"')


def extract_token(html: str) -> str:
    match = _TOKEN.search(_unescape(html))
    return match.group(1).strip() if match else ""


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _enc(tag: str, text: str, stage: int) -> Optional[Dict[str, Any]]:
    """enc-dec a veces devuelve 502 o corta la conexión: se reintenta."""
    url = f"{API}/enc-{tag}?text={quote(text, safe='')}&stage={int(stage)}"
    last = ""
    for attempt in range(3):
        try:
            response = http_client.get(
                url,
                headers={"User-Agent": _ua()},
                timeout=min(_TIMEOUT, 10.0),
            )
        except Exception as exc:  # noqa: BLE001
            last = type(exc).__name__
            print(f"[{tag.upper()}] enc{stage} fail: {last} (intento {attempt + 1})", flush=True)
            time.sleep(0.6)
            continue
        payload = _json(response.text or "")
        if isinstance(payload, dict) and str(payload.get("status")) == "200":
            result = payload.get("result")
            if isinstance(result, dict):
                return result
        detail = (payload or {}).get("error") if isinstance(payload, dict) else ""
        last = f"status={getattr(response, 'status_code', '?')} {detail}"
        print(f"[{tag.upper()}] enc{stage} {last} (intento {attempt + 1})", flush=True)
        time.sleep(0.6)
    print(f"[{tag.upper()}] enc{stage} agotado: {last}", flush=True)
    return None


def _dec(tag: str, text: str) -> Any:
    try:
        response = http_client.post(
            f"{API}/dec-{tag}",
            data=json.dumps({"text": text}).encode(),
            headers={"User-Agent": _ua(), "Content-Type": "application/json"},
            timeout=_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[{tag.upper()}] dec fail: {type(exc).__name__}", flush=True)
        return None
    payload = _json(response.text or "")
    if not isinstance(payload, dict) or str(payload.get("status")) != "200":
        return None
    return payload.get("result")


def _post(url: str, headers: Dict[str, str]) -> str:
    try:
        response = http_client.post(url, headers=headers, timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[VIDSTAGE] post fail: {type(exc).__name__}", flush=True)
        return ""
    return response.text or ""


def fetch(
    base: str,
    tag: str,
    tmdb: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
) -> Tuple[List[str], str]:
    """Devuelve ([urls…], error). `error` vacío cuando hay urls."""
    page = page_url(base, tmdb, is_tv=is_tv, season=season, episode=episode)
    headers = {
        "User-Agent": _ua(),
        "Referer": base.rstrip("/") + "/",
        "Origin": base.rstrip("/"),
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        html = http_client.get(page, headers={"User-Agent": _ua()}, timeout=_TIMEOUT).text or ""
    except Exception as exc:  # noqa: BLE001
        return [], f"{tag}_page_{type(exc).__name__}"

    token = extract_token(html)
    if not token:
        return [], f"{tag}_no_token"

    stage1 = _enc(tag, token, 1)
    if not stage1:
        return [], f"{tag}_enc1"
    headers["X-CSRF-Token"] = str(stage1.get("token") or "")
    target = _join(base, str(stage1.get("stage1") or ""))
    if not target:
        return [], f"{tag}_enc1"

    blob1 = _post(target, headers)
    if route_not_found(blob1):
        print(f"[{tag.upper()}] el sitio cambió el enrutado (404 en stage1)", flush=True)
        return [], f"{tag}_route_changed"
    if not blob1:
        return [], f"{tag}_stage1_empty"

    stage2 = _enc(tag, blob1, 2)
    if not stage2:
        return [], f"{tag}_enc2"
    headers["X-CSRF-Token"] = str(stage2.get("token") or "")

    servers_url = _join(base, str(stage2.get("servers") or ""))
    stream_base = _join(base, str(stage2.get("stream") or ""))
    if not servers_url or not stream_base:
        return [], f"{tag}_enc2"

    servers_blob = _post(servers_url, headers)
    if route_not_found(servers_blob):
        return [], f"{tag}_route_changed"
    servers = _dec(tag, servers_blob)
    if not isinstance(servers, list) or not servers:
        return [], f"{tag}_no_servers"

    urls: List[str] = []
    for server in servers[:_SERVERS_TO_TRY]:
        data = (server or {}).get("data") if isinstance(server, dict) else None
        if not data:
            continue
        blob = _post(f"{stream_base.rstrip('/')}/{data}", headers)
        if not blob or route_not_found(blob):
            continue
        payload = _dec(tag, blob)
        url = ""
        if isinstance(payload, dict):
            url = str(payload.get("url") or payload.get("file") or "").strip()
        elif isinstance(payload, str):
            url = payload.strip()
        if url.startswith("http") and url not in urls:
            name = str((server or {}).get("name") or "").strip()
            print(f"[{tag.upper()}] OK server={name or '?'}", flush=True)
            try:
                from streams.hls_local import trust_host

                trust_host(url)
            except Exception:  # noqa: BLE001 - el proxy mantiene su allowlist base
                pass
            urls.append(url)

    if not urls:
        return [], f"{tag}_no_streams"
    return urls, ""
