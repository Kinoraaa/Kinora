"""OK.ru: películas subidas por usuarios (sobre todo cine clásico y difícil de encontrar).

1) GET ok.ru/video/search/<título + idioma> → el HTML trae, por cada video, un
   bloque JSON "movie" con id, título y duración (ms).
2) Se acepta un video solo si:
   - su título (sin palabras de relleno como "película completa") casa con una
     variante de TMDB con el mismo filtro estricto que el resto de providers;
   - su duración coincide con la de TMDB (descarta tráilers, clips y partes);
   - el título declara el audio pedido (latino / castellano) o, en inglés, no
     declara un doblaje.
3) POST ok.ru/dk?cmd=videoPlayerMetadata&mid=<id> → hlsManifestUrl.

Los enlaces del CDN van ligados a la IP que pidió los metadatos, por eso se
sirven siempre por el proxy HLS del servidor.
Solo películas: las series en OK.ru no tienen una numeración fiable.
"""
from __future__ import annotations

import json
import re
from contextlib import closing
from html import unescape
from typing import List, Optional, Tuple
from urllib.parse import quote, urlsplit

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.hls_local import trust_host
from streams.title_match import score_query_against_slug, search_queries

_BASE = "https://ok.ru"
_HEADERS = {
    # Sin "br": requests no siempre trae brotli y la página llegaría ilegible.
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}
_MOVIE = re.compile(
    r'"movie":\{"href":"/video/(\d+)","id":"\1","provider":"[^"]*","title":"((?:[^"\\]|\\.)*)".*?"duration":(\d+)',
    re.S,
)
_CDN_SUFFIXES = (".okcdn.ru", ".mycdn.me", ".vkuser.net", ".ok.ru")

# Palabras de las subidas que no forman parte del título.
_NOISE = {
    "pelicula", "peliculas", "completa", "completo", "full", "movie", "film", "hd", "fullhd", "uhd",
    "1080p", "720p", "480p", "4k", "ver", "online", "gratis", "audio", "espanol", "latino", "lat",
    "castellano", "espana", "doblaje", "doblada", "doblado", "dub", "dubbed", "subtitulada",
    "subtitulado", "subtitulos", "sub", "subs", "english", "ingles", "version", "original",
    "remasterizada", "remastered", "sin", "cortes", "vose", "vos", "dvdrip", "bluray", "brrip",
    "webrip", "hdrip", "1", "parte", "german", "deutsch", "eng", "ensubbed", "subbed", "x264", "x265",
    "h264", "aac", "web", "dl",
}
# Doblajes: si la subida los declara, el audio ya no es el original.
_DUB_MARKS = re.compile(r"\b(latino|lat|castellano|espanol|espana|doblaje|doblad[oa]|dublado|dubbed|dub|vf)\b")
_ENGLISH_AUDIO = re.compile(r"\b(english|ingles|eng)\b")
_ENGLISH_SUBS = re.compile(r"\b(eng(lish)?[ .-]?subs?|subs?[ .-]?eng(lish)?|ensubbed|subtitulad\w*|legendad\w*|vose\w*)\b")
_OTHER_SCRIPT = re.compile("[Ѐ-ӿ฀-๿]")  # cirílico y tailandés: doblajes locales
_LANG_QUERY = {"es-MX": "latino", "es-ES": "castellano", "en": "", "de": ""}


def _clean_title(title: str) -> str:
    """Título de la subida sin relleno, como slug para el matching estricto."""
    words = [w for w in re.findall(r"[a-z0-9]+", _fold_raw(title)) if w not in _NOISE]
    return "-".join(words)


def _fold_raw(text: str) -> str:
    import unicodedata

    norm = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _speaks(title: str, lang: str, original_language: str = "") -> bool:
    """¿La subida declara el audio pedido? Sin marca clara se descarta."""
    if _OTHER_SCRIPT.search(title or ""):
        return False
    low = _fold_raw(title)
    if lang == "es-MX":
        return bool(re.search(r"\blat(ino)?\b", low))
    if lang == "es-ES":
        return bool(re.search(r"\b(castellano|espana)\b", low))
    if lang == "en" and _ENGLISH_AUDIO.search(low) and not _ENGLISH_SUBS.search(low):
        return True
    # En el idioma original de la película vale la subida sin doblaje declarado,
    # aunque traiga subtítulos (p. ej. alemán con subtítulos en inglés).
    return original_language == lang and not _DUB_MARKS.search(low)


