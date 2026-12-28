"""Proveedor de series SmartPelis con audio latino."""

import re
from contextlib import closing
from html import unescape
from urllib.parse import quote, urljoin

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery
from streams.providers.hosters import FASTREAM_MIRRORS, resolve_hoster_url
from streams.providers.hosters_scrape_extra import https_url
from streams.title_match import _fold, pick_search_result, search_queries
from streams.tmdb_metadata import details

_BASE = "https://smartpelis.tv"
_SERIES_LINK = re.compile(r"""href=["']([^"']*/series?/[^"']+)["']""", re.I)
_IFRAME = re.compile(r"""<iframe\b[^>]*\bsrc=["']([^"']+)["']""", re.I)


def _catalog_url(value, prefix):
    url = urljoin(_BASE, unescape(value))
    parsed = https_url(url)
    if parsed and parsed.hostname == "smartpelis.tv" and parsed.path.startswith(prefix):
        return url
    return ""


def _find_series(fetch, titles):
    def search(query):
        html = fetch(f"{_BASE}/?s={quote(query)}")
        urls = [_catalog_url(match.group(1), ("/serie/", "/series/"))
                for match in _SERIES_LINK.finditer(html)]
        return pick_search_result(titles, [url for url in urls if url])

    return discovery.first(search, search_queries(titles, limit=3)) or _guess_series(fetch, titles)


def _guess_series(fetch, titles):
    """El buscador responde 403 a IPs de datacenter, pero las fichas no:
    probar la URL que sale del título y validarla igual de estricto."""
    tried = set()
    for title in list(titles)[:4]:
        slug = "-".join(re.findall(r"[a-z0-9]+", _fold(title)))
        if not slug or slug in tried:
            continue
        tried.add(slug)
        url = f"{_BASE}/serie/{slug}/"
        if pick_search_result(titles, [url]) and "/capitulo/" in fetch(url):
            return url
    return None


def _episode_pages(fetch, series, season, episode):
    slug = https_url(series).path.rstrip("/").rsplit("/", 1)[-1]
    ending = f"-temporada-{season}-capitulo-{episode}"
    links = re.findall(r"""href=["']([^"']+)["']""", fetch(series))
    pages = []
    for link in links:
        url = _catalog_url(link, "/capitulo/")
        if url and https_url(url).path.rstrip("/").endswith(ending):
            pages.append(url)
    return list(dict.fromkeys([*pages[:3], f"{_BASE}/capitulo/{slug}{ending}/"]))


def _spanish_original(content_id):
    try:
        info = details(str(content_id), "tv")
    except Exception:
        cancel.check()
        return False
    return info.get("original_language") == "es" or "ES" in (info.get("origin_country") or [])


def _fastream(url):
    parsed = https_url(url)
    return bool(parsed and any(parsed.hostname == host or parsed.hostname.endswith("." + host)
                               for host in FASTREAM_MIRRORS))


class SmartPelisProvider(BaseProvider):
    name = "smartpelis"
    langs = ("es-MX", "es-ES")

    def _fetch(self, url, ref=""):
        try:
            request = self.get(url, headers={"Referer": ref or _BASE + "/"}, allow_redirects=False)
            with closing(request) as response:
                return unescape(response.text or "") if response.status_code == 200 else ""
        except Exception:
            cancel.check()
            return ""

    def resolve_movie(self, content_id):
        return empty_result(self.name, error="smartpelis_tv_only")

    def resolve_tv(self, content_id, season=1, episode=1):
        # El catálogo es latino; en Castellano solo sirve si la serie es española
        # (su único audio es el original).
        lang = cancel.audio_language.get()
        # Fuera del español no tiene nada: antes devolvía el latino para cualquier idioma.
        if lang not in ("es", "es-MX", "es-ES"):
            return empty_result(self.name, error="smartpelis_latino_only")
        if lang == "es-ES" and not _spanish_original(content_id):
            return empty_result(self.name, error="smartpelis_latino_only")
        titles = self.titles(content_id, is_tv=True)
        if not titles:
            return empty_result(self.name, error="smartpelis_needs_title")
        series = _find_series(self._fetch, titles)
        if not series:
            return empty_result(self.name, error="not_in_catalog")

        def try_episode(page):
            html = self._fetch(page, series)
            pairs = re.findall(r"trembed=(\d+)&trid=(\d+)", html)
            if not pairs:
                post = re.search(r"\btrid=(\d+)", html)
                if not post:
                    return None
                indexes = dict.fromkeys(re.findall(r"\btrembed=(\d+)", html) or ("0", "1", "2"))
                pairs = [(index, post.group(1)) for index in indexes]

            def try_embed(pair):
                index, post_id = pair
                embed = f"{_BASE}/?trembed={index}&trid={post_id}&trtype=2"
                for found in _IFRAME.finditer(self._fetch(embed, page)):
                    hoster = urljoin(embed, found.group(1))
                    if not _fastream(hoster):
                        continue
                    candidates = [url for url in resolve_hoster_url(hoster, referer=page) if _fastream(url)]
                    if candidates:
                        return candidates
                return None

            candidates = discovery.first(try_embed, list(dict.fromkeys(pairs))[:6])
            if candidates:
                return ok_result(self.name, candidates[0], candidates=candidates, ref_url=page)
            return None

        return discovery.first(try_episode, _episode_pages(self._fetch, series, season, episode), limit=2) or (
            empty_result(self.name, error="no_sources", ref_url=series)
        )
