"""Warnings from explicit classification descriptors and specific TMDB tags."""

import json
import os
import re
from functools import lru_cache
from pathlib import Path


_TERMS = {
    "violence": r"violence|violent content|graphic violence|bloody violence|gore|violencia",
    "language": r"strong language|coarse language|crude language|profanity|swearing|lenguaje soez",
    "fear": r"scary scenes|frightening scenes|scary images|horror scenes|fear|miedo",
    "drugs": r"drugs|drug use|drug abuse|drug addiction|drug misuse|drogas",
    "sex": r"sex|sexual content|sex scene|sexual activity|sexo|contenido sexual",
    "nudity": r"nudity|desnudez",
    "sexualViolence": r"sexual violence|sexual assault|rape|violencia sexual",
    "suggestiveDialogue": r"suggestive dialogue",
}
_US_TV_CODES = {"v": "violence", "l": "language", "d": "suggestiveDialogue", "s": "sex"}
_PATTERNS = {
    key: re.compile(rf"\b(?:{terms})\b", re.I) for key, terms in _TERMS.items()
}
_IMDB_CATEGORIES = {
    "Sex & Nudity": "sexOrNudity",
    "Violence & Gore": "violence",
    "Profanity": "language",
    "Alcohol, Drugs & Smoking": "substances",
    "Frightening & Intense Scenes": "fear",
}


@lru_cache(maxsize=1)
def _imdb_guide(path):
    """Load a local, licensed export keyed by IMDb title ID once per process."""
    try:
        with Path(path).open(encoding="utf-8") as source:
            data = json.load(source)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _imdb_descriptors(imdb_id):
    path = os.environ.get("KINORA_IMDB_PARENTAL_GUIDE_PATH")
    if not path or not imdb_id:
        return None
    rows = _imdb_guide(path).get(imdb_id)
    if not isinstance(rows, list):
        return None
    levels = {
        _IMDB_CATEGORIES[row["category"]]: row["severity"]
        for row in rows if isinstance(row, dict)
        and isinstance(row.get("category"), str)
        and row.get("category") in _IMDB_CATEGORIES
        and row.get("severity") in ("None", "Mild", "Moderate", "Severe")
    }
    if not levels:
        return None
    return [key for key in _IMDB_CATEGORIES.values() if levels.get(key) in ("Mild", "Moderate", "Severe")]


def content_descriptors(data, imdb_id=None):
    imdb = _imdb_descriptors(imdb_id)
    if imdb is not None:
        return imdb
    found = set()
    for rating in (data.get("content_ratings") or {}).get("results") or []:
        descriptors = rating.get("descriptors") or []
        for descriptor in descriptors if isinstance(descriptors, list) else [descriptors]:
            if not isinstance(descriptor, str):
                continue
            code = descriptor.strip().lower()
            if rating.get("iso_3166_1") == "US" and code in _US_TV_CODES:
                found.add(_US_TV_CODES[code])
            found.update(key for key, pattern in _PATTERNS.items() if pattern.search(descriptor))

    keywords = data.get("keywords") or {}
    for row in keywords.get("keywords") or keywords.get("results") or []:
        name = str(row.get("name") or "").strip()
        found.update(key for key, pattern in _PATTERNS.items() if pattern.fullmatch(name))
    return [key for key in _TERMS if key in found]