def parse_results(page: str) -> List[Tuple[str, str, int]]:
    """[(id, título, duración en segundos)] del HTML de búsqueda."""
    text = unescape(page or "")
    out, seen = [], set()
    for match in _MOVIE.finditer(text):
        vid = match.group(1)
        if vid in seen:
            continue
        seen.add(vid)
        try:
            title = json.loads(f'"{match.group(2)}"')
        except ValueError:
            title = match.group(2)
        out.append((vid, title, int(match.group(3)) // 1000))
    return out


def pick(results, titles, year: Optional[int], runtime: Optional[int], lang: str,
         original_language: str = "") -> Optional[str]:
    """Id del mejor video o None. Exige título, idioma y duración."""
    best, best_key = None, None
    for vid, title, seconds in results:
        if not _speaks(title, lang, original_language):
            continue
        if runtime:
            minutes = seconds / 60
            if abs(minutes - runtime) > max(8, runtime * 0.12):
                continue
        elif seconds < 60 * 60:
            continue
        slug = _clean_title(title)
        score = max((score_query_against_slug(t, slug, year=year) for t in titles), default=0)
        if score <= 0:
            continue
        key = (score, -abs(seconds / 60 - (runtime or seconds / 60)))
        if best_key is None or key > best_key:
            best, best_key = vid, key
    return best


class OkRuProvider(BaseProvider):
    name = "okru"
    langs = ("es-MX", "es-ES", "en", "de")
    request_timeout = 10.0

    def _search(self, query: str):
        # OK.ru a veces sirve la página de búsqueda sin el bloque de resultados:
        # se repite una vez antes de darla por vacía.
        for _ in range(2):
            cancel.check()
            try:
                with closing(self.get(f"{_BASE}/video/search/{quote(query)}", headers=_HEADERS)) as response:
                    results = parse_results(response.text) if response.status_code == 200 else []
            except Exception:
                results = []
            if results:
                return results
        return []

    def _metadata(self, vid: str) -> dict:
        from streams.http_client import post

        headers = dict(_HEADERS, **{
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": _BASE,
            "Referer": f"{_BASE}/video/{vid}",
        })
        try:
            with closing(post(f"{_BASE}/dk?cmd=videoPlayerMetadata&mid={vid}", headers=headers,
                              data="", timeout=self.request_timeout)) as response:
                return response.json() if response.status_code == 200 else {}
        except Exception:
            cancel.check()
            return {}

    def resolve_movie(self, content_id):
        lang = cancel.audio_language.get()
        if lang not in _LANG_QUERY:
            return empty_result(self.name, error="okru_lang_unsupported")
        cid = self.tmdb_id(content_id)
        titles = self.titles(content_id, is_tv=False) if cid else []
        if not titles:
            return empty_result(self.name, error="okru_needs_title")
        from streams import tmdb_metadata

        details = tmdb_metadata.details(cid, "movie") or {}
        runtime = details.get("runtime") or None
        original_language = str(details.get("original_language") or "")
        year = getattr(titles, "year", None)
        suffix = _LANG_QUERY[lang]

        vid = None
        for query in search_queries(titles, limit=3):
            cancel.check()
            text = f"{query} {year or ''} {suffix}".split()
            vid = pick(self._search(" ".join(text)), titles, year, runtime, lang, original_language)
            if vid:
                break
        if not vid:
            return empty_result(self.name, error="not_in_catalog")

        meta = self._metadata(vid)
        movie = meta.get("movie") or {}
        page = f"{_BASE}/video/{vid}"
        if movie.get("status") not in (None, "OK") or movie.get("isLive"):
            return empty_result(self.name, error="okru_unavailable", ref_url=page)
        # Las subidas antiguas no traen hlsManifestUrl, solo ondemandHls.
        url = str(meta.get("hlsManifestUrl") or meta.get("ondemandHls") or "")
        host = (urlsplit(url).hostname or "").lower()
        if not url.startswith("https://") or not host.endswith(_CDN_SUFFIXES):
            return empty_result(self.name, error="okru_no_stream", ref_url=page)
        trust_host(host)
        print(f"[OKRU] OK lang={lang} video={vid}", flush=True)
        return ok_result(self.name, url, stream_type="hls", ref_url=page)

    def resolve_tv(self, content_id, season=1, episode=1):
        return empty_result(self.name, error="okru_tv_unsupported")
