"""Películas en inglés del catálogo público de 1Movies con servidor Vidmoly."""

import json
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit

from streams import guarded_requests as requests

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.content_guard import tmdb_imdb
from streams.hls_local import trust_host
from streams.title_match import pick_search_result, titles_for

_CATALOG = "https://1movies.stream"
_TIMEOUT = 4
_MOVIE_LINK = re.compile(r"""href\s*=\s*['"](?:https://1movies\.stream)?(/watch-movie/([a-z0-9-]+)-watch-online/)['"]""", re.I)
_SCHEMA = re.compile(r"""<script\b[^>]*\btype=['"]application/ld\+json['"][^>]*>(.*?)</script>""", re.I | re.S)
_EMBED_PATH = re.compile(r"/embed-[a-z0-9]+\.html")
_TITLE = re.compile(r"<title>\s*(tt\d+)\s*</title>", re.I)
_SOURCE = re.compile(r"""\bsources\s*:\s*\[\s*\{\s*file\s*:\s*(['"])(https://[^'"\s<>]+)\1""")


class _PlayerIdentifier(HTMLParser):
    def __init__(self):
        super().__init__()
        self.value = ""

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        token = fields.get("data-token")
        if not token or len(token) > 2048:
            return
        if fields.get("id") == "main-wrapper" or (
            not self.value and "watch_block" in (fields.get("class") or "").split()
        ):
            self.value = token


def _movie_page(session, path, titles):
    cancel.check()
    with session.get(_CATALOG + path, timeout=_TIMEOUT, allow_redirects=False) as response:
        if response.status_code != 200:
            return None
        body = response.text
    for schema in _SCHEMA.findall(body):
        try:
            movie = json.loads(schema)
        except ValueError:
            continue
        if not isinstance(movie, dict) or movie.get("@type") != "Movie":
            continue
        name = movie.get("name")
        year = str(movie.get("datePublished") or "")[:4]
        if not isinstance(name, str) or not re.fullmatch(r"[0-9]{4}", year):
            continue
        if not pick_search_result(titles, [f"{name}-{year}"]):
            continue
        player = _PlayerIdentifier()
        player.feed(body)
        return player.value, str(movie.get("inLanguage") or "").lower().split("-")[0]
    return None


def _find_movie(session, titles):
    original = titles.original_title or titles[0]
    slug = re.sub(r"[^a-z0-9]+", "-", original.lower()).strip("-")
    path = f"/watch-movie/{slug}-{titles.year}-watch-online/"
    match = _movie_page(session, path, titles)
    if match is not None:
        return path, match

    # El buscador encuentra mejor la parte principal que el título con subtítulo.
    keyword = re.split(r"[:!?]", original, maxsplit=1)[0].strip() or original
    cancel.check()
    with session.get(f"{_CATALOG}/search", params={"keyword": keyword}, timeout=_TIMEOUT, allow_redirects=False) as response:
        if response.status_code != 200:
            return None
        paths = {slug: href for href, slug in _MOVIE_LINK.findall(response.text) if href != path}
    best = pick_search_result(titles, list(paths))
    if best:
        match = _movie_page(session, paths[best], titles)
        if match is not None:
            return paths[best], match
    return None


def _vidmoly_embed(session, path, player_id):
    cancel.check()
    with session.post(
        f"{_CATALOG}/ajax/ajax.php",
        files={"players": (None, player_id)},
        headers={"Referer": _CATALOG + path, "Accept": "application/json"},
        timeout=_TIMEOUT,
        allow_redirects=False,
    ) as response:
        if response.status_code != 200:
            return ""
        servers = response.json()
    for server in servers if isinstance(servers, list) else [servers]:
        if not isinstance(server, dict) or str(server.get("name") or "").lower() != "vidmoly":
            continue
        link = urlsplit(str(server.get("link") or ""))
        if link.scheme == "https" and link.netloc == "kaembed.net" and _EMBED_PATH.fullmatch(link.path):
            return link.geturl()
    return ""


class VidmolyProvider(BaseProvider):
    name = "vidmoly"
    langs = ("en",)

    def resolve_movie(self, content_id: str):
        titles = titles_for(content_id, is_tv=False)
        if not titles or not titles.year:
            return empty_result(self.name, error="vidmoly_needs_title")
        with requests.Session() as session:
            match = _find_movie(session, titles)
            if not match:
                return empty_result(self.name, error="vidmoly_not_in_catalog")
            path, (player_id, language) = match
            if language != "en" or not player_id:
                return empty_result(self.name, error="vidmoly_no_stream_for_lang")
            embed = _vidmoly_embed(session, path, player_id)
            if not embed:
                return empty_result(self.name, error="vidmoly_no_embed")
            cancel.check()
            with session.get(embed, timeout=_TIMEOUT, allow_redirects=False) as response:
                if response.status_code != 200:
                    return empty_result(self.name, error=f"vidmoly_http_{response.status_code}")
                page = response.text

        title = _TITLE.search(page)
        if not title or title.group(1) != tmdb_imdb(content_id):
            return empty_result(self.name, error="title_mismatch")
        source = _SOURCE.search(page)
        if not source:
            return empty_result(self.name, error="vidmoly_no_stream")

        url = unescape(source.group(2))
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.netloc != host or not host.endswith(".vmpx.online") or not parts.path.endswith(".m3u8"):
            return empty_result(self.name, error="vidmoly_no_stream")

        trust_host(host)
        return ok_result(self.name, url, stream_type="hls", ref_url=embed)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1):
        return empty_result(self.name, error="vidmoly_tv_unsupported")
