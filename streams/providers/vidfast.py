"""
Provider EN: VidFast (vidfast.vc).

Estado (dic-2026): el flujo «stage» de enc-dec quedó atrás. El sitio pasó a un
reproductor ejecutado en una máquina virtual ofuscada (`/_protection/v3/…`,
`POST /<token>/a/vm-key-v2`): la página entrega el token `"en":"…"` y el
reproductor pide la URL del manifiesto con un POST de un solo uso. Repetirlo
desde el servidor devuelve 409, y la ruta vieja `/p/muh/…` contesta 404, así que
no hay forma de sacar el m3u8 con un cliente HTTP.

Lo que sí se puede: la ficha no manda `X-Frame-Options` ni CSP y su CDN sólo
exige `Referer: https://vidfast.vc/`, así que se ofrece el reproductor oficial
como iframe (misma vía que vimeos/byse, ver `streams/iframes.py`). Para que la
cadena lo use hay que activar `STREAM_EXPERIMENTAL_PROVIDERS=vidfast` y
`STREAM_IFRAME_FALLBACK=1`.
"""
from __future__ import annotations

from typing import Any, Dict

from streams.base import BaseProvider, empty_result, ok_result
from streams.providers import vidstage

_BASE = "https://vidfast.vc"
_TAG = "vidfast"
_TIMEOUT = 22.0


def _resolve(
    tmdb: str,
    *,
    season: int = 1,
    episode: int = 1,
    is_tv: bool = False,
) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[VIDFAST] resolve {label}", flush=True)
    urls, error = vidstage.fetch(
        _BASE, _TAG, tmdb, is_tv=is_tv, season=season, episode=episode
    )
    if not urls:
        # Sin stream directo posible: queda el reproductor oficial en iframe.
        from streams.providers.henaojara import with_iframes

        page = vidstage.page_url(_BASE, tmdb, is_tv=is_tv, season=season, episode=episode)
        return with_iframes(
            empty_result("vidfast", error=error or "vidfast_no_streams", ref_url=_BASE + "/"),
            [page.rstrip("/")],
            _BASE + "/",
        )
    return ok_result(
        "vidfast",
        urls[0],
        stream_type="hls",
        candidates=urls,
        ref_url=_BASE + "/",
    )


class VidFastProvider(BaseProvider):
    name = "vidfast"
    langs = ("en",)
    lookup_timeout = _TIMEOUT

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidfast_needs_tmdb", ref_url=_BASE + "/")
        return _resolve(tmdb)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="vidfast_needs_tmdb", ref_url=_BASE + "/")
        return _resolve(tmdb, season=season, episode=episode, is_tv=True)
