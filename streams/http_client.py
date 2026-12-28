"""
Cliente HTTP compartido para providers.

- User-Agent Chrome real (no Python-urllib)
- Accept-Language es-419 (contenido latino)
- Prefer curl_cffi con impersonate; fallback a requests SOLO si curl_cffi no
  está instalado. Antes se repetía la petición ante cualquier excepción
  (timeout incluido), así que cada provider caído costaba el doble de latencia.
- Certificados verificados por defecto. Excepciones por hostname exacto.
"""
from __future__ import annotations

import os
from threading import Lock, current_thread
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from streams import cf_gate, egress
from streams.session_cache import provider_sessions

# Varios sitios (cuevana3o, mirrors DooPlay) devuelven 403 a versiones de Chrome
# que ya no existen en la calle: el 131 pasó a bloqueado en dic-2026 y el 137
# responde 200. Si vuelve a pasar, subir este número antes de tocar providers.
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS: Dict[str, str] = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-419,es;q=0.9,en;q=0.8",
    # Evitar br: varios clients no decodifican Brotli y el HTML llega basura.
    "Accept-Encoding": "gzip, deflate",
    "Cache-Control": "no-cache",
}

_curl_mod: Any = None
_curl_checked = False
_curl_lock = Lock()

AETHER_ORIGIN = "https://aether.ist"
AETHER_CDN_DOMAINS = ("tnmr.org", "cdn-tnmr.org")


def is_aether_cdn(host: Optional[str]) -> bool:
    host = host or ""
    return any(host == domain or host.endswith("." + domain) for domain in AETHER_CDN_DOMAINS)


def aether_media_headers(url: str, headers: dict) -> Optional[dict]:
    """Keep the same HTTP client and origin from source lookup to playback."""
    ref = headers.get("Referer")
    if ref != AETHER_ORIGIN + "/" or not is_aether_cdn(urlsplit(url).hostname):
        return None

    from requests.utils import default_user_agent

    media_headers = {"Origin": AETHER_ORIGIN, "Referer": ref, "User-Agent": default_user_agent()}
    if "Range" in headers:
        media_headers["Range"] = headers["Range"]
    return media_headers


def _curl() -> Any:
    """Importa curl_cffi una sola vez (evita repetir el import por request)."""
    global _curl_mod, _curl_checked
    if not _curl_checked:
        with _curl_lock:
            if not _curl_checked:
                try:
                    from curl_cffi import requests as creq

                    _curl_mod = creq
                except Exception:  # noqa: BLE001
                    _curl_mod = None
                _curl_checked = True
    return _curl_mod


def browser_headers(**extra: str) -> Dict[str, str]:
    h = dict(DEFAULT_HEADERS)
    h.update({k: v for k, v in extra.items() if v is not None})
    return h


from streams.cancel import ChainCancelled, check, note_request, note_response, request_timeout  # noqa: E402


def connect_timeout() -> float:
    """Un host que no acepta la conexión en este plazo está caído.

    Solo acota el establecimiento (DNS + TCP + TLS): la lectura de un host vivo
    pero lento conserva su timeout completo.
    """
    return max(0.001, float(os.environ.get("STREAM_CONNECT_TIMEOUT") or 4))


def curl_timeout(seconds: Any) -> Any:
    """curl_cffi: (conexión, resto). curl suma ambos como límite total, que no cambia."""
    connect = connect_timeout()
    if isinstance(seconds, tuple):
        available_connect, read = seconds
        connect = min(connect, available_connect)
        seconds = available_connect + read
    total = request_timeout(seconds)
    return (connect, total - connect) if total > connect else total


def requests_timeout(timeout: Any) -> Any:
    """requests: (conexión, lectura por socket), con la lectura recortada al plazo de la cadena."""
    connect, read = timeout if isinstance(timeout, tuple) else (None, timeout)
    read = request_timeout(float("inf") if read is None else read)
    limit = min(connect_timeout(), read)
    return (limit if connect is None else min(connect, limit), None if read == float("inf") else read)


def checked_response(response):
    try:
        check()
    except ChainCancelled:
        response.close()
        raise
    note_response(response)
    return response


