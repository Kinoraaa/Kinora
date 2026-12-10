"""
Provider FR anime: Voiranime (voiranime.rip) — VOSTFR (audio japonés + subtítulos
en francés) y VF.

Flujo verificado (live 2026-12):
  1) GET /search.php?q=<título> → tarjetas `class="card-base"` con `/slug/`.
     (La ruta /search?q= devuelve el buscador, pero el canónico es search.php.)
  2) /{slug}/saison-{S}/episode-{E}/{vostfr|vf}/ → <option value="https://host/embed-ID.html">
     de cada lector.
  3) El id del vídeo es el mismo en todos los mirrors (ansembed, voembed, vidmoly,
     uqload): se pide https://ansembed.net/embed-<id>.html y el HTML ya trae la
     URL del master.m3u8 (CDN prx-*.vmptp.online, token en la query, TTL 12 h).
  4) Sin cookies y sin Referer propio: streams/validate confirma master, variante
     y segmento.

Audio: VOSTFR primero (es lo que pide la cadena FR); si el vídeo está caído se
prueba VF. Solo series: las fichas de película del sitio no exponen lector en el
HTML (se resuelven con JS).
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, List, Optional

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get
from streams.title_match import pick_search_result, titles_for

_ORIGIN = "https://voiranime.rip"
_LANG_PREF = ("vostfr", "vf")
# El id del vídeo vale en cualquiera de los mirrors; ansembed es el más estable.
_EMBED_MIRRORS = ("https://ansembed.net", "https://voembed.net")
_MAX_EMBEDS = 4

_STREAM_RE = re.compile(r"https?://[^\"'\s<>]+\.m3u8[^\"'\s<>]*")
_FILE_RE = re.compile(
    r"(?:sources\s*:\s*\[\s*\{\s*file\s*:\s*['\"]|['\"]file['\"]\s*:\s*['\"])(https?://[^'\"]+)"
)
_EMBED_ID_RE = re.compile(
    r"https?://[a-z0-9.\-]*?(?:ansembed|voembed|vidmoly|uqload)\.[a-z]+/embed-([a-z0-9]+)\.html",
    re.I,
)
_SLUG_RE = re.compile(r"^/[a-z0-9][a-z0-9\-]*/$")


def _headers(ref: Optional[str] = None) -> Dict[str, str]:
    h = browser_headers()
    h["Referer"] = ref or _ORIGIN + "/"
    h["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    return h


def _get(url: str, ref: Optional[str] = None) -> str:
    try:
        r = get(url, headers=_headers(ref), timeout=8)
    except Exception as exc:  # noqa: BLE001
        print(f"[VOIRANIME] GET fail {url}: {exc}", flush=True)
        return ""
    if r.status_code != 200:
        if r.status_code not in (404,):
            print(f"[VOIRANIME] HTTP {r.status_code} {url}", flush=True)
        return ""
    return r.text or ""


def _search(query: str) -> List[str]:
    """Enlaces de ficha que devuelve el buscador del sitio."""
    html = _get(f"{_ORIGIN}/search.php?q={urllib.parse.quote(query)}")
    if not html:
        return []
    out: List[str] = []
    for tag in re.findall(r"<a[^>]*>", html):
        if "card-base" not in tag:
            continue
        m = re.search(r'href="([^"]+)"', tag)
        if not m:
            continue
        path = m.group(1)
        if _SLUG_RE.match(path) and path not in out:
            out.append(path)
    return [_ORIGIN + path for path in out]


def _guessed(titles: List[str]) -> List[str]:
    """El slug del sitio es predecible; evita que el buscador devuelva otra ficha
    de la misma franquicia (p. ej. /cyberpunk-edgerunners-2 para la S1)."""
    out: List[str] = []
    for title in titles[:2]:
        slug = BaseProvider.slug(title)
        if len(slug) < 3:
            continue
        url = f"{_ORIGIN}/{slug}/"
        if url not in out:
            out.append(url)
    return out


def _pick(titles: List[str]) -> Optional[str]:
    for query in titles[:2]:
        links = _search(query)
        if not links:
            continue
        # El sitio duplica fichas con sufijo (-2, -3…): el slug exacto manda.
        for title in titles:
            exact = BaseProvider.slug(title)
            for link in links:
                if link.rstrip("/").rsplit("/", 1)[-1] == exact:
                    return link
        best = pick_search_result(titles, links)
        if best:
            return best
    return None


def _episode_pages(series: str, season: int, episode: int) -> List[str]:
    """URLs del episodio por preferencia de audio; se prueban en orden."""
    base = series.rstrip("/")
    season = max(1, int(season or 1))
    episode = max(1, int(episode or 1))
    out: List[str] = []
    for lang in _LANG_PREF:
        for url in (
            f"{base}/saison-{season}/episode-{episode}/{lang}/",
            f"{base}/episode-{episode}/{lang}/",
        ):
            if url not in out:
                out.append(url)
    return out


def _streams_from_embed(embed_id: str, ref: str) -> List[str]:
    """El HTML del embed expone el master.m3u8 (o un mp4) del CDN."""
    for mirror in _EMBED_MIRRORS:
        html = _get(f"{mirror}/embed-{embed_id}.html", ref)
        if not html:
            continue
        found = _STREAM_RE.findall(html)
        if not found:
            found = _FILE_RE.findall(html)
        found = [u for u in dict.fromkeys(found) if u.startswith("https://")]
        if found:
            return found
    return []


def _audio_of(page: str) -> str:
    parts = [p for p in page.split("/") if p]
    for lang in _LANG_PREF:
        if lang in parts:
            return lang
    return "vostfr"


def _resolve(
    content_id: str,
    *,
    is_tv: bool,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    if not is_tv:
        return empty_result("voiranime", error="voiranime_tv_only", ref_url=_ORIGIN + "/")

    titles = [t for t in (titles_for(str(content_id), is_tv=True) or []) if t]
    if not titles:
        return empty_result("voiranime", error="voiranime_needs_title")
    print(f"[VOIRANIME] resolve q={titles[:3]!r} s={season} e={episode}", flush=True)

    series = _guessed(titles)
    picked = _pick(titles)
    if picked and picked not in series:
        series.append(picked)
    if not series:
        return empty_result("voiranime", error="voiranime_not_found", ref_url=_ORIGIN + "/")

    for name in series:
        print(f"[VOIRANIME] serie={name}", flush=True)
        for page in _episode_pages(name, season, episode):
            html = _get(page, name)
            if not html:
                continue
            ids = list(dict.fromkeys(_EMBED_ID_RE.findall(html)))
            if not ids:
                continue
            audio = _audio_of(page)
            streams: List[str] = []
            for vid in ids[:_MAX_EMBEDS]:
                for url in _streams_from_embed(vid, page):
                    if url not in streams:
                        streams.append(url)
                if streams:
                    break
            if not streams:
                print(f"[VOIRANIME] {page} sin stream ({len(ids)} embeds)", flush=True)
                continue
            first = streams[0]
            stype = "mp4" if first.lower().split("?")[0].endswith(".mp4") else "hls"
            print(f"[VOIRANIME] OK {audio} n={len(streams)} {page}", flush=True)
            return ok_result(
                "voiranime",
                first,
                stream_type=stype,
                candidates=streams,
                ref_url=page,
                audio=audio,
                audio_by_url=dict.fromkeys(streams, audio),
            )

    return empty_result("voiranime", error="voiranime_no_stream", ref_url=series[0])


class VoiranimeProvider(BaseProvider):
    name = "voiranime"
    langs = ("fr",)
    request_timeout = 8.0
    lookup_timeout = 22.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
