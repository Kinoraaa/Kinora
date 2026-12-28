"""Proveedor por IMDb para películas y episodios de PelisSeriesHoy.

El reproductor histórico (player.pelisserieshoy.com) responde Cloudflare 403
desde la VM. El mismo catálogo sigue servido por los espejos del ecosistema
(pelismart.mov / pelispedia.mov, páginas /vidurl/ con dataLink cifrado), que
resuelve el módulo embed69. Se usa ese espejo como vía principal.
"""
import re

from streams import tmdb_metadata
from streams.base import BaseProvider, empty_result, ok_result

_IMDB_ID = re.compile(r"tt[0-9]+")


class PelisSeriesHoyProvider(BaseProvider):
    name = "pelisserieshoy"
    langs = ("es-MX", "es-ES", "sub")

    def _resolve(self, content_id, *, kind, season=1, episode=1):
        content_id = str(content_id or "").strip()
        imdb = content_id
        if content_id.isascii() and content_id.isdecimal():
            imdb = tmdb_metadata.details(content_id, kind).get("imdb_id") or ""
        if not isinstance(imdb, str) or not _IMDB_ID.fullmatch(imdb):
            return empty_result(self.name, error="needs_imdb")

        try:
            from streams.providers.embed69 import _resolve as resolve_embed69

            if kind == "tv":
                res = resolve_embed69(imdb, int(season), int(episode))
            else:
                res = resolve_embed69(imdb)
        except Exception as exc:  # noqa: BLE001
            print(f"[PELISSERIESHOY] mirror fail: {type(exc).__name__}: {exc}", flush=True)
            res = {}

        if res.get("stream_url"):
            return ok_result(
                self.name,
                res["stream_url"],
                stream_type=res.get("stream_type") or "hls",
                candidates=res.get("candidates") or [res["stream_url"]],
                ref_url=res.get("ref_url") or "https://pelismart.mov/",
            )
        return empty_result(
            self.name,
            error=res.get("error") or "no_sources",
            ref_url=res.get("ref_url") or "https://pelismart.mov/",
        )

    def resolve_movie(self, content_id):
        return self._resolve(content_id, kind="movie")

    def resolve_tv(self, content_id, season=1, episode=1):
        return self._resolve(
            content_id, kind="tv", season=int(season or 1), episode=int(episode or 1)
        )
