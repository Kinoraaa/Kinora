"""
Provider ES: PoseidónHD (poseidonhd2.co) — películas en latino, por TMDB id.

Flujo verificado (live 2026-11):
  1) La ficha se resuelve SOLO por TMDB: /pelicula/{tmdb}/{slug} ignora el slug.
  2) La ficha trae N hosters como atributos `data-tr="https://player.poseidonhd2.co/player.php?h=…"`.
  3) Cada player.php devuelve una cáscara con `var url = '<embed del hoster>'`
     (streamwish, dood, filemoon… según el hoster).
  4) hosters.resolve_hoster_url(embed) → m3u8/mp4.

Series: la ruta del episodio que publica su __NEXT_DATA__
(`series/{tmdb}/{slug}/seasons/{s}/episodes/{e}`) responde 404 en el sitio, así que
este provider solo cubre películas (`poseidonhd_tv_unsupported`).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery
from streams.http_client import browser_headers
from streams.providers.hosters import looks_like_stream, resolve_hoster_url

_SITE = "https://www.poseidonhd2.co"
_TIMEOUT = 18
# El slug de la URL no se valida en el servidor: cualquiera sirve.
_SLUG = "pelicula"


def _headers(ref: str = "") -> Dict[str, str]:
    h = browser_headers()
    h["Accept-Language"] = "es-419,es;q=0.9,en;q=0.6"
    h["Referer"] = ref or _SITE + "/"
    return h


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(_headers())
    return s


def _get(sess: requests.Session, url: str, ref: str) -> str:
    try:
        r = sess.get(url, headers=_headers(ref), timeout=_TIMEOUT)
        if r.status_code != 200:
            return ""
        return r.text or ""
    except Exception as exc:  # noqa: BLE001
        print(f"[POSEIDONHD] get fail {url[:70]}: {exc}", flush=True)
        return ""


def _players(html: str) -> List[str]:
    return list(dict.fromkeys(re.findall(r'data-tr="([^"]+)"', html or "")))


def _embed(player_html: str) -> Optional[str]:
    """player.php sólo trae la URL del hoster en un var."""
    for pat in (
        r"var\s+url\s*=\s*'([^']+)'",
        r'var\s+url\s*=\s*"([^"]+)"',
        r"location\.href\s*=\s*'([^']+)'",
        r"window\.location\s*=\s*'([^']+)'",
    ):
        m = re.search(pat, player_html or "")
        if m and m.group(1).startswith("http"):
            return m.group(1).strip()
    return None


def _resolve(content_id: str) -> Dict[str, Any]:
    cid = (content_id or "").strip()
    if not cid.isdigit():
        return empty_result("poseidonhd", error="poseidonhd_needs_tmdb")

    print(f"[POSEIDONHD] resolve movie tmdb={cid}", flush=True)
    sess = _session()
    ficha = f"{_SITE}/{_SLUG}/{cid}/{_SLUG}"
    html = _get(sess, ficha, _SITE + "/")
    if not html:
        return empty_result("poseidonhd", error="poseidonhd_not_found", ref_url=ficha)

    players = _players(html)
    if not players:
        return empty_result("poseidonhd", error="poseidonhd_no_players", ref_url=ficha)
    print(f"[POSEIDONHD] players={len(players)}", flush=True)

    cookies = sess.cookies.copy()
    sess.close()

    def lookup(player):
        with _session() as connection:
            connection.cookies.update(cookies)
            embed = _embed(_get(connection, player, ficha))
        if not embed:
            return []
        if looks_like_stream(embed):
            return [embed]
        try:
            found = resolve_hoster_url(embed, referer=_SITE + "/")
        except Exception:
            return []
        return list(dict.fromkeys(url for url in found or [] if looks_like_stream(url)))

    streams = discovery.first(lookup, players[:8]) or []
    if not streams:
        return empty_result("poseidonhd", error="poseidonhd_no_stream", ref_url=ficha)
    low = streams[0].lower().split("?")[0]
    return ok_result(
        "poseidonhd",
        streams[0],
        stream_type="mp4" if low.endswith(".mp4") else "hls",
        candidates=streams,
        ref_url=ficha,
    )


class PoseidonHdProvider(BaseProvider):
    name = "poseidonhd"
    langs = ("es",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return empty_result("poseidonhd", error="poseidonhd_tv_unsupported")
