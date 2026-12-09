"""Matching estricto título ↔ slug/path de catálogos pirate.

Evita: "Friends" → Thomas and Friends, "Amélie" → Love Me Tender y
"Naruto Shippuden 2: Lazos" → otro título del mismo buscador.

La verificación no se queda en la URL: cuando el provider entrega la página
de la ficha (`ref_url`), se lee su <title>/og:title/h1 y se compara también.
Así un catálogo que tenga el slug correcto pero el contenido equivocado no
gana la cadena.
"""
from __future__ import annotations

import json
import re
import time
from html import unescape
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from streams import tmdb_metadata

_STOP = {
    "the", "and", "or", "of", "a", "an", "to", "in", "on", "for", "with",
    "el", "la", "los", "las", "de", "del", "y", "o", "un", "una", "en", "al",
    # Francés: artículos y muletillas de los slugs ("le-fabuleux-destin-d-amelie…")
    "le", "les", "l", "d", "des", "du", "et", "au", "aux", "une",
    "film", "films", "streaming", "regarder", "complet", "vf", "vff", "vfq",
    "vostfr", "saison", "saisons", "dub", "dubbed",
    "online", "gratis", "ver", "pelicula", "peliculas", "serie", "series",
    "temporada", "temporadas", "capitulo", "capitulos", "episodio", "episodios",
    "season", "seasons", "episode", "episodes", "completo", "completa", "full",
    "hd", "4k", "8k", "p", "webrip", "webdl", "bluray", "brrip", "dvdrip",
    "latino", "castellano", "espanol", "subtitulada", "subtitulado", "descargar",
    "cinecalidad", "pelisplus", "pelisplushd", "cuevana", "cuevana3", "cuevana4",
    "cuevana3ai", "french-stream", "frenchstream", "ythd", "vidrift", "fsvid", "vidzy",
    "repelis",
    "seriesmetro", "sololatino", "moviedays", "lamovie", "gnula", "poseidonhd",
    "hdfull", "playlatinsrc", "unlimplay", "embed69", "tioplus", "watch", "free",
    "movie", "tv", "com", "www", "https", "http",
    # TLDs que aparecen en el <title> de las fichas: "… | SoloLatino.Net"
    "net", "org", "info", "biz", "app", "site", "vip", "xyz", "cc",
    "click", "li", "io",
}

# Diferencia de años que se tolera entre TMDB y la ficha del catálogo.
YEAR_TOLERANCE = 1

# Códigos de calidad que nunca forman parte del título.
_QUALITY_NUMBERS = {"480", "720", "1080", "2160"}

# Marcas de que la URL/título es una ficha de episodio: sus números no son
# parte del título de la serie.
_EPISODE_WORDS = (
    "temporada",
    "temporadas",
    "capitulo",
    "capitulos",
    "episodio",
    "episodios",
    "season",
    "seasons",
    "episode",
    "episodes",
)


class TitleVariants(list):
    """Variantes de título de TMDB, con nombre original y año de estreno."""

    def __init__(self, values=(), year: Optional[int] = None, original_title: str = ""):
        super().__init__(values)
        self.year = year
        self.original_title = original_title


def _fold(s: str) -> str:
    """Quita acentos para comparar slug ASCII vs título ES."""
    rep = (
        ("á", "a"), ("à", "a"), ("ä", "a"), ("â", "a"),
        ("é", "e"), ("è", "e"), ("ë", "e"), ("ê", "e"),
        ("í", "i"), ("ì", "i"), ("ï", "i"), ("î", "i"),
        ("ó", "o"), ("ò", "o"), ("ö", "o"), ("ô", "o"),
        ("ú", "u"), ("ù", "u"), ("ü", "u"), ("û", "u"),
        ("ñ", "n"), ("ç", "c"),
    )
    s = (s or "").lower()
    for a, b in rep:
        s = s.replace(a, b)
    return s


def title_tokens(text: str) -> List[str]:
    raw = re.findall(r"[a-z0-9]+", _fold(text or ""))
    out = []
    for t in raw:
        if t in _STOP:
            continue
        if t in _QUALITY_NUMBERS:
            continue
        out.append(t)
    return out


