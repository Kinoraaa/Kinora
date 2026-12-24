"""Provider VOD: Cinebetix (misma sesion que Epic TV).

Portado del camino web del plugin Apache-2.0 `xuper-plugin/kino-plugin-moviebox`
(dic-2026). El plugin ya no usa `X-Bettix-Key`: la API de cinebetix.com pide la
cookie de invitado `bx_web` (administrada en `streams.epic_tv`) mas Referer y
Origin de cinebetix.com.

Flujo de resolucion (por TMDB id, como el resto de providers de Kinora):

  1) POST /api/vod/sources  {tmdbId, title, originalTitle, type, year, quality,
                             season, episode, isAnime, client:"web"}
  2) Cada fuente `embedUrl` que no es directa (unlimplay, etc.) responde
     {streams:[{url, quality, label, language, type}]}; se prefiere el HLS y,
     si hay varias, el audio pedido (Latino por defecto).
  3) La fuente `isDirect` es un MP4 firmado; queda como ultimo recurso.
  4) Los headers del stream llevan la cookie solo si el host es cinebetix.com.

El borde de Cinebetix devuelve 403 HTML si faltan cabeceras `Sec-Fetch-*` de un XHR
de navegador y 401 aunque `bx_web` sea valida si el cliente no tiene huella TLS de
Chrome de escritorio o usa UA movil. Por eso usa `streams.http_client` (curl_cffi
con UA Chrome de escritorio), igual que Epic TV y Bettix Full FHD. El provider no
salta Turnstile: devuelve `cinebetix_cookie_expired` si falta o vencio la cookie, o
`cinebetix_blocked` si el borde corta por IP. No usa WebView ni `bx_humano`
(Full FHD).
"""
from __future__ import annotations

import json
import os
import re
from threading import BoundedSemaphore
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

from streams import cancel, epic_tv, http_client, tmdb_metadata
from streams.base import BaseProvider, empty_result, ok_result
from streams.hls_local import _host_ok
from streams.title_match import titles_for

BASE = "https://cinebetix.com"
_UA = http_client.UA
_TIMEOUT = 12
_RESOLVES = BoundedSemaphore(4)
_MAX_JSON = 2_000_000


def enabled() -> bool:
    flag = (os.environ.get("KINORA_CINEBETIX_VOD_ENABLED") or "1").strip().lower()
    return flag not in ("0", "false", "no", "off")


def _ok_host(value: Any) -> str:
    url = str(value or "").strip()
    if not url:
        return ""
    if url.startswith("/"):
        url = BASE + url
    if not url.startswith("https://") or not _host_ok(url, catalog=True)[0]:
        return ""
    return url


def _headers(cookie: str, *, json_body: bool = False) -> Dict[str, str]:
    # El borde devuelve 403 HTML sin Sec-Fetch-* (cliente que no parece navegador)
    # antes de mirar la cookie; con cabeceras de XHR real llega a la API y responde
    # 401 HUMAN_VERIFICATION_REQUIRED si el pase bx_web vencio.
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
    if cookie:
        headers["Cookie"] = cookie
    return headers


def _request_json(
    method: str, url: str, payload: Optional[Dict[str, Any]], cookie: str,
) -> Tuple[int, Any]:
    target = url
    data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
    try:
        for _hop in range(4):
            cancel.check()
            if not _host_ok(target, catalog=True)[0]:
                return 0, None
            headers = _headers(cookie, json_body=payload is not None)
            if method.upper() == "POST":
                response = http_client.post(
                    target, data=data, headers=headers, timeout=_TIMEOUT, allow_redirects=False,
                )
            else:
                response = http_client.get(
                    target, headers=headers, timeout=_TIMEOUT, allow_redirects=False,
                )
            try:
                status = int(response.status_code)
                if status in (301, 302, 303, 307, 308):
                    nxt = urljoin(target, response.headers.get("Location") or "")
                    if not nxt or nxt == target:
                        return status, None
                    target = nxt
                    continue
                if status != 200:
                    return status, None
                raw = response.content[:_MAX_JSON]
                try:
                    return status, json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    return status, None
            finally:
                response.close()
        return 0, None
    except cancel.ChainCancelled:
        raise
    except Exception:  # noqa: BLE001 - red/TLS/respuesta rota: sin fuente
        return 0, None


def _info(tmdb: str, is_tv: bool) -> Tuple[str, str, str]:
    """Titulo, titulo original y anio del titulo TMDB para el cuerpo de sources."""
    kind = "tv" if is_tv else "movie"
    titles = titles_for(tmdb, is_tv=is_tv)
    details: Dict[str, Any] = {}
    try:
        details = tmdb_metadata.details(tmdb, kind) or {}
    except Exception:  # noqa: BLE001
        details = {}
    if not isinstance(details, dict):
        details = {}
    title = str(details.get("title") or details.get("name") or (titles[0] if titles else "") or "").strip()
    original = str(
        details.get("original_title") or details.get("original_name")
        or getattr(titles, "original_title", "") or title
    ).strip()
    year = str(getattr(titles, "year", "") or "")[:4]
    if not year:
        year = str(details.get("release_date") or details.get("first_air_date") or "")[:4]
    return title[:200], original[:200], year if year.isdigit() else ""


def _audio() -> str:
    try:
        return str(cancel.audio_language.get() or "es-MX")
    except Exception:  # noqa: BLE001
        return "es-MX"


