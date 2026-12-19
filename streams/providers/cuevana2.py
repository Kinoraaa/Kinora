"""Cuevana2 (cuevana2.lat): catálogo Next.js con servidores agrupados por idioma.

1) GET /search?q=<título>  → __NEXT_DATA__.results.data[] con TMDbId exacto.
2) Película: /pelicula/<slug>  (pageProps.post)
   Episodio: /episodio/<slug>-<S>x<E>  (pageProps.episode)
3) players = {latino, spanish, english, japanese}: cada uno es un
   player.cuevana2.lat/player.php?h=… que contiene el embed del hoster
   (voe, streamwish, vidhide, vidara, dood) → resolve_hoster_url.

El emparejamiento es por TMDbId, no por texto: no confunde títulos parecidos.
"""
import json
import re
from contextlib import closing
from html import unescape
from urllib.parse import quote, urlparse

from streams import cancel
from streams.base import BaseProvider, empty_result, guess_stream_type, ok_result
from streams.concurrent_lookup import discovery
from streams.providers.hosters import resolve_hoster_url
from streams.title_match import search_queries

_BASE = "https://www.cuevana2.lat"
_PLAYER_HOST = "player.cuevana2.lat"
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_URL = re.compile(r"""https?://[^\s"'<>\\]+""")
_EMBED_PATH = re.compile(r"^/(?:e|embed|v|d|f)/|^/embed-", re.I)
# "cuevana" cubre el player y la web de cada mirror (player.cuevana2.lat, player.cuevana3.eu…).
_NOT_HOSTER = ("yandex.", "adangle.", "google", "cloudflare", "jsdelivr", "cuevana")

# Idioma de audio pedido → grupo de servidores del sitio.
_GROUPS = {
    "es-MX": ("latino",),
    "es": ("latino",),
    "es-ES": ("spanish",),
    "en": ("english",),
    "sub": ("english", "japanese"),
}
_HOSTER_ORDER = ("streamwish", "vidhide", "voesx", "vidara", "doodstream")
_ENOUGH_PLAYERS = 3


def _page_props(html):
    match = _NEXT_DATA.search(html or "")
    if not match:
        return {}
    try:
        return (json.loads(match.group(1)).get("props") or {}).get("pageProps") or {}
    except ValueError:
        return {}


def _hoster_url(html):
    for found in _URL.finditer(unescape(html or "")):
        url = found.group(0).replace("\\/", "/")
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host and not any(bad in host for bad in _NOT_HOSTER) and _EMBED_PATH.search(parsed.path or ""):
            return url
    return ""


def _players(entry, lang):
    # cuevana2 los llama "players"; cuevana3.eu, "videos". Mismo formato.
    groups = (entry or {}).get("players") or (entry or {}).get("videos") or {}
    found = []
    # Idioma sin grupo propio (fr/de/pt…): nada. Antes caía al latino y
    # servía audio en español a quien pedía otro idioma.
    for group in _GROUPS.get(lang, ()):
        found.extend(p for p in groups.get(group) or [] if isinstance(p, dict) and p.get("result"))

    def rank(player):
        name = str(player.get("cyberlocker") or "").lower()
        return _HOSTER_ORDER.index(name) if name in _HOSTER_ORDER else len(_HOSTER_ORDER)

    return sorted(found, key=rank)


