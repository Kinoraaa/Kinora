"""fastream.to (script xupload): series y películas dobladas al latino/castellano.

1) `/?op=search&k=<título>` lista los archivos subidos (una sola página, hasta
   ~600), con nombres como "Hora de Aventura S07E38 720p Lat", "Malcolm el de
   Enmedio Temporada 1 Cápitulo 5 lat" (hay erratas como "temptada") o
   "Shrek Latino 1080p". El buscador mezcla contenido para adultos: se filtra.
2) Cada archivo tiene una página `/embed-<code>.html` con el reproductor
   jwplayer empaquetado (Dean Edwards) y dentro el master.m3u8.
3) El token del CDN (`sNN.fastream.to`) va firmado con el **User-Agent y el
   Accept-Language** de quien pidió la página. Validador, proxy (`hls_local`) y
   nginx mandan los de `http_client.DEFAULT_HEADERS`, así que la página se pide
   con esos mismos; cambiar el idioma aquí devuelve 403 en el manifiesto.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import get
from streams.providers.hosters import unpack_packer
from streams.title_match import search_queries

_BASE = "https://fastream.to"
_TIMEOUT = 8
# Sin Accept-Language propio: ver el punto 3 del docstring.
_HEADERS = {"Referer": _BASE + "/"}

# Un mismo archivo suele estar subido 2–3 veces (calidades distintas).
_MAX_CODES = 4
_MAX_STREAMS = 2
# Palabras que acompañan al título de una película y no lo cambian.
_MOVIE_WORDS = {
    "pelicula", "pelcula", "pelic", "movie", "film", "completa", "extendida",
    "version", "remasterizada", "dual", "audio", "full", "uhd", "4k", "2160p",
}
_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")

# <a class="link-body-emphasis" href="https://fastream.to/CODE">\n  Título
_ITEM = re.compile(
    r'href="https://fastream\.to/([a-z0-9]{12})"[^>]*>\s*([^<\n]{2,200}?)\s*<', re.I
)
_SXXEXX = re.compile(r"\bs\s*0*(\d{1,2})\s*[ex]\s*0*(\d{1,3})\b", re.I)
_NXNN = re.compile(r"\b0*(\d{1,2})\s*x\s*0*(\d{1,3})\b", re.I)
# "Temporada 1 Cápitulo 5", con erratas del sitio ("temptada", "Cápitulo").
_TEMP_CAP = re.compile(
    r"t[a-z]{3,12}\s*0*(\d{1,2})[^0-9]{0,30}?c[aá]p[a-z]*\s*0*(\d{1,3})", re.I
)
_LANG = re.compile(r"\b(multilat|latino|lat|espa[nñ]ol|esp|castellano|cast|sub)", re.I)
_NOISE = re.compile(
    r"\b(?:1080p|720p|480p|360p|240p|fhd|hd|sd|latino|lat|multilat|espa[nñ]ol|esp|"
    r"castellano|cast|subtitulad[oa]|sub|temporada|temp[oa]rada|temptada|"
    r"cap[ií]tulo|cap[ií]t|cap)\b",
    re.I,
)
_STOP = {
    "the", "and", "of", "in", "el", "la", "los", "las", "de", "del", "y", "en",
    "un", "una", "al", "a", "que", "por", "con", "para", "su", "sus",
}
# El buscador del sitio devuelve sus resultados de adultos mezclados.
_ADULT = (
    "xxx", "porno", "penetr", "desvirgad", "follar", "sexo", "coño", "leche",
    "verga", "culiad", "mamad", "orgia", "orgía", "tetas",
)


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in plain if not unicodedata.combining(ch))


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", _fold(text))


def _strip_noise(name: str) -> str:
    clean = _NOISE.sub(" ", _SXXEXX.sub(" ", _NXNN.sub(" ", name or "")))
    clean = _TEMP_CAP.sub(" ", clean)
    return re.sub(r"\s+", " ", clean).strip(" -–|")


def parse_episode(name: str) -> Optional[Tuple[int, int]]:
    """(temporada, episodio) del nombre del archivo, o None si no lo dice."""
    for pattern in (_SXXEXX, _NXNN, _TEMP_CAP):
        match = pattern.search(name or "")
        if match:
            return int(match.group(1)), int(match.group(2))
    return None


def parse_lang(name: str) -> str:
    """`lat` | `esp` | `sub` (o "" si el nombre no lo dice)."""
    found = _LANG.findall(name or "")
    if not found:
        return ""
    word = found[-1].lower()
    if word.startswith("sub"):
        return "sub"
    if word in ("esp", "espanol", "español", "cast", "castellano"):
        return "esp"
    return "lat"


def _significant(text: str) -> List[str]:
    return [tok for tok in _fold(text).split() if tok.isalnum() and tok not in _STOP]


def name_matches(titles, name: str) -> bool:
    """¿El nombre del archivo es de esta serie? (estricto, sin spin-offs)."""
    compact = _compact(_strip_noise(name))
    if len(compact) < 3:
        return False
    words = re.findall(r"[a-z0-9]+", _fold(_strip_noise(name)))
    for title in titles or ():
        query = _strip_noise(title)
        query_compact = _compact(query)
        if len(query_compact) < 3:
            continue
        tokens = _significant(query)
        if not tokens:
            continue
        # La serie va al principio del nombre ("Will Trent … Malcolm" no cuenta).
        start = compact.find(query_compact)
        if not compact.startswith(tokens[0]) and not 0 <= start <= 3:
            continue
        # …y empieza una palabra: "ReLIFE" contiene "elif" pero no es Elif.
        head = tokens[0][: max(2, len(tokens[0]) - 1)]
        if not any(word.startswith(head) for word in words[:3]):
            continue
        if not all(tok[: max(2, len(tok) - 1)] in compact for tok in tokens):
            continue
        # Palabras sobrantes: "Misiones Secundarias" es otra serie.
        extra = [
            word
            for word in _significant(_strip_noise(name))
            if len(word) >= 3 and not any(word in tok or tok in word for tok in tokens)
        ]
        if len(extra) > 1:
            continue
        return True
    return False


def _movie_words(text: str) -> List[str]:
    """Palabras del título sin calidad, idioma, año ni "película"."""
    clean = _YEAR.sub(" ", _strip_noise(text))
    return [
        word for word in re.findall(r"[a-z0-9]+", _fold(clean))
        if word not in _STOP and word not in _MOVIE_WORDS
    ]


def movie_matches(titles, name: str, year: Optional[int] = None) -> bool:
    """¿El archivo es esta película? Título exacto (sin palabras de más) y año ±1.

    "Shrek Tercero" no es "Shrek": a diferencia de las series no se tolera
    ninguna palabra extra, porque en películas suele ser otra entrega.
    """
    if parse_episode(name):
        return False
    found = _YEAR.search(name or "")
    if found and year and abs(int(found.group(1)) - int(year)) > 1:
        return False
    words = _movie_words(name)
    if not words or len("".join(words)) < 3:
        return False
    return any(words == _movie_words(title) for title in titles or ())


def parse_items(page: str) -> List[Tuple[str, str]]:
    """[(código, título)] del listado/buscador, sin duplicados."""
    seen: Dict[str, str] = {}
    for code, title in _ITEM.findall(page or ""):
        title = re.sub(r"&#?\w+;", " ", title).strip()
        if len(title) < 2 or any(bad in _fold(title) for bad in _ADULT):
            continue
        seen.setdefault(code, title)
    return list(seen.items())


def _get(url: str) -> str:
    cancel.check()
    try:
        response = get(url, headers=_HEADERS, timeout=_TIMEOUT)
    except Exception:  # noqa: BLE001 - red caída o URL rota: sin resultado
        cancel.check()
        return ""
    if response.status_code != 200:
        return ""
    return response.text or ""


def search_codes(query: str) -> List[Tuple[str, str]]:
    return parse_items(_get(f"{_BASE}/?op=search&k={quote(query)}"))


def embed_stream(code: str) -> str:
    """master.m3u8 del archivo, o "" si está borrado."""
    page = f"{_BASE}/embed-{code}.html"
    html = _get(page)
    if not html or "File Not Found" in html:
        return ""
    blob = unpack_packer(html) or html
    for match in re.finditer(r"""https?://[^"'\s<>\\]+?\.m3u8[^"'\s<>\\]*""", blob):
        url = match.group(0).replace("\\/", "/")
        host = re.sub(r"^https?://([^/]+).*$", r"\1", url).lower()
        if host == "fastream.to" or host.endswith(".fastream.to"):
            return url
    return ""


