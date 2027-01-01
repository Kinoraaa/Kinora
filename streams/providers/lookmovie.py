"""LookMovie2 (audio original, casi todo EN): API JSON propia y HLS abierto.

1) `GET /api/v1/movies/do-search/?q=<título>` (series: `/api/v1/shows/do-search/`)
   devuelve `result[]` con `id_movie`/`id_show`, `slug`, `title` y `year`. El
   `slug` empieza por el número de IMDb de la ficha (`0137523-fight-club-1999`),
   así que con el `imdb_id` de TMDB el match es exacto; sin él se valida título
   y año como en el resto de catálogos.
2) `GET /movies/play/<slug>` (series: `/shows/play/<slug>`) trae
   `window['movie_storage']` / `window['show_storage']` con el id, `hash` y
   `expires`. Ese hash caduca pronto: la página se pide en la misma resolución.
3) `GET /api/v1/security/movie-access?id_movie=&hash=&expires=` (series:
   `episode-access?id_episode=`) devuelve `streams` por calidad.
4) El CDN (`srvNNN.<dominio>.shop`) sirve el m3u8 sin Referer y con
   `Access-Control-Allow-Origin: *`: el navegador lo reproduce directo, así que
   no se marca `ref_url` y la VM no gasta ancho de banda.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import get
from streams.title_match import search_queries

_BASE = "https://www.lookmovie2.to"
_TIMEOUT = 8
_HEADERS = {"Referer": _BASE + "/"}
_SEARCH = _BASE + "/api/v1/{kind}/do-search/?q={query}"
_ACCESS_MOVIE = _BASE + "/api/v1/security/movie-access?id_movie={id}&hash={hash}&expires={exp}"
_ACCESS_EPISODE = _BASE + "/api/v1/security/episode-access?id_episode={id}&hash={hash}&expires={exp}"
_PLAY = _BASE + "/{kind}/play/{slug}"

# window['movie_storage'] = { id_movie: 5451, … hash: "…", expires: 1797052809 }
_STORAGE = re.compile(r"window\['(?:movie|show)_storage'\]\s*=\s*\{")
_HASH = re.compile(r"""hash\s*:\s*['"]([^'"]+)['"]""")
_EXPIRES = re.compile(r"""expires\s*:\s*(\d{6,})""")
_JSON_ID = re.compile(r"""(?:id_movie|id_show)\s*:\s*['"]?(\d+)""")
_EPISODE_BLOCK = re.compile(r"\{[^{}]*id_episode[^{}]*\}")
_EPISODE_ID = re.compile(r"id_episode\s*:\s*['\"]?(\d+)")
_EPISODE_SEASON = re.compile(r"\bseason\s*:\s*['\"]?(\d+)")
_EPISODE_NUMBER = re.compile(r"\bepisode\s*:\s*['\"]?(\d+)")
_QUALITY = re.compile(r"(\d{3,4})")
_IMDB_PREFIX = re.compile(r"^(\d{7,8})-")


def _get(url: str, *, json_body: bool = False) -> Any:
    cancel.check()
    try:
        response = get(url, headers=_HEADERS, timeout=_TIMEOUT)
    except Exception:  # noqa: BLE001 - red caída o URL rota: sin resultado
        cancel.check()
        return {} if json_body else ""
    if response.status_code != 200:
        return {} if json_body else ""
    if json_body:
        try:
            return response.json()
        except ValueError:
            return {}
    return response.text or ""


def parse_search(payload: Any, kind: str) -> List[Dict[str, Any]]:
    """[(id, slug, title, year)] de la respuesta de `do-search`."""
    rows = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    key = "id_show" if kind == "shows" else "id_movie"
    out: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        slug = str(row.get("slug") or "").strip().strip("/")
        ident = row.get(key)
        if not slug or not ident:
            continue
        found = _IMDB_PREFIX.match(slug)
        year = row.get("year")
        out.append(
            {
                "id": str(ident),
                "slug": slug,
                "title": str(row.get("title") or "").strip(),
                "year": int(year) if str(year or "").isdigit() else None,
                "imdb": found.group(1) if found else "",
            }
        )
    return out


def parse_storage(html: str) -> Dict[str, Any]:
    """`{id, hash, expires, episodes: [(season, episode, id_episode)]}`.

    El bloque llega dentro de un `<script>` con comillas simples o dobles según
    el campo, así que se parsea por trozos y no como JSON.
    """
    match = _STORAGE.search(html or "")
    if not match:
        return {}
    block = html[match.start() : match.start() + 400_000]
    hash_match = _HASH.search(block)
    expires = _EXPIRES.search(block)
    ident = _JSON_ID.search(block)
    if not hash_match or not expires or not ident:
        return {}
    episodes = []
    for entry in _EPISODE_BLOCK.finditer(block):
        part = entry.group(0)
        found_id = _EPISODE_ID.search(part)
        found_season = _EPISODE_SEASON.search(part)
        found_number = _EPISODE_NUMBER.search(part)
        if found_id and found_season and found_number:
            episodes.append(
                (int(found_season.group(1)), int(found_number.group(1)), int(found_id.group(1)))
            )
    return {
        "id": ident.group(1),
        "hash": hash_match.group(1),
        "expires": expires.group(1),
        "episodes": episodes,
    }


def episode_id(storage: Dict[str, Any], season: int, episode: int) -> Optional[str]:
    """`id_episode` de la temporada/capítulo pedidos (o None si no está)."""
    for found_season, found_episode, found_id in storage.get("episodes") or ():
        if found_season == int(season) and found_episode == int(episode):
            return str(found_id)
    return None


def best_streams(payload: Any) -> List[str]:
    """URLs del manifiesto, de mejor a peor calidad (`1080p`, `720`…)."""
    streams = payload.get("streams") if isinstance(payload, dict) else None
    if not isinstance(streams, dict):
        return []
    found = []
    for quality, url in streams.items():
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        number = _QUALITY.search(str(quality))
        found.append((int(number.group(1)) if number else 0, url))
    found.sort(key=lambda item: -item[0])
    return list(dict.fromkeys(url for _quality, url in found))


def _imdb_of(content_id: str, is_tv: bool) -> str:
    try:
        from streams import tmdb_metadata

        data = tmdb_metadata.details(str(content_id), "tv" if is_tv else "movie") or {}
        return str(data.get("imdb_id") or "").strip().lower()
    except Exception:  # noqa: BLE001 - sin TMDB se sigue por título
        return ""


def _title_words(text: str) -> set:
    return {word for word in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(word) > 1}


def _pick(rows: List[Dict[str, Any]], titles, imdb: str) -> Optional[Dict[str, Any]]:
    """Ficha exacta: primero por IMDb del slug, luego título + año (±1).

    El título del resultado tiene que estar formado por las mismas palabras: no
    se acepta "Fight Club" para otra entrega ni un spin-off con palabras de más.
    """
    want = re.sub(r"^tt", "", (imdb or "").lower())
    if want:
        for row in rows:
            if row.get("imdb") == want:
                return row
    year = getattr(titles, "year", None)
    variants = [_title_words(title) for title in titles or ()]
    for row in rows:
        if not row.get("title"):
            continue
        if year and row.get("year") and abs(int(row["year"]) - int(year)) > 1:
            continue
        found = _title_words(row["title"])
        if found and any(found == variant for variant in variants):
            return row
    return None


class LookMovieProvider(BaseProvider):
    name = "lookmovie"
    langs = ("en",)

    def resolve_movie(self, content_id: str):
        return self._resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1):
        return self._resolve(content_id, is_tv=True, season=int(season or 1), episode=int(episode or 1))

    def _resolve(self, content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1):
        titles = self.titles(content_id, is_tv=is_tv)
        if not titles:
            return empty_result(self.name, error="lookmovie_needs_title")
        kind = "shows" if is_tv else "movies"
        imdb = _imdb_of(content_id, is_tv)

        rows: List[Dict[str, Any]] = []
        found: Optional[Dict[str, Any]] = None
        for query in search_queries(titles, limit=3):
            rows = parse_search(_get(_SEARCH.format(kind=kind, query=quote(query)), json_body=True), kind)
            found = _pick(rows, titles, imdb)
            if found:
                break
        if not found:
            return empty_result(self.name, error="lookmovie_not_in_catalog")

        page = _PLAY.format(kind=kind, slug=found["slug"])
        storage = parse_storage(_get(page))
        if not storage:
            return empty_result(self.name, error="lookmovie_no_player", ref_url=page)

        if is_tv:
            wanted = episode_id(storage, season, episode)
            if not wanted:
                return empty_result(self.name, error="lookmovie_no_episode", ref_url=page)
            access = _ACCESS_EPISODE.format(id=wanted, hash=storage["hash"], exp=storage["expires"])
        else:
            access = _ACCESS_MOVIE.format(id=storage["id"], hash=storage["hash"], exp=storage["expires"])

        payload = _get(access, json_body=True)
        urls = best_streams(payload)
        if not urls:
            return empty_result(self.name, error="lookmovie_no_stream", ref_url=page)
        # El CDN rota de subdominio por título (srv329.<palabra>.shop): el proxy
        # necesita conocerlo para el respaldo cuando el navegador no va directo.
        try:
            from streams.hls_local import trust_host

            for url in urls:
                trust_host(url)
        except Exception:  # noqa: BLE001 - sin proxy se sigue sirviendo directo
            pass
        label = f"s{season:02d}e{episode:02d}" if is_tv else "movie"
        print(f"[LOOKMOVIE] {label} {found['slug'][:40]} ok={len(urls)}", flush=True)
        return ok_result(
            self.name, urls[0], stream_type="hls", candidates=urls,
            heights={url: label for label, url in payload["streams"].items() if isinstance(url, str)},
        )
