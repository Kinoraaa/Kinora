"""OK.ru: películas y series subidas por usuarios (sobre todo clásicos difíciles de encontrar).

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
Series: solo subidas que digan el episodio ("S01x20", "1x20", "T1 E20") y cuyo nombre,
hasta ese número, sea exactamente el de la serie.
"""
from __future__ import annotations

import json
import re
import threading
import time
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
# Cada resultado es un bloque `"movie":{…}`; sus campos se leen por separado para
# que un cambio de orden en la página no deje la búsqueda vacía.
_MOVIE = '"movie":{'
_MOVIE_ID = re.compile(r'"href":"/video/(\d+)"')
_MOVIE_TITLE = re.compile(r'"title":"((?:[^"\\]|\\.)*)"')
_MOVIE_DURATION = re.compile(r'"duration":(\d+)')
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
# Audios de otros idiomas que las subidas de series suelen declarar.
_FOREIGN_AUDIO = re.compile(r"\b(fr|french|vf|vostfr|ita|italiano|german|deutsch|ger|rus|russian|turkce|pl|polski|hindi)\b")
_SUBTITLED = re.compile(r"\b(legendad\w*|sub\w*|vose?)\b")
_EPISODE = (
    re.compile(r"\b(?:s|t|temp|temporada|season)[\s._-]*0*(\d{1,2})[\s._,-]*(?:e|x|ep|c|cap|capitulo|episodio|episode)[\s._-]*0*(\d{1,3})\b"),
    re.compile(r"\b0*(\d{1,2})x0*(\d{1,3})\b"),
)
# "1x01-1x02" o "1x01-02": varios episodios en un mismo video.
_EPISODE_RANGE = re.compile(r"\s*[-&+y]\s*(?:\d{1,2}x\d|e\d|\d{1,3}\b)")
_LANG_QUERY = {"es-MX": "latino", "es-ES": "castellano", "en": "", "de": ""}


# Con muchas búsquedas seguidas OK.ru contesta 204 vacío a esa IP durante un rato: se
# recuerdan los resultados (una búsqueda trae casi toda la temporada) y, si pide parar, se para.
_FOUND: dict = {}
_FOUND_TTL = 1800
_REST = 120
_LOCK = threading.Lock()
_rest_until = 0.0


def resting() -> bool:
    return time.monotonic() < _rest_until