def _tls_options(url: str, allow_redirects: bool = True) -> dict:
    parsed = urlsplit(url)
    allowed = {value.strip().lower() for value in os.environ.get("STREAM_TLS_INSECURE_HOSTS", "").split(",")}
    insecure = bool(
        parsed.scheme == "https" and parsed.hostname
        and parsed.hostname in allowed and not parsed.username and not parsed.password
    )
    # La excepción no se hereda a un destino diferente mediante un redirect.
    return {"verify": not insecure, "allow_redirects": allow_redirects and not insecure}


def session():
    """Cliente con cookies para resoluciones que necesitan más de una petición."""
    creq = _curl()
    if creq is not None:
        return creq.Session(impersonate="chrome131")
    import requests

    return requests.Session()


def _close_response(response: Any) -> None:
    try:
        response.close()
    except Exception:  # noqa: BLE001 - cerrar una respuesta ya leída no es error
        pass


_MAX_BUFFERED_BYTES = 32 * 1024 * 1024


def _curl_request(client, method, url, proxies: Optional[Dict[str, str]] = None, plain: bool = False, **kwargs):
    # `plain` = sin impersonate (TLS/headers básicos). Algunos WAF (embed69)
    # cierran con 444 el fingerprint de Chrome desde IP residencial y dejan pasar
    # al cliente básico; se usa solo en el reintento de egress.
    note_request(url)
    if proxies:
        kwargs["proxies"] = proxies
    if kwargs.get("stream"):
        # curl_cffi duplica el handle en streaming y no reutiliza el pool.
        if not plain:
            kwargs["impersonate"] = "chrome131"
        return checked_response(client.request(method, url, **kwargs))

    from curl_cffi import CurlOpt

    def new_session():
        options = {
            "use_thread_local_curl": False,
            "curl_options": {
                CurlOpt.MAXCONNECTS: 2, CurlOpt.MAXAGE_CONN: 20,
                # Aquí el cuerpo entero va a memoria: un vídeo por error no debe llenarla.
                CurlOpt.MAXFILESIZE_LARGE: _MAX_BUFFERED_BYTES,
            },
        }
        if not plain:
            options["impersonate"] = "chrome131"
        return client.Session(**options)

    # La sesión va fijada por proxy y perfil: una conexión directa cacheada no
    # debe reutilizarse cuando la petición tiene que salir por otra IP.
    proxy_key = (proxies or {}).get("https") or (proxies or {}).get("http") or ""
    key = ("curl", current_thread(), kwargs.get("verify") is False, proxy_key, plain)
    with provider_sessions.borrow(key, new_session) as pooled:
        try:
            return checked_response(pooled.request(method, url, **kwargs))
        finally:
            pooled.cookies.clear()


def _get_once(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 20,
    allow_redirects: bool = True,
    cookies: Any = None,
    stream: bool = False,
    session: Any = None,
    proxies: Optional[Dict[str, str]] = None,
    plain: bool = False,
) -> Any:
    """GET con UA Chrome. Devuelve response (curl_cffi o requests)."""
    check()
    media_headers = aether_media_headers(url, headers or {})
    if media_headers is not None:
        from streams import guarded_requests as requests

        return checked_response(requests.get(
            url, headers=media_headers, timeout=timeout, allow_redirects=False, stream=stream,
        ))
    hdrs = browser_headers(**(headers or {}))
    tls = _tls_options(url, allow_redirects)
    proxy_kwargs = {"proxies": proxies} if proxies else {}
    if session is not None:
        from requests import Session as RequestsSession

        note_request(url)
        budget = requests_timeout(timeout) if isinstance(session, RequestsSession) or _curl() is None else curl_timeout(timeout)
        return checked_response(session.get(
            url, headers=hdrs, timeout=budget, cookies=cookies, stream=stream, **tls, **proxy_kwargs,
        ))
    creq = _curl()
    if creq is not None:
        # Sin try/except: un timeout debe propagarse, no repetirse con requests.
        return _curl_request(
            creq, "GET", url,
            proxies=proxies,
            plain=plain,
            headers=hdrs,
            timeout=curl_timeout(timeout),
            cookies=cookies,
            stream=stream,
            **tls,
        )
    from streams import guarded_requests as requests
    return checked_response(requests.get(
        url,
        headers=hdrs,
        timeout=timeout,
        cookies=cookies,
        stream=stream,
        **tls,
        **proxy_kwargs,
    ))


