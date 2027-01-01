"""AnimeYT (animeyt.cc): anime en japonés con subtítulos en español.

  1) GET /wp-json/aniyt/v1/catalog/search?q=  → fichas /tv/<slug>[-temporada-N]/ y /pelicula/<slug>/
  2) la ficha lista sus episodios: /<id>/anime/<slug>-capitulo-N/
  3) el episodio abre un reproductor de mytsumi.com con una pestaña por servidor
     (`container.php`; antes `videoTabs`); los más viejos llevan los reproductores
     en la propia página, y casi todos esos servidores ya cerraron.

El sitio nombra las series en japonés («Sousou no Frieren»), así que a los títulos
de siempre se suma el romaji de TMDB. La temporada sale del slug o, en los arcos
con nombre propio («yuukaku-hen»), de la fecha de estreno de la ficha.
"""
from __future__ import annotations

import html as html_lib
import json
import re
from datetime import date
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import get
from streams.providers.henaojara import _playable
from streams.providers.okru import OkRuProvider
from streams.providers.season_slugs import pick_slug
from streams.title_match import TitleVariants, pick_search_result, search_queries
from streams.tmdb_metadata import details
from streams.validate import validate_stream

_BASE = "https://animeyt.cc"
_PLAYER = "https://mytsumi.com/multiplayer/"
_TIMEOUT = 12
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-419,es;q=0.9",
}
# Primero los que reproducen; Mega no se puede resolver.
_ORDER = ("archive.org", "mytsumi.com", "ok.ru", "yourupload.com")
_SKIP = ("mega.nz",)
_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
# Con el nombre de la temporada en el slug, la fecha solo descarta otra serie
# (el sitio fecha algunas mal); si es la única pista, tiene que cuadrar.
_LOOSE_DAYS = 200
_EXACT_DAYS = 4


def _get(url: str, ref: str = "") -> str:
    cancel.check()
    response = get(url, headers=dict(_HEADERS, Referer=ref or _BASE + "/"), timeout=_TIMEOUT)
    return response.text if response.status_code == 200 else ""


def _search(query: str) -> List[str]:
    try:
        rows = json.loads(_get(f"{_BASE}/wp-json/aniyt/v1/catalog/search?q={quote(query)}") or "{}").get("results")
    except (ValueError, AttributeError):
        return []
    urls = [str(row.get("url") or "") for row in rows or [] if isinstance(row, dict)]
    return [url for url in urls if url.startswith(_BASE + "/")]


