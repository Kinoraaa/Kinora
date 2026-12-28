"""
Provider ES anime: MonosChinos (monoschinos.st).

Catálogo anime sub/español. Live verificado:
  - Búsqueda /buscar?q=
  - Anime page → /ver/{slug}-episodio-N
  - data-player= base64 → embeds (filemoon, voe, mixdrop, dood, mp4upload, …)
  - hosters.resolve_hoster_url

Pruebas: "Los diarios de la boticaria" (kusuriya), "YATAGARASU" (karasu-wa-aruji…).
"""
from __future__ import annotations

import base64
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urljoin

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result
from streams.validate import validate_stream

_BASES = [
    "https://monoschinos.st",
    "https://monoschinos2.com",
]
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 14


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-419,es;q=0.9,en;q=0.5",
        "Accept-Encoding": "gzip, deflate",
    }
    if ref:
        h["Referer"] = ref
    return h


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(_headers())
    return s


def _get(sess: requests.Session, url: str, ref: str = "") -> Optional[str]:
    try:
        r = sess.get(url, headers=_headers(ref or url), timeout=_TIMEOUT)
        if r.status_code != 200:
            print(f"[MONOSCHINOS] GET {r.status_code} {url[:70]}", flush=True)
            return None
        return r.text or ""
    except Exception as exc:
        print(f"[MONOSCHINOS] GET fail {url[:70]}: {exc}", flush=True)
        return None


def _score_slug(query: str, slug: str, title_hint: str = "") -> int:
    q = re.sub(r"[^a-z0-9]+", " ", (query or "").lower()).split()
    s = slug.lower().replace("-", " ")
    if not q:
        return 0
    hits = sum(1 for t in q if t in s)
    # prefer base series over -s2 -s3 when query doesn't ask season
    if re.search(r"-s\d+", slug) and not re.search(r"\bs\d+\b|season|temporada", query.lower()):
        hits -= 1
    if title_hint:
        th = re.sub(r"[^a-z0-9]+", " ", title_hint.lower()).split()
        hits += sum(1 for t in th if t in s)
    return hits


def _search_anime(sess: requests.Session, base: str, queries: List[str]) -> Optional[str]:
    """La búsqueda del sitio ya filtra por título ES/JP; confiar en resultados.

    Preferir slug base (sin -s2/-s3) salvo que el query pida temporada.
    """
    best_url: Optional[str] = None
    best_score = -1
    for q in queries:
        if not q or len(q) < 2:
            continue
        url = f"{base}/buscar?q={quote(q)}"
        html = _get(sess, url, base + "/")
        if not html:
            continue
        found = re.findall(
            r'href="((?:https?://[^"]+)?/anime/([a-z0-9\-]+))"',
            html,
            re.I,
        )
        seen_slug = set()
        for href, slug in found:
            if slug in ("", "page", "genero", "categoria") or slug in seen_slug or slug.endswith(("-latino", "-castellano")):
                continue
            seen_slug.add(slug)
            sc = _score_slug(q, slug)
            # Site search already matched: base boost + prefer no season suffix
            sc += 3
            if re.search(r"-s\d+", slug) and not re.search(
                r"\bs\d+\b|season|temporada|2nd|3rd", q.lower()
            ):
                sc -= 2
            if sc > best_score:
                best_score = sc
                best_url = urljoin(base + "/", href)
        if best_url and best_score >= 3:
            break
    if best_url and best_score >= 0:
        print(f"[MONOSCHINOS] search hit score={best_score} {best_url}", flush=True)
        return best_url
    return None


def _episode_url(anime_url: str, episode: int) -> Optional[str]:
    """/anime/foo-sub-espanol → /ver/foo-episodio-N (strip -sub-espanol suffix variants)."""
    m = re.search(r"/anime/([a-z0-9\-]+)", anime_url, re.I)
    if not m:
        return None
    slug = m.group(1)
    # quitar sufijos de idioma del slug de anime
    for suf in (
        "-sub-espanol",
        "-espanol-latino",
        "-latino",
        "-castellano",
        "-sub",
        "-dub",
    ):
        if slug.endswith(suf):
            slug = slug[: -len(suf)]
            break
    base = anime_url.split("/anime/")[0]
    return f"{base}/ver/{slug}-episodio-{int(episode)}"


def _decode_players(html: str) -> List[str]:
    out: List[str] = []
    for raw in re.findall(r'data-player="([^"]+)"', html):
        try:
            pad = "=" * (-len(raw) % 4)
            url = base64.b64decode(raw + pad).decode("utf-8", errors="replace").strip()
            if url.startswith("http") and url not in out:
                out.append(url)
        except Exception:
            continue
    return out


