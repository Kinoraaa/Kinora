"""
Provider EN: asiaflix.in — dramas asiáticos (sin anime) con embeds de vidmoly.

Flujo (sale del scrape de `/drama/love-in-disguise-2/episode-1`):
  1. `GET /search?q=<título>` → fichas `/drama/<slug>`.
  2. La ficha lista sus episodios (`/drama/<slug>/episode-<n>`).
  3. La página del episodio trae los embeds `vidmoly.org/embed-<file_code>.html`
     (también `vidmoly.biz`).
  4. El embed de vidmoly ya incluye el `master.m3u8` (host `*.vmpx.online`) con
     token fresco; se extrae y se valida.

El catálogo es sólo series/dramas: no hay `/movie/` útil, así que las películas
devuelven `movie_unsupported` (también figura en `_TV_ONLY_PROVIDERS`).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get as http_get
from streams.providers.hosters import looks_like_stream, unpack_packer
from streams.title_match import titles_for, pick_search_result

_BASE = "https://asiaflix.in"
_REF = _BASE + "/"
_TIMEOUT = 14
_M3U8_RE = re.compile(r"https?://[^\s'\"<>]+\.m3u8[^\s'\"<>]*", re.I)
_MP4_RE = re.compile(r"https?://[^\s'\"<>]+\.mp4[^\s'\"<>]*", re.I)
_DRAMA_LINK_RE = re.compile(r"""href=["'](/drama/[a-z0-9-]+)["']""", re.I)
_EPISODE_LINK_RE = re.compile(r"""href=["'](/drama/[a-z0-9-]+)/episode-(\d+)["']""", re.I)
_VIDMOLY_RE = re.compile(
    r"""https?://vidmoly\.(?:org|biz|me|net)/embed-([a-z0-9]+)\.html""",
    re.I,
)


def _get(url: str, ref: str = _REF) -> tuple[int, str]:
    r = http_get(
        url,
        headers=browser_headers(Referer=ref, Accept="text/html,application/json,*/*"),
        timeout=_TIMEOUT,
    )
    code = int(getattr(r, "status_code", 0) or 0)
    text = getattr(r, "text", "") or ""
    r.close()
    return code, text


_STOPWORDS = {
    "the", "a", "an", "of", "and", "to", "in", "on", "my", "me", "is", "it",
}


def _search(query: str) -> List[str]:
    """`/search?q=` devuelve fichas de drama (y de anime, que no usamos aquí)."""
    url = f"{_BASE}/search?q={quote((query or '').strip())}"
    status, html = _get(url)
    if status >= 400 or not html:
        return []
    out: List[str] = []
    for m in _DRAMA_LINK_RE.finditer(html):
        u = urljoin(_BASE, m.group(1))
        if u not in out:
            out.append(u)
    return out


def _search_variants(query: str) -> List[str]:
    """El buscador hace OR de las palabras y corta en ~10 fichas.

    Con el título completo la ficha buena se queda fuera (`Love in Disguise` no
    devuelve `love-in-disguise`), así que además se busca la palabra más
    distintiva, que sí la encuentra.
    """
    q = (query or "").strip()
    out: List[str] = []

    def add(v: str) -> None:
        v = (v or "").strip()
        if v and v.lower() not in {x.lower() for x in out}:
            out.append(v)

    add(q)
    # Una sola palabra basta: dos búsquedas por variante de título ya sobra.
    words = [w for w in re.split(r"[^\w]+", q) if len(w) > 2 and w.lower() not in _STOPWORDS]
    for w in sorted(words, key=len, reverse=True)[:1]:
        add(w)
    return out





def _episode_numbers(html: str) -> List[int]:
    nums: List[int] = []
    for _, n in _EPISODE_LINK_RE.findall(html or ""):
        try:
            v = int(n)
        except ValueError:
            continue
        if v not in nums:
            nums.append(v)
    return sorted(nums)


def _resolve_vidmoly(embed_url: str) -> List[str]:
    """El embed de vidmoly lleva el master.m3u8 en el HTML (a veces empaquetado)."""
    try:
        status, body = _get(embed_url, ref=_REF)
    except Exception as exc:  # noqa: BLE001
        print(f"[ASIAFLIX] vidmoly fail: {exc}", flush=True)
        return []
    if status >= 400 or not body:
        return []
    texts = [body]
    if "function(p,a,c,k,e" in body:
        try:
            texts.append(unpack_packer(body) or "")
        except Exception:  # noqa: BLE001
            pass
    out: List[str] = []
    for text in texts:
        for rx in (_M3U8_RE, _MP4_RE):
            for m in rx.findall(text):
                u = m.replace("\\/", "/")
                if looks_like_stream(u) and u not in out:
                    out.append(u)
    return out


def _resolve_episode(series_url: str, season: int, episode: int) -> List[str]:
    """Busca la página del episodio y devuelve los streams de sus embeds."""
    status, html = _get(series_url)
    if status >= 400 or not html:
        return []
    nums = _episode_numbers(html)
    print(f"[ASIAFLIX] {series_url.rsplit('/', 1)[-1]} episodios={len(nums)}", flush=True)
    candidates: List[str] = []
    if nums:
        # Los dramas listan una sola temporada: el nº de episodio es el de la ficha.
        pick = episode if episode in nums else None
        if pick is None and 1 <= episode <= len(nums):
            pick = nums[episode - 1]
        if pick is not None:
            candidates.append(f"{series_url.rstrip('/')}/episode-{pick}")
    if season <= 1 and episode >= 1:
        direct = f"{series_url.rstrip('/')}/episode-{episode}"
        if direct not in candidates:
            candidates.append(direct)

    for ep_url in candidates:
        st, page = _get(ep_url)
        if st >= 400 or not page:
            continue
        embeds = list(dict.fromkeys(_VIDMOLY_RE.findall(page)))
        print(f"[ASIAFLIX] {ep_url.rsplit('/', 1)[-1]} embeds={len(embeds)}", flush=True)
        streams: List[str] = []
        for code in embeds:
            for host in ("vidmoly.org", "vidmoly.biz"):
                got = _resolve_vidmoly(f"https://{host}/embed-{code}.html")
                for u in got:
                    if u not in streams:
                        streams.append(u)
                if streams:
                    return streams
    return []


def _resolve_tv(content_id: str, season: int, episode: int) -> Dict[str, Any]:
    titles = titles_for(content_id, is_tv=True)
    if not titles:
        return empty_result("asiaflix", error="needs_title", ref_url=_REF)
    last: Dict[str, Any] = empty_result("asiaflix", error="asiaflix_not_in_catalog", ref_url=_REF)
    for query in list(titles)[:3]:
        best: Optional[str] = None
        for variant in _search_variants(query):
            links = _search(variant)
            print(f"[ASIAFLIX] search {variant!r} -> {len(links)}", flush=True)
            if not links:
                continue
            best = pick_search_result(titles, links)
            if best:
                break
        if not best:
            last = empty_result("asiaflix", error="asiaflix_no_match", ref_url=_REF)
            continue
        print(f"[ASIAFLIX] pick {best}", flush=True)
        # Varias fichas comparten título base (`love-in-disguise` y
        # `love-in-disguise-2` por temporada) y a veces sólo una tiene embeds
        # cargados. Se prueban las que comparten slug, no sólo la puntuada.
        base = best.rstrip("/").rsplit("/", 1)[-1]
        siblings = [
            u
            for u in links
            if u != best
            and (
                u.rstrip("/").rsplit("/", 1)[-1].startswith(base)
                or base.startswith(u.rstrip("/").rsplit("/", 1)[-1])
            )
        ][:2]
        for page_url in [best, *siblings]:
            streams = _resolve_episode(page_url, season, episode)
            if streams:
                return ok_result("asiaflix", streams[0], candidates=streams, ref_url=page_url)
            last = empty_result("asiaflix", error="asiaflix_no_stream", ref_url=page_url)
    return last


class AsiaflixProvider(BaseProvider):
    name = "asiaflix"
    langs = ("en",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return empty_result(self.name, error="movie_unsupported", ref_url=_REF)

    def resolve_tv(
        self,
        content_id: str,
        season: int = 1,
        episode: int = 1,
    ) -> Dict[str, Any]:
        return _resolve_tv(str(content_id or "").strip(), season, episode)
