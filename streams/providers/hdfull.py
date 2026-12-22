"""Provider VOD: HDFull (catálogo TMDB con hosters sin captcha).

Revisado el plugin `xuper-plugin/kino-plugin-hdfull` (sin licencia visible,
implementación propia). El catálogo se publica en los releases del repo como
cadenas compactas por TMDB:

  movies:  "<tmdb>:<codigos>"   (una línea por película)
  series:  "<tmdb>:<t>.<e>=<codigos>;<t>.<e>=<codigos>;..."

Cada copia es `<idioma><host><code>`:
  idioma: E=Castellano, L=Latino, S=Subtitulado, O=Original
  host:   v=Vidmoly, s=Streamtape, m=Mixdrop, o=Vidoza, g=Gamovideo

Se filtran por idioma pedido y se ordenan por host (Vidmoly HLS primero) y se intentan
las primeras 4 copias. Solo se usan hosters sin captcha.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from streams import cancel, guarded_requests as requests
from streams.base import BaseProvider, empty_result, guess_stream_type, ok_result
from streams.providers import hosters

CATALOG_URL = (
    "https://github.com/xuper-plugin/kino-plugin-hdfull/releases/download/catalog/catalog.json"
)
REFERER = "https://hdfull.org/"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 15
_CATALOG_TTL = 6 * 3600
_FAIL_TTL = 120
_MAX_COPIES = 4
_CODE_RE = re.compile(r"^[ELSO][vsmog][A-Za-z0-9]{6,40}$")
_MEDIA_RE = re.compile(
    r"""https?://[^"'\\\s<>]+\.(?:m3u8|mp4)(?:\?[^"'\\\s<>]*)?""", re.I
)
_HOST_RANK = {"v": 0.0, "s": 0.3, "m": 0.6, "o": 0.7, "g": 0.9}
_EMBED = {
    "v": "https://vidmoly.biz/embed-{code}.html",
    "s": "https://streamtape.com/e/{code}",
    "m": "https://mixdrop.bz/e/{code}",
    "o": "https://vidoza.net/embed-{code}.html",
    "g": "https://gamovideo.com/{code}",
}

_catalog_lock = threading.Lock()
_catalog_state: Dict[str, Any] = {
    "at": 0.0, "fail_at": 0.0, "movies": None, "series": None, "version": "",
}
_resolves = threading.BoundedSemaphore(4)


def enabled() -> bool:
    flag = (os.environ.get("KINORA_HDFULL_VOD_ENABLED") or "1").strip().lower()
    return flag not in ("0", "false", "no", "off")


def _load_catalog() -> Dict[str, Any]:
    with requests.Session() as session:
        response = session.get(
            CATALOG_URL,
            headers={"Accept": "application/json, */*", "User-Agent": _UA},
            timeout=30,
        )
        if response.status_code != 200:
            raise ValueError(f"http {response.status_code}")
        data = response.json()
    if not isinstance(data, dict) or "movies" not in data or "series" not in data:
        raise ValueError("catalogo invalido")
    return data


def parse_catalog(data: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, Dict[str, str]]]:
    """Convierte las cadenas compactas en índices por TMDB."""
    movies: Dict[str, str] = {}
    for line in str(data.get("movies") or "").splitlines():
        cut = line.find(":")
        if cut > 0:
            movies[line[:cut].strip()] = line[cut + 1:].strip()
    series: Dict[str, Dict[str, str]] = {}
    for line in str(data.get("series") or "").splitlines():
        cut = line.find(":")
        if cut <= 0:
            continue
        tv = line[:cut].strip()
        episodes: Dict[str, str] = {}
        for part in line[cut + 1:].split(";"):
            if "=" not in part:
                continue
            se, codes = part.split("=", 1)
            if "." not in se:
                continue
            episodes[se.strip()] = codes.strip()
        if episodes:
            series[tv] = episodes
    return movies, series


def catalog_index() -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, Dict[str, str]]]]:
    now = time.monotonic()
    with _catalog_lock:
        state = _catalog_state
        if state["movies"] is not None and now - state["at"] < _CATALOG_TTL:
            return state["movies"], state["series"]
        if state["movies"] is not None and now - state["fail_at"] < _FAIL_TTL:
            return state["movies"], state["series"]
        try:
            movies, series = parse_catalog(_load_catalog())
        except (OSError, ValueError, requests.RequestException, cancel.ChainCancelled) as exc:
            state["fail_at"] = now
            print(f"[HDFULL] catalogo: {type(exc).__name__}", flush=True)
            if state["movies"] is not None:
                return state["movies"], state["series"]
            return None, None
        state.update(at=now, fail_at=0.0, movies=movies, series=series)
        return movies, series