def _year_of(text: str) -> Optional[int]:
    m = re.search(r"\b(19\d{2}|20\d{2})\b", _fold(text or ""))
    return int(m.group(1)) if m else None


def score_query_against_slug(
    query: str,
    slug_or_url: str,
    *,
    year: Optional[int] = None,
) -> int:
    """Score ≥ 1 solo si TODOS los tokens del query aparecen y el slug no es un título distinto.

    Returns 0 → rechazar candidato.
    """
    qt = title_tokens(query)
    if not qt:
        return 0
    path = slug_or_url or ""
    try:
        if path.startswith("http"):
            path = urlparse(path).path
    except Exception:
        pass
    path_l = _fold(path).replace("_", "-")
    st = title_tokens(re.sub(r"[/\-.]+", " ", path_l))

    episode_page = any(word in path_l for word in _EPISODE_WORDS)

    want_year = int(year) if year else _year_of(query)
    slug_year = _year_of(path_l)
    # Un remake del mismo título con otro año es otra película. En una ficha
    # de episodio el año visible puede ser el de emisión, no el de la serie.
    # ±1: los catálogos fechan la misma película con el año de estreno
    # internacional o el del festival (2003 vs 2004); un remake está a más.
    if (
        not episode_page
        and want_year
        and slug_year
        and abs(want_year - slug_year) > YEAR_TOLERANCE
    ):
        return 0

    # 1) todos los tokens del query deben estar en el path.
    # Los números se comparan como token exacto: "2" no debe casar con el
    # "2" de "2001" ni con el "3" de una secuela.
    def present(token: str) -> bool:
        if token.isdigit():
            return token in st
        return token in path_l

    if not all(present(t) for t in qt):
        return 0

    # 2) tokens extra en el slug (contenido distinto).
    # - Los años del slug no cuentan: "amelie-2001" es la ficha de Amélie.
    # - En una ficha de episodio, los números de temporada/capítulo tampoco.
    # - En una película, un número pequeño SÍ cuenta: "Naruto 2" ≠ "Naruto 3".
    extra = [
        t
        for t in st
        if t not in qt
        and t not in _STOP
        and not (t.isdigit() and (len(t) == 4 or episode_page))
    ]
    # Query de 1 palabra: no permitir extras de contenido (Friends ≠ Thomas and Friends)
    if len(qt) == 1 and extra:
        return 0
    # Query corto (2): como mucho 1 extra (ej. subtítulo débil)
    if len(qt) == 2 and len(extra) > 1:
        return 0
    # Query largo: extras no pueden superar a los matched
    if len(extra) > len(qt):
        return 0

    return len(qt) * 10 - len(extra)


def pick_search_result(
    titles: Iterable[str],
    urls: Sequence[str],
    *,
    min_score: int = 1,
    year: Optional[int] = None,
) -> Optional[str]:
    """Mejor candidato probando varias variantes del título (ES / original / EN).

    Los buscadores de los catálogos devuelven resultados difusos; quedarse con
    el primer enlace servía otra película (Amélie → Viva Las Vegas).
    """
    if year is None:
        year = getattr(titles, "year", None)
    variants = [t for t in titles if t]
    if not variants:
        return None
    best_u: Optional[str] = None
    best_sc = 0
    for u in urls:
        for title in variants:
            sc = score_query_against_slug(title, u, year=year)
            if sc > best_sc:
                best_sc = sc
                best_u = u
    return best_u if best_sc >= min_score else None


# Rutas típicas de ficha de película/serie en los catálogos scrapeados.
_CATALOG_HINTS = (
    "/pelicula",
    "/peliculas",
    "/serie",
    "/series",
    "/ver-",
    "/episodio",
    "/temporada",
    "/watch/",
    "/movie/",
    "/tv/",
)


def _slug_tokens(url: str) -> List[str]:
    path = url or ""
    try:
        if path.startswith("http"):
            path = urlparse(path).path
    except Exception:
        pass
    return title_tokens(re.sub(r"[/\-.]+", " ", _fold(path)))


