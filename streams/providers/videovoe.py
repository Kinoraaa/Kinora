"""VideoVoe (videovoe.com): índice de lo que está subido a VOE.

1) `index.php?buscar=<título>` devuelve fichas
   `index.php?pagina=detalle&tipo=peliculas|series&id=<slug>`.
   El slug es el título en minúsculas con todo lo que no sea `[a-z0-9]` pasado a
   `-` y el año al final ("justicia-ciega-1994"); en series el año suele ser 0
   ("volver-a-florecer-0"), así que se busca, no se adivina.
2) La ficha lista los archivos con su etiqueta de audio ("Latino 720P",
   "Castellano") y el embed de VOE en `data-player-url` (voe.sx/e/<code>).
   En series, `<details class="season-panel">` → "Temporada N" →
   `<h3>Episodio M</h3>` → variantes.
3) El embed se resuelve con `hosters.resolve_hoster_url` (LUT de VOE).

El manifiesto de VOE lleva token atado a la IP del que resuelve (`i=`, `asn=`):
desde el navegador da 403, así que NO se puede marcar como `direct`; siempre
pasa por el proxy de Kinora (la VM resuelve y sirve los segmentos).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import get
from streams.providers.hosters import VOE_ALIASES, resolve_hoster_url
from streams.title_match import pick_search_result, search_queries

_BASE = "https://videovoe.com"
_TIMEOUT = 10
_HEADERS = {"Accept-Language": "es-419,es;q=0.9", "Referer": _BASE + "/"}
# Variantes de audio probadas por película/episodio.
_MAX_TRIES = 3

_ITEM = re.compile(
    r'class="media-title" href="index\.php\?pagina=detalle&amp;tipo=(peliculas|series)'
    r'&amp;id=([^"&]+)">([^<]+)</a>(.*?)</article>',
    re.S,
)
_YEAR = re.compile(r'class="media-meta">\s*(\d{4})', re.S)
_ROW = re.compile(
    r'class="variant-row"(.*?)(?=class="variant-row"|</details>|</section>|\Z)', re.S
)
_LABEL = re.compile(r"<strong>([^<]+)</strong>", re.S)
_PLAYER = re.compile(r'data-player-url="(https?://[^"]+)"', re.S)
_SEASON = re.compile(r'<details class="season-panel">(.*?)</details>', re.S)
_TITLE_SEASON = re.compile(r"<summary>\s*Temporada\s*(\d+)", re.I)
_EP_MARK = re.compile(r'class="episode-block">')
_TITLE_EPISODE = re.compile(r"<h3>\s*Episodio\s*(\d+)", re.I)


def lang_of(label: str) -> str:
    """`lat` | `esp` | `sub`: audio que ofrece una variante."""
    low = (label or "").lower()
    if "sub" in low:
        return "sub"
    if any(word in low for word in ("castellano", "españa", "espana", "español", "espanol")):
        return "esp"
    return "lat"


def _rows(chunk: str) -> List[Tuple[str, str]]:
    """[(etiqueta de audio, embed de VOE)] de un trozo de HTML."""
    out = []
    for row in _ROW.findall(chunk or ""):
        player = _PLAYER.search(row)
        if not player:
            continue
        label = _LABEL.search(row)
        out.append(((label.group(1).strip() if label else ""), player.group(1)))
    return out


def parse_search(page: str, kind: str) -> List[Dict[str, Any]]:
    """Fichas del buscador: tipo, id, título y año."""
    out = []
    for tipo, slug, title, tail in _ITEM.findall(page or ""):
        if tipo != kind:
            continue
        year = _YEAR.search(tail)
        out.append(
            {
                "id": slug.strip(),
                "title": re.sub(r"\s+", " ", title).strip(),
                "year": int(year.group(1)) if year else None,
                "url": f"{_BASE}/index.php?pagina=detalle&tipo={tipo}&id={slug.strip()}",
            }
        )
    return out


def _blocks(chunk: str) -> List[str]:
    """Trozos que siguen a cada `class="episode-block">`."""
    marks = list(_EP_MARK.finditer(chunk or ""))
    return [
        chunk[mark.end(): marks[index + 1].start() if index + 1 < len(marks) else len(chunk)]
        for index, mark in enumerate(marks)
    ]


def parse_episodes(page: str) -> Dict[Tuple[int, int], List[Tuple[str, str]]]:
    """{(temporada, episodio): variantes} de una ficha de serie."""
    out: Dict[Tuple[int, int], List[Tuple[str, str]]] = {}
    for panel in _SEASON.findall(page or ""):
        season = _TITLE_SEASON.search(panel)
        if not season:
            continue
        for block in _blocks(panel):
            episode = _TITLE_EPISODE.search(block)
            if not episode:
                continue
            rows = _rows(block)
            if rows:
                out[(int(season.group(1)), int(episode.group(1)))] = rows
    return out


def is_voe(url: str) -> bool:
    low = (url or "").lower()
    host = re.sub(r"^https?://([^/]+).*$", r"\1", low)
    return any(host == alias or host.endswith("." + alias) for alias in VOE_ALIASES)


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


def _ranked(rows: List[Tuple[str, str]], want: str) -> List[Tuple[str, str]]:
    """Variantes del audio pedido primero (latino, luego castellano; nunca sub)."""
    order = ("lat", "esp") if want == "lat" else ("esp", "lat")

    def key(row: Tuple[str, str]) -> int:
        lang = lang_of(row[0])
        if lang == "sub":
            return 9
        try:
            return order.index(lang)
        except ValueError:
            return 5

    return sorted(rows, key=key)


def _pick(item: str, titles, kind: str, *, year: Optional[int] = None) -> Optional[str]:
    """URL de la ficha que corresponde al título pedido (y su año)."""
    found = parse_search(item, kind)
    if not found:
        return None
    if year:
        same = [row for row in found if not row["year"] or abs(row["year"] - year) <= 1]
        found = same or found
    chosen = pick_search_result(titles, [f"/{row['id']}" for row in found], year=None)
    if not chosen:
        return None
    slug = chosen.lstrip("/")
    for row in found:
        if row["id"] == slug:
            return row["url"]
    return None


class VideoVoeProvider(BaseProvider):
    name = "videovoe"
    langs = ("es", "es-MX", "es-ES")

    def _want(self) -> str:
        return "esp" if str(cancel.audio_language.get() or "").startswith("es-ES") else "lat"

    def _play(self, rows: List[Tuple[str, str]], ref: str):
        want = self._want()
        urls: List[str] = []
        for label, embed in _ranked(rows, want)[:_MAX_TRIES]:
            if not is_voe(embed):
                continue
            for url in resolve_hoster_url(embed) or []:
                if url not in urls:
                    urls.append(url)
            if urls:
                print(f"[VIDEOVOE] {ref.rsplit('=', 1)[-1]} audio={label} ok=1", flush=True)
                break
        if not urls:
            return empty_result(self.name, error="videovoe_no_stream", ref_url=ref)
        return ok_result(self.name, urls[0], stream_type="hls", candidates=urls, ref_url=ref)

    def resolve_movie(self, content_id: str):
        titles = self.titles(content_id, is_tv=False)
        if not titles:
            return empty_result(self.name, error="videovoe_needs_title")
        year = getattr(titles, "year", None)
        url = None
        for query in search_queries(titles, limit=3):
            url = _pick(_get(f"{_BASE}/index.php?buscar={quote(query)}"), titles, "peliculas", year=year)
            if url:
                break
        if not url:
            return empty_result(self.name, error="videovoe_not_in_catalog")
        rows = _rows(_get(url))
        if not rows:
            return empty_result(self.name, error="videovoe_no_embeds", ref_url=url)
        return self._play(rows, url)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1):
        titles = self.titles(content_id, is_tv=True)
        if not titles:
            return empty_result(self.name, error="videovoe_needs_title")
        year = getattr(titles, "year", None)
        url = None
        for query in search_queries(titles, limit=3):
            url = _pick(_get(f"{_BASE}/index.php?buscar={quote(query)}"), titles, "series", year=year)
            if url:
                break
        if not url:
            return empty_result(self.name, error="videovoe_not_in_catalog")
        rows = parse_episodes(_get(url)).get((int(season or 1), int(episode or 1)))
        if not rows:
            return empty_result(self.name, error="videovoe_episode_not_found", ref_url=url)
        return self._play(rows, url)