def _words(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def with_romaji(titles, data: Dict[str, Any]) -> TitleVariants:
    """Títulos de TMDB con el japonés en letras latinas delante.

    De la lista japonesa se quitan los que alargan a otro («… The Final Season»,
    OVA): son temporadas o especiales, no la serie.
    """
    rows = data.get("alternative_titles") or {}
    names = [
        str(row.get("title") or "").strip() for row in rows.get("results") or rows.get("titles") or []
        if row.get("iso_3166_1") == "JP"
    ]
    names = [name for name in names if name.isascii() and len(_words(name)) > 3]
    keys = [_words(name) for name in names]
    names = [name for name, key in zip(names, keys) if not any(key.startswith(other + "-") for other in keys)]
    return TitleVariants(
        dict.fromkeys([*names, *titles]), getattr(titles, "year", None), getattr(titles, "original_title", "")
    )


def premiere(page: str) -> Optional[date]:
    """Fecha de «Estreno» de la ficha («Dic 05, 2021»)."""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    match = re.search(r"\bEstreno:? ([A-Za-z]{3})[a-z]*\.? (\d{1,2}), (\d{4})", text)
    if not match or match.group(1).lower() not in _MONTHS:
        return None
    try:
        return date(int(match.group(3)), _MONTHS.index(match.group(1).lower()) + 1, int(match.group(2)))
    except ValueError:
        return None


def _near(page: str, start: Optional[date], days: int, unknown: bool) -> bool:
    shown = premiere(page)
    return unknown if not shown or not start else abs((shown - start).days) <= days


def lang_of(slug: str):
    """Todo es subtitulado salvo las fichas que dicen otro audio en el nombre."""
    if re.search(r"-(latino|castellano|doblad[ao])(-|$)", slug):
        return None
    return "sub", slug


def _slug(url: str) -> str:
    return urlsplit(url).path.strip("/").split("/")[-1]


def episode_url(page: str, episode: int) -> Optional[str]:
    match = re.search(
        rf'href="({re.escape(_BASE)}/\d+/anime/[a-z0-9-]+-capitulo-0*{int(episode)}/?)"', page
    )
    return match.group(1) if match else None


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def players(page: str) -> List[str]:
    """Reproductores del episodio, del más fiable al menos."""
    page = html_lib.unescape(page)
    found: List[str] = []
    modern = re.search(r"mytsumi\.com/container\.php\?[^\"'\s]*?\bid=([\w-]+)", page)
    value = re.search(r"mytsumi\.com/multiplayer/options\.php\?[^\"'\s]*?\bvalue=([\w-]+)", page)
    if modern:
        # La portada solo lleva el botón de reproducir, que enlaza a esta misma dirección.
        url = f"https://mytsumi.com/container.php?id={modern.group(1)}&lang=SUB&only=SUB"
        found = re.findall(r'data-player-url="(https://[^"]+)"', html_lib.unescape(_get(url + "&open=1", url)))
    elif value:
        tabs = re.search(
            r"const videoTabs = (\[.*?\]);", _get(f"{_PLAYER}contenedor.php?id={value.group(1)}", _PLAYER), re.S
        )
        try:
            rows = json.loads(tabs.group(1)) if tabs else []
        except ValueError:
            rows = []
        found = [str(row.get("url") or "") for row in rows if isinstance(row, dict) and row.get("status") == "active"]
    found += re.findall(r'<iframe[^>]+?src="(https://[^"]+)"', page)

    usable = [
        url for url in dict.fromkeys(found)
        if url.startswith("https://") and _host(url) not in _SKIP
        and "options.php" not in url and "container.php" not in url
    ]
    return sorted(usable, key=lambda url: _ORDER.index(_host(url)) if _host(url) in _ORDER else len(_ORDER))


class AnimeYTProvider(BaseProvider):
    name = "animeyt"
    langs = ("sub",)

    def _names(self, content_id, is_tv: bool):
        titles = self.titles(content_id, is_tv=is_tv)
        data = details(str(content_id), "tv" if is_tv else "movie") if titles else {}
        return (with_romaji(titles, data) if titles else titles), data

    def resolve_movie(self, content_id, **kwargs: Any) -> Dict[str, Any]:
        titles, _ = self._names(content_id, False)
        if not titles:
            return empty_result(self.name, error="animeyt_needs_title")
        for query in search_queries(titles, limit=4):
            urls = [url for url in _search(query) if "/pelicula/" in url and lang_of(_slug(url))]
            page_url = pick_search_result(titles, urls)
            if page_url:
                page = _get(page_url)
                # «Ver película» lleva a su única página de video, sin número.
                watch = re.search(rf'href="({re.escape(_BASE)}/\d+/anime/[a-z0-9-]+/?)"', page)
                link = watch.group(1) if watch else None
                return self._serve(link or page_url, _get(link, page_url) if link else page)
        return empty_result(self.name, error="not_in_catalog")

    def resolve_tv(self, content_id, season: int = 1, episode: int = 1, **kwargs: Any) -> Dict[str, Any]:
        titles, data = self._names(content_id, True)
        if not titles:
            return empty_result(self.name, error="animeyt_needs_title")
        starts = {row[0]: row[1] for row in data.get("season_dates") or ()}
        try:
            start = date.fromisoformat(str(starts.get(int(season)) or "")[:10])
        except ValueError:
            start = None
        found: Dict[str, str] = {}
        for query in search_queries(titles, limit=4):
            found.update((_slug(url), url) for url in _search(query) if "/tv/" in url)
            slug = pick_slug(
                titles, list(found), season=season, lang_of=lang_of, lang="sub", year=getattr(titles, "year", None),
            )
            page = _get(found[slug]) if slug else ""
            if page and _near(page, start, _LOOSE_DAYS, True):
                return self._episode(found[slug], page, episode)
        return self._arc(titles, found, start, episode)

    def _arc(self, titles, found: Dict[str, str], start: Optional[date], episode: int) -> Dict[str, Any]:
        """Temporadas con nombre propio: empiezan como la serie y estrenaron ese mismo día."""
        prefixes = tuple(_words(title) + "-" for title in titles if len(_words(title)) > 3)
        arcs = [slug for slug in found if start and slug.startswith(prefixes) and lang_of(slug)]
        for slug in arcs[:6]:
            page = _get(found[slug])
            if _near(page, start, _EXACT_DAYS, False):
                return self._episode(found[slug], page, episode)
        return empty_result(self.name, error="not_in_catalog")

    def _episode(self, url: str, page: str, episode: int) -> Dict[str, Any]:
        link = episode_url(page, episode)
        if not link:
            return empty_result(self.name, error="episode_not_found", ref_url=url)
        return self._serve(link, _get(link, url))

    def _serve(self, url: str, page: str) -> Dict[str, Any]:
        embeds = players(page)
        if not embeds:
            return empty_result(self.name, error="no_embeds", ref_url=url)
        print(f"[ANIMEYT] {_slug(url)} reproductores={len(embeds)}", flush=True)
        for embed in embeds:
            result = self._direct(embed, url)
            if result:
                return result
        return _playable(self.name, embeds, url)

    def _direct(self, embed: str, ref_url: str) -> Optional[Dict[str, Any]]:
        """Los que no pasan por `hosters`: archivos MP4 a la vista y videos de OK.ru."""
        cancel.check()
        if urlsplit(embed).path.lower().endswith(".mp4") and _host(embed) == "archive.org":
            if validate_stream(embed, stream_type="mp4", ref=ref_url)[0]:
                return ok_result(self.name, embed, stream_type="mp4", ref_url=ref_url)
        video = re.match(r"https://(?:www\.)?ok\.ru/(?:videoembed|video)/(\d+)", embed)
        if video:
            found = OkRuProvider()._deliver(video.group(1), "sub")
            stream = found.get("stream_url")
            if stream and validate_stream(stream, stream_type="hls", ref=found["ref_url"])[0]:
                return ok_result(self.name, stream, stream_type="hls", ref_url=found["ref_url"])
        return None
