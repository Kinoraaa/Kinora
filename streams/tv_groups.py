"""Las pocas etiquetas de la sección TV.

Cada fuente trae sus propias categorías («TV en Vivo · Colombia», «Nuvio Sports ·
Golf»…) y sumadas daban unas 40 pestañas. Aquí se reparten en diez grupos: por el
id de la categoría cuando se conoce y, si es genérica o nueva, por el nombre del
canal. Ningún canal se queda fuera: lo que no encaja va a «Entretenimiento».
"""
from __future__ import annotations

import re
import unicodedata
from typing import Dict, Optional, Tuple

# El orden es el de las pestañas.
GROUPS: Dict[str, str] = {
    "deportes": "Deportes",
    "partidos": "Partidos y eventos",
    "cine": "Cine y series",
    "infantil": "Infantil y anime",
    "noticias": "Noticias",
    "nacionales": "Canales nacionales",
    "entretenimiento": "Entretenimiento",
    "cultura": "Cultura y documentales",
    "musica": "Música",
    "religion": "Religión",
}
ORDER = {group: index for index, group in enumerate(GROUPS)}

_BY_ID = {
    "caricaturas": "infantil",
    "anime": "infantil",
    "novelas": "cine",
    "series": "cine",
    "regionales": "nacionales",
    "epic-eventos": "partidos",
    "ns-live": "partidos",
    "ns-upcoming": "partidos",
    "tvv-novelas": "cine",
    "tvv-cine": "cine",
    "tvv-infantil": "infantil",
    "tvv-docs": "cultura",
    "tvv-deportes": "deportes",
    "tvv-intl": "nacionales",
    "cvh-sports": "deportes",
    "cvh-entertainment": "nacionales",
    "cvh-movies": "cine",
    "cvh-kids": "infantil",
    "cvh-education": "cultura",
}
_COUNTRY_BY_ID = {f"tvv-{code}": code.upper() for code in ("co", "mx", "pe", "ar", "us")}
# Categorías que mezclan de todo: manda el nombre del canal.
_MIXED = {"cvh-otros", "tvv-otros", "xuper"}

_EVENT = re.compile(r"\bvs\b|^live\b|\w (?:at|v) \w")
# De lo más concreto a lo más general: «Discovery Kids» es infantil y «TNT Sports», deportes.
_WORDS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = tuple(
    (group, re.compile(rf"\b(?:{words})"))
    for group, words in (
        ("infantil", r"infantil|kids\b|disney (?:channel|jr|junior|xd)|cartoon|nick|boomerang|tooncast|baby|"
                     r"anime|junior\b|pakapaka|semillitas|caricatura|dreamworks|zoomoo|"
                     r"masha|picapiedra|patrulla canina|go diego|bob esponja|thundercats|gargolas|dora\b|peppa|pokemon"),
        ("deportes", r"deport|sport|espn|dsports|dazn|bein\b|tyc\b|tudn|win\b|gol\b|goltv|golf|tennis|tenis|nba\b|"
                     r"nfl\b|mlb\b|nhl\b|ufc\b|wwe\b|liga\b|laliga|futbol|futv|f1\b|formula 1|motogp|afizzionados|"
                     r"racing|nascar|soccer|mls\b|combate|campeones|eurosport|tigo sp|canal del futbol|lucha"),
        ("noticias", r"noticia|news|cnn\b|24 horas|24h\b|ntn\b|telesur|euronews|dw\b|informativo|rt en|"
                     r"bloomberg|milenio|foro tv"),
        ("cultura", r"discovery|nat ?geo|national geographic|history|animal planet|documental|cultura|educa|"
                    r"smithsonian|love nature|investigation|h&h\b|science|natura"),
        ("cine", r"cine|hbo|movie|pelicula|serie|tnt\b|tcm\b|warner|axn|sony|star\b|st r\b|universal|fxm?\b|"
                 r"paramount|amc\b|golden|hallmark|netflix|space\b|studio|novela|pasiones|syfy|a&e|lifetime|"
                 r"comedy|film|multipremier|panico|axn|action|edge\b|tlnovelas"),
        ("musica", r"music|mtv|vh1|htv\b|radio|hits\b|ritmoson|bandamax|telehit"),
        ("religion", r"religi|ewtn|enlace\b|iglesia|cristo|catoli|jesus|dios\b|evangel|tbn\b"),
    )
)


def _plain(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9&+]+", " ", text).strip()


def by_name(name: str) -> str:
    """Grupo que delata el nombre del canal, o "" si no dice nada."""
    text = _plain(name)
    if "24 7" in text:
        # «24/7 Dr House»: una serie en bucle, aunque el título hable de otra cosa.
        return "infantil" if _WORDS[0][1].search(text) else "cine"
    return next((group for group, words in _WORDS if words.search(text)), "")


def group_of(category_id: str, label: str = "", name: str = "") -> str:
    cid = str(category_id or "")
    if cid.startswith("ns-") and cid not in _BY_ID:
        # Deportes sueltos de Nuvio: mezclan canales fijos con partidos.
        return "partidos" if _EVENT.search(_plain(name)) else "deportes"
    if cid in GROUPS:
        return cid
    if cid in _BY_ID:
        return _BY_ID[cid]
    if cid in _COUNTRY_BY_ID:
        return "nacionales"
    if cid in _MIXED:
        return by_name(name) or "entretenimiento"
    return by_name(label) or by_name(name) or "entretenimiento"


def country_of(category_id: str) -> Optional[str]:
    """País que solo figura en el id de la categoría (para el filtro de país)."""
    return _COUNTRY_BY_ID.get(str(category_id or ""))
