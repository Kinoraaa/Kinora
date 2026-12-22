"""Provider VOD: KingRed (catálogo público y Firebase anónimo).

Revisado el plugin `xuper-plugin/kino-plugin-kingred` (sin licencia visible,
implementación propia). KingRed publica las fuentes de cada título en Firebase
Storage, con acceso anónimo:

  POST https://identitytoolkit.googleapis.com/v1/accounts:signUp?key=...
       -> idToken anónimo (se reutiliza hasta cerca de su expiración)
  GET  firebasestorage.googleapis.com/v0/b/duo-play.appspot.com/o/
       SourcesM/<tmdb>.json?alt=media      (película)
       SourcesT/<tmdb>.json?alt=media      (serie: temporadas/capítulos)

Cada fuente trae `idioma`/`language` y una URL que puede llevar prefijo
`token::` (wish::, lion::, vida::). Se filtran por idioma, priorizando los
hosters que suelen resolver directo (Vidara, OK.ru) y se prueban en paralelo
las primeras copias con los resolutores de hosters de Kinora.
"""
from __future__ import annotations

import os
import re
import threading
import time
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

from streams import cancel, guarded_requests as requests
from streams.base import BaseProvider, empty_result, guess_stream_type, ok_result
from streams.concurrent_lookup import discovery
from streams.providers import hosters
from streams.validate import validate_stream

