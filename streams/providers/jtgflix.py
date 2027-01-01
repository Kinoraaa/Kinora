"""Provider EN: JtgFlix (jtgflix.xyz) — agregador de servidores para inglés.

JtgFlix es una ficha Next.js que solo encadena iframes de terceros; su
`/api/playback-source` exige Turnstile y no se usa aquí. Se consultan por TMDB
los backends de su lista que responden sin navegador y sirven HLS inglés:

  - Cinezo / Punkflix (`punkflix.net/movie|tv/...json`, Referer
    https://player.cinezo.live/). Es el mismo backend que usan Cinezo Live y
    Helium/111movies. El master multi-audio se acepta si declara
    `LANGUAGE="en"`; si solo trae `und`/una pista, se acepta cuando TMDB dice
    que la obra se rodó en inglés.
  - VidBolt (`vidbolt.xyz/movie|tv/...` y `/api/resolve`). La ficha trae el
    token `window.__vbTok` y la API devuelve el master HLS multi-audio con
    `en`; se descartan las fuentes `separate` (4K sin audio). Su CDN exige
    Referer https://vidbolt.xyz/ y rechaza `Sec-Fetch-Dest: document`, así que
    el resultado lleva `stream_headers={"Sec-Fetch-Dest": "empty"}`.
  - VidGold (`q.vidgold.vip/pk/...`): playlist directa por TMDB, de la familia de
    Cinezo. No etiqueta el audio, así que solo vale si la obra se rodó en
    inglés; va de último y no cubre todo el catálogo (404).

Del scrape de jtgflix (dic-2026) quedan fuera: vidlink (solo DASH),
streamingnow / multiembed (Turnstile en el reproductor), vidcore (su sitio
prohíbe el acceso automático) y los providers que Kinora ya tiene en la
cadena EN (vidup, vidfast, vidnest, vidsrc, cinemaos).

Los hosts de sus CDN están en la allowlist de `hls_local` y en las tablas
de Referer (`hls_local._REFERER_BY_SUFFIX` y `referers._BY_HOST`); el provider
devuelve `ref_url=""` para que cada CDN reciba su propio Referer.
"""
from __future__ import annotations

import re
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from streams import http_client
from streams.audio import family, original_language, track_langs
from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery

_JTG_REF = "https://jtgflix.xyz/"
_CINEZO_REF = "https://player.cinezo.live/"
_PUNK_API = "https://punkflix.net"
_VIDBOLT = "https://vidbolt.xyz"
_VIDBOLT_REF = _VIDBOLT + "/"
_VIDGOLD = "https://q.vidgold.vip"

_TOKEN_RE = re.compile(r"""window\.__vbTok=["']([^"']+)["']""")
_TIMEOUT = 10.0
_API_TIMEOUT = 14.0
_MASTER_TIMEOUT = 5.0
_MAX_CANDIDATES = 8
_BACKEND_ORDER = {"vidbolt": 0, "cinezo": 1, "vidgold": 2}
_RES_RE = re.compile(r"(\d{3,4})\s*[xX×]\s*(\d{3,4})")


def _headers(ref: str, accept: str = "*/*") -> Dict[str, str]:
    return {
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": ref,
        "Sec-Fetch-Dest": "empty",
    }


def _video_height(text: Any) -> int:
    value = str(text or "").lower()
    if "4k" in value or "2160" in value:
        return 2160
    for height in (1440, 1080, 720, 480, 360, 240):
        if str(height) in value:
            return height
    return 0


def _resolution_height(data: Dict[str, Any]) -> int:
    quality = data.get("quality") if isinstance(data.get("quality"), dict) else {}
    resolution = str(quality.get("resolution") or "")
    match = _RES_RE.search(resolution)
    if match:
        return int(match.group(2))
    return _video_height(quality.get("quality") or data.get("quality"))


def _source_height(source: Dict[str, Any]) -> int:
    heights = [_video_height(source.get("quality"))]
    for item in source.get("qualities") or []:
        heights.append(_video_height(item))
    return max(heights or [0])


def _json(response: Any) -> Optional[Dict[str, Any]]:
    try:
        data = response.json()
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def _master_english(playlist: str) -> Optional[bool]:
    """True = declara inglés; False = declara solo otros; None = no declara pistas."""
    langs = track_langs(playlist, "AUDIO")
    if "en" in langs:
        return True
    if langs:
        return False
    return None


def _original_is_english(tmdb: str, is_tv: bool) -> bool:
    try:
        return (original_language(tmdb, is_tv) or "").lower() == "en"
    except Exception:  # noqa: BLE001 - sin TMDB no se puede confirmar
        return False