def _clean_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_page_title(html: str) -> str:
    """Título visible de la ficha; descarta páginas genéricas de catálogo."""
    if not html:
        return ""
    patterns = (
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']',
        r"<title[^>]*>(.*?)</title>",
        r"<h1[^>]*>(.*?)</h1>",
    )
    for pattern in patterns:
        m = re.search(pattern, html, re.I | re.S)
        if not m:
            continue
        text = _clean_text(m.group(1))
        if title_tokens(text):
            return text
    return ""


def page_matches_titles(
    titles: Iterable[str],
    html: str,
    *,
    year: Optional[int] = None,
) -> Optional[bool]:
    """¿El <title>/og:title/h1 de esta ficha es del título pedido?

    Se llama en el proveedor, que ya tiene el HTML: evita el segundo GET del
    guardia del registro (lento y bloqueable por Cloudflare). Devuelve None
    cuando la página no da una señal usable (título genérico del sitio).
    """
    page_title = _extract_page_title(html)
    if not page_title:
        return None
    tokens = title_tokens(page_title)
    # "Player", "Reproductor", "Ver online": una señal tan pobre no sirve para
    # rechazar una ficha válida.
    if len(tokens) < 2:
        return None
    variants = [t for t in titles if t]
    if not variants:
        return None
    if year is None:
        year = getattr(titles, "year", None)
    if any(score_query_against_slug(v, page_title, year=year) >= 1 for v in variants):
        return True
    return False


def ficha_matches(
    content_id: str,
    is_tv: bool,
    html: str,
    *,
    provider: str = "",
    page_url: str = "",
) -> bool:
    """Valida el HTML de la ficha contra los títulos de TMDB del id pedido.

    False solo si la ficha declara explícitamente otro título: un catálogo que
    tiene /pelicula/amelie para la película de 2025 no debe ganar con 194.
    """
    try:
        titles = tmdb_titles(content_id, is_tv)
        if not titles:
            return True
        verdict = page_matches_titles(titles, html)
    except Exception:
        return True
    if verdict is False:
        print(
            f"[{provider or 'provider'}] ficha de otro título: {page_url[:100]}",
            flush=True,
        )
        return False
    return True


_PAGE_TITLE_CACHE: Dict[str, Tuple[float, str]] = {}
_PAGE_TITLE_TTL = 6 * 3600
_PAGE_TITLE_ERROR_TTL = 600


def _page_title_for(url: str) -> str:
    """Lee el título real de la ficha con caché corta.

    Si el catálogo devuelve un challenge de Cloudflare no se usa el texto:
    se cae a la verificación por slug para no rechazar una ficha válida.
    """
    now = time.time()
    hit = _PAGE_TITLE_CACHE.get(url)
    if hit:
        ttl = _PAGE_TITLE_TTL if hit[1] else _PAGE_TITLE_ERROR_TTL
        if now - hit[0] < ttl:
            return hit[1]

    html = ""
    try:
        from streams.http_client import browser_headers, get

        r = get(url, headers=browser_headers(), timeout=4.5, allow_redirects=True)
        html = getattr(r, "text", "") or ""
    except Exception:
        html = ""

    low = html[:4000].lower()
    if any(
        x in low
        for x in (
            "just a moment",
            "enable javascript",
            "checking your browser",
            "cf-challenge",
            "attention required",
        )
    ):
        html = ""

    title = _extract_page_title(html)
    if len(_PAGE_TITLE_CACHE) > 300:
        _PAGE_TITLE_CACHE.clear()
    _PAGE_TITLE_CACHE[url] = (now, title)
    return title


def ref_matches_titles(
    titles: Iterable[str],
    ref_url: str,
    *,
    year: Optional[int] = None,
) -> Optional[bool]:
    """¿La página de la que salió el stream corresponde al título pedido?

    None → no se puede juzgar (CDN, embed por id, sin tokens): se deja pasar.
    """
    if not ref_url:
        return None
    low = _fold(ref_url)
    if not any(hint in low for hint in _CATALOG_HINTS):
        return None
    if not _slug_tokens(ref_url):
        return None
    variants = [t for t in titles if t]
    if not variants:
        return None
    if year is None:
        year = getattr(titles, "year", None)

    url_hit = any(
        score_query_against_slug(v, ref_url, year=year) >= 1 for v in variants
    )
    page_title = _page_title_for(ref_url)
    if page_title:
        page_hit = any(
            score_query_against_slug(v, page_title, year=year) >= 1
            for v in variants
        )
        if page_hit:
            return True
        # La ficha dice explícitamente otro título/año.
        if title_tokens(page_title):
            return False

    return url_hit


