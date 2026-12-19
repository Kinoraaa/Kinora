"""
Provider FR: French-Stream (VF / VOSTFR) — scrape por título, sin Playwright.

Flujo verificado:
  1) Título vía TMDB (fr-FR / en-US / original)
  2) GET /?do=search&subaction=search&story={title}
  3) Elegir newsid (match título; meta.tagz s-{tmdb} cuando exista)
  4) Movie → /engine/ajax/film_api.php?id={newsid}
       players.{host}.{default|vff|vfq|vostfr} → embed URLs
  5) TV → /ep-data.php?id={newsid}
       vf|vostfr.{episode}.{host} → embed URLs
  6) hosters.resolve_hoster_url (vidzy / fsvid packer / uqload / …) → m3u8

Dominios: french-stream.net, french-stream.pink
"""
from __future__ import annotations

import json
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery
from streams.providers.hosters import resolve_embeds
from streams.title_match import tmdb_titles
from streams.validate import validate_stream

_BASES = (
    "https://french-stream.net",
    "https://french-stream.pink",
)
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 16
# Prefer VF dub, then VFQ, then VOSTFR
_LANG_KEYS_MOVIE = ("vff", "default", "vfq", "vostfr")
_LANG_KEYS_TV = ("vf", "vostfr", "vo")
_TL = threading.local()


def _session():
    sess = getattr(_TL, "session", None)
    if sess is None:
        sess = requests.Session()
        _TL.session = sess
    return sess


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
    }
    if ref:
        h["Referer"] = ref
    return h


def _tmdb_titles(tmdb_id: str, is_tv: bool) -> List[str]:
    return tmdb_titles(tmdb_id, is_tv, langs=("fr-FR", "en-US"))[:3]


