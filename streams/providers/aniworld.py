"""
Provider DE anime: AniWorld.to (alemán).

Flujo verificado (live 2026-12, sitio Laravel nuevo):
  1) Título vía TMDB (de-DE / en-US)
  2) GET /suche?term=<q> → HTML con fichas /anime/<slug>
  3) Ficha /anime/<slug> → temporadas /staffel-N → episodio
     /anime/<slug>/staffel-N/episode-M
  4) Cada hoster es un botón [data-play-url="/r?t=..."]. El gate /r responde
     HTML con redirección JS al embed real (dominio rotativo VOE, Filemoon…).
  5) VOE se resuelve con hosters.resolve_voe (gate ALTCHA incluido); el resto
     con hosters.resolve_hoster_url.

Audio: AniWorld etiqueta cada hoster con data-track-key / data-language-label.
  de     = Deutsch · Synchron
  ja+de  = Deutsch · Untertitel
  ja+en  = Englisch · Untertitel
Solo se aceptan pistas con audio/subtítulo alemán; nunca inglés como alemán.
"""
from __future__ import annotations

import html as html_lib
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers
from streams.providers.hosters import looks_like_stream, resolve_hoster_url, resolve_voe

_SITE = "https://aniworld.to"
_TIMEOUT = 18
# Preferencia: alemán doblado, luego alemán subtitulado.
_TRACK_PREF = ("de", "ja+de")


def _headers(ref: str = "") -> Dict[str, str]:
    h = browser_headers()
    h["Accept-Language"] = "de-DE,de;q=0.9,en;q=0.8"
    h["Referer"] = ref or (_SITE + "/")
    return h


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(_headers())
    return s


def _strip_tags(value: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", "", value or "")).strip()


def _is_playable(url: str) -> bool:
    """looks_like_stream acepta rutas /stream/ de la propia web: se excluyen."""
    u = (url or "").strip()
    if not looks_like_stream(u):
        return False
    low = u.lower()
    if "aniworld.to/" in low or "test-videos.co.uk" in low:
        return False
    return True


def _titles(content_id: str, is_tv: bool) -> List[str]:
    from streams.title_match import titles_for

    try:
        return [t for t in (titles_for(str(content_id), is_tv) or []) if t]
    except Exception:
        return []


def _fold(text: str) -> str:
    """ASCII sin acentos (AniWorld devuelve HTML si la query trae puntuación)."""
    rep = {
        "á": "a", "à": "a", "ä": "a", "â": "a", "å": "a",
        "é": "e", "è": "e", "ë": "e", "ê": "e",
        "í": "i", "ì": "i", "ï": "i", "î": "i",
        "ó": "o", "ò": "o", "ö": "o", "ô": "o", "ø": "o",
        "ú": "u", "ù": "u", "ü": "u", "û": "u",
        "ñ": "n", "ç": "c",
        "ß": "ss",
    }
    out = []
    for ch in (text or "").casefold():
        out.append(rep.get(ch, ch))
    return "".join(out)


def _queries(title: str) -> List[str]:
    """Variantes tolerantes al buscador: con puntuación falla, sin ella acierta."""
    base = (title or "").strip()
    if not base:
        return []
    plain = re.sub(r"\s+", " ", re.sub(r"[^\w\s]+", " ", _fold(base))).strip()
    words = plain.split()
    out: List[str] = []
    longest = max(words, key=len) if words else ""
    for cand in (
        plain,
        " ".join(words[:4]),
        " ".join(words[:3]),
        " ".join(words[:2]),
        longest,
        words[0] if words else "",
    ):
        cand = cand.strip()
        if len(cand) >= 3 and cand not in out:
            out.append(cand)
    return out


def _search(sess: requests.Session, query: str) -> List[Dict[str, str]]:
    """GET /suche?term=<q> → fichas /anime/<slug>."""
    try:
        r = sess.get(
            f"{_SITE}/suche",
            params={"term": query},
            headers=_headers(_SITE + "/"),
            timeout=_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] search fail {query!r}: {exc}", flush=True)
        return []
    if r.status_code != 200:
        return []
    text = r.text or ""
    out: List[Dict[str, str]] = []
    seen: set = set()
    for link in re.findall(r'href="(/anime/[a-z0-9-]+)"', text, re.I):
        if link in seen:
            continue
        seen.add(link)
        out.append({"title": link.rsplit("/", 1)[-1], "link": link})
    return out


def _pick(candidates: List[Dict[str, str]], titles: List[str]) -> Optional[str]:
    """Todas las variantes del título contra todos los resultados (estricto)."""
    from streams.title_match import pick_search_result

    slug_to_link = {
        c["link"].rstrip("/").rsplit("/", 1)[-1]: c["link"]
        for c in candidates
        if c.get("link")
    }
    if not slug_to_link:
        return None
    best = pick_search_result(titles, list(slug_to_link))
    return slug_to_link.get(best) if best else None


def _seasons(sess: requests.Session, series_link: str) -> List[int]:
    url = _SITE + series_link
    try:
        r = sess.get(url, headers=_headers(_SITE + "/"), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] series fail {url}: {exc}", flush=True)
        return []
    html = r.text or ""
    found = {int(m) for m in re.findall(r"/staffel-(\d+)", html)}
    return sorted(found)


def _films(sess: requests.Session, series_link: str) -> List[int]:
    """AniWorld lista las películas como /filme/film-N."""
    url = _SITE + series_link
    try:
        r = sess.get(url, headers=_headers(_SITE + "/"), timeout=_TIMEOUT)
        html = r.text or ""
    except Exception:
        return []
    return sorted({int(m) for m in re.findall(r"/filme/film-(\d+)", html)})


def _episode_html(sess: requests.Session, url: str) -> str:
    try:
        r = sess.get(url, headers=_headers(url), timeout=_TIMEOUT)
        if r.status_code != 200:
            return ""
        return r.text or ""
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] episode fail {url}: {exc}", flush=True)
        return ""