class Cuevana2Provider(BaseProvider):
    name = "cuevana2"
    langs = ("es-MX", "es-ES", "en", "ja")
    base = _BASE
    player_host = _PLAYER_HOST

    def _fetch(self, url, ref=""):
        try:
            request = self.get(url, headers={"Referer": ref or self.base + "/"}, allow_redirects=False)
            with closing(request) as response:
                return (response.text or "") if response.status_code == 200 else ""
        except Exception:
            cancel.check()
            return ""

    # --- Lo que cambia entre mirrors de la misma plataforma Next.js ---------
    def _search_items(self, props):
        return (props.get("results") or {}).get("data") or []

    def _movie_page(self, slug):
        return f"{self.base}/pelicula/{slug}"

    def _movie_entry(self, props):
        return props.get("post") or {}

    def _episode_page(self, slug, season, episode):
        return f"{self.base}/episodio/{slug}-{int(season)}x{int(episode)}"

    # -------------------------------------------------------------------------
    def _find(self, content_id, is_tv):
        kind = "series/" if is_tv else "movies/"
        titles = self.titles(content_id, is_tv=is_tv)

        def search(query):
            props = _page_props(self._fetch(f"{self.base}/search?q={quote(query)}"))
            for item in self._search_items(props):
                slug = ((item.get("url") or {}).get("slug") or "")
                if str(item.get("TMDbId")) == str(content_id) and slug.startswith(kind):
                    return (item.get("slug") or {}).get("name") or slug.rsplit("/", 1)[-1]
            return None

        return discovery.first(search, search_queries(titles, limit=3)) if titles else None

    def _resolve(self, page, entry):
        lang = cancel.audio_language.get()
        players = _players(entry, lang)
        if not players:
            return empty_result(self.name, error=f"{self.name}_no_lang", ref_url=page)

        def try_player(player):
            embed = _hoster_url(self._fetch(player["result"], page))
            if not embed:
                return None
            return resolve_hoster_url(embed, referer=f"https://{self.player_host}/") or None

        # Junta hasta _ENOUGH_PLAYERS servidores en vez de quedarse con el primero:
        # si ese enlace está caído, el registro valida el siguiente candidato.
        resolved = {}
        with closing(discovery.results(lambda player: (player, try_player(player)), players[:5])) as results:
            for player, found in results:
                if found:
                    resolved[id(player)] = found
                    if len(resolved) >= _ENOUGH_PLAYERS:
                        break
        ordered = [url for player in players[:5] for url in resolved.get(id(player), [])]
        if not ordered:
            return empty_result(self.name, error=f"{self.name}_no_stream", ref_url=page)
        # El registro valida todos los candidatos con un solo tipo (el del primero).
        kind = guess_stream_type(ordered[0])
        streams = list(dict.fromkeys(url for url in ordered if guess_stream_type(url) == kind))
        print(f"[{self.name.upper()}] OK lang={lang} {len(streams)} streams de {len(resolved)} servidores", flush=True)
        return ok_result(self.name, streams[0], stream_type=kind, candidates=streams, ref_url=page)

    def resolve_movie(self, content_id):
        slug = self._find(content_id, is_tv=False)
        if not slug:
            return empty_result(self.name, error="not_in_catalog")
        page = self._movie_page(slug)
        post = self._movie_entry(_page_props(self._fetch(page)))
        if str(post.get("TMDbId")) != str(content_id):
            return empty_result(self.name, error=f"{self.name}_mismatch", ref_url=page)
        return self._resolve(page, post)

    def resolve_tv(self, content_id, season=1, episode=1):
        slug = self._find(content_id, is_tv=True)
        if not slug:
            return empty_result(self.name, error="not_in_catalog")
        page = self._episode_page(slug, season, episode)
        props = _page_props(self._fetch(page))
        if str((props.get("serie") or {}).get("TMDbId")) != str(content_id):
            return empty_result(self.name, error="episode_not_found", ref_url=page)
        return self._resolve(page, props.get("episode") or {})


class Cuevana3Provider(Cuevana2Provider):
    """cuevana3.eu (wv3.): la misma plataforma que cuevana2 con otras rutas.

    Búsqueda → pageProps.movies[] (TMDbId + url.slug "movies/…" | "series/…").
    Película /ver-pelicula/<slug> → pageProps.thisMovie.videos.
    Episodio /episodio/<slug>-temporada-S-episodio-E → pageProps.episode.videos.
    Sus enlaces son copias propias (otros IDs de VOE/streamwish que cuevana2).
    """

    name = "cuevana3"
    base = "https://wv3.cuevana3.eu"
    player_host = "player.cuevana3.eu"

    def _search_items(self, props):
        return props.get("movies") or []

    def _movie_page(self, slug):
        return f"{self.base}/ver-pelicula/{slug}"

    def _movie_entry(self, props):
        return props.get("thisMovie") or {}

    def _episode_page(self, slug, season, episode):
        return f"{self.base}/episodio/{slug}-temporada-{int(season)}-episodio-{int(episode)}"
