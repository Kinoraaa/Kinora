"""VK Video (vkvideo.ru): películas y series subidas por usuarios (como OK.ru).

1) GET al_video.php?act=search_video&al=1&q=<título año> → por cada video:
   [owner_id, id, miniatura, título, ..., duración "H:MM:SS", ..., segundos].
2) Se acepta un video solo si:
   - su título (sin palabras de relleno como "película completa") casa con una
     variante de TMDB con el mismo filtro estricto que el resto de providers;
   - su duración coincide con la de TMDB (descarta tráilers, clips y partes);
   - el título o la colección declaran el audio pedido (latino / castellano /
     english…) y no es un doblaje de otro idioma. La descripción solo vale si
     habla del audio («audio latino»): también cuenta el argumento de la película.
3) GET al_video.php?act=show&al=1&video=<owner>_<id> → título, descripción y
   player.params[0].hls para las subidas nativas.
   Algunas subidas son de OK.ru: el reproductor es un iframe ok.ru/videoembed/<id>;
   ahí se leen hlsManifestUrl y el nombre de la colección (a veces dice
   «Castellano» o «Latino»).
4) El master HLS se parte en sus calidades (RESOLUTION). Se ofrecen como
   candidatos con `heights`, igual que los demás providers. El CDN es okcdn.ru.
5) Las subidas rusas con «дубляж» o «перевод» se descartan para otros idiomas.

Series: solo subidas que digan el episodio ("S01x20", "1x20", "T1 E20") y cuyo
nombre, hasta ese número, sea exactamente el de la serie.
"""
from __future__ import annotations

import json
import re
import threading
import time
from contextlib import closing
from html import unescape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit

from streams import cancel, quality
from streams.base import BaseProvider, empty_result, ok_result
from streams.hls_local import trust_host
from streams.title_match import score_query_against_slug, search_queries

_BASE = "https://vkvideo.ru"
_HEADERS = {
    # Sin "br": requests no siempre trae brotli y la página llegaría ilegible.
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "X-Requested-With": "XMLHttpRequest",
    "Origin": _BASE,
    "Referer": f"{_BASE}/",
}
_CDN_HEADERS = {
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}
_OK_HEADERS = {**_CDN_HEADERS, "Referer": "https://ok.ru/"}
_CDN_SUFFIXES = (".okcdn.ru", ".mycdn.me", ".vkuser.net", ".ok.ru", ".vk-cdn.net")
# Subidas públicas que el buscador de VK no devuelve (solo accesibles por enlace).
_DIRECT = {
    "20379": "https://vkvideo.ru/video422198122_456258812",  # Grand Prix (1966), Castellano
}