# Máximo de variantes que se devuelven. Cada una puede costar una petición de
# búsqueda en el catálogo, así que las más probables van primero.
MAX_TITLE_VARIANTS = 14

# Idiomas de las traducciones TMDB que sirven para casar slugs de catálogos
# (latino, castellano, inglés, francés, portugués, italiano).
_TRANSLATION_LANGS = ("es", "en", "fr", "pt", "it")

# Países de los títulos alternativos, de más a menos útiles para un catálogo
# en español. Los títulos de otros países (ruso, chino…) no casan con ningún slug.
_ALT_COUNTRY_RANK = (
    "MX", "AR", "CO", "CL", "PE", "VE", "UY", "EC", "BO", "PY", "CR", "PA",
    "DO", "GT", "ES", "US", "GB", "FR", "PT", "BR", "IT", "DE",
)

# data/title_aliases.json → títulos que TMDB no conoce, a mano.
_ALIASES_PATH = Path(__file__).resolve().parent.parent / "data" / "title_aliases.json"
_ALIASES_CACHE: Tuple[float, Dict[str, List[str]]] = (-1.0, {})


def _title_key(title: str) -> str:
    """Clave de deduplicación: mismos tokens ⇒ mismo título ("Amélie" == "amelie")."""
    return " ".join(title_tokens(title))


