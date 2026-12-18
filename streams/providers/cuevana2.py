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
from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery
from streams.providers.hosters import resolve_hoster_url
from streams.title_match import search_queries

_BASE = "https://www.cuevana2.lat"
_PLAYER_HOST = "player.cuevana2.lat"
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_URL = re.compile(r"""https?://[^\s"'<>\\]+""")
_EMBED_PATH = re.compile(r"^/(?:e|embed|v|d|f)/|^/embed-", re.I)
_NOT_HOSTER = ("yandex.", "adangle.", "google", "cloudflare", "jsdelivr", _PLAYER_HOST, "cuevana2.lat")

# Idioma de audio pedido → grupo de servidores del sitio.
_GROUPS = {
    "es-MX": ("latino",),
    "es": ("latino",),
    "es-ES": ("spanish",),
    "en": ("english",),
    "sub": ("english", "japanese"),
}
_HOSTER_ORDER = ("streamwish", "vidhide", "voesx", "vidara", "doodstream")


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
    groups = (entry or {}).get("players") or {}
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

    def _fetch(self, url, ref=""):
        try:
            request = self.get(url, headers={"Referer": ref or _BASE + "/"}, allow_redirects=False)
            with closing(request) as response:
                return (response.text or "") if response.status_code == 200 else ""
        except Exception:
            cancel.check()
            return ""

    def _find(self, content_id, is_tv):
        kind = "series/" if is_tv else "movies/"
        titles = self.titles(content_id, is_tv=is_tv)

        def search(query):
            props = _page_props(self._fetch(f"{_BASE}/search?q={quote(query)}"))
            for item in ((props.get("results") or {}).get("data") or []):
                slug = ((item.get("url") or {}).get("slug") or "")
                if str(item.get("TMDbId")) == str(content_id) and slug.startswith(kind):
                    return (item.get("slug") or {}).get("name") or slug.rsplit("/", 1)[-1]
            return None

        return discovery.first(search, search_queries(titles, limit=3)) if titles else None

    def _resolve(self, page, entry):
        lang = cancel.audio_language.get()
        players = _players(entry, lang)
        if not players:
            return empty_result(self.name, error="cuevana2_no_lang", ref_url=page)

        def try_player(player):
            embed = _hoster_url(self._fetch(player["result"], page))
            if not embed:
                return None
            return resolve_hoster_url(embed, referer=f"https://{_PLAYER_HOST}/") or None

        streams = discovery.first(try_player, players[:5])
        if not streams:
            return empty_result(self.name, error="cuevana2_no_stream", ref_url=page)
        streams = list(dict.fromkeys(streams))
        print(f"[CUEVANA2] OK lang={lang} {len(streams)} streams", flush=True)
        return ok_result(self.name, streams[0], candidates=streams, ref_url=page)

    def resolve_movie(self, content_id):
        slug = self._find(content_id, is_tv=False)
        if not slug:
            return empty_result(self.name, error="not_in_catalog")
        page = f"{_BASE}/pelicula/{slug}"
        post = _page_props(self._fetch(page)).get("post") or {}
        if str(post.get("TMDbId")) != str(content_id):
            return empty_result(self.name, error="cuevana2_mismatch", ref_url=page)
        return self._resolve(page, post)

    def resolve_tv(self, content_id, season=1, episode=1):
        slug = self._find(content_id, is_tv=True)
        if not slug:
            return empty_result(self.name, error="not_in_catalog")
        page = f"{_BASE}/episodio/{slug}-{int(season)}x{int(episode)}"
        props = _page_props(self._fetch(page))
        if str((props.get("serie") or {}).get("TMDbId")) != str(content_id):
            return empty_result(self.name, error="episode_not_found", ref_url=page)
        return self._resolve(page, props.get("episode") or {})