def _resolve_from_episode(sess: requests.Session, ep_url: str, anime_url: str) -> Dict[str, Any]:
    html = _get(sess, ep_url, anime_url)
    if not html:
        return empty_result("monoschinos", error="ep_empty", ref_url=ep_url)
    embeds = _decode_players(html)
    if not embeds:
        return empty_result("monoschinos", error="no_embeds", ref_url=ep_url)

    skip = ("mega.nz", "gofile.io", "pixeldrain.com", "mediafire.com")
    ref = f"{urljoin(ep_url, '/')}"
    # Priorizar hosters que resolvemos bien desde DC
    def _emb_rank(u: str) -> int:
        low = u.lower()
        if "mp4upload" in low:
            return 0
        if "mixdrop" in low:
            return 1
        if "lulu" in low:
            return 2
        if "streamwish" in low or "dood" in low:
            return 3
        if "filemoon" in low or "bysekoze" in low:
            return 4
        if "voe" in low:
            return 5
        return 6
    embeds = sorted(embeds, key=_emb_rank)
    print(f"[MONOSCHINOS] embeds={len(embeds)} first={embeds[0][:60] if embeds else None}", flush=True)
    from streams.providers.hosters import resolve_embeds

    def playable(url):
        path = url.lower().split("?")[0]
        return (
            not any(marker in path for marker in (".css", ".js", ".json", ".png", ".jpg", ".svg", ".swf", "okcdn.ru"))
            and "&quot;" not in url and chr(92) + "u" not in url
        )

    eligible = [
        embed for embed in embeds[:6] if not any(marker in embed for marker in skip)
        and not any(marker in embed.lower() for marker in ("filemoon", "bysekoze", "voe.sx", "voe-un", "mega.nz"))
    ]
    candidates = resolve_embeds(eligible, referer=ref, accept=playable)

    if not candidates:
        return empty_result("monoschinos", error="hoster_empty", ref_url=ep_url)

    m3u8s = [c for c in candidates if ".m3u8" in c.lower()]
    ordered = m3u8s + [c for c in candidates if c not in m3u8s]
    best = None
    for c in ordered:
        ok, _ = validate_stream(c, stream_type=("mp4" if c.lower().split("?")[0].endswith(".mp4") else "hls"), ref="")
        if ok:
            best = c
            break
    if not best:
        # Devolver primer candidato aunque probe falle desde DC (cliente puede reproducir)
        best = ordered[0]
        print(f"[MONOSCHINOS] probe fail, returning first cand", flush=True)
    print(f"[MONOSCHINOS] OK best={best[:70]}", flush=True)
    st = "mp4" if best.lower().split("?")[0].endswith(".mp4") else "hls"
    return ok_result(
        "monoschinos",
        best,
        stream_type=st,
        candidates=ordered,
        ref_url=ref,
    )


def _resolve_tv(
    content_id: str, season: int, episode: int, title_hint: str = ""
) -> Dict[str, Any]:
    titles: List[str] = []
    if title_hint:
        titles.append(title_hint)
    titles.extend(MonosChinosProvider.titles(content_id, is_tv=True))
    # dedupe
    seen = set()
    queries = []
    for t in titles:
        t = (t or "").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            queries.append(t)
    if not queries:
        return empty_result("monoschinos", error="monoschinos_needs_title", ref_url=_BASES[0] + "/")

    print(
        f"[MONOSCHINOS] resolve tv tmdb={content_id} S{season}E{episode} q={queries!r}",
        flush=True,
    )
    sess = _session()
    anime_url = None
    used_base = _BASES[0]
    for base in _BASES:
        anime_url = _search_anime(sess, base, queries)
        if anime_url:
            used_base = base
            break
    if not anime_url:
        return empty_result("monoschinos", error="not_in_catalog", ref_url=_BASES[0] + "/")

    # Episodios suelen ser flat (no por temporada en el slug)
    ep_url = _episode_url(anime_url, episode)
    if not ep_url:
        return empty_result("monoschinos", error="bad_slug", ref_url=anime_url)
    print(f"[MONOSCHINOS] anime={anime_url} ep={ep_url}", flush=True)
    return _resolve_from_episode(sess, ep_url, anime_url)


class MonosChinosProvider(BaseProvider):
    name = "monoschinos"
    # Su catálogo es audio japonés con subtítulos en español.
    langs = ("sub",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        # Anime movies a veces están como episodio 1
        try:
            return _resolve_tv(str(content_id), 1, 1)
        except Exception as exc:  # noqa: BLE001
            return empty_result(self.name, error=f"monoschinos_exc:{type(exc).__name__}")

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        try:
            return _resolve_tv(str(content_id), int(season or 1), int(episode or 1))
        except Exception as exc:  # noqa: BLE001
            print(f"[MONOSCHINOS] exc: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"monoschinos_exc:{type(exc).__name__}")