def _cinezo_lookup(
    tmdb: str, is_tv: bool, season: int = 1, episode: int = 1
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Cinezo Live / Helium por su backend Jennifer (Punkflix)."""
    if is_tv:
        path = f"/tv/{tmdb}/{int(season or 1)}/{int(episode or 1)}.json"
    else:
        path = f"/movie/{tmdb}.json"
    url = _PUNK_API + path
    try:
        response = http_client.get(
            url, headers=_headers(_CINEZO_REF, "application/json, text/plain, */*"), timeout=_TIMEOUT
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[JTGFLIX] cinezo fail: {type(exc).__name__}", flush=True)
        return [], "cinezo_request_failed"
    status = int(getattr(response, "status_code", 0) or 0)
    if status != 200:
        return [], f"cinezo_http_{status}"
    data = _json(response)
    if not data:
        return [], "cinezo_bad_json"
    stream = data.get("stream") if isinstance(data.get("stream"), dict) else {}
    master_url = str(stream.get("hls") or stream.get("original") or "").strip()
    if not master_url.startswith("https://") or ".m3u8" not in master_url.split("?")[0].lower():
        return [], "cinezo_no_url"
    try:
        master_resp = http_client.get(
            master_url, headers=_headers(_CINEZO_REF), timeout=_MASTER_TIMEOUT
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[JTGFLIX] cinezo master fail: {type(exc).__name__}", flush=True)
        return [], "cinezo_master_failed"
    if int(getattr(master_resp, "status_code", 0) or 0) != 200:
        return [], f"cinezo_master_http_{getattr(master_resp, 'status_code', 0)}"
    playlist = getattr(master_resp, "text", "") or ""
    if not playlist.lstrip().startswith("#EXTM3U"):
        return [], "cinezo_not_m3u"
    english = _master_english(playlist)
    if english is False:
        return [], "cinezo_no_en_audio"
    if english is None:
        audio = [item for item in (data.get("audio") or []) if isinstance(item, dict)]
        listed = {family(item.get("language")) for item in audio}
        listed.discard("")
        if listed:
            if "en" not in listed:
                return [], "cinezo_no_en_audio"
        elif not _original_is_english(tmdb, is_tv):
            return [], "cinezo_unknown_audio"
    return [{"url": master_url, "height": _resolution_height(data), "backend": "cinezo"}], None


def _vidgold_lookup(
    tmdb: str, is_tv: bool, season: int = 1, episode: int = 1
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """VidGold: índice HLS directo, sin idioma declarado."""
    path = f"tv/{tmdb}/{int(season or 1)}/{int(episode or 1)}" if is_tv else f"movie/{tmdb}"
    url = f"{_VIDGOLD}/pk/{path}/index.m3u8"
    response = http_client.get(url, headers=_headers(_CINEZO_REF), timeout=_MASTER_TIMEOUT)
    status = int(getattr(response, "status_code", 0) or 0)
    if status != 200:
        return [], f"vidgold_http_{status}"
    playlist = getattr(response, "text", "") or ""
    # A veces responde 200 con una lista sin segmentos.
    if "#EXTINF" not in playlist and "#EXT-X-STREAM-INF" not in playlist:
        return [], "vidgold_empty"
    english = _master_english(playlist)
    if english is False or (english is None and not _original_is_english(tmdb, is_tv)):
        return [], "vidgold_unknown_audio"
    return [{"url": url, "height": 0, "backend": "vidgold"}], None


def _vidbolt_lookup(
    tmdb: str, is_tv: bool, season: int = 1, episode: int = 1
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    session = http_client.session()
    try:
        return _vidbolt_sources(session, tmdb, is_tv, season, episode)
    finally:
        session.close()


def _vidbolt_sources(
    session: Any, tmdb: str, is_tv: bool, season: int, episode: int
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """VidBolt: ficha con token y /api/resolve (master HLS multi-audio)."""
    season_i = int(season or 1)
    episode_i = int(episode or 1)
    if is_tv:
        page_path = f"/tv/{tmdb}/{season_i}/{episode_i}"
    else:
        page_path = f"/movie/{tmdb}"
    page_url = _VIDBOLT + page_path
    page_headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": _JTG_REF,
        "Sec-Fetch-Dest": "iframe",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "cross-site",
        "Upgrade-Insecure-Requests": "1",
    }
    try:
        page = http_client.get(
            page_url, headers=page_headers, timeout=_TIMEOUT, session=session
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[JTGFLIX] vidbolt page fail: {type(exc).__name__}", flush=True)
        return [], "vidbolt_page_failed"
    if int(getattr(page, "status_code", 0) or 0) != 200:
        return [], f"vidbolt_page_http_{getattr(page, 'status_code', 0)}"
    token = _TOKEN_RE.search(getattr(page, "text", "") or "")
    if not token:
        return [], "vidbolt_no_token"

    params: List[Tuple[str, str]] = [
        ("type", "tv" if is_tv else "movie"),
        ("id", tmdb),
    ]
    if is_tv:
        params += [("season", str(season_i)), ("episode", str(episode_i))]
    params.append(("hevc", "0"))
    api_url = _VIDBOLT + "/api/resolve?" + urlencode(params)
    api_headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": page_url,
        "Origin": _VIDBOLT,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "x-vb-token": token.group(1),
    }
    try:
        api = http_client.get(
            api_url, headers=api_headers, timeout=_API_TIMEOUT, session=session
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[JTGFLIX] vidbolt api fail: {type(exc).__name__}", flush=True)
        return [], "vidbolt_api_failed"
    if int(getattr(api, "status_code", 0) or 0) != 200:
        return [], f"vidbolt_api_http_{getattr(api, 'status_code', 0)}"
    payload = _json(api)
    stream = payload.get("stream") if payload and isinstance(payload.get("stream"), dict) else {}
    sources = stream.get("sources") if isinstance(stream, dict) else None
    if not isinstance(sources, list) or not sources:
        return [], "vidbolt_no_sources"

    rows: List[Dict[str, Any]] = []
    seen = set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        if str(source.get("kind") or "").lower() != "hls" or source.get("separate"):
            continue
        url = str(source.get("url") or "").strip()
        if not url.startswith("https://") or ".m3u8" not in url.split("?")[0].lower():
            continue
        if url in seen:
            continue
        playlist = str(source.get("master") or "")
        if not playlist:
            try:
                master_resp = http_client.get(
                    url, headers=_headers(_VIDBOLT_REF), timeout=_MASTER_TIMEOUT, session=session
                )
            except Exception:  # noqa: BLE001
                continue
            if int(getattr(master_resp, "status_code", 0) or 0) != 200:
                continue
            playlist = getattr(master_resp, "text", "") or ""
        if not playlist.lstrip().startswith("#EXTM3U"):
            continue
        english = _master_english(playlist)
        if english is False:
            continue
        if english is None:
            declared = family(source.get("language") or "")
            if declared and declared != "en":
                continue
            if not declared and not _original_is_english(tmdb, is_tv):
                continue
        seen.add(url)
        rows.append({"url": url, "height": _source_height(source), "backend": "vidbolt"})
    if not rows:
        return [], "vidbolt_no_en_hls"
    return rows, None


def _resolve(
    content_id: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    tmdb = str(content_id or "").strip()
    if not tmdb.isdigit():
        return empty_result("jtgflix", error="jtgflix_needs_tmdb", ref_url=_JTG_REF)
    label = f"tmdb={tmdb}" + (f" S{int(season or 1)}E{int(episode or 1)}" if is_tv else "")
    print(f"[JTGFLIX] resolve {label}", flush=True)

    def lookup(backend: str):
        try:
            if backend == "cinezo":
                rows, error = _cinezo_lookup(tmdb, is_tv, season, episode)
            elif backend == "vidgold":
                rows, error = _vidgold_lookup(tmdb, is_tv, season, episode)
            else:
                rows, error = _vidbolt_lookup(tmdb, is_tv, season, episode)
        except Exception as exc:  # noqa: BLE001
            print(f"[JTGFLIX] {backend} fail: {type(exc).__name__}", flush=True)
            return backend, [], type(exc).__name__
        return backend, rows or [], error

    rows: List[Dict[str, Any]] = []
    errors: List[str] = []
    seen = set()
    order = 0
    backends = ("vidbolt", "cinezo", "vidgold")
    with closing(discovery.results(lookup, backends, limit=len(backends))) as results:
        for name, found, error in results:
            if found:
                print(f"[JTGFLIX] {name} OK n={len(found)}", flush=True)
            elif error:
                errors.append(f"{name}:{error}")
            for row in found:
                url = row["url"]
                if url in seen:
                    continue
                seen.add(url)
                rows.append({**row, "order": order})
                order += 1
    if not rows:
        print(f"[JTGFLIX] sin fuentes {label} {','.join(errors)[:140]}", flush=True)
        result = empty_result("jtgflix", error="jtgflix_no_stream", ref_url=_JTG_REF)
        if errors:
            result["error_detail"] = "; ".join(errors)[:240]
        return result

    rows.sort(
        key=lambda row: (
            -int(row.get("height") or 0),
            _BACKEND_ORDER.get(str(row.get("backend") or ""), 9),
            int(row.get("order") or 0),
        )
    )
    urls = [row["url"] for row in rows][:_MAX_CANDIDATES]
    try:
        from streams.hls_local import trust_host

        for value in urls + [
            "https://media.punkflix.net/",
            "https://api.vidbolt.cymru/",
            "https://img.vidbolt.cymru/",
            _VIDGOLD + "/",
        ]:
            trust_host(value)
    except Exception:  # noqa: BLE001 - sin proxy se sigue sirviendo igual
        pass
    used = ",".join(sorted({str(row.get("backend") or "") for row in rows}))
    print(f"[JTGFLIX] OK {label} n={len(urls)} backends={used}", flush=True)
    return ok_result(
        "jtgflix",
        urls[0],
        stream_type="hls",
        candidates=urls,
        # El Referer lo pone cada CDN por sufijo (ver hls_local/referers).
        ref_url="",
        audio="en",
        audio_by_url=dict.fromkeys(urls, "en"),
        heights={row["url"]: row.get("height") for row in rows},
        # curl_cffi añade Sec-Fetch-Dest: document y el CDN de VidBolt lo rechaza.
        stream_headers={"Sec-Fetch-Dest": "empty"},
    )


class JtgflixProvider(BaseProvider):
    name = "jtgflix"
    langs = ("en",)
    lookup_timeout = 24.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(
            content_id, is_tv=True, season=int(season or 1), episode=int(episode or 1)
        )