def _norm(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _title_score(query: str, candidate: str) -> int:
    q = _norm(query)
    c = _norm(candidate)
    if not q or not c:
        return 0
    if q == c:
        return 100
    if q in c or c in q:
        return 80
    qw, cw = set(q.split()), set(c.split())
    if not qw:
        return 0
    inter = len(qw & cw)
    return int(100 * inter / max(len(qw), 1))


def _get(url: str, *, ref: str = "", ajax: bool = False) -> Optional[requests.Response]:
    h = _headers(ref or _BASES[0] + "/")
    if ajax:
        h["X-Requested-With"] = "XMLHttpRequest"
        h["Accept"] = "application/json, text/plain, */*"
    sess = _session()
    try:
        resp = sess.get(url, headers=h, timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[FRENCHSTREAM] GET fail {url}: {exc}", flush=True)
        return None
    body = resp.text or ""
    # Anti-bot: el sitio pone una cookie fsschal desde JS y luego responde normal.
    if "fsschal" in body and "Verification" in body:
        m = re.search(r"fsschal=([a-z0-9]+)", body)
        if m:
            host = urlparse(url).hostname or ""
            sess.cookies.set("fsschal", m.group(1), domain=host, path="/")
            try:
                resp = sess.get(url, headers=h, timeout=_TIMEOUT)
            except Exception as exc:  # noqa: BLE001
                print(f"[FRENCHSTREAM] GET retry fail {url}: {exc}", flush=True)
                return None
    return resp


def _search(title: str) -> List[Tuple[str, str, str]]:
    """Return list of (newsid, href, alt_title)."""
    q = quote(title.strip())
    out: List[Tuple[str, str, str]] = []
    for base in _BASES:
        url = f"{base}/?do=search&subaction=search&story={q}"
        r = _get(url, ref=base + "/")
        if not r or r.status_code != 200:
            continue
        html = r.text
        # poster links with alt
        for m in re.finditer(
            r'href=["\']([^"\']*newsid=(\d+))["\'][^>]*alt=["\']([^"\']*)["\']',
            html,
            re.I,
        ):
            href, nid, alt = m.group(1), m.group(2), m.group(3).strip()
            full = href if href.startswith("http") else base + href
            out.append((nid, full, alt))
        if not out:
            for m in re.finditer(r'href=["\']([^"\']*newsid=(\d+))["\']', html, re.I):
                href, nid = m.group(1), m.group(2)
                full = href if href.startswith("http") else base + href
                out.append((nid, full, ""))
        if out:
            break
    # dedupe by newsid
    seen = set()
    uniq: List[Tuple[str, str, str]] = []
    for item in out:
        if item[0] in seen:
            continue
        seen.add(item[0])
        uniq.append(item)
    return uniq


def _season_in_title(text: str) -> Optional[int]:
    m = re.search(r"\b(?:saison|season)\s+(\d+)\b", text or "", re.I)
    return int(m.group(1)) if m else None


def _pick_newsid(
    hits: List[Tuple[str, str, str]],
    titles: List[str],
    tmdb_id: str,
    is_tv: bool,
    season: Optional[int] = None,
) -> Optional[Tuple[str, str]]:
    """Pick (newsid, page_url). En TV prioriza la ficha de la temporada pedida."""
    if not hits:
        return None
    # Score by title first; en series cada temporada es una ficha distinta.
    scored: List[Tuple[int, str, str]] = []
    for nid, href, alt in hits:
        score = 0
        for t in titles:
            score = max(score, _title_score(t, alt or ""))
        if is_tv and season is not None:
            hit_season = _season_in_title(alt or "")
            if hit_season == int(season):
                score += 1000
            elif hit_season is not None:
                score -= 1000
        scored.append((score, nid, href))
    scored.sort(key=lambda x: x[0], reverse=True)

    # If we have a strong title match, use it
    if scored and scored[0][0] >= 50:
        return scored[0][1], scored[0][2]

    # Verify top candidates against meta.tagz s-{tmdb}
    tag_re = re.compile(rf"\bs-{re.escape(tmdb_id)}\b")
    for score, nid, href in scored[:6]:
        base = href.split("/index.php")[0] if "/index.php" in href else _BASES[0]
        api = f"{base}/engine/ajax/film_api.php?id={nid}"
        r = _get(api, ref=href, ajax=True)
        if not r or r.status_code != 200:
            continue
        try:
            data = r.json()
        except Exception:
            continue
        meta = (data or {}).get("meta") or {}
        tagz = str(meta.get("tagz") or "")
        if tag_re.search(tagz):
            return nid, href
        # TV often uses ep-data; still accept decent title score
        if score >= 40:
            return nid, href

    if scored:
        return scored[0][1], scored[0][2]
    return None


def _movie_embeds(base: str, newsid: str, page_url: str) -> List[str]:
    api = f"{base}/engine/ajax/film_api.php?id={newsid}"
    r = _get(api, ref=page_url, ajax=True)
    if not r or r.status_code != 200:
        return []
    try:
        data = r.json()
    except Exception:
        return []
    players = (data or {}).get("players") or {}
    urls: List[str] = []
    for _host, variants in players.items():
        if not isinstance(variants, dict):
            continue
        for key in _LANG_KEYS_MOVIE:
            u = (variants.get(key) or "").strip()
            if u.startswith("http") and u not in urls:
                urls.append(u)
        # any other http values
        for u in variants.values():
            if isinstance(u, str) and u.startswith("http") and u not in urls:
                urls.append(u)
    return urls


def _tv_embeds(base: str, newsid: str, page_url: str, episode: int) -> List[str]:
    api = f"{base}/ep-data.php?id={newsid}"
    r = _get(api, ref=page_url, ajax=True)
    if not r or r.status_code != 200:
        return []
    try:
        data = r.json()
    except Exception:
        return []
    ep_key = str(int(episode))
    urls: List[str] = []
    for lang in _LANG_KEYS_TV:
        group = (data or {}).get(lang) or {}
        hosts = group.get(ep_key) or {}
        if not isinstance(hosts, dict):
            continue
        for u in hosts.values():
            if isinstance(u, str) and u.startswith("http") and u not in urls:
                urls.append(u)
    return urls


def _resolve_embeds(embeds: List[str], ref: str) -> List[str]:
    return resolve_embeds(embeds[:8], referer=ref)


def _base_from(url: str) -> str:
    for b in _BASES:
        if url.startswith(b):
            return b
    return _BASES[0]


def _resolve(
    content_id: str,
    *,
    season: Optional[int] = None,
    episode: Optional[int] = None,
) -> Dict[str, Any]:
    tmdb = BaseProvider.tmdb_id(content_id)
    if not tmdb:
        return empty_result("frenchstream", error="frenchstream_needs_tmdb")
    is_tv = season is not None
    titles = _tmdb_titles(tmdb, is_tv)
    if not titles:
        return empty_result("frenchstream", error="frenchstream_needs_title")

    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[FRENCHSTREAM] resolve {label} q={titles[0]!r}", flush=True)

    hits = _search(titles[0])
    if not hits and len(titles) > 1:
        hits = _search(titles[1])
    if not hits:
        return empty_result("frenchstream", error="frenchstream_search_miss")

    picked = _pick_newsid(hits, titles, tmdb, is_tv, season if is_tv else None)
    if not picked:
        return empty_result("frenchstream", error="frenchstream_no_match")
    newsid, page_url = picked
    base = _base_from(page_url)
    print(f"[FRENCHSTREAM] newsid={newsid} page={page_url}", flush=True)

    if is_tv:
        embeds = _tv_embeds(base, newsid, page_url, int(episode or 1))
        # Some series store whole-season data under wrong newsid from movie search —
        # try sibling hits if empty
        if not embeds:
            for nid, href, _alt in hits[:5]:
                if nid == newsid:
                    continue
                embeds = _tv_embeds(_base_from(href), nid, href, int(episode or 1))
                if embeds:
                    newsid, page_url, base = nid, href, _base_from(href)
                    break
    else:
        embeds = _movie_embeds(base, newsid, page_url)

    if not embeds:
        return empty_result(
            "frenchstream", error="frenchstream_no_embeds", ref_url=page_url
        )

    def try_embed(embed: str):
        streams = _resolve_embeds([embed], page_url)
        for stream in streams:
            ok, _ = validate_stream(stream, ref=page_url)
            if ok:
                return stream, embed, streams
        return None

    picked = discovery.first(try_embed, embeds[:8], limit=4)
    if not picked:
        return empty_result(
            "frenchstream", error="frenchstream_no_stream", ref_url=page_url
        )
    stream, embed, streams = picked

    print(f"[FRENCHSTREAM] OK n={len(streams)} first={stream[:90]}", flush=True)
    return ok_result(
        "frenchstream",
        stream,
        candidates=streams,
        ref_url=page_url,
        embed_url=embed,
    )


class FrenchStreamProvider(BaseProvider):
    name = "frenchstream"
    langs = ("fr",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        # Cada temporada es una ficha distinta; _pick_newsid elige la pedida.
        return _resolve(content_id, season=int(season), episode=int(episode))
