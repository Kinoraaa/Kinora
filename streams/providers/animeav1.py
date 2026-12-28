"""
Provider ES anime: AnimeAV1 — subtítulos / latino prioritario.

Flujo verificado (live):
  1) Título vía TMDB o title_hint
  2) POST animeav1.com/api/search {"query":...}  (fallback: API pública)
  3) GET animeav1.ahmedrangel.com/api/anime/{slug}/{episode}
  4) embeds (Voe, etc.) → hosters.resolve_hoster_url → m3u8

Preferencia de audio: SUB (español) primero, luego DUB.
"""
from __future__ import annotations

from contextlib import closing

import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from streams import guarded_requests as requests

from streams.audio import wanted
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get
from streams.providers.hosters import resolve_hoster_url
from streams.concurrent_lookup import discovery
from streams.validate import validate_stream

_SITE = "https://animeav1.com"
_API_PUBLIC = "https://animeav1.ahmedrangel.com/api"
_TIMEOUT = 18
_HDR = {"Accept-Encoding": "gzip, deflate"}


def _score_match(query: str, title: str, slug: str) -> int:
    """Score estricto: tokens del query deben aparecer en title o slug."""
    q_tokens = [t for t in re.findall(r"[a-z0-9]{3,}", query.lower())]
    stop = {"los", "las", "del", "de", "la", "el", "the", "and", "of", "no", "una", "un"}
    q_tokens = [t for t in q_tokens if t not in stop]
    if not q_tokens:
        return 0
    blob = f"{title} {slug}".lower()
    hits = sum(1 for t in q_tokens if t in blob)
    if hits < max(1, (len(q_tokens) + 1) // 2) and hits < 2:
        return 0
    score = hits * 10
    # Preferir serie base si el query no pide season N
    if not re.search(r"(season|temporada|\d+(st|nd|rd|th))", query.lower()):
        if re.search(r"(\d+(st|nd|rd|th)-season|season-\d+|temporada)", slug):
            score -= 5
        else:
            score += 3  # bonus serie base
    return score


def _native_search(query: str) -> List[Dict[str, str]]:
    try:
        h = browser_headers(**_HDR)
        h["Content-Type"] = "application/json"
        h["Accept"] = "application/json"
        h["Referer"] = _SITE + "/"
        r = requests.post(
            f"{_SITE}/api/search",
            headers=h,
            json={"query": query},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list):
                return [
                    {"title": str(x.get("title") or ""), "slug": str(x.get("slug") or "")}
                    for x in data
                    if x.get("slug")
                ]
    except Exception as exc:
        print(f"[ANIMEAV1] native search err: {exc}", flush=True)
    return []


def _search_slug(title: str, extra_titles: Optional[List[str]] = None) -> Optional[str]:
    """Busca slug con varias queries (ES/EN/JP). Rechaza matches basura."""
    queries: List[str] = []
    for qt in [title] + list(extra_titles or []):
        qt = (qt or "").strip()
        if qt and qt not in queries:
            queries.append(qt)

    best_slug: Optional[str] = None
    best_score = -1
    best_query = ""

    for q in queries:
        items = _native_search(q)
        if not items:
            continue
        for rank, item in enumerate(items[:8]):
            sc = _score_match(q, item["title"], item["slug"])
            for alt in queries:
                sc = max(sc, _score_match(alt, item["title"], item["slug"]))
            # Confiar en top hits SOLO si la query es EN/romaji (no ES puro).
            # Búsquedas en español en AnimeAV1 devuelven basura sin relación.
            is_es_query = bool(re.search(r"[áéíóúñ]", q.lower())) or any(
                w in q.lower().split() for w in ("los", "las", "del", "una", "diarios", "boticaria")
            )
            if sc == 0 and not is_es_query and re.search(r"[a-z]{5,}", item["slug"]) and len(item["slug"]) > 8:
                spam = ("dragon-ball", "naruto", "one-piece", "bleach", "saint-seiya")
                if not any(s in item["slug"] for s in spam):
                    sc = 2
                    if not re.search(r"(season|temporada|\d+(st|nd|rd|th))", q.lower()):
                        if re.search(r"(\d+(st|nd|rd|th)-season|season-\d+)", item["slug"]):
                            sc = 1
                        else:
                            sc = 3
            if sc > best_score:
                best_score = sc
                best_slug = item["slug"]
                best_query = q

    if best_slug and best_score > 0:
        print(f"[ANIMEAV1] search hit q={best_query!r} slug={best_slug} score={best_score}", flush=True)
        return best_slug

    # último recurso: probar slugify de queries romaji
    for q in queries:
        if re.search(r"[a-zA-Z]{4,}", q) and not re.search(r"[áéíóúñ]", q.lower()):
            slug = AnimeAv1Provider.slug(q)
            # verificar que el slug exista en API de episodio 1
            try:
                r = requests.get(
                    f"{_API_PUBLIC}/anime/{quote(slug)}/1",
                    headers=browser_headers(**_HDR),
                    timeout=8,
                )
                if r.status_code == 200 and (r.json().get("data") or r.json().get("embeds") or r.json().get("success")):
                    print(f"[ANIMEAV1] search fallback slugify OK={slug}", flush=True)
                    return slug
            except Exception:
                pass

    print(f"[ANIMEAV1] search miss queries={queries!r}", flush=True)
    return None


def _episode_embeds(slug: str, episode: int) -> List[Dict[str, str]]:
    """Lista de {name, url, type} del audio pedido (DUB = latino, SUB = japonés con subtítulos)."""
    embeds: List[Dict[str, str]] = []
    try:
        r = requests.get(
            f"{_API_PUBLIC}/anime/{quote(slug)}/{int(episode)}",
            headers=browser_headers(**_HDR),
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            j = r.json()
            data = j.get("data") or j
            raw = data.get("embeds") or []
            for e in raw:
                if isinstance(e, dict) and e.get("url"):
                    embeds.append(
                        {
                            "name": str(e.get("name") or ""),
                            "url": str(e["url"]),
                            "type": str(e.get("type") or "SUB").upper(),
                        }
                    )
    except Exception as exc:
        print(f"[ANIMEAV1] episode api err: {exc}", flush=True)

    want = "SUB" if wanted() == "sub" else "DUB"
    embeds = [e for e in embeds if e["type"] == want]

    # Los hosters que mejor resuelven, primero.
    def score(e: Dict[str, str]) -> int:
        name = e["name"].lower()
        host = 0
        if "voe" in name or "voe" in e["url"]:
            host = 0
        elif "streamwish" in name or "wish" in e["url"]:
            host = 1
        elif "hls" in name:
            host = 2
        else:
            host = 3
        return host

    embeds.sort(key=score)
    return embeds


def _resolve_tv(
    content_id: str, season: int, episode: int, title_hint: str = ""
) -> Dict[str, Any]:
    titles = list(AnimeAv1Provider.titles(content_id, is_tv=True))
    if title_hint and title_hint.strip() and title_hint.strip() not in titles:
        titles.insert(0, title_hint.strip())
    if not titles:
        return empty_result(
            "animeav1",
            error="animeav1_needs_title",
            ref_url=_SITE + "/",
        )
    title = titles[0]
    # AnimeAV1 usa numeración lineal de episodios (no seasons separadas en API)
    ep_num = int(episode or 1)
    if int(season or 1) > 1:
        ep_num = (int(season) - 1) * 12 + int(episode or 1)

    print(
        f"[ANIMEAV1] resolve tv tmdb={content_id} S{season}E{episode} → ep={ep_num} q={titles!r}",
        flush=True,
    )
    slug = _search_slug(title, extra_titles=titles[1:])
    if not slug:
        return empty_result("animeav1", error="not_in_catalog", ref_url=_SITE + "/")
    print(f"[ANIMEAV1] slug={slug}", flush=True)

    embeds = _episode_embeds(slug, ep_num)
    if not embeds:
        return empty_result("animeav1", error="no_embeds", ref_url=_SITE + "/")
    print(
        f"[ANIMEAV1] embeds={len(embeds)} first={embeds[0].get('name')} {embeds[0].get('url','')[:60]}",
        flush=True,
    )

    def _looks_stream(u: str) -> bool:
        low = u.lower().split("?")[0]
        if any(x in low for x in (".css", ".js", ".json", ".png", ".jpg", ".svg", ".woff")):
            return False
        if "vidcache.net" in low:  # yourupload CDN suele morir desde datacenter
            return False
        if ".m3u8" in low or "/hls" in low or "master." in low:
            return True
        if low.endswith(".mp4") and "vidcache" not in low:
            return True
        if any(x in low for x in ("/stream/", "/video/", "/media/", "/play/")):
            return True
        return False

    candidates: List[str] = []
    ref = _SITE + "/"
    urls = []
    for emb in embeds[:12]:
        url = emb["url"]
        if not url.startswith("http"):
            continue
        if any(x in url for x in ("uns.bio", "zilla-networks", "mp4upload.com", "yourupload.com")):
            continue
        urls.append(url)
    with closing(discovery.results(lambda url: resolve_hoster_url(url, referer=ref), dict.fromkeys(urls))) as results:
        for streams in results:
            for stream in streams:
                if stream and stream.startswith("http") and _looks_stream(stream) and stream not in candidates:
                    candidates.append(stream)
            if any(".m3u8" in candidate.lower() for candidate in candidates):
                break

    if not candidates:
        return empty_result("animeav1", error="hoster_empty", ref_url=_SITE + "/")

    m3u8s = [c for c in candidates if ".m3u8" in c.lower()]
    ordered = m3u8s + [c for c in candidates if c not in m3u8s]
    best = None
    for c in ordered:
        ok, _ = validate_stream(c, ref=ref)
        if ok:
            best = c
            break
    if not best:
        return empty_result("animeav1", error="validation_failed", ref_url=_SITE + "/")
    print(f"[ANIMEAV1] OK streams={len(candidates)} best={best[:70]}", flush=True)
    return ok_result(
        "animeav1",
        best,
        candidates=ordered,
        ref_url=ref,
    )


class AnimeAv1Provider(BaseProvider):
    name = "animeav1"
    langs = ("es-MX", "sub")

    def resolve_movie(self, content_id: str, title_hint: str = "") -> Dict[str, Any]:
        # películas/ovas: tratar como ep 1
        try:
            return _resolve_tv(str(content_id), 1, 1, title_hint=title_hint or "")
        except Exception as exc:  # noqa: BLE001
            return empty_result(self.name, error=f"animeav1_exc:{type(exc).__name__}")

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1, title_hint: str = ""
    ) -> Dict[str, Any]:
        try:
            return _resolve_tv(
                str(content_id), int(season or 1), int(episode or 1), title_hint=title_hint or ""
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[ANIMEAV1] exception: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"animeav1_exc:{type(exc).__name__}")
