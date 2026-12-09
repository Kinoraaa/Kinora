"""Nombres de usuario (@handle) y nombres prohibidos.

Kinora es una página cristiana: no se aceptan nombres como Dios, Satán,
Satanás, Baal o Moloch ni sus variantes (mayúsculas, tildes, letras
repetidas, separadores, números en lugar de letras o letras de otros
alfabetos que se ven iguales). Aplica al @usuario y al apodo visible.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Tuple

USERNAME_RE = re.compile(r"^[a-z0-9_.]{3,20}$")
MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-z0-9_.]{2,19}[A-Za-z0-9_])")

# Raíces bloqueadas sobre el texto ya normalizado (solo letras a-z). Cada letra
# admite repetirse: «diooos», «saaatan».
_BLOCKED = [
    r"d+i+o+s+",        # dios, diosito, adios… mejor de más que de menos
    r"s+a+t+a+n+",      # satan, satanas, satanico, satana
    r"b+a{2,}l+",       # baal, baall
    r"m+o+l+o+(?:c+h*|k+)",  # moloch, moloc, molok
]
# Traducciones cortas: solo si el nombre entero es eso, para no bloquear
# «godzilla» o «diogenes».
_BLOCKED_EXACT = {"god", "deus", "dieu", "gott", "dio", "dioz", "lucifer"}
_BLOCKED_RE = re.compile("|".join(_BLOCKED))

_LEET = str.maketrans({
    "0": "o", "1": "i", "!": "i", "|": "i", "3": "e", "4": "a", "@": "a",
    "5": "s", "$": "s", "7": "t", "+": "t", "8": "b", "6": "g", "9": "g",
    "2": "z", "z": "s",
})
# Cirílico y griego que se confunden con letras latinas.
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "і": "i", "ѕ": "s", "с": "c", "т": "t",
    "в": "b", "д": "d", "к": "k", "м": "m", "н": "h", "р": "p", "х": "x",
    "α": "a", "ο": "o", "ι": "i", "τ": "t", "β": "b", "δ": "d", "κ": "k",
    "μ": "m", "ѐ": "e", "ё": "e", "ł": "l", "ø": "o", "ß": "s",
})
# Y por cómo suenan: «Сатана» se lee satana aunque la «с» parezca una c.
_PHONETIC = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "и": "i",
    "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "х": "h", "ч": "ch", "ы": "i", "э": "e",
    "α": "a", "β": "b", "δ": "d", "ε": "e", "ι": "i", "κ": "k", "λ": "l", "μ": "m",
    "ν": "n", "ο": "o", "σ": "s", "ς": "s", "τ": "t", "χ": "ch",
})


def _skeleton(text: str, table=_HOMOGLYPHS) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").lower().translate(table))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.translate(_LEET)
    return re.sub(r"[^a-z]", "", text)


def is_forbidden(text: str) -> bool:
    for table in (_HOMOGLYPHS, _PHONETIC):
        skel = _skeleton(text, table)
        if not skel:
            continue
        if _BLOCKED_RE.search(skel):
            return True
        collapsed = re.sub(r"(.)\1+", r"\1", skel)
        if skel in _BLOCKED_EXACT or collapsed in _BLOCKED_EXACT:
            return True
    return False


def clean_username(raw: str) -> Tuple[str, str]:
    """Devuelve (username, error). Sin error y vacío = quitar el username."""
    name = str(raw or "").strip().lstrip("@").lower()
    if not name:
        return "", ""
    if not USERNAME_RE.match(name) or name.startswith(".") or name.endswith(".") or ".." in name:
        return "", "bad_username"
    if is_forbidden(name):
        return "", "username_forbidden"
    return name, ""
