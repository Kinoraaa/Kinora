"""Retos activos de Cloudflare (`cf-mitigated: challenge`): detectar y reusar.

`curl_cffi` con huella de Chrome pasa el filtrado por TLS/HTTP2, pero no un reto
activo (JS challenge / Turnstile): ese devuelve 403 con `cf-mitigated: challenge`
y una cookie `cf_clearance` solo aparece después de ejecutar el JS del sitio.

La estrategia barata es no resolverlo por request:

1. Se guarda el `cf_clearance` que ya haya en `data/cf_clearance.json` (host →
   cookie + caducidad) y se reenvía como `Cookie` en las siguientes peticiones.
2. Si no hay cookie válida y `KINORA_CF_SOLVER=1`, se abre un Chromium headless
   con nodriver UNA vez por host, se espera el reto y se cachea la cookie unas
   horas. Sin esa variable (por defecto) no se levanta ningún navegador.

Hoy ningún provider de Kinora responde con reto (se probó voe, filemoon y dood
desde la VM y desde local: 200 sin `cf-mitigated`), así que este módulo está
armado pero inactivo hasta que alguno empiece a pedirlo.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "cf_clearance.json"
_COOKIE_TTL = 25 * 60
_BODY_MARKERS = (
    "just a moment",
    "cf_chl_opt",
    "cf_challenge",
    "attention required",
    "checking your browser",
)


def host_of(url: str) -> str:
    try:
        return (urlsplit(str(url)).hostname or "").lower()
    except ValueError:
        return ""


def looks_challenged(response: Any) -> bool:
    """¿La respuesta es un reto de Cloudflare y no contenido?"""
    if response is None:
        return False
    try:
        status = int(getattr(response, "status_code", 0) or 0)
    except (TypeError, ValueError):
        return False
    if status not in (403, 429, 503):
        return False
    headers = getattr(response, "headers", {}) or {}
    if str(headers.get("cf-mitigated") or headers.get("CF-Mitigated") or "").lower() == "challenge":
        return True
    text = (getattr(response, "text", "") or "")[:4096].lower()
    return any(marker in text for marker in _BODY_MARKERS)


def _load() -> Dict[str, Any]:
    try:
        data = json.loads(CACHE_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: Dict[str, Any]) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    except OSError:
        pass


def remember(url: str, cookies: str, *, seconds: int = _COOKIE_TTL) -> None:
    host = host_of(url)
    if not host or not cookies:
        return
    data = _load()
    data[host] = {"cookie": cookies, "expires": int(time.time()) + seconds}
    _save(data)


def forget(url: str) -> None:
    host = host_of(url)
    data = _load()
    if data.pop(host, None) is not None:
        _save(data)


def cookie_header(url: str) -> str:
    """Cookie cacheada para el host, o "" si no hay o caducó."""
    host = host_of(url)
    entry = _load().get(host) if host else None
    if not isinstance(entry, dict):
        return ""
    if int(entry.get("expires") or 0) <= int(time.time()):
        forget(url)
        return ""
    return str(entry.get("cookie") or "")


def solve(url: str) -> str:
    """Abre un Chromium headless (nodriver) y devuelve la cookie del reto.

    Solo con `KINORA_CF_SOLVER=1`: en la VM de 1 GB un navegador por host es
    caro y hoy no hace falta. Si nodriver no está instalado, devuelve "".
    """
    if os.environ.get("KINORA_CF_SOLVER", "0").strip() != "1":
        return ""
    try:
        import asyncio

        import nodriver  # noqa: F401 - import perezoso: es opcional
    except Exception:  # noqa: BLE001
        print("[cf] reto detectado y nodriver no está instalado", flush=True)
        return ""
    try:
        cookies = asyncio.run(_solve_async(url))
    except Exception as exc:  # noqa: BLE001 - el navegador nunca debe tumbar la request
        print(f"[cf] solver falló: {type(exc).__name__}", flush=True)
        return ""
    if cookies:
        remember(url, cookies)
    return cookies


async def _solve_async(url: str) -> str:
    import nodriver as uc

    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    browser = await uc.start(headless=True, sandbox=False)
    try:
        tab = await browser.get(url)
        for _ in range(30):
            await tab.sleep(1)
            found = await tab.send(uc.cdp.network.get_cookies(urls=[origin]))
            pairs = [
                f"{cookie.name}={cookie.value}"
                for cookie in found.cookies
                if str(cookie.name).startswith(("cf_", "__cf"))
            ]
            if any(pair.startswith("cf_clearance=") for pair in pairs):
                return "; ".join(pairs)
        return ""
    finally:
        browser.stop()


def clearance_for(url: str) -> str:
    """Cookie para reintentar una petición: la cacheada o la de un solver."""
    cached = cookie_header(url)
    if cached:
        return cached
    return solve(url)


def escalated(response: Any, url: str) -> str:
    """¿Hay que reintentar `url` con otra cookie? Devuelve la cookie o ""."""
    if not looks_challenged(response):
        return ""
    return clearance_for(url)


__all__ = [
    "CACHE_PATH",
    "clearance_for",
    "cookie_header",
    "escalated",
    "forget",
    "host_of",
    "looks_challenged",
    "remember",
    "solve",
]