# Palabras de las subidas que no forman parte del título.
_NOISE = {
    "pelicula", "peliculas", "completa", "completo", "full", "movie", "film", "hd", "fullhd", "uhd",
    "1080p", "720p", "480p", "4k", "ver", "online", "gratis", "audio", "espanol", "latino", "lat",
    "castellano", "espana", "doblaje", "doblada", "doblado", "dub", "dubbed", "subtitulada",
    "subtitulado", "subtitulos", "sub", "subs", "english", "ingles", "version", "original",
    "remasterizada", "remastered", "sin", "cortes", "vose", "vos", "dvdrip", "bluray", "brrip",
    "webrip", "hdrip", "1", "parte", "german", "deutsch", "eng", "ensubbed", "subbed", "x264", "x265",
    "h264", "aac", "web", "dl", "vhs", "bdrip", "rip", "dvo", "mvo", "avo", "tr",
}
_CASTELLANO = re.compile(r"\b(castellano|castellana|espana)\b")
_LATINO = re.compile(r"\b(latino|latina|latinoamerica|latam)\b")
_SPANISH_MARK = re.compile(r"\b(castellano|castellana|espana|latino|latina|latinoamerica|latam|espanol)\b")
# «Subtítulos en español latino», «VOSE castellano»: eso no es el audio.
_SUBTITLES = re.compile(
    r"\b(?:vose?|sub\w*|legendad\w*)\b(?:[\W_]+(?:en|al|in|espanol|de|castellan[oa]|espana|latin[oa]|latam)\b)*"
)
# En la descripción, el idioma solo cuenta si lo que se nombra es el audio.
_AUDIO_NOTE = re.compile(
    r"\b(?:(?:audio|doblaje|doblad[oa]|hablad[oa]|idioma|version|en)[\W_]+(?:(?:en|al|es|de|espanol)[\W_]+)*"
    r"(?:castellano|latino|latam)|(?:audio|doblaje|espanol)[\W_]+(?:de[\W_]+)?espana|espanol[\W_]+(?:castellano|latino|latam))\b"
)
# Marcas de las copias rusas: doblaje, varias voces, una voz.
_RELEASE_DUB = re.compile(r"\b(dub|dubbed|dvo|mvo|avo|vo)\b")
# Una ficha en español y sin marca es casi siempre un doblaje.
_SPANISH_TEXT = re.compile(r"\b(reparto|sinopsis|pelicula|peliculas|protagonizada|dirigida)\b")
_ENGLISH_AUDIO = re.compile(r"\b(english|ingles|eng)\b")
_ENGLISH_SUBS = re.compile(
    r"\b(eng(lish)?[ .-]?subs?|subs?[ .-]?eng(lish)?|ensubbed|subtitl\w*|subtitulad\w*|legendad\w*|vose\w*)\b"
)
_GERMAN_AUDIO = re.compile(r"\b(german|deutsch|aleman)\b")
_OTHER_DUB = re.compile(
    r"\b(vf|vff|vfq|vostfr|french|francais|italiano|italian|german|deutsch|portugues|dublado|"
    r"legendado|turkce|polski|polaco|hindi|rus|russian|japones|japanese|coreano|korean)\b"
)
# Doblajes rusos: «перевод дубляж СССР», «озвучка», «многоголосый»…
_RUSSIAN_DUB = re.compile(r"(дубляж|дублирован|перевод|переведен|озвучк|озвучен|многоголос|одноголос|советск|русск)")
_CYRILLIC = re.compile("[\u0400-\u04FF]")
# Árabe y tailandés: copias con doblaje o subtítulos pegados de esos países.
_OTHER_SCRIPT = re.compile("[\u0600-\u06FF\u0E00-\u0E7F]")
_EPISODE = (
    re.compile(r"\b(?:s|t|temp|temporada|season)[\s._-]*0*(\d{1,2})[\s._,-]*(?:e|x|ep|c|cap|capitulo|episodio|episode)[\s._-]*0*(\d{1,3})\b"),
    re.compile(r"\b0*(\d{1,2})x0*(\d{1,3})\b"),
)
# "1x01-1x02" o "1x01-02": varios episodios en un mismo video.
_EPISODE_RANGE = re.compile(r"\s*[-&+y]\s*(?:\d{1,2}x\d|e\d|\d{1,3}\b)")
_RESOLUTION = re.compile(r"RESOLUTION=(\d+)x(\d+)", re.IGNORECASE)
_BANDWIDTH = re.compile(r"(?:AVERAGE-)?BANDWIDTH=(\d+)", re.IGNORECASE)
_LANG_QUERY = {"es-MX": "latino", "es-ES": "castellano", "en": "", "de": ""}

# Con muchas búsquedas seguidas VK puede contestar 204/429: se recuerdan los
# resultados y, si pide parar, se para un rato.
_FOUND: dict = {}
_FOUND_TTL = 1800
_REST = 120
# Fichas que se abren por película: cada una es una petición de casi un segundo.
_MAX_SHOWS = 6
_LOCK = threading.Lock()
_rest_until = 0.0


def resting() -> bool:
    return time.monotonic() < _rest_until


def _rest():
    global _rest_until
    if not resting():
        print(f"[VKVIDEO] límite de búsquedas: descansa {_REST} s", flush=True)
    _rest_until = time.monotonic() + _REST


def _fold_raw(text: str) -> str:
    import unicodedata

    norm = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _clean_title(title: str) -> str:
    """Título de la subida sin relleno, como slug para el matching estricto."""
    words = [w for w in re.findall(r"[a-z0-9]+", _fold_raw(title)) if w not in _NOISE]
    return "-".join(words)