def _pick_stream(streams: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    valid = [s for s in streams if isinstance(s, dict) and s.get("url")]
    if not valid:
        return None
    audio = _audio()
    want = ("castellano", "españa", "es-es") if audio == "es-ES" else (
        ("sub",) if audio == "sub" else ("latino", "lat")
    )
    for stream in valid:
        text = f"{stream.get('language') or ''} {stream.get('label') or ''}".lower()
        if any(word in text for word in want):
            return stream
    # Sin copia en el idioma pedido solo vale una que no declare ninguno.
    return next((s for s in valid if not str(s.get("language") or "").strip()), None)


def _is_hls(stream: Dict[str, Any], url: str) -> bool:
    return bool(
        re.match(r"^hls$", str(stream.get("type") or ""), re.I)
        or ".m3u8" in url.lower()
        or "hls-proxy" in url.lower()
    )


def _stream_headers(url: str, cookie: str) -> Dict[str, str]:
    headers = {
        "Accept": "*/*",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
        "User-Agent": _UA,
        "Referer": BASE + "/",
    }
    host = (urlsplit(url).hostname or "").lower()
    if host == "cinebetix.com" or host.endswith(".cinebetix.com"):
        headers["Origin"] = BASE
        headers["Sec-Fetch-Dest"] = "empty"
        headers["Sec-Fetch-Mode"] = "cors"
        headers["Sec-Fetch-Site"] = "same-origin"
        if cookie:
            headers["Cookie"] = cookie
    return headers


def _embed_stream(src: Dict[str, Any], cookie: str) -> Optional[Tuple[str, str]]:
    embed = _ok_host(src.get("embedUrl"))
    if not embed:
        return None
    status, data = _request_json("GET", embed, None, cookie)
    if status != 200 or not isinstance(data, dict):
        return None
    streams = data.get("streams") or []
    if not isinstance(streams, list):
        return None
    stream = _pick_stream(streams)
    if not stream:
        return None
    url = _ok_host(stream.get("url"))
    if not url:
        return None
    return url, ("hls" if _is_hls(stream, url) else "mp4")


def _resolve(content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    if not enabled():
        return empty_result("cinebetix", error="cinebetix_disabled", ref_url=BASE + "/")
    tmdb = BaseProvider.tmdb_id(str(content_id), allow_prefix=True)
    if not tmdb:
        return empty_result("cinebetix", error="cinebetix_needs_tmdb", ref_url=BASE + "/")
    cookie = epic_tv.cookie()
    if not cookie:
        return empty_result("cinebetix", error="cinebetix_no_cookie", ref_url=BASE + "/")
    title, original, year = _info(tmdb, is_tv)
    payload: Dict[str, Any] = {
        "tmdbId": tmdb,
        "title": title,
        "originalTitle": original,
        "type": "tv" if is_tv else "movie",
        "year": year,
        "quality": "auto",
        "season": int(season or 0) if is_tv else 0,
        "episode": int(episode or 0) if is_tv else 0,
        "isAnime": False,
        "client": "web",
    }
    if not _RESOLVES.acquire(blocking=False):
        return empty_result("cinebetix", error="cinebetix_busy", ref_url=BASE + "/")
    try:
        status, data = _request_json("POST", BASE + "/api/vod/sources", payload, cookie)
        if status == 403:
            # 403 HTML del borde WAF (p. ej. IP marcada o cabeceras no-navegador).
            return empty_result("cinebetix", error="cinebetix_blocked", ref_url=BASE + "/")
        if status == 401:
            # 401 HUMAN_VERIFICATION_REQUIRED: el pase bx_web vencio; hay que pasar
            # Turnstile en el navegador y guardar la cookie nueva.
            print(f"[cinebetix] cookie bx_web rechazada o vencida (HTTP {status})", flush=True)
            return empty_result("cinebetix", error="cinebetix_cookie_expired", ref_url=BASE + "/")
        if status == 0:
            return empty_result("cinebetix", error="cinebetix_unavailable", ref_url=BASE + "/")
        if status != 200 or not isinstance(data, dict):
            return empty_result("cinebetix", error=f"cinebetix_sources_http_{status}", ref_url=BASE + "/")
        raw_sources = data.get("data") or []
        sources = [s for s in raw_sources if isinstance(s, dict)] if isinstance(raw_sources, list) else []
        for src in sources:
            if not src.get("embedUrl") or src.get("isDirect") or src.get("directIframe"):
                continue
            picked = _embed_stream(src, cookie)
            if picked:
                url, stype = picked
                print(f"[cinebetix] ok tmdb={tmdb} tipo={stype} fuente={src.get('id') or '?'}", flush=True)
                return ok_result(
                    "cinebetix", url, stream_type=stype, ref_url=BASE + "/",
                    stream_headers=_stream_headers(url, cookie),
                )
        direct = next(
            (s for s in sources if s.get("embedUrl") and s.get("isDirect")),
            None,
        )
        if direct:
            url = _ok_host(direct.get("embedUrl"))
            if url:
                print(f"[cinebetix] ok tmdb={tmdb} tipo=mp4 fuente=direct", flush=True)
                return ok_result(
                    "cinebetix", url, stream_type="mp4", ref_url=BASE + "/",
                    stream_headers=_stream_headers(url, cookie),
                )
        return empty_result("cinebetix", error="cinebetix_no_source", ref_url=BASE + "/")
    finally:
        _RESOLVES.release()


class CinebetixProvider(BaseProvider):
    name = "cinebetix"
    langs = ("es", "es-MX")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1,
    ) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