def _preferred_letter() -> str:
    try:
        audio = str(cancel.audio_language.get() or "es-MX")
    except Exception:  # noqa: BLE001
        audio = "es-MX"
    if audio == "es-ES":
        return "E"
    if audio == "sub":
        return "S"
    return "L"


def rank_codes(codes_str: str, prefer: str) -> List[str]:
    codes = [
        code.strip()
        for code in str(codes_str or "").split(",")
        if _CODE_RE.fullmatch(code.strip())
    ]
    # Solo el idioma pedido: la cadena es-ES ya se consulta aparte y rotulada.
    codes = [code for code in dict.fromkeys(codes) if code[0] == prefer]
    return sorted(codes, key=lambda code: _HOST_RANK.get(code[1], 1.0))


def _resolve_vidmoly(embed: str) -> List[str]:
    try:
        with requests.Session() as session:
            response = session.get(
                embed,
                headers={"User-Agent": _UA, "Referer": REFERER, "Accept": "*/*"},
                timeout=_TIMEOUT,
            )
            if response.status_code != 200:
                return []
            html = response.text or ""
    except cancel.ChainCancelled:
        raise
    except (OSError, requests.RequestException):
        return []
    texts = [html]
    if "function(p,a,c,k,e" in html:
        try:
            texts.append(hosters.unpack_packer(html) or "")
        except Exception:  # noqa: BLE001
            pass
    out: List[str] = []
    for text in texts:
        clean = text.replace("\\/", "/")
        for match in _MEDIA_RE.findall(clean):
            if match not in out:
                out.append(match)
    return out


def _embed_for(code: str) -> str:
    template = _EMBED.get(code[1])
    return template.format(code=code[2:]) if template else ""


def _play_slot(code: str) -> Optional[Tuple[str, List[str], Dict[str, str], str]]:
    embed = _embed_for(code)
    if not embed:
        return None
    if code[1] == "v":
        urls, headers = _resolve_vidmoly(embed), {}
    else:
        try:
            urls, headers = hosters.resolve_hoster_source(embed, referer=REFERER)
        except cancel.ChainCancelled:
            raise
        except Exception:  # noqa: BLE001
            urls, headers = [], {}
    urls = [url for url in dict.fromkeys(urls or []) if isinstance(url, str) and url.startswith("http")]
    if not urls:
        return None
    return urls[0], urls, headers if isinstance(headers, dict) else {}, embed


def _resolve(content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    if not enabled():
        return empty_result("hdfull", error="hdfull_disabled", ref_url=REFERER)
    tmdb = BaseProvider.tmdb_id(str(content_id), allow_prefix=True)
    if not tmdb:
        return empty_result("hdfull", error="hdfull_needs_tmdb", ref_url=REFERER)
    if not _resolves.acquire(blocking=False):
        return empty_result("hdfull", error="hdfull_busy", ref_url=REFERER)
    try:
        movies, series = catalog_index()
        if movies is None or series is None:
            return empty_result("hdfull", error="hdfull_unavailable", ref_url=REFERER)
        if is_tv:
            key = f"{int(season)}.{int(episode)}"
            codes_str = (series.get(tmdb) or {}).get(key, "")
        else:
            codes_str = movies.get(tmdb, "")
        if not codes_str:
            return empty_result("hdfull", error="hdfull_not_in_catalog", ref_url=REFERER)
        prefer = _preferred_letter()
        ranked = rank_codes(codes_str, prefer)
        if not ranked:
            return empty_result("hdfull", error="hdfull_no_lang", ref_url=REFERER)
        for code in ranked[:_MAX_COPIES]:
            cancel.check()
            played = _play_slot(code)
            if not played:
                continue
            url, urls, headers, embed = played
            stype = guess_stream_type(url)
            print(f"[HDFULL] ok tmdb={tmdb} tipo={stype} host={code[1]}", flush=True)
            return ok_result(
                "hdfull", url, stream_type=stype, candidates=list(dict.fromkeys(urls)),
                ref_url=embed, stream_headers=headers,
            )
        return empty_result("hdfull", error="hdfull_no_source", ref_url=REFERER)
    finally:
        _resolves.release()


class HDFullProvider(BaseProvider):
    name = "hdfull"
    langs = ("es", "es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
