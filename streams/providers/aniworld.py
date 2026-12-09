"""
Provider DE anime: AniWorld.to (alemán).

Flujo verificado (live 2026-11):
  1) Título vía TMDB (de-DE / en-US)
  2) POST /ajax/search {keyword} → ficha /anime/stream/{slug}
  3) Ficha → temporadas (staffel-N) → episodio (staffel-N/episode-M)
  4) Cada hoster de la página es un /redirect/{id} que responde 301 al embed
     (VOE, Vidmoly, Filemoon, Doodstream…)
  5) hosters.resolve_hoster_url(embed) → m3u8/mp4

Audio: AniWorld etiqueta cada hoster con data-lang-key
  1 = Deutsch (Dub), 3 = mit Untertitel Deutsch (Sub), 2 = Englisch (Dub).
Se prefieren 1 → 3 (alemán) antes que 2 (inglés) porque el provider declara
langs = ("de",): nunca debe devolver audio inglés como si fuera alemán.
"""
from __future__ import annotations

import re
from html import unescape
from typing import Any, Dict, List, Optional

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers
from streams.providers.hosters import looks_like_stream, resolve_hoster_url

_SITE = "https://aniworld.to"
_TIMEOUT = 18
_UA = browser_headers().get("User-Agent", "")

# 1 = Deutsch Dub, 3 = Deutsch Sub, 2 = Englisch Dub
_LANG_PREF = ("1", "3", "2")

# Páginas de relleno que AniWorld devuelve cuando el slug no existe.
_FALLBACK_TITLES = ("Alle Animes", "Alle Serien")


def _headers(ref: str = "", ajax: bool = False) -> Dict[str, str]:
    h = browser_headers()
    h["Accept-Language"] = "de-DE,de;q=0.9,en;q=0.8"
    if ajax:
        h["X-Requested-With"] = "XMLHttpRequest"
        h["Accept"] = "application/json, text/javascript, */*; q=0.01"
    h["Referer"] = ref or (_SITE + "/")
    return h


def _session(ref: str = "") -> requests.Session:
    s = requests.Session()
    s.headers.update(_headers(ref))
    return s


def _strip_tags(value: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", value or "")).strip()


def _is_playable(url: str) -> bool:
    """looks_like_stream acepta rutas /steam/ de la propia web: se excluyen."""
    u = (url or "").strip()
    if not looks_like_stream(u):
        return False
    return "aniworld.to/" not in u.lower()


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
    """POST /ajax/search → [{title, description, link}]."""
    try:
        r = sess.post(
            f"{_SITE}/ajax/search",
            data={"keyword": query},
            headers=_headers(_SITE + "/search", ajax=True),
            timeout=_TIMEOUT,
        )
        if r.status_code != 200 or not (r.content or b"").strip():
            # Cuerpo vacío = sin resultados (no es un error del buscador)
            return []
        data = r.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] search fail {query!r}: {exc}", flush=True)
        return []
    if not isinstance(data, list):
        return []
    if not data:
        # Algunas queries sólo devuelven HTML/errores: se reintenta limpio.
        print(f"[ANIWORLD] sin resultados para {query!r}", flush=True)
    out: List[Dict[str, str]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        link = (item.get("link") or "").strip()
        title = _strip_tags(item.get("title") or "")
        if link.startswith("/anime/stream/") or link.startswith("/serie/"):
            out.append({"title": title, "link": link})
    return out


def _pick(candidates: List[Dict[str, str]], titles: List[str]) -> Optional[str]:
    """Todas las variantes del título contra todos los resultados (estricto)."""
    from streams.title_match import pick_search_result

    links = [c["link"] for c in candidates if c.get("link")]
    if not links:
        return None
    return pick_search_result(titles, links)


def _seasons(sess: requests.Session, series_link: str) -> List[int]:
    url = _SITE + series_link
    try:
        r = sess.get(url, headers=_headers(_SITE + "/"), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] series fail {url}: {exc}", flush=True)
        return []
    html = r.text or ""
    if any(t in html for t in _FALLBACK_TITLES) and "staffel-" not in html:
        return []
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


def _redirects(html: str, lang_pref: tuple = _LANG_PREF) -> List[str]:
    """Links /redirect/{id} agrupados por data-lang-key, en orden de preferencia."""
    blocks = re.findall(
        r'<li[^>]*data-lang-key="(\d+)"[^>]*>(.*?)</li>', html or "", re.S | re.I
    )
    by_lang: Dict[str, List[str]] = {}
    for key, body in blocks:
        for link in re.findall(r'href="(/redirect/[^"]+)"', body, re.I):
            by_lang.setdefault(key, []).append(link)
    ordered: List[str] = []
    for key in lang_pref:
        ordered.extend(by_lang.get(key, []))
    for key in sorted(by_lang):
        if key not in lang_pref:
            ordered.extend(by_lang[key])
    return list(dict.fromkeys(ordered))


def _resolve_redirect(sess: requests.Session, path: str, ref: str) -> List[str]:
    """Sigue /redirect/{id} y resuelve el embed resultante."""
    url = _SITE + path
    loc = ""
    try:
        r = sess.get(url, headers=_headers(ref), timeout=_TIMEOUT, allow_redirects=False)
        loc = (r.headers.get("location") or "").strip()
        if not loc:
            # algunas respuestas usan meta refresh / JS
            body = r.text or ""
            m = re.search(r'https?://[^"\'<> ]+', body)
            loc = m.group(0) if m else ""
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] redirect fail {path}: {exc}", flush=True)
        return []
    if not loc.startswith("http"):
        return []
    if _is_playable(loc):
        return [loc]
    try:
        found = resolve_hoster_url(loc, referer=ref)
    except Exception as exc:  # noqa: BLE001
        print(f"[ANIWORLD] hoster fail {loc[:60]}: {exc}", flush=True)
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
    links = _redirects(html)
    if not links:
        return empty_result("aniworld", error="aniworld_no_embeds", ref_url=url)
    print(f"[ANIWORLD] {series_link} s{chosen}e{episode} hosters={len(links)}", flush=True)
    streams: List[str] = []
    for path in links[:8]:
        streams = _resolve_redirect(sess, path, url)
        if streams:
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
    links = _redirects(html)
    streams: List[str] = []
    for path in links[:8]:
        streams = _resolve_redirect(sess, path, url)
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