def manual_aliases(tmdb_id: str, is_tv: bool) -> List[str]:
    """Títulos extra de data/title_aliases.json para un id de TMDB.

    Formato: {"9020": ["bienvenidos a belleville"], "tv:1399": ["jdt"]}.
    La clave "movie:<id>" / "tv:<id>" limita el alias a ese tipo; "<id>" a secas
    vale para ambos. Se recarga sola cuando cambia el archivo.
    """
    global _ALIASES_CACHE
    try:
        mtime = _ALIASES_PATH.stat().st_mtime
    except OSError:
        return []
    if _ALIASES_CACHE[0] != mtime:
        data: Dict[str, List[str]] = {}
        try:
            raw = json.loads(_ALIASES_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if str(k).startswith("_") or not isinstance(v, list):
                        continue
                    data[str(k).strip().lower()] = [str(x) for x in v if str(x).strip()]
        except Exception as exc:  # noqa: BLE001
            print(f"[title_match] title_aliases.json inválido: {exc}", flush=True)
        _ALIASES_CACHE = (mtime, data)
    cid = str(tmdb_id or "").strip().lower()
    kind = "tv" if is_tv else "movie"
    return list(_ALIASES_CACHE[1].get(f"{kind}:{cid}", [])) + list(
        _ALIASES_CACHE[1].get(cid, [])
    )


def _alt_titles_from(j: dict) -> List[str]:
    """Títulos alternativos de TMDB, ordenados por país útil (latino primero)."""
    block = j.get("alternative_titles") or {}
    rows = block.get("titles") or block.get("results") or []
    ranked: List[Tuple[int, str]] = []
    for row in rows:
        title = (row or {}).get("title") or ""
        if not title:
            continue
        country = ((row or {}).get("iso_3166_1") or "").upper()
        if country and country not in _ALT_COUNTRY_RANK:
            continue
        rank = _ALT_COUNTRY_RANK.index(country) if country else len(_ALT_COUNTRY_RANK)
        ranked.append((rank, str(title)))
    ranked.sort(key=lambda x: x[0])
    return [t for _, t in ranked]


def _translated_titles_from(rows: List[Tuple[str, str]]) -> List[str]:
    out: List[Tuple[int, str]] = []
    for locale, title in rows:
        lang = locale.split("-", 1)[0].lower()
        if title and lang in _TRANSLATION_LANGS:
            out.append((_TRANSLATION_LANGS.index(lang), str(title)))
    out.sort(key=lambda x: x[0])
    return [t for _, t in out]


def tmdb_titles(
    tmdb_id: str,
    is_tv: bool,
    langs: Sequence[str] = ("es-MX", "es-ES", "en-US"),
) -> TitleVariants:
    """Todas las formas de llamar a un título + año de estreno.

    Orden: título es-MX / es-ES / en-US y original; traducciones TMDB (es, en,
    fr, pt, it); títulos alternativos por país (latino primero); y los alias
    manuales de data/title_aliases.json. Sin duplicados (por tokens) ni títulos
    sin letras latinas. Un catálogo que indexa "Bienvenidos a Belleville" casa
    aunque TMDB-latino lo llame "Las trillizas de Belleville".

    Sin TMDB_API_KEY devuelve [] y quien llama decide seguir sin verificar.
    """
    cid = str(tmdb_id or "").strip()
    if not cid.isdigit():
        return TitleVariants()
    if not tmdb_metadata.api_key():
        return TitleVariants()
    kind = "tv" if is_tv else "movie"
    data = tmdb_metadata.details(cid, kind)
    rows = data.get("translations") or []
    localized = {locale.lower(): value for locale, value in rows if value}
    primary = data.get("title") or data.get("name")
    if primary:
        localized["es-mx"] = primary
    original = str(data.get("original_title") or data.get("original_name") or "")
    date = str(data.get("release_date") or data.get("first_air_date") or "")
    year = int(date[:4]) if re.match(r"^\d{4}", date) else None
    main = [value for lang in (langs or ("es-MX", "es-ES", "en-US"))
            if (value := localized.get(lang.lower()))]
    main.insert(1, original)
    extra = _translated_titles_from(rows) + _alt_titles_from(data) + manual_aliases(cid, is_tv)

    titles: List[str] = []
    seen = set()
    for value in main + extra:
        value = str(value).strip()
        k = _title_key(value)
        if not k or k in seen:
            continue
        seen.add(k)
        titles.append(value)
        if len(titles) >= MAX_TITLE_VARIANTS:
            break
    return TitleVariants(titles, year, original)


def titles_for(content_id: str, is_tv: bool, hint: str = "") -> TitleVariants:
    """Variantes de título de un id de TMDB; `hint` (si lo hay) va primero.

    Sustituye a los `_tmdb_title()` sueltos de cada provider, que devolvían UN
    solo título (es-MX) y por eso no encontraban fichas con otro nombre.
    Vacío ⇒ sin TMDB_API_KEY / id no numérico: el provider decide.
    """
    base = tmdb_titles(content_id, is_tv)
    out = TitleVariants([], getattr(base, "year", None), getattr(base, "original_title", ""))
    seen = set()
    for t in ([hint] if hint else []) + list(base):
        k = _title_key(t or "")
        if k and k not in seen:
            seen.add(k)
            out.append(t.strip())
    return out


def search_queries(titles: Iterable[str], limit: int = 4) -> List[str]:
    """Textos a probar en el buscador de un catálogo, del más al menos probable.

    Las variantes van tal cual; al final, una consulta corta con la palabra que
    comparten más variantes ("belleville"): el buscador de la mayoría de los
    catálogos es difuso y esa palabra encuentra la ficha aunque la lleven con un
    nombre que no conocemos. El resultado se sigue validando de forma estricta
    contra TODAS las variantes, así que ampliar la búsqueda no deja pasar nada.
    """
    ordered: List[str] = []
    seen = set()
    for t in titles:
        k = _title_key(t or "")
        if k and k not in seen:
            seen.add(k)
            ordered.append(t.strip())
    if not ordered:
        return []

    queries = ordered[: max(1, limit - 1)] if len(ordered) > limit else list(ordered)
    shared = _shared_token(ordered)
    if shared and _title_key(shared) not in {_title_key(q) for q in queries}:
        queries = queries[: max(1, limit - 1)] + [shared]
    return queries[:limit]


def _shared_token(titles: Sequence[str]) -> Optional[str]:
    """Palabra que aparece en más variantes (≥2 variantes, ≥4 letras, no número)."""
    counts: Dict[str, int] = {}
    for t in titles:
        for tok in set(title_tokens(t)):
            if len(tok) >= 4 and not tok.isdigit():
                counts[tok] = counts.get(tok, 0) + 1
    best = [(n, len(tok), tok) for tok, n in counts.items() if n >= 2]
    if not best:
        return None
    best.sort(reverse=True)
    return best[0][2]