def _hosters(html: str) -> List[Dict[str, str]]:
    """Botones hb-host-li con play-url, proveedor y pista de audio."""
    items: List[Dict[str, str]] = []
    for m in re.finditer(r'<li[^>]*class="[^"]*hb-host-li[^"]*"(.*?)</li>', html or "", re.S):
        block = m.group(1)
        attrs = dict(
            re.findall(
                r'data-(play-url|provider-name|language-label|track-key)="([^"]*)"',
                block,
            )
        )
        if attrs.get("play-url"):
            items.append({k: html_lib.unescape(v) for k, v in attrs.items()})
    return items


def _german_hosters(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Solo pistas alemanas (de, ja+de), doblado antes que subtitulado."""
    selected: List[Dict[str, str]] = []
    for item in items:
        key = (item.get("track-key") or "").lower()
        label = (item.get("language-label") or "").lower()
        if key not in _TRACK_PREF and not label.startswith("deutsch"):
            continue
        selected.append(item)
    selected.sort(
        key=lambda it: (
            0 if (it.get("track-key") or "").lower() == "de" else 1,
            0 if "synchron" in (it.get("language-label") or "").lower() else 1,
        )
    )
    return selected


def _gate_target(sess: requests.Session, path: str, ref: str) -> str:
    """Sigue /r?t=... y devuelve la URL del embed real (redirección JS)."""
    try:
        r = sess.get(_SITE + path, headers=_headers(ref), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] gate fail {path[:50]}: {exc}", flush=True)
        return ""
    if 300 <= r.status_code < 400:
        loc = (r.headers.get("location") or "").strip()
        if loc.startswith("http"):
            return loc
    body = r.text or ""
    m = re.search(r"window\.location\.href\s*=\s*['\"](https?://[^'\"]+)", body)
    if m:
        return m.group(1)
    for u in re.findall(r"https?://[^\"'\s<>]+", body):
        if "aniworld.to" not in u and "google" not in u:
            return u
    return ""


def _resolve_hoster(sess: requests.Session, item: Dict[str, str], ref: str) -> List[str]:
    target = _gate_target(sess, item["play-url"], ref)
    if not target:
        return []
    provider = (item.get("provider-name") or "").lower()
    try:
        if "voe" in provider:
            found = resolve_voe(target, referer=ref)
        else:
            found = resolve_hoster_url(target, referer=ref)
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] hoster {provider} fail {target[:60]}: {exc}", flush=True)
        return []
    return [u for u in (found or []) if _is_playable(u)]


def _finish(streams: List[str], ref: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    streams = list(dict.fromkeys(streams))
    if not streams:
        return empty_result("aniworld", error="aniworld_no_stream", ref_url=ref)
    low = streams[0].lower().split("?")[0]
    st = "mp4" if low.endswith(".mp4") else "hls"
    data = ok_result(
        "aniworld",
        streams[0],
        stream_type=st,
        candidates=streams,
        ref_url=ref,
    )
    if extra:
        data.update(extra)
    return data


def _resolve_episode(sess: requests.Session, series_link: str, season: int, episode: int) -> Dict[str, Any]:
    seasons = _seasons(sess, series_link)
    if not seasons:
        return empty_result("aniworld", error="aniworld_no_seasons", ref_url=_SITE + series_link)
    chosen = season if season in seasons else seasons[0]
    url = f"{_SITE}{series_link}/staffel-{chosen}/episode-{episode}"
    html = _episode_html(sess, url)
    if not html:
        return empty_result("aniworld", error="aniworld_no_episode", ref_url=url)
    items = _german_hosters(_hosters(html))
    if not items:
        return empty_result("aniworld", error="aniworld_no_embeds", ref_url=url)
    print(f"[ANIWORLD] {series_link} s{chosen}e{episode} hosters={len(items)}", flush=True)
    streams: List[str] = []
    for item in items[:8]:
        streams = _resolve_hoster(sess, item, url)
        if streams:
            print(
                f"[ANIWORLD] OK {item.get('provider-name')} {item.get('language-label')}",
                flush=True,
            )
            break
    return _finish(streams, url, {"season": chosen, "episode": episode})


def _resolve(content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    titles = _titles(content_id, is_tv)
    if not titles:
        return empty_result("aniworld", error="aniworld_needs_title")
    print(f"[ANIWORLD] resolve q={titles[:3]!r} tv={is_tv} s={season} e={episode}", flush=True)

    sess = _session()
    series_link: Optional[str] = None
    for title in titles[:3]:
        for query in _queries(title):
            candidates = _search(sess, query)
            if not candidates:
                continue
            series_link = _pick(candidates, titles)
            if series_link:
                break
        if series_link:
            break
    if not series_link:
        return empty_result("aniworld", error="aniworld_not_found", ref_url=_SITE + "/")

    if is_tv:
        return _resolve_episode(sess, series_link, season, episode)

    films = _films(sess, series_link)
    if not films:
        return empty_result(
            "aniworld", error="aniworld_movie_unsupported", ref_url=_SITE + series_link
        )
    url = f"{_SITE}{series_link}/filme/film-{films[0]}"
    html = _episode_html(sess, url)
    items = _german_hosters(_hosters(html))
    streams: List[str] = []
    for item in items[:8]:
        streams = _resolve_hoster(sess, item, url)
        if streams:
            break
    return _finish(streams, url)


class AniWorldProvider(BaseProvider):
    name = "aniworld"
    langs = ("de",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
