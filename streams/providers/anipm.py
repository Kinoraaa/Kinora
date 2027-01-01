"""AniPM (anipm.pk): anime con doblaje al inglés en HLS.

Una ficha por temporada, con su propia numeración:
  1) GET /api/anime/search?q=            → fichas {id, slug, title, type, year, dubCount, anilistId}
  2) GET /api/anime/series/{id}          → episodes[] {number, dub, aired}
  3) https://vod.settlar.io/v/{anilistId}-{slug}-v2/E0001/master.m3u8

La temporada se reconoce por la fecha de estreno (TMDB y la ficha la traen), no
por el nombre: «Season 2», «Arise from the Shadow» o «Swordsmith Village Arc» no
siguen ninguna regla. El master trae varios audios (japonés, inglés…): solo se
sirve si declara el inglés. Parte del catálogo no está en ese CDN y responde 404.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from streams import cancel, http_client
from streams.audio import track_langs
from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import pick_search_result, search_queries
from streams.tmdb_metadata import details

_BASE = "https://anipm.pk"
_CDN = "https://vod.settlar.io/v"
_REF = _BASE + "/"
_TIMEOUT = 10.0
# Días de diferencia admitidos entre el estreno de TMDB y el de la ficha.
_DATE_SLACK = 4
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Referer": _REF,
}


def _json(url: str) -> Dict[str, Any]:
    cancel.check()
    response = http_client.get(url, headers=_HEADERS, timeout=_TIMEOUT)
    if response.status_code != 200:
        return {}
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _words(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’`]", "", (text or "").lower())).strip("-")


def _day(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _search(titles) -> List[Dict[str, Any]]:
    """Fichas con doblaje y enlace propio, sin repetir."""
    found: Dict[Any, Dict[str, Any]] = {}
    for query in search_queries(titles, limit=3):
        for item in _json(f"{_BASE}/api/anime/search?q={quote(query)}").get("items") or []:
            if isinstance(item, dict) and item.get("slug") and item.get("anilistId") and item.get("dubCount"):
                found.setdefault(item.get("id"), item)
        if any(_same_name(titles, item) for item in found.values()):
            break
    return list(found.values())


def _same_name(titles, item: Dict[str, Any]) -> int:
    """2 si se llama igual, 1 si es el nombre de la serie más el de su temporada, 0 si es otra."""
    name = _words(item.get("title"))
    best = 0
    for title in titles:
        wanted = _words(title)
        if not wanted:
            continue
        if name == wanted:
            return 2
        if name.startswith(wanted + "-"):
            best = 1
    return best


def season_entry(titles, items: List[Dict[str, Any]], start: Optional[date], load) -> Optional[Dict[str, Any]]:
    """Ficha que empieza el día en que estrenó la temporada, o None.

    `load(id)` devuelve la ficha completa. Sin fecha en alguno de los dos lados
    no se adivina: servir otra temporada es peor que no tenerla.
    """
    if start is None:
        return None
    near = [
        item for item in items
        if _same_name(titles, item) and item.get("type") in ("TV", "ONA")
        and (not item.get("year") or abs(int(item["year"]) - start.year) <= 1)
    ]
    near.sort(key=lambda item: (-_same_name(titles, item), item.get("type") != "TV", len(item.get("title") or "")))
    for item in near[:5]:
        full = load(item["id"])
        episodes = full.get("episodes") or []
        first = _day(episodes[0].get("aired")) if episodes else None
        if first and abs((first - start).days) <= _DATE_SLACK:
            return dict(item, episodes=episodes)
    return None


def movie_entry(titles, items: List[Dict[str, Any]], year: Optional[int]) -> Optional[Dict[str, Any]]:
    movies = [
        item for item in items
        if item.get("type") == "Movie" and (not year or not item.get("year") or abs(int(item["year"]) - year) <= 1)
    ]
    for item in movies:
        if _same_name(titles, item) == 2:
            return item
    by_url = {f"{_BASE}/{_words(item.get('title'))}": item for item in movies}
    return by_url.get(pick_search_result(titles, list(by_url), year=year) or "")


def master_urls(item: Dict[str, Any], episode: int) -> List[str]:
    """El slug suele acabar en un código de cinco letras que el CDN no lleva."""
    slug = str(item["slug"])
    names = dict.fromkeys((re.sub(r"-[a-z0-9]{5}$", "", slug), slug))
    return [f"{_CDN}/{item['anilistId']}-{name}-v2/E{int(episode):04d}/master.m3u8" for name in names if name]


class AniPMProvider(BaseProvider):
    name = "anipm"
    langs = ("en",)

    def resolve_movie(self, content_id, **kwargs: Any) -> Dict[str, Any]:
        titles = self.titles(content_id, is_tv=False)
        if not titles:
            return empty_result(self.name, error="anipm_needs_title", ref_url=_REF)
        item = movie_entry(titles, _search(titles), getattr(titles, "year", None))
        if not item:
            return empty_result(self.name, error="not_in_catalog", ref_url=_REF)
        return self._serve(item, 1)

    def resolve_tv(self, content_id, season: int = 1, episode: int = 1, **kwargs: Any) -> Dict[str, Any]:
        titles = self.titles(content_id, is_tv=True)
        if not titles:
            return empty_result(self.name, error="anipm_needs_title", ref_url=_REF)
        season, episode = int(season or 1), int(episode or 1)
        dates = {row[0]: row[1] for row in details(str(content_id), "tv").get("season_dates") or ()}
        item = season_entry(
            titles, _search(titles), _day(dates.get(season)), lambda cid: _json(f"{_BASE}/api/anime/series/{cid}")
        )
        if not item:
            return empty_result(self.name, error="not_in_catalog", ref_url=_REF)
        row = next((ep for ep in item["episodes"] if ep.get("number") == episode), None)
        if not row or not row.get("dub"):
            return empty_result(self.name, error="episode_not_found", ref_url=_REF)
        return self._serve(item, episode)

    def _serve(self, item: Dict[str, Any], episode: int) -> Dict[str, Any]:
        error = "no_stream"
        for url in master_urls(item, episode):
            cancel.check()
            response = http_client.get(url, headers=_HEADERS, timeout=_TIMEOUT)
            playlist = response.text if response.status_code == 200 else ""
            if not playlist.lstrip().startswith("#EXTM3U"):
                continue
            if "en" not in track_langs(playlist, "AUDIO"):
                error = "wrong_language"
                continue
            print(f"[ANIPM] {item['slug']} ep={episode}", flush=True)
            return ok_result(self.name, stream_url=url, stream_type="hls", candidates=[url], ref_url=_REF)
        return empty_result(self.name, error=error, ref_url=_REF)
