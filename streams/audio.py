"""Reglas de idioma de los streams, en un solo sitio.

1. Se sirve el audio pedido y ninguno más: latino y castellano son distintos.
2. Latino ↔ castellano solo si la obra se rodó en español (`original_language`).
3. Si no hay doblaje vale el audio original con subtítulos en el idioma pedido.
4. Inglés es solo audio en inglés: no admite el punto 3.
"""
import re
from typing import Callable, Iterable, List, Optional

from streams import cancel, tmdb_metadata

SPANISH = ("es-MX", "es-ES")
# Audio original, sea cual sea: solo se usa con subtítulos externos.
ORIGINAL = "vo"
# Sin grupo «subtitulado» propio en los proveedores: subtítulos de OpenSubtitles.
SUBTITLE_LANGS = {"pt-BR": "pt-br,pt-pt", "fr": "fr", "de": "de"}

_SUB = re.compile(r"\b(sub\w*|vose?|vost\w*|legendad\w*)\b")
_LATIN = re.compile(r"\b(lat\w*|multilat|es-?mx|es-?419|mexic\w*)\b")
_CASTILIAN = re.compile(r"\b(cast\w*|espana|spain|es-?es|esp\w*|spanish)\b")
_ENGLISH = re.compile(r"\b(en|eng|ingles|english)\b")
_ISO3 = {
    "spa": "es", "eng": "en", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de", "por": "pt",
    "ita": "it", "jpn": "ja", "kor": "ko", "zho": "zh", "chi": "zh", "rus": "ru", "hin": "hi",
    "ara": "ar", "tur": "tr", "tam": "ta", "tel": "te", "pol": "pl", "nld": "nl", "dut": "nl",
}
_NAMES = {
    "english": "en", "ingles": "en", "spanish": "es", "espanol": "es", "latino": "es", "castellano": "es",
    "french": "fr", "francais": "fr", "german": "de", "deutsch": "de", "portuguese": "pt", "portugues": "pt",
    "italian": "it", "italiano": "it", "japanese": "ja", "korean": "ko", "hindi": "hi", "russian": "ru",
}


def _fold(text) -> str:
    return str(text or "").lower().translate(str.maketrans("áéíóúñç", "aeiounc")).replace("_", " ")


def label_lang(label) -> str:
    """Etiqueta de un sitio en español → es-MX | es-ES | sub | en | other ("" si no dice nada)."""
    text = _fold(label).strip(" -–|·")
    if not text:
        return ""
    # «Subtitulado» manda: «Español (Sub)» no es un doblaje.
    for pattern, lang in ((_SUB, "sub"), (_LATIN, "es-MX"), (_CASTILIAN, "es-ES"), (_ENGLISH, "en")):
        if pattern.search(text):
            return lang
    return "other"


def wanted() -> str:
    """Audio que busca la cadena en curso (latino si no se dice)."""
    lang = str(cancel.audio_language.get() or "es-MX")
    return "es-MX" if lang == "es" else lang


def only_wanted(items: Iterable, label: Callable, unlabeled: str = "es-MX") -> List:
    """Los elementos cuyo idioma es el pedido. Sin etiqueta cuentan como `unlabeled`."""
    want = wanted()
    return [item for item in items if (label_lang(label(item)) or unlabeled) == want]


def serves(declared: Iterable, lang: str) -> bool:
    """¿El proveedor declara justo ese idioma? «es» a secas es latino."""
    if lang == ORIGINAL:
        lang = "en"
    same = {"es": "es-MX", "pt": "pt-BR"}
    return same.get(lang, lang) in {same.get(str(d), str(d)) for d in declared}


def family(code) -> str:
    """«es-419», «spa» o «Español» → «es»; "" si no identifica un idioma."""
    text = _fold(code).strip()
    if text in _NAMES:
        return _NAMES[text]
    head = re.split(r"[^a-z]", text)[0]
    if head in _ISO3:
        return _ISO3[head]
    return head if len(head) == 2 else _NAMES.get(head, "")


def track_langs(playlist: str, kind: str) -> tuple:
    """Idiomas que declara un master HLS para sus pistas AUDIO o SUBTITLES."""
    found = []
    for line in (playlist or "").splitlines():
        if not line.startswith("#EXT-X-MEDIA:") or f"TYPE={kind}" not in line:
            continue
        attrs = dict(re.findall(r'(LANGUAGE|NAME)="([^"]*)"', line))
        lang = family(attrs.get("LANGUAGE")) or family(attrs.get("NAME"))
        if lang and lang not in found:
            found.append(lang)
    return tuple(found)


def original_language(content_id, is_tv: bool) -> str:
    """Idioma en que se rodó, según TMDB ("" si no se sabe)."""
    if not str(content_id or "").isdigit():
        return ""
    try:
        data = tmdb_metadata.details(str(content_id), "tv" if is_tv else "movie")
    except cancel.ChainCancelled:
        raise
    except Exception:  # noqa: BLE001
        return ""
    return str((data or {}).get("original_language") or "").lower()


def fallback_for(lang: str, original: str) -> Optional[str]:
    """Cadena de reserva cuando nadie tiene el audio pedido (None = no hay)."""
    if lang in ("es", *SPANISH):
        if original == "es":
            return "es-MX" if lang == "es-ES" else "es-ES"
        return "sub"
    return ORIGINAL if lang in SUBTITLE_LANGS else None
