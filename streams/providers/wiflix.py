"""
Provider FR: Wiflix (VF / VOSTFR) — catálogo por título, sin Playwright.

El ecosistema francés no tiene capa de TMDB-id: todo es HTML con búsqueda por
título y slugs en francés. Este provider sigue el flujo verificado del sitio:

  1) Títulos TMDB con fr-FR primero (el catálogo está en francés)
  2) GET /search?keywords={title}  → fichas /watch/<slug> con <img alt>
  3) Película: GET /watch/<slug>
        <a data-src="…" class="server-item"><span>Uqload</span></a>
        + <div class="version-option" data-version="FRENCH|VOSTFR" data-url="…">
  4) Serie: GET /watch/<slug-saison-N>?language=FRENCH&episode=E
        (y, solo si VF falla, language=VOSTFR)
  5) resolve_hoster_url: uqload (JW8 empaquetado) → HLS con token, vidzy → hls2

Etiquetado de audio: cada enlace sale con `audio` = "vf" (doblado al francés)
o "vostfr" (VO subtitulada). VF va siempre primero: a la audiencia latina el
VOSTFR le suena a "el proveedor está roto" porque oye inglés.

Dominio: wiflix.tv (la familia Flemmix comparte backend; cuando sirven sin
desafío de Cloudflare se pueden sumar como bases de respaldo).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import score_query_against_slug, tmdb_titles

_BASES = ("https://www.wiflix.tv",)
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 16
# Hosts que sabemos extraer van primero; Netu/rotativos al final (no soportados).
_HOST_RANK = ("uqload", "vidzy", "fsvid", "voe", "dood", "filemoon", "vidmoly")


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
    }
    if ref:
        h["Referer"] = ref
    return h


def _get(url: str, *, ref: str = "", params: Optional[Dict[str, Any]] = None):
    try:
        return requests.get(
            url,
            headers=_headers(ref),
            params=params,
            timeout=_TIMEOUT,
            allow_redirects=True,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[WIFLIX] GET fail {url}: {exc}", flush=True)
        return None


def _audio_of(label: str) -> str:
    """FRENCH/VF/VFQ → vf (doblado). VOSTFR/VO → vostfr (subtitulada)."""
    low = (label or "").strip().lower()
    if "vost" in low or low in ("vo", "subfrench", "sub"):
        return "vostfr"
    return "vf"


def _search(title: str) -> List[Tuple[str, str]]:
    """Devuelve [(url_ficha, alt/título)] del buscador del sitio."""
    hits: List[Tuple[str, str]] = []
    for base in _BASES:
        r = _get(f"{base}/search", ref=base + "/", params={"keywords": title.strip()})
        if not r or r.status_code != 200 or len(r.text or "") < 500:
            continue
        html = r.text
        for m in re.finditer(r'data-link="(/watch/[^"]+)"', html):
            href = urljoin(base + "/", m.group(1))
            window = html[max(0, m.start() - 700): m.start()]
            alt = ""
            alts = re.findall(r'alt="([^"]*)"', window)
            if alts:
                alt = alts[-1].strip()
            hits.append((href, alt))
        if hits:
            break
    seen = set()
    uniq: List[Tuple[str, str]] = []
    for href, alt in hits:
        if href in seen:
            continue
        seen.add(href)
        uniq.append((href, alt))
    return uniq


def _pick(
    hits: List[Tuple[str, str]],
    titles: List[str],
    *,
    season: Optional[int] = None,
) -> Optional[Tuple[int, str]]:
    """Mejor ficha por puntuación estricta de título (y temporada si es serie)."""
    best: Optional[Tuple[int, str]] = None
    for href, _alt in hits:
        if season is not None:
            m = re.search(r"saison[-_](\d+)", href)
            if not m or int(m.group(1)) != int(season):
                continue
        score = 0
        for t in titles:
            score = max(score, score_query_against_slug(t, href))
        if not score:
            continue
        if best is None or score > best[0]:
            best = (score, href)
    return best


_ITEM_RE = re.compile(
    r'data-src="(?P<src>https?://[^"]+)"[^>]*?class=.server-item.[^>]*>\s*<span[^>]*>(?P<label>[^<]*)</span>'
    r'|data-version="(?P<ver>[^"]+)"\s+data-url="(?P<vurl>https?://[^"]+)"',
    re.I,
)


def _variants(html: str, default_audio: str) -> List[Tuple[str, str, str]]:
    """[(audio, url, host)] de una ficha, ordenado con lo reproducible primero."""
    hosts: List[Dict[str, Any]] = []
    for m in _ITEM_RE.finditer(html or ""):
        if m.group("src"):
            hosts.append(
                {"src": m.group("src"), "label": m.group("label") or "", "vers": []}
            )
        elif hosts:
            hosts[-1]["vers"].append((m.group("ver") or "", m.group("vurl")))
    out: List[Tuple[str, str, str]] = []
    seen = set()
    for h in hosts:
        entries = (
            [(_audio_of(v), u) for v, u in h["vers"]]
            if h["vers"]
            else [(default_audio, h["src"])]
        )
        for audio, url in entries:
            if not url or url in seen:
                continue
            seen.add(url)
            host = re.sub(r"^https?://([^/]+).*$", r"\1", url).lower()
            out.append((audio, url, host))

    def rank(item: Tuple[str, str, str]) -> Tuple[int, int]:
        audio, _url, host = item
        idx = next((i for i, k in enumerate(_HOST_RANK) if k in host), len(_HOST_RANK))
        return (0 if audio == "vf" else 1, idx)

    out.sort(key=rank)
    return out


def _resolve_variants(
    variants: List[Tuple[str, str, str]], page_url: str
) -> Tuple[List[str], Dict[str, str]]:
    from itertools import groupby
    from streams.providers.hosters import resolve_embeds

    for audio, group in groupby(variants[:9], key=lambda item: item[0]):
        streams = resolve_embeds((url for _, url, _ in group), referer=page_url)
        if streams:
            return streams, dict.fromkeys(streams, audio)
    return [], {}


def _titles(tmdb: str, is_tv: bool) -> List[str]:
    return list(tmdb_titles(tmdb, is_tv, langs=("fr-FR", "en-US")))


def _resolve_movie(tmdb_id: str) -> Dict[str, Any]:
    titles = _titles(tmdb_id, False)
    if not titles:
        return empty_result("wiflix", error="wiflix_needs_title")
    hits = _search(titles[0])
    if not hits and len(titles) > 1:
        hits = _search(titles[1])
    if not hits:
        return empty_result("wiflix", error="wiflix_search_miss")
    picked = _pick(hits, titles)
    if not picked:
        return empty_result("wiflix", error="wiflix_no_match")
    page = picked[1]
    print(f"[WIFLIX] movie {tmdb_id} q={titles[0]!r} page={page}", flush=True)
    r = _get(page, ref=_BASES[0] + "/")
    if not r or r.status_code != 200:
        return empty_result("wiflix", error="wiflix_page_fail", ref_url=page)
    variants = _variants(r.text, "vf")
    if not variants:
        return empty_result("wiflix", error="wiflix_no_embeds", ref_url=page)
    streams, audio_by_url = _resolve_variants(variants, page)
    if not streams:
        return empty_result("wiflix", error="wiflix_no_stream", ref_url=page)
    print(
        f"[WIFLIX] OK n={len(streams)} audio={audio_by_url.get(streams[0])} "
        f"host={variants[0][2]}",
        flush=True,
    )
    return ok_result(
        "wiflix",
        streams[0],
        candidates=streams,
        ref_url=page,
        audio_by_url=audio_by_url,
        audio=audio_by_url.get(streams[0], "vf"),
    )


def _resolve_tv(tmdb_id: str, season: int, episode: int) -> Dict[str, Any]:
    titles = _titles(tmdb_id, True)
    if not titles:
        return empty_result("wiflix", error="wiflix_needs_title")
    hits = _search(f"{titles[0]} saison {int(season)}")
    if not hits:
        hits = _search(titles[0])
    if not hits:
        return empty_result("wiflix", error="wiflix_search_miss")
    picked = _pick(hits, titles, season=int(season))
    if not picked:
        return empty_result("wiflix", error="wiflix_no_match")
    page = picked[1]
    print(
        f"[WIFLIX] tv {tmdb_id} S{season}E{episode} page={page}",
        flush=True,
    )
    last_ref = page
    for language, default_audio in (("FRENCH", "vf"), ("VOSTFR", "vostfr")):
        r = _get(
            page,
            ref=_BASES[0] + "/",
            params={"language": language, "episode": int(episode)},
        )
        if not r or r.status_code != 200:
            continue
        last_ref = r.url
        variants = _variants(r.text, default_audio)
        if not variants:
            continue
        streams, audio_by_url = _resolve_variants(variants, last_ref)
        if streams:
            print(
                f"[WIFLIX] OK tv S{season}E{episode} n={len(streams)} "
                f"audio={audio_by_url.get(streams[0])}",
                flush=True,
            )
            return ok_result(
                "wiflix",
                streams[0],
                candidates=streams,
                ref_url=last_ref,
                audio_by_url=audio_by_url,
                audio=audio_by_url.get(streams[0], default_audio),
            )
    return empty_result("wiflix", error="wiflix_no_stream", ref_url=last_ref)


class WiflixProvider(BaseProvider):
    name = "wiflix"
    langs = ("fr",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        cid = (content_id or "").strip()
        if not cid.isdigit():
            return empty_result("wiflix", error="wiflix_needs_tmdb")
        return _resolve_movie(cid)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        cid = (content_id or "").strip()
        if not cid.isdigit():
            return empty_result("wiflix", error="wiflix_needs_tmdb")
        return _resolve_tv(cid, int(season), int(episode))