def _rest():
    global _rest_until
    if not resting():
        print(f"[OKRU] límite de búsquedas: descansa {_REST} s", flush=True)
    _rest_until = time.monotonic() + _REST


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
    blocks = unescape(page or "").split(_MOVIE)[1:]
    out, seen = [], set()
    for block in blocks:
        found = [pattern.search(block) for pattern in (_MOVIE_ID, _MOVIE_TITLE, _MOVIE_DURATION)]
        if not all(found):
            continue
        vid, raw_title, duration = (match.group(1) for match in found)
        if vid in seen:
            continue
        seen.add(vid)
        try:
            title = json.loads(f'"{raw_title}"')
        except ValueError:
            title = raw_title
        out.append((vid, title, int(duration) // 1000))
    if blocks and not out:
        print(f"[OKRU] {len(blocks)} resultados ilegibles: cambió la página de búsqueda", flush=True)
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


def _names_show(prefix: str, titles, year: Optional[int]) -> bool:
    """¿Lo que va antes del número de episodio es exactamente el nombre de la serie?"""
    words = [w for w in _clean_title(prefix).split("-") if w and w not in ("serie", "series", "tv")]
    undated = [w for w in words if not (year and re.fullmatch(r"(19|20)\d\d", w) and abs(int(w) - year) <= 1)]
    names = {_clean_title(title) for title in titles} - {""}
    return "-".join(words) in names or "-".join(undated) in names


def pick_episodes(results, titles, year: Optional[int], runtimes, season: int, episode: int, lang: str,
                  original_language: str = "") -> List[str]:
    """Ids de las subidas de ese episodio, la mejor primero."""
    found = []
    for vid, title, seconds in results:
        low = _fold_raw(title)
        match = next(filter(None, (pattern.search(low) for pattern in _EPISODE)), None)
        if (not match or (int(match[1]), int(match[2])) != (season, episode)
                or _EPISODE_RANGE.match(low, match.end())
                or not _speaks(title, lang, original_language)
                or lang == "en" and _FOREIGN_AUDIO.search(low)
                or not _names_show(low[:match.start()], titles, year)):
            continue
        minutes = seconds / 60
        # TMDB da la duración habitual de la serie, no la de cada episodio.
        if runtimes and not min(runtimes) * 0.7 <= minutes <= max(runtimes) * 1.35 + 5:
            continue
        if not runtimes and minutes < 10:
            continue
        found.append((bool(_SUBTITLED.search(low)), -minutes, vid))
    return list(dict.fromkeys(vid for _subs, _minutes, vid in sorted(found)))


class OkRuProvider(BaseProvider):
    name = "okru"
    langs = ("es-MX", "es-ES", "en", "de")
    request_timeout = 10.0

    def _search(self, query: str):
        with _LOCK:
            hit = _FOUND.get(query)
            if hit and hit[0] > time.monotonic():
                return hit[1]
        # OK.ru a veces sirve la página de búsqueda sin el bloque de resultados:
        # se repite una vez antes de darla por vacía.
        for _ in range(2):
            cancel.check()
            if resting():
                return []
            try:
                with closing(self.get(f"{_BASE}/video/search/{quote(query)}", headers=_HEADERS)) as response:
                    if response.status_code in (204, 429):
                        _rest()
                        return []
                    results = parse_results(response.text) if response.status_code == 200 else []
            except Exception:
                results = []
            if results:
                with _LOCK:
                    if len(_FOUND) >= 300:
                        _FOUND.pop(next(iter(_FOUND)))
                    _FOUND[query] = (time.monotonic() + _FOUND_TTL, results)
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
        # Su buscador distingue tildes y casi todas las subidas van sin ellas.
        queries = dict.fromkeys(map(_fold_raw, search_queries(titles, limit=3)))
        queries.setdefault(titles[0].lower())
        for query in queries:
            cancel.check()
            text = f"{query} {year or ''} {suffix}".split()
            vid = pick(self._search(" ".join(text)), titles, year, runtime, lang, original_language)
            if vid:
                break
        if not vid:
            return self._not_found()
        return self._deliver(vid, lang)

    def _not_found(self):
        return empty_result(self.name, error="okru_rate_limited" if resting() else "not_in_catalog")

    def _deliver(self, vid: str, lang: str):
        meta = self._metadata(vid)
        movie = meta.get("movie") or {}
        page = f"{_BASE}/video/{vid}"
        if movie.get("status") not in (None, "OK") or movie.get("isLive"):
            return empty_result(self.name, error="okru_video_gone", ref_url=page)
        # Las subidas antiguas no traen hlsManifestUrl, solo ondemandHls.
        url = str(meta.get("hlsManifestUrl") or meta.get("ondemandHls") or "")
        host = (urlsplit(url).hostname or "").lower()
        if not url.startswith("https://") or not host.endswith(_CDN_SUFFIXES):
            return empty_result(self.name, error="okru_no_stream", ref_url=page)
        trust_host(host)
        print(f"[OKRU] OK lang={lang} video={vid}", flush=True)
        return ok_result(self.name, url, stream_type="hls", ref_url=page)

    def resolve_tv(self, content_id, season=1, episode=1):
        lang = cancel.audio_language.get()
        if lang not in _LANG_QUERY:
            return empty_result(self.name, error="okru_lang_unsupported")
        cid, season, episode = self.tmdb_id(content_id), int(season or 1), int(episode or 1)
        titles = self.titles(content_id, is_tv=True) if cid else []
        if not titles:
            return empty_result(self.name, error="okru_needs_title")
        from streams import tmdb_metadata

        details = tmdb_metadata.details(cid, "tv") or {}
        original_language = str(details.get("original_language") or "")
        names = list(titles)
        if not lang.startswith("es"):
            # "Misión del deber 3x13" sin más señas puede ser un doblaje: para el audio
            # original solo vale el nombre original o el de ese idioma.
            own = [details.get("original_name")] + [
                name for code, name in details.get("translations") or [] if str(code).startswith(lang + "-")]
            names = list(dict.fromkeys(name for name in own if name)) or names
        runtimes = [int(value) for value in details.get("episode_run_time") or [] if value]
        suffix = _LANG_QUERY[lang]
        numbers = [f"s{season:02d}x{episode:02d}", f"{season}x{episode:02d}", f"s{season:02d}e{episode:02d}"]
        if not suffix:
            numbers.reverse()
        queries = [f"{_fold_raw(names[0])} {number} {suffix}" for number in numbers]
        queries += [f"{_fold_raw(name)} {numbers[0]} {suffix}" for name in names[1:2]]
        failed = None
        tried = set()
        for query in dict.fromkeys(q.strip() for q in queries):
            for vid in pick_episodes(self._search(query), names, getattr(titles, "year", None), runtimes,
                                     season, episode, lang, original_language):
                if vid in tried or len(tried) >= 3:
                    continue
                tried.add(vid)
                failed = self._deliver(vid, lang)
                if failed.get("stream_url"):
                    return failed
        return failed or self._not_found()