def get(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 20,
    allow_redirects: bool = True,
    cookies: Any = None,
    stream: bool = False,
    session: Any = None,
) -> Any:
    """GET con UA Chrome; si Cloudflare pide reto, reintenta con su cookie.

    La cookie sale de la caché (`data/cf_clearance.json`) o, con
    `KINORA_CF_SOLVER=1`, de un navegador headless usado una sola vez por host.
    Si el host bloquea la IP de la VM (Cloudflare 1005/444/403), reintenta por
    el proxy de salida (`STREAM_EGRESS_PROXY_LIST`) y lo fija para ese host.
    """
    pin = egress.pinned(url)
    initial = pin[1] if pin else None
    initial_plain = pin[2] if pin else False
    response = _get_once(
        url, headers=headers, timeout=timeout, allow_redirects=allow_redirects,
        cookies=cookies, stream=stream, session=session, proxies=initial, plain=initial_plain,
    )
    if egress.enabled() and egress.blocked(response):
        via = pin[0] if pin else None
        via_plain = pin[2] if pin else None
        dead = set()
        for server, proxies, use_plain in egress.fallbacks(url, via, via_plain):
            if server in dead:
                continue
            try:
                candidate = _get_once(
                    url, headers=headers, timeout=timeout, allow_redirects=allow_redirects,
                    cookies=cookies, stream=stream, session=session, proxies=proxies, plain=use_plain,
                )
            except Exception:  # noqa: BLE001 - proxy caído: siguiente proxy o el directo
                if not use_plain:
                    dead.add(server)
                continue
            if not egress.blocked(candidate):
                egress.remember(url, server, plain=use_plain)
                _close_response(response)
                response = candidate
                break
            _close_response(candidate)
    clearance = cf_gate.escalated(response, url)
    if not clearance:
        return response
    _close_response(response)
    return _get_once(
        url, headers={**(headers or {}), "Cookie": clearance}, timeout=timeout,
        allow_redirects=allow_redirects, cookies=cookies, stream=stream, session=session,
    )


def head(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 12,
    allow_redirects: bool = True,
) -> Any:
    check()
    hdrs = browser_headers(**(headers or {}))
    tls = _tls_options(url, allow_redirects)
    pin = egress.pinned(url)
    proxies = pin[1] if pin else None
    proxy_kwargs = {"proxies": proxies} if proxies else {}
    creq = _curl()
    if creq is not None:
        return _curl_request(
            creq, "HEAD", url,
            proxies=proxies,
            plain=pin[2] if pin else False,
            headers=hdrs,
            timeout=curl_timeout(timeout),
            **tls,
        )
    from streams import guarded_requests as requests
    return checked_response(requests.head(
        url,
        headers=hdrs,
        timeout=timeout,
        **tls,
        **proxy_kwargs,
    ))


def _post_once(url, data, headers, timeout, proxies, plain=False, allow_redirects=True):
    client = _curl()
    kwargs = dict(
        data=data, headers=browser_headers(**(headers or {})),
        **_tls_options(url, allow_redirects),
    )
    if client is not None:
        return _curl_request(
            client, "POST", url, proxies=proxies, plain=plain, timeout=curl_timeout(timeout), **kwargs,
        )
    from streams import guarded_requests as requests
    if proxies:
        kwargs["proxies"] = proxies
    return requests.post(url, timeout=timeout, **kwargs)


def post(url: str, *, data=None, headers=None, timeout=16, allow_redirects=True):
    """Provider POST: propagate failures instead of sending the same body twice."""
    check()
    pin = egress.pinned(url)
    initial = pin[1] if pin else None
    initial_plain = pin[2] if pin else False

    def once(proxies, plain):
        if allow_redirects:
            return _post_once(url, data, headers, timeout, proxies, plain)
        return _post_once(url, data, headers, timeout, proxies, plain, allow_redirects=False)

    response = once(initial, initial_plain)
    if egress.enabled() and egress.blocked(response):
        via = pin[0] if pin else None
        via_plain = pin[2] if pin else None
        dead = set()
        for server, proxies, use_plain in egress.fallbacks(url, via, via_plain):
            if server in dead:
                continue
            try:
                candidate = once(proxies, use_plain)
            except Exception:  # noqa: BLE001 - proxy caído: siguiente proxy o el directo
                if not use_plain:
                    dead.add(server)
                continue
            if not egress.blocked(candidate):
                egress.remember(url, server, plain=use_plain)
                _close_response(response)
                return candidate
            _close_response(candidate)
    return response
