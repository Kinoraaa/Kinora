"""Slugs de catálogos que separan temporada e idioma en la URL de la serie.

HenaoJara y DoramasYT tienen una ficha por temporada y por audio:
  one-punch-man, one-punch-man-2nd-season, one-punch-man-3, one-punch-man-latino
  whats-wrong-with-secretary-kim-latino-sub-espanol / ...-sub-espanol

`pick_slug` separa idioma y temporada, compara la base con TODAS las variantes
de TMDB usando el matching estricto de siempre y devuelve la ficha exacta.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence, Tuple

from streams.title_match import score_query_against_slug

# Fichas que no son la serie: especiales, películas, recopilatorios…
_NOT_SERIES = re.compile(
    r"(?:^|-)(especiales?|specials?|movie|pelicula|ova|ovas|ona|recap|resumen|part|parte|live-action|1080p|720p)(?:-|$)"
)
_SEASON_PATTERNS = (
    re.compile(r"^(?P<base>.+)-(?P<n>\d{1,2})(?:st|nd|rd|th)-season$"),
    re.compile(r"^(?P<base>.+)-season-(?P<n>\d{1,2})$"),
    re.compile(r"^(?P<base>.+)-temporada-(?P<n>\d{1,2})$"),
    re.compile(r"^(?P<base>.+)-(?P<n>[2-9])$"),
)


def readings(slug: str) -> List[Tuple[str, int]]:
    """Lecturas posibles (base, temporada) de un slug ya sin sufijo de idioma.

    "kaiju-no-8" se lee como serie completa y como "kaiju-no" temporada 8; el
    matching estricto contra el título descarta la lectura equivocada.
    """
    out = [(slug, 1)]
    for pattern in _SEASON_PATTERNS:
        match = pattern.match(slug)
        if match:
            out.append((match.group("base"), int(match.group("n"))))
            break
    return out


def pick_slug(
    titles: Iterable[str],
    slugs: Sequence[str],
    *,
    season: int,
    lang_of,
    lang: str,
    year: Optional[int] = None,
) -> Optional[str]:
    """Slug de la ficha con la temporada y el idioma pedidos, o None.

    `lang_of(slug)` devuelve (idioma, slug_sin_sufijo) o None si no es una ficha.
    """
    variants = [t for t in titles if t]

    def score(base: str) -> int:
        return max((score_query_against_slug(t, base, year=year) for t in variants), default=0)

    best, best_key = None, None
    for slug in dict.fromkeys(slugs):
        parsed = lang_of(slug)
        if not parsed:
            continue
        slug_lang, bare = parsed
        if slug_lang != lang or _NOT_SERIES.search(bare):
            continue
        options = readings(bare)
        # "spy-x-family-season-2" es la temporada 2 de Spy x Family, no la serie entera.
        if any(number > 1 and score(base) > 0 for base, number in options[1:]):
            options = options[1:]
        for base, number in options:
            if number != int(season or 1):
                continue
            value = score(base)
            # Empate: el slug más corto (sin palabras de más) es la ficha principal.
            key = (value, -len(bare))
            if value > 0 and (best_key is None or key > best_key):
                best, best_key = slug, key
    return best