REFERER = "https://st.kinghydra.site/"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
_FIREBASE_KEY = "AIzaSyCEvQwLPt1CFDPCVy1bLptJ6SzO356G3sk"
_SIGNUP_URL = (
    "https://identitytoolkit.googleapis.com/v1/accounts:signUp?key=" + _FIREBASE_KEY
)
_STORAGE_BASE = "https://firebasestorage.googleapis.com/v0/b/duo-play.appspot.com/o/"
_TOKEN_MARGIN = 300.0
_TIMEOUT = 15
_EMBED_BUDGET = 16.0
_MAX_SOURCES = 8
_MAX_CANDIDATES = 6
_TOKEN_HINTS = {"vida": "vidara", "wish": "streamwish", "lion": "filelions"}
_VIDEO_RE = re.compile(r"\.(?:mp4|m3u8|mkv|webm)(?:[?#]|$)", re.I)
_OKRU_HEADERS = {
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

_token_lock = threading.Lock()
_token: Dict[str, Any] = {"value": "", "exp": 0.0}
_resolves = threading.BoundedSemaphore(4)


def enabled() -> bool:
    flag = (os.environ.get("KINORA_KINGRED_VOD_ENABLED") or "1").strip().lower()
    return flag not in ("0", "false", "no", "off")


def _signup() -> Tuple[str, float]:
    with requests.Session() as session:
        response = session.post(
            _SIGNUP_URL,
            json={"returnSecureToken": True},
            headers={"Content-Type": "application/json", "User-Agent": _UA},
            timeout=_TIMEOUT,
        )
        if response.status_code != 200:
            raise ValueError(f"firebase http {response.status_code}")
        data = response.json()
    token = str((data or {}).get("idToken") or "")
    if not token:
        raise ValueError("firebase sin idToken")
    try:
        ttl = float((data or {}).get("expiresIn") or 3600)
    except (TypeError, ValueError):
        ttl = 3600.0
    return token, ttl


def firebase_token(force: bool = False) -> str:
    now = time.time()
    with _token_lock:
        if not force and _token["value"] and now < float(_token["exp"]) - _TOKEN_MARGIN:
            return str(_token["value"])
        token, ttl = _signup()
        _token.update(value=token, exp=now + ttl)
        return token


def _clear_token() -> None:
    with _token_lock:
        _token.update(value="", exp=0.0)


def storage_json(path: str, *, force: bool = False) -> Optional[Dict[str, Any]]:
    token = firebase_token(force=force)
    url = _STORAGE_BASE + quote(path, safe="") + "?alt=media"
    try:
        with requests.Session() as session:
            response = session.get(
                url,
                headers={"Authorization": f"Firebase {token}", "User-Agent": _UA},
                timeout=_TIMEOUT + 5,
            )
            status = response.status_code
            if status in (401, 403) and not force:
                _clear_token()
                return storage_json(path, force=True)
            if status != 200:
                return None
            data = response.json()
    except cancel.ChainCancelled:
        raise
    except (OSError, ValueError, requests.RequestException):
        return None
    return data if isinstance(data, dict) else None


def clean_embed(raw: str) -> Tuple[str, str]:
    """Devuelve (pista de servidor, url limpia) y quita el prefijo `token::`."""
    text = str(raw or "").strip()
    cut = text.find("::")
    if cut > 0 and (cut + 2 >= len(text) or text[cut + 2] != "/"):
        token = text[:cut].strip().lower()
        return _TOKEN_HINTS.get(token, token), text[cut + 2:].strip()
    return "", text


def _lang_of(label: str) -> str:
    low = str(label or "").lower()
    if "latino" in low:
        return "Latino"
    if "castellano" in low:
        return "Castellano"
    if "sub" in low:
        return "Subtitulado"
    return "Otro"


def parse_sources(
    doc: Dict[str, Any], *, is_tv: bool, season: int = 1, episode: int = 1,
) -> List[Dict[str, str]]:
    items: List[Any] = []
    if is_tv:
        for chapter in doc.get("temporadas") or []:
            if not isinstance(chapter, dict):
                continue
            try:
                if int(chapter.get("temporada")) != int(season):
                    continue
                if int(chapter.get("capitulo")) != int(episode):
                    continue
            except (TypeError, ValueError):
                continue
            raw = chapter.get("sources")
            if isinstance(raw, list):
                items = raw
            break
    else:
        raw = doc.get("sources")
        if isinstance(raw, list):
            items = raw
    out: List[Dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        hint, url = clean_embed(str(item.get("url") or ""))
        if not url.startswith(("https://", "http://")):
            continue
        label = item.get("idioma")
        if label is None:
            label = item.get("language") or ""
        out.append({
            "lang": _lang_of(str(label)),
            "label": str(label),
            "url": url,
            "server": hint,
        })
    return out


def _preferred_lang() -> str:
    try:
        audio = str(cancel.audio_language.get() or "es-MX")
    except Exception:  # noqa: BLE001
        audio = "es-MX"
    if audio == "es-ES":
        return "Castellano"
    if audio == "sub":
        return "Subtitulado"
    return "Latino"


def _tier(source: Dict[str, str]) -> int:
    hint = str(source.get("server") or "").lower()
    url = str(source.get("url") or "")
    host = (urlsplit(url).hostname or "").lower()
    for inline in ("vidara", "ok.ru"):
        if hint == inline or host == inline or host.endswith("." + inline):
            return 0
    if _VIDEO_RE.search(url):
        return 0
    return 2


def rank_sources(sources: List[Dict[str, str]]) -> List[Dict[str, str]]:
    pref = _preferred_lang()
    # Solo el idioma pedido: la cadena es-ES ya se consulta aparte y rotulada.
    return sorted((s for s in sources if s.get("lang") == pref), key=_tier)


def _resolve_okru(url: str) -> Tuple[List[str], Dict[str, str]]:
    match = re.search(r"/video(?:es)?/(\d+)", url)
    if not match:
        return [], {}
    vid = match.group(1)
    from streams.http_client import post

    headers = dict(_OKRU_HEADERS)
    headers.update({
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://ok.ru",
        "Referer": f"https://ok.ru/video/{vid}",
    })
    try:
        with closing(post(
            f"https://ok.ru/dk?cmd=videoPlayerMetadata&mid={vid}",
            headers=headers, data="", timeout=10,
        )) as response:
            data = response.json() if response.status_code == 200 else {}
    except cancel.ChainCancelled:
        raise
    except Exception:  # noqa: BLE001
        return [], {}
    if not isinstance(data, dict):
        return [], {}
    urls: List[str] = []
    for key in ("hlsManifestUrl", "ondemandHls"):
        value = str(data.get(key) or "")
        if value.startswith("https://"):
            urls.append(value)
    for video in data.get("videos") or []:
        if isinstance(video, dict) and str(video.get("url") or "").startswith("https://"):
            urls.append(str(video["url"]))
    return list(dict.fromkeys(urls)), {}


def _resolve_embed(source: Dict[str, str]) -> Tuple[List[str], Dict[str, str]]:
    url = source["url"]
    host = (urlsplit(url).hostname or "").lower()
    if host == "ok.ru" or host.endswith(".ok.ru"):
        return _resolve_okru(url)
    try:
        urls, headers = hosters.resolve_hoster_source(url, referer="https://embed69.org/")
    except cancel.ChainCancelled:
        raise
    except Exception:  # noqa: BLE001
        urls, headers = [], {}
    urls = [
        u for u in dict.fromkeys(urls or [])
        if isinstance(u, str) and u.startswith("http")
    ]
    urls.sort(key=lambda u: 0 if ".m3u8" in u.lower() else 1)
    return urls, headers if isinstance(headers, dict) else {}


def _resolve_group(
    sources: List[Dict[str, str]], deadline: float,
) -> Optional[Tuple[Dict[str, str], List[str], Dict[str, str]]]:
    if not sources:
        return None

    def try_source(source: Dict[str, str]):
        try:
            urls, headers = _resolve_embed(source)
            if not urls:
                return None
            for url in urls[:2]:
                cancel.check()
                ok, _err = validate_stream(url, ref=source["url"], headers=headers)
                if ok:
                    ordered = [url] + [u for u in urls if u != url]
                    return source, ordered[:_MAX_CANDIDATES], headers
            return None
        except cancel.ChainCancelled:
            raise
        except Exception:  # noqa: BLE001
            return None

    with closing(discovery.results(
        try_source, sources, limit=min(len(sources), _MAX_SOURCES), deadline=deadline,
    )) as results:
        for result in results:
            if result:
                return result
    return None


def resolve_sources(
    ranked: List[Dict[str, str]],
) -> Optional[Tuple[Dict[str, str], List[str], Dict[str, str]]]:
    if not ranked:
        return None
    return _resolve_group(ranked[:_MAX_SOURCES], time.monotonic() + _EMBED_BUDGET)


def _resolve(content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    if not enabled():
        return empty_result("kingred", error="kingred_disabled", ref_url=REFERER)
    tmdb = BaseProvider.tmdb_id(str(content_id), allow_prefix=True)
    if not tmdb:
        return empty_result("kingred", error="kingred_needs_tmdb", ref_url=REFERER)
    if not _resolves.acquire(blocking=False):
        return empty_result("kingred", error="kingred_busy", ref_url=REFERER)
    try:
        path = f"SourcesT/{tmdb}.json" if is_tv else f"SourcesM/{tmdb}.json"
        doc = storage_json(path)
        if not isinstance(doc, dict):
            return empty_result("kingred", error="kingred_not_in_catalog", ref_url=REFERER)
        sources = parse_sources(doc, is_tv=is_tv, season=season, episode=episode)
        if not sources:
            return empty_result("kingred", error="kingred_no_source", ref_url=REFERER)
        ranked = rank_sources(sources)
        if not ranked:
            return empty_result("kingred", error="kingred_no_lang", ref_url=REFERER)
        found = resolve_sources(ranked)
        if not found:
            return empty_result("kingred", error="kingred_no_source", ref_url=REFERER)
        source, urls, headers = found
        url = urls[0]
        stype = guess_stream_type(url)
        print(f"[KINGRED] ok tmdb={tmdb} tipo={stype} lang={source.get('lang')}", flush=True)
        return ok_result(
            "kingred", url, stream_type=stype, candidates=urls[:_MAX_CANDIDATES],
            ref_url=source["url"], stream_headers=headers,
        )
    finally:
        _resolves.release()


class KingRedProvider(BaseProvider):
    name = "kingred"
    langs = ("es", "es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