def _spanish_audio(text: str) -> str:
    """"es-MX" o "es-ES" si solo se nombra uno; con los dos no se sabe cuál suena."""
    latino, castellano = bool(_LATINO.search(text)), bool(_CASTELLANO.search(text))
    if latino == castellano:
        return "?" if latino else ""
    return "es-MX" if latino else "es-ES"


def _without(text: str, titles) -> str:
    """El texto sin el nombre de la película: «The English Patient» no declara el audio."""
    for name in sorted({_fold_raw(title) for title in titles} - {""}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", text)
    return text


def speaks(label: str, lang: str, original_language: str = "", notes: str = "", titles=()) -> bool:
    """¿La subida declara el audio pedido? Sin marca clara se descarta.

    `label` es el título y la colección; `notes`, la descripción.
    """
    low, more = _without(_fold_raw(label), titles), _fold_raw(notes)
    if lang in ("es-MX", "es-ES"):
        if _RUSSIAN_DUB.search(low):
            return False
        declared = _spanish_audio(_SUBTITLES.sub(" ", low)) or _spanish_audio(
            " ".join(match[0] for match in _AUDIO_NOTE.finditer(_SUBTITLES.sub(" ", more))))
        return declared == lang
    text = f"{low} {more}"
    if (_RUSSIAN_DUB.search(text) or _SPANISH_MARK.search(text) or _RELEASE_DUB.search(low)
            or _SPANISH_TEXT.search(more) or _OTHER_SCRIPT.search(low)):
        return False
    mark = {"en": _ENGLISH_AUDIO, "de": _GERMAN_AUDIO}.get(lang)
    if mark is None:
        return False
    if _CYRILLIC.search(text):
        # Ficha rusa: «eng» en la descripción suele ser una pista más, no la que suena.
        return bool(mark.search(low)) and not _ENGLISH_SUBS.search(low)
    if mark.search(text) and not (lang == "en" and _ENGLISH_SUBS.search(text)):
        return True
    if _OTHER_DUB.search(text) or lang == "en" and _ENGLISH_SUBS.search(text):
        return False
    return original_language == lang


def own_names(details: Dict[str, Any], titles, lang: str) -> List[str]:
    """Nombres que valen para ese audio. «El Padrino» a secas no es la versión inglesa."""
    if lang.startswith("es"):
        return list(titles)
    own = [details.get("original_title") or details.get("original_name")] + [
        name for code, name in details.get("translations") or [] if str(code).startswith(lang + "-")]
    return list(dict.fromkeys(name for name in own if name)) or list(titles)


def foreign_name(title: str, names, titles) -> bool:
    """¿La subida lleva además el nombre de otro país? «Psicosis (Psycho)» es la española."""
    def strip(text, known):
        for slug in sorted({_clean_title(name) for name in known} - {""}, key=len, reverse=True):
            text = re.sub(rf"(?:(?<=-)|^){re.escape(slug)}(?=-|$)", "", text)
        return text

    rest = strip(_clean_title(title), names)
    return strip(rest, titles) != rest


def _duration(row: list) -> int:
    """Segundos del video: el campo numérico o «H:MM:SS»."""
    try:
        if len(row) > 19 and str(row[19]).isdigit() and int(row[19]) > 0:
            return int(row[19])
    except (TypeError, ValueError):
        pass
    text = str(row[5]) if len(row) > 5 else ""
    if re.fullmatch(r"\d+:\d+(?::\d+)?", text):
        parts = [int(part) for part in text.split(":")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return 0


def parse_results(data: Any) -> List[Tuple[str, str, int]]:
    """[(owner_id_video_id, título, duración en segundos)] del JSON de búsqueda."""
    try:
        items = data["payload"][1][2]["list"]
    except (KeyError, IndexError, TypeError):
        return []
    out, seen = [], set()
    for row in items or []:
        if not isinstance(row, list) or len(row) < 6:
            continue
        owner, vid, title = str(row[0]), str(row[1]), unescape(str(row[3] or "")).strip()
        if not re.fullmatch(r"-?\d+", owner) or not vid.isdigit() or not title:
            continue
        seconds = _duration(row)
        if seconds <= 0:
            continue
        key = f"{owner}_{vid}"
        if key in seen:
            continue
        seen.add(key)
        out.append((key, title, seconds))
    return out


def rank(results, titles, year: Optional[int], runtime: Optional[int]) -> List[Tuple[str, str, int]]:
    """Candidatos que pasan título y duración, el mejor primero."""
    ranked = []
    for key, title, seconds in results:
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
        ranked.append((score, -abs(seconds / 60 - (runtime or seconds / 60)), key, title, seconds))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [(key, title, seconds) for _score, _diff, key, title, seconds in ranked]


def pick(results, titles, year: Optional[int], runtime: Optional[int], lang: str,
         original_language: str = "", hints: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Clave del mejor video o None. Exige título, idioma y duración."""
    hints = hints or {}
    for key, title, _seconds in rank(results, titles, year, runtime):
        if speaks(f"{title} {hints.get(key, '')}", lang, original_language):
            return key
    return None


def _names_show(prefix: str, titles, year: Optional[int]) -> bool:
    """¿Lo que va antes del número de episodio es exactamente el nombre de la serie?"""
    words = [w for w in _clean_title(prefix).split("-") if w and w not in ("serie", "series", "tv")]
    undated = [w for w in words if not (year and re.fullmatch(r"(19|20)\d\d", w) and abs(int(w) - year) <= 1)]
    names = {_clean_title(title) for title in titles} - {""}
    return "-".join(words) in names or "-".join(undated) in names


def rank_episodes(results, titles, year: Optional[int], runtimes, season: int,
                  episode: int) -> List[Tuple[str, str, int]]:
    """Candidatos de ese episodio, el mejor primero."""
    found = []
    for key, title, seconds in results:
        low = _fold_raw(title)
        match = next(filter(None, (pattern.search(low) for pattern in _EPISODE)), None)
        if (not match or (int(match[1]), int(match[2])) != (season, episode)
                or _EPISODE_RANGE.match(low, match.end())
                or not _names_show(low[:match.start()], titles, year)):
            continue
        minutes = seconds / 60
        # TMDB da la duración habitual de la serie, no la de cada episodio.
        if runtimes and not min(runtimes) * 0.7 <= minutes <= max(runtimes) * 1.35 + 5:
            continue
        if not runtimes and minutes < 10:
            continue
        found.append((-minutes, key, title, seconds))
    found.sort(key=lambda item: item[0])
    return [(key, title, seconds) for _minutes, key, title, seconds in found]


def episode_ok(title: str, titles, year: Optional[int], runtimes, season: int, episode: int) -> bool:
    low = _fold_raw(title)
    match = next(filter(None, (pattern.search(low) for pattern in _EPISODE)), None)
    if not match or (int(match[1]), int(match[2])) != (season, episode) or _EPISODE_RANGE.match(low, match.end()):
        return False
    return _names_show(low[:match.start()], titles, year)


def parse_master(text: str, master_url: str) -> List[Tuple[str, int]]:
    """[(url, altura)] de las variantes del master HLS, de mejor a peor.

    La altura se lleva al escalón del reproductor (`quality.step`), igual que la
    del master que lee el validador.
    """
    variants: List[Dict[str, Any]] = []
    width = height = bandwidth = 0
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-STREAM-INF"):
            res = _RESOLUTION.search(line)
            width, height = (int(res.group(1)), int(res.group(2))) if res else (0, 0)
            bw = _BANDWIDTH.search(line)
            bandwidth = int(bw.group(1)) if bw else 0
            continue
        if line.startswith("#"):
            continue
        rung = quality.step(width, height) if width and height else 0
        variants.append({"url": urljoin(master_url, line), "height": rung, "bandwidth": bandwidth})
        width = height = bandwidth = 0
    if not variants:
        return []
    if not any(item["height"] for item in variants):
        seen, out = set(), []
        for item in sorted(variants, key=lambda row: -row["bandwidth"]):
            if item["url"] not in seen:
                seen.add(item["url"])
                out.append((item["url"], 0))
        return out
    # A igual altura se queda el que más bits trae.
    best: Dict[int, Dict[str, Any]] = {}
    for item in variants:
        current = best.get(item["height"])
        if current is None or item["bandwidth"] > current["bandwidth"]:
            best[item["height"]] = item
    ordered = sorted(best.values(), key=lambda item: (item["height"], item["bandwidth"]), reverse=True)
    return [(item["url"], item["height"]) for item in ordered if item["url"]]


def _key_from_url(url: str) -> str:
    match = re.search(r"video(-?\d+)_(\d+)", url or "")
    return f"{match.group(1)}_{match.group(2)}" if match else ""


class VkVideoProvider(BaseProvider):
    name = "vkvideo"
    langs = ("es-MX", "es-ES", "en", "de")
    request_timeout = 12.0

    def _search(self, query: str):
        with _LOCK:
            hit = _FOUND.get(query)
            if hit and hit[0] > time.monotonic():
                return hit[1]
        # VK a veces sirve la búsqueda sin resultados: se repite una vez antes
        # de darla por vacía.
        for _ in range(2):
            cancel.check()
            if resting():
                return []
            try:
                url = f"{_BASE}/al_video.php?act=search_video&al=1&q={quote(query)}"
                with closing(self.get(url, headers=_HEADERS)) as response:
                    if response.status_code in (204, 429):
                        _rest()
                        return []
                    results = parse_results(response.json()) if response.status_code == 200 else []
            except Exception:
                cancel.check()
                results = []
            if results:
                with _LOCK:
                    if len(_FOUND) >= 300:
                        _FOUND.pop(next(iter(_FOUND)))
                    _FOUND[query] = (time.monotonic() + _FOUND_TTL, results)
                return results
        return []

    def _show(self, key: str) -> Dict[str, Any]:
        """Título, descripción, duración y HLS de una subida de VK."""
        owner, vid = key.split("_", 1)
        url = f"{_BASE}/al_video.php?act=show&al=1&video={owner}_{vid}"
        try:
            with closing(self.get(url, headers=_HEADERS)) as response:
                if response.status_code != 200:
                    return {}
                body = response.content if isinstance(response.content, bytes) else str(response.text).encode()
        except Exception:
            cancel.check()
            return {}
        try:
            raw = body.decode("utf-8")
        except UnicodeDecodeError:
            raw = body.decode("cp1251", errors="replace")
        raw = re.sub(r"^\s*<!--", "", raw)
        raw = re.sub(r"-->\s*$", "", raw)
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        payload = data.get("payload") or []
        if len(payload) < 2 or not isinstance(payload[1], list):
            return {}
        arr = payload[1]
        title = str(arr[0] or "") if arr and isinstance(arr[0], str) else ""
        player_html = str(arr[1] or "") if len(arr) > 1 and isinstance(arr[1], str) else ""
        info = arr[4] if len(arr) > 4 and isinstance(arr[4], dict) else {}
        movie = info.get("mvData") if isinstance(info.get("mvData"), dict) else {}
        if movie.get("title"):
            title = str(movie["title"])
        desc = str(movie.get("desc") or "")
        duration = 0
        try:
            duration = int(movie.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        ok_id = ""
        match = re.search(r"ok\.ru/videoembed/(\d+)", player_html or raw)
        if match:
            ok_id = match.group(1)
        hls = ""
        if not ok_id:
            player = info.get("player") if isinstance(info.get("player"), dict) else {}
            params = player.get("params") if isinstance(player.get("params"), list) else []
            first = params[0] if params and isinstance(params[0], dict) else {}
            hls = str(first.get("hls") or first.get("hls_fmp4") or "")
            if not desc:
                desc = str(first.get("description") or "")
            if not duration:
                try:
                    duration = int(first.get("duration") or 0)
                except (TypeError, ValueError):
                    duration = 0
        return {"title": unescape(title), "desc": re.sub(r"<[^>]+>", " ", unescape(desc)), "duration": duration, "ok_id": ok_id, "hls": hls}

    def _ok_embed(self, ok_id: str) -> Dict[str, str]:
        """HLS y nombre de la colección de un video incrustado de OK.ru."""
        url = f"https://ok.ru/videoembed/{ok_id}"
        try:
            with closing(self.get(url, headers=_OK_HEADERS)) as response:
                if response.status_code != 200:
                    return {}
                plain = unescape(response.text or "")
        except Exception:
            cancel.check()
            return {}

        def field(name: str) -> str:
            found = re.search(rf'"{name}":"((?:[^"\\]|\\.)*)"', plain)
            if not found:
                return ""
            try:
                return json.loads(f'"{found.group(1)}"')
            except ValueError:
                return found.group(1)

        return {
            "hls": field("hlsManifestUrl") or field("ondemandHls"),
            "compilation": field("compilationTitle"),
            "title": field("title"),
        }

    def _variants(self, hls_url: str) -> List[Tuple[str, int]]:
        try:
            with closing(self.get(hls_url, headers=_CDN_HEADERS)) as response:
                if response.status_code != 200:
                    return []
                text = response.text or ""
        except Exception:
            cancel.check()
            return []
        return parse_master(text, hls_url)

    def _deliver(self, key: str, info: Dict[str, Any], ok_info: Dict[str, str], lang: str):
        page = f"{_BASE}/video{key}"
        hls_url = str((ok_info or {}).get("hls") or info.get("hls") or "")
        host = (urlsplit(hls_url).hostname or "").lower() if hls_url else ""
        if not hls_url.startswith("https://") or not host.endswith(_CDN_SUFFIXES):
            return empty_result(self.name, error="vkvideo_no_stream", ref_url=page)
        variants = self._variants(hls_url)
        if len(variants) > 1:
            candidates = [url for url, _height in variants]
            heights = {url: f"{height}p" for url, height in variants if height}
            top_height = variants[0][1] or 0
            best = candidates[0]
        else:
            candidates = [hls_url]
            heights = {}
            top_height = 0
            best = hls_url
        for url in dict.fromkeys([hls_url, *candidates]):
            host = (urlsplit(url).hostname or "").lower()
            if host.endswith(_CDN_SUFFIXES):
                trust_host(host)
        print(
            f"[VKVIDEO] OK lang={lang} video={key} hls={len(candidates)} "
            f"q={[height for _url, height in variants] or '-'}",
            flush=True,
        )
        extra: Dict[str, Any] = {
            "audio": lang,
            "audio_by_url": dict.fromkeys(candidates, lang),
            "heights": heights,
        }
        if top_height:
            extra["quality"] = f"{top_height}p"
        return ok_result(
            self.name, best, stream_type="hls", candidates=candidates, ref_url=page, **extra
        )

    @staticmethod
    def _movie_ok(title: str, seconds: int, titles, year: Optional[int], runtime: Optional[int]) -> bool:
        if not title:
            return False
        if runtime:
            if not seconds or abs(seconds / 60 - runtime) > max(8, runtime * 0.12):
                return False
        elif seconds and seconds < 60 * 60:
            return False
        slug = _clean_title(title)
        return max((score_query_against_slug(t, slug, year=year) for t in titles), default=0) > 0

    def _attempt(self, key: str, lang: str, original_language: str, accept, titles=()) -> Optional[Dict[str, Any]]:
        info = self._show(key)
        if not info:
            return None
        ok_info: Dict[str, str] = {}
        if info.get("ok_id"):
            ok_info = self._ok_embed(str(info["ok_id"]))
            if not ok_info.get("hls") and not info.get("hls"):
                return None
        title = str(info.get("title") or "")
        if not accept(info, title):
            return None
        label = " ".join(part for part in (title, ok_info.get("compilation")) if part)
        if not speaks(label, lang, original_language, str(info.get("desc") or ""), titles):
            return None
        return self._deliver(key, info, ok_info, lang)

    def _not_found(self):
        return empty_result(self.name, error="vkvideo_rate_limited" if resting() else "not_in_catalog")

    def resolve_movie(self, content_id):
        lang = cancel.audio_language.get()
        if lang not in _LANG_QUERY:
            return empty_result(self.name, error="vkvideo_lang_unsupported")
        cid = self.tmdb_id(content_id)
        titles = self.titles(content_id, is_tv=False) if cid else []
        if not titles:
            return empty_result(self.name, error="vkvideo_needs_title")
        from streams import tmdb_metadata

        details = tmdb_metadata.details(cid, "movie") or {}
        runtime = details.get("runtime") or None
        original_language = str(details.get("original_language") or "")
        year = getattr(titles, "year", None)

        direct = _DIRECT.get(cid) if cid else None
        if direct:
            key = _key_from_url(direct)
            if key:
                result = self._attempt(
                    key, lang, original_language,
                    lambda info, title: self._movie_ok(
                        title, int(info.get("duration") or 0), titles, year, runtime
                    ),
                    titles,
                )
                if result and result.get("stream_url"):
                    return result

        names = own_names(details, titles, lang)
        queries = dict.fromkeys(map(_fold_raw, search_queries(names, limit=3)))
        suffix = _LANG_QUERY[lang]
        tried: set = set()
        for query in queries:
            cancel.check()
            candidates: list = []
            # Con «latino» o «castellano» el buscador enseña primero las que lo declaran.
            texts = (f"{query} {suffix}", f"{query} {year or ''}") if suffix else (f"{query} {year or ''}", query)
            for text in dict.fromkeys(text.strip() for text in texts):
                found = [row for row in rank(self._search(text), names, year, runtime)
                         if row not in candidates and not (
                             _CYRILLIC.search(row[1]) if suffix else foreign_name(row[1], names, titles))]
                candidates += found
                if found and not suffix:
                    break
            # Primero las que ya lo dicen en el título: cada una cuesta una petición.
            candidates.sort(key=lambda row: not speaks(row[1], lang, original_language, titles=titles))
            for key, row_title, row_seconds in candidates:
                if key in tried or len(tried) >= _MAX_SHOWS:
                    continue
                tried.add(key)
                cancel.check()

                def accept(info, title, row_title=row_title, row_seconds=row_seconds):
                    return self._movie_ok(
                        title or row_title,
                        int(info.get("duration") or row_seconds or 0),
                        names, year, runtime,
                    )

                result = self._attempt(key, lang, original_language, accept, titles)
                if result and result.get("stream_url"):
                    return result
        return self._not_found()

    def resolve_tv(self, content_id, season=1, episode=1):
        lang = cancel.audio_language.get()
        if lang not in _LANG_QUERY:
            return empty_result(self.name, error="vkvideo_lang_unsupported")
        cid, season, episode = self.tmdb_id(content_id), int(season or 1), int(episode or 1)
        titles = self.titles(content_id, is_tv=True) if cid else []
        if not titles:
            return empty_result(self.name, error="vkvideo_needs_title")
        from streams import tmdb_metadata

        details = tmdb_metadata.details(cid, "tv") or {}
        original_language = str(details.get("original_language") or "")
        # "Misión del deber 3x13" sin más señas puede ser un doblaje: para el audio
        # original solo vale el nombre original o el de ese idioma.
        names = own_names(details, titles, lang)
        runtimes = [int(value) for value in details.get("episode_run_time") or [] if value]
        year = getattr(titles, "year", None)
        numbers = [f"s{season:02d}x{episode:02d}", f"{season}x{episode:02d}", f"s{season:02d}e{episode:02d}"]
        if not lang.startswith("es"):
            numbers.reverse()
        queries = [f"{_fold_raw(names[0])} {number}" for number in numbers]
        queries += [f"{_fold_raw(name)} {numbers[0]}" for name in names[1:2]]
        failed = None
        tried: set = set()
        for query in dict.fromkeys(q.strip() for q in queries):
            cancel.check()
            for key, row_title, row_seconds in rank_episodes(
                    self._search(query), names, year, runtimes, season, episode)[:4]:
                if key in tried:
                    continue
                tried.add(key)
                cancel.check()

                def accept(info, title, row_title=row_title, row_seconds=row_seconds):
                    name = title or row_title
                    if not episode_ok(name, names, year, runtimes, season, episode):
                        return False
                    seconds = int(info.get("duration") or row_seconds or 0)
                    minutes = seconds / 60 if seconds else 0
                    if runtimes:
                        return min(runtimes) * 0.7 <= minutes <= max(runtimes) * 1.35 + 5
                    return minutes >= 10

                result = self._attempt(key, lang, original_language, accept, titles)
                if result and result.get("stream_url"):
                    return result
                failed = result or failed
        return failed or self._not_found()
