"""SeriesGod episode catalog with language-specific Lulu streams."""

from functools import lru_cache
from html import unescape
import re
import time
from urllib.parse import urljoin, urlsplit

from streams import guarded_requests as requests

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers
from streams.providers.hosters import resolve_lulu
from streams.title_match import pick_search_result, search_queries, titles_for


_BASE = "https://www.seriesgod.sbs"
_TIMEOUT = 4
_TABS = {"es": "mx", "es-MX": "mx", "es-ES": "es", "sub": "jp"}
_LULU_HOSTS = {"lulustream.com", "luluvdo.com", "luluvid.com"}
_HREF = re.compile(r"""\bhref=["']([^"']+)["']""", re.I)
_SERIES_PATH = re.compile(r"/ver-serie/([^/]+)/")
_HEADING = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)


def _catalog_links(html, route):
    links = dict.fromkeys(urljoin(_BASE, unescape(href)) for href in _HREF.findall(html))
    for url in links:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.netloc == "www.seriesgod.sbs":
            if not parts.query and not parts.fragment and route.fullmatch(parts.path):
                yield url


class _Blocked(Exception):
    """El sitio pide la verificación de Cloudflare: no es que falte la serie."""


def _fetch(session, url, ref, params=None):
    cancel.check()
    response = session.get(
        url, params=params, headers={"Referer": ref}, timeout=_TIMEOUT, allow_redirects=False,
    )
    if response.status_code == 403 and response.headers.get("cf-mitigated"):
        raise _Blocked
    return response.text if response.status_code == 200 else ""


def _find_episode(session, titles, season, episode):
    seen = set()
    for query in search_queries(titles, limit=3):
        search = _fetch(session, _BASE + "/", _BASE + "/", params={"s": query})
        links = list(_catalog_links(search, _SERIES_PATH))
        series_url = pick_search_result(titles, links)
        if not series_url or series_url in seen:
            continue
        seen.add(series_url)
        series_html = _fetch(session, series_url, _BASE + "/")
        heading = _HEADING.search(series_html)
        if not heading:
            continue
        heading_text = unescape(re.sub(r"<[^>]*>", "", heading[1])).strip(" |")
        if not pick_search_result(titles, [heading_text]):
            continue
        slug = urlsplit(series_url).path.rstrip("/").rsplit("/", 1)[-1]
        title_slug = re.sub(r"-(?:19|20)\d{2}$", "", slug)
        route = re.compile(rf"/ver-episode/(?:{re.escape(title_slug)}|{re.escape(slug)})-{season}x{episode}/")
        return next(_catalog_links(series_html, route), None)
    return None


def _lulu_option(html, tab):
    group = re.search(rf"""<div\b[^>]*\bid=["']embed-{tab}["'][^>]*>\s*<ul\b[^>]*>(.*?)</ul>""", html, re.I | re.S)
    if not group:
        return None
    for option, body in re.findall(r"<li\b([^>]*)>(.*?)</li>", group[1], re.I | re.S):
        if not re.search(r">\s*lulu(?:vido?|vdo|stream)\s*<", body, re.I):
            continue
        attrs = dict(re.findall(r"""\bdata-(type|post|nume)=["']([\w-]+)["']""", option))
        if attrs.get("type") == "tv" and all(attrs.get(k, "").isdigit() for k in ("post", "nume")):
            return {"action": "doo_player_ajax", **attrs}
    return None


@lru_cache(maxsize=128)
def _episode_options(content_id, season, episode, _cache_window):
    titles = titles_for(content_id, is_tv=True)
    if not titles:
        return None, {}
    with requests.Session() as session:
        session.headers.update(browser_headers())
        episode_url = _find_episode(session, titles, season, episode)
        if not episode_url:
            return None, {}
        html = _fetch(session, episode_url, _BASE + "/")
        if not html:
            raise requests.RequestException("episode page unavailable")
        options = {tab: _lulu_option(html, tab) for tab in ("mx", "es", "jp")}
    return episode_url, options


class SeriesGodProvider(BaseProvider):
    name = "seriesgod"
    langs = ("es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id):
        return empty_result(self.name, error="seriesgod_tv_only")

    def resolve_tv(self, content_id, season=1, episode=1):
        lang = cancel.audio_language.get()
        tab = _TABS.get(lang)
        if not tab:
            return empty_result(self.name, error="seriesgod_unsupported_language")
        try:
            # Las variantes de audio del episodio comparten la misma página pública.
            episode_url, options = _episode_options(
                str(content_id), int(season), int(episode), int(time.monotonic() // 60),
            )
            if not episode_url:
                return empty_result(self.name, error="episode_not_found")
            option = options.get(tab)
            if not option:
                return empty_result(self.name, error="seriesgod_no_option")
            with requests.Session() as session:
                session.headers.update(browser_headers())
                cancel.check()
                response = session.post(
                    _BASE + "/wp-admin/admin-ajax.php",
                    data=option,
                    headers={"Origin": _BASE, "Referer": episode_url, "X-Requested-With": "XMLHttpRequest"},
                    timeout=_TIMEOUT,
                    allow_redirects=False,
                )
                if response.status_code != 200:
                    return empty_result(self.name, error="seriesgod_no_embed")
                payload = response.json()
                embed = payload.get("embed_url") if isinstance(payload, dict) else None
                parts = urlsplit(embed) if isinstance(embed, str) else None
                if not parts or parts.scheme != "https" or parts.netloc not in _LULU_HOSTS:
                    return empty_result(self.name, error="seriesgod_no_embed")
                cancel.check()
                streams = resolve_lulu(embed, referer=episode_url)
        except _Blocked:
            return empty_result(self.name, error="seriesgod_blocked")
        except (requests.RequestException, ValueError):
            return empty_result(self.name, error="seriesgod_request_failed")
        if not streams:
            return empty_result(self.name, error="seriesgod_no_media")
        return ok_result(self.name, streams[0], candidates=streams, ref_url=embed)