class FastreamProvider(BaseProvider):
    name = "fastream"
    langs = ("es", "es-MX", "es-ES")

    def resolve_movie(self, content_id: str):
        titles = self.titles(content_id, is_tv=False)
        if not titles:
            return empty_result(self.name, error="fastream_needs_title")
        year = getattr(titles, "year", None)
        return self._resolve(titles, lambda name: movie_matches(titles, name, year), "movie")

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1):
        season = int(season or 1)
        episode = int(episode or 1)
        titles = self.titles(content_id, is_tv=True)
        if not titles:
            return empty_result(self.name, error="fastream_needs_title")
        return self._resolve(
            titles,
            lambda name: parse_episode(name) == (season, episode) and name_matches(titles, name),
            f"s{season:02d}e{episode:02d}",
        )

    def _resolve(self, titles, wanted, label: str):
        want = "esp" if str(cancel.audio_language.get() or "").startswith("es-ES") else "lat"
        # Sin fallback entre idiomas de audio: castellano solo si el nombre lo
        # dice; latino también acepta nombres sin etiqueta (el sitio es casi
        # todo latino). Subtitulado no es audio en español: nunca.
        accepted = ("esp",) if want == "esp" else ("lat", "")
        found: List[Tuple[str, str]] = []
        seen = set()
        for query in search_queries(titles, limit=3):
            for code, title in search_codes(query):
                if code not in seen:
                    seen.add(code)
                    if parse_lang(title) in accepted and wanted(title):
                        found.append((code, title))
            if found:
                break
        if not found:
            return empty_result(self.name, error="fastream_not_in_catalog")

        # Primero los que dicen el idioma explícitamente.
        ranked = sorted(found, key=lambda item: parse_lang(item[1]) != want)
        urls: List[str] = []
        ref = ""
        for code, _title in ranked[:_MAX_CODES]:
            url = embed_stream(code)
            if url and url not in urls:
                urls.append(url)
                ref = ref or f"{_BASE}/embed-{code}.html"
                if len(urls) >= _MAX_STREAMS:
                    break
        if not urls:
            return empty_result(self.name, error="fastream_no_stream")
        print(
            f"[FASTREAM] {label} lang={want} matches={len(found)} ok={len(urls)}",
            flush=True,
        )
        return ok_result(
            self.name, urls[0], stream_type="hls", candidates=urls, ref_url=ref
        )
