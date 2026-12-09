"""Proveedor por IMDb para películas y episodios de PelisSeriesHoy."""

import re

from streams import tmdb_metadata
from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery
from streams.providers.hosters_scrape_extra import PELISSER_HOST, resolve_pelisser_proxy

_BASE = f"https://{PELISSER_HOST}"
_IMDB_ID = re.compile(r"tt[0-9]+")


class PelisSeriesHoyProvider(BaseProvider):
    name = "pelisserieshoy"
    langs = ("es",)

    def _resolve(self, content_id, *, kind, suffixes):
        content_id = str(content_id or "").strip()
        imdb = content_id
        if content_id.isascii() and content_id.isdecimal():
            imdb = tmdb_metadata.details(content_id, kind).get("imdb_id") or ""
        if not isinstance(imdb, str) or not _IMDB_ID.fullmatch(imdb):
            return empty_result(self.name, error="needs_imdb")

        def lookup(suffix):
            page = f"{_BASE}/f/{imdb}{suffix}"
            candidates = resolve_pelisser_proxy(page)
            if candidates:
                return ok_result(self.name, candidates[0], stream_type="hls",
                                 candidates=candidates, ref_url=page)
            return None

        return discovery.first(lookup, dict.fromkeys(suffixes), limit=2) or empty_result(
            self.name, error="no_sources", ref_url=_BASE + "/"
        )

    def resolve_movie(self, content_id):
        return self._resolve(content_id, kind="movie", suffixes=("",))

    def resolve_tv(self, content_id, season=1, episode=1):
        return self._resolve(content_id, kind="tv", suffixes=(
            f"-{season}x{episode}", f"-{season}x{episode:02d}",
        ))
