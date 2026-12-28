"""
Provider ES anime doblado: Latanime (latanime.org).

Especializado en doblaje latino/castellano (hermanos de MonosChinos).
Live verificado (2026-10):
  - One Punch Man latino, Sailor Moon Crystal latino, Diarios de la Boticaria
  - /anime/{slug} y /anime/{slug}-latino
  - /ver/{slug}-episodio-N
  - data-player base64 → mp4upload, uqload, mixdrop, lulu…
"""
from __future__ import annotations

import base64
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from streams import guarded_requests as requests

from streams.audio import wanted
from streams.base import BaseProvider, empty_result, ok_result
from streams.validate import validate_stream

_BASE = "https://latanime.org"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 12


def _headers(ref: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.5",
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
        r = sess.get(url, headers=_headers(ref or _BASE), timeout=_TIMEOUT)
        if r.status_code != 200:
            return None
        if "Just a moment" in (r.text or "")[:800]:
            return None
        return r.text or ""
    except Exception as exc:
        print(f"[LATANIME] GET fail {url[:70]}: {exc}", flush=True)
        return None


def _find_anime_url(sess: requests.Session, queries: List[str]) -> Optional[str]:
    """Ficha del audio pedido: `-latino`, `-castellano` o sin sufijo (subtitulado)."""
    want = wanted()
    suffixes = {"es-MX": ("-latino", "-audio-latino"), "es-ES": ("-castellano", "-audio-castellano")}.get(want, ("",))
    tried = set()
    for q in queries:
        base_slug = LatanimeProvider.slug(q)
        if not base_slug or base_slug in tried:
            continue
        tried.add(base_slug)
        for slug in (base_slug + suffix for suffix in suffixes):
            url = f"{_BASE}/anime/{slug}"
            html = _get(sess, url)
            if not html:
                continue
            # Página válida si lista episodios
            if re.search(rf"/ver/{re.escape(slug)}-episodio-\d+", html) or "episodio" in html.lower():
                print(f"[LATANIME] anime hit slug={slug}", flush=True)
                return url
    # Fallback: página /animes?buscar= (catálogo ruidoso, score por slug)
    for q in queries[:2]:
        html = _get(sess, f"{_BASE}/animes?buscar={quote(q)}")
        if not html:
            continue
        found = re.findall(r'href="(https://latanime\.org/anime/([^"]+))"', html)
        best = None
        best_sc = -1
        qn = re.sub(r"[^a-z0-9]+", " ", q.lower())
        tokens = [t for t in qn.split() if len(t) > 2]
        for full, slug in found:
            low = slug.lower()
            if any(x in low for x in ("genero", "page", "categoria")):
                continue
            dub = "es-MX" if low.endswith("-latino") else "es-ES" if low.endswith("-castellano") else "sub"
            if dub != want:
                continue
            sc = 0
            for t in tokens:
                if t in low:
                    sc += 2
            if sc > best_sc:
                best_sc = sc
                best = full
        if best and best_sc >= 4:
            print(f"[LATANIME] search hit score={best_sc} {best}", flush=True)
            return best
    return None


def _episode_url(anime_url: str, episode: int) -> Optional[str]:
    m = re.search(r"/anime/([^/?#]+)", anime_url)
    if not m:
        return None
    slug = m.group(1)
    return f"{_BASE}/ver/{slug}-episodio-{int(episode)}"


def _extract_embeds(html: str) -> List[str]:
    out: List[str] = []
    for raw in re.findall(r'data-player="([^"]+)"', html):
        try:
            dec = base64.b64decode(raw).decode("utf-8", "ignore").strip()
        except Exception:
            continue
        if not dec.startswith("http"):
            continue
        if dec not in out:
            out.append(dec)
    return out


def _rank_embed(url: str) -> int:
    low = url.lower()
    if any(host in low for host in ("voe", "loritrainingstate", "cloudwindow")):
        return 0
    if "uqload" in low:
        return 1
    if "hexload" in low or "hexupload" in low:
        return 2
    if "savefiles" in low or "streamhls" in low:
        return 3
    if "mp4upload" in low:
        return 4
    if "mixdrop" in low or "mxdrop" in low:
        return 5
    if "lulu" in low:
        return 6
    if any(host in low for host in ("filemoon", "bysekoze", "dood", "ok.ru")):
        return 9
    return 7


def _resolve_tv(
    content_id: str,
    season: int,
    episode: int,
    *,
    title_hint: str = "",
) -> Dict[str, Any]:
    sess = _session()
    queries: List[str] = []
    if title_hint:
        queries.append(title_hint)
    queries.extend(LatanimeProvider.titles(content_id, is_tv=True))
    # dedupe
    seen = set()
    qlist = []
    for q in queries:
        k = q.lower().strip()
        if k and k not in seen:
            seen.add(k)
            qlist.append(q)
    print(
        f"[LATANIME] resolve tv tmdb={content_id} S{season}E{episode} q={qlist[:3]}",
        flush=True,
    )
    if not qlist:
        return empty_result("latanime", error="latanime_needs_title")

    anime_url = _find_anime_url(sess, qlist)
    if not anime_url:
        return empty_result("latanime", error="not_in_catalog")

    # Episodios flat (número absoluto, no por temporada en la mayoría)
    # Si season>1 y no hay hits, probar offset aproximado no fiable → solo ep number
    ep_url = _episode_url(anime_url, int(episode or 1))
    if not ep_url:
        return empty_result("latanime", error="bad_slug", ref_url=anime_url)

    print(f"[LATANIME] ep={ep_url}", flush=True)
    html = _get(sess, ep_url, ref=anime_url)
    if not html:
        # Si S>1, a veces el ep es continuo: no inventamos offset
        return empty_result("latanime", error="episode_not_found", ref_url=anime_url)

    embeds = _extract_embeds(html)
    embeds = sorted(embeds, key=_rank_embed)
    print(
        f"[LATANIME] embeds={len(embeds)} first={embeds[0] if embeds else None}",
        flush=True,
    )
    if not embeds:
        return empty_result("latanime", error="no_embeds", ref_url=ep_url)

    from streams.providers.hosters import resolve_embeds

    def playable(url):
        path = url.lower().split("?")[0]
        return not any(ext in path for ext in (".css", ".js", ".json", ".png", ".jpg", ".svg"))

    ref = _BASE + "/"
    candidates = resolve_embeds(embeds[:8], referer=ref, accept=playable)

    if not candidates:
        return empty_result("latanime", error="hoster_empty", ref_url=ep_url)

    # Validar
    best = None
    valid: List[str] = []
    for u in candidates:
        st = "mp4" if u.lower().split("?")[0].endswith(".mp4") else "hls"
        ok, _ = validate_stream(u, stream_type=st, ref="")
        if ok:
            valid.append(u)
            if best is None:
                best = u
    if not best:
        return empty_result("latanime", error="validation_failed", ref_url=ep_url)

    print(f"[LATANIME] OK best={best[:70]}", flush=True)
    st = "mp4" if best.lower().split("?")[0].endswith(".mp4") else "hls"
    return ok_result(
        "latanime",
        stream_url=best,
        stream_type=st,
        ref_url=ref,
        candidates=valid,
        headers={"Referer": "https://www.mp4upload.com/" if "mp4upload" in best else ref},
    )


class LatanimeProvider(BaseProvider):
    name = "latanime"
    langs = ("es-MX", "es-ES", "sub")

    def resolve_movie(self, content_id: str, **kwargs: Any) -> Dict[str, Any]:
        try:
            return _resolve_tv(str(content_id), 1, 1, title_hint=kwargs.get("title") or "")
        except Exception as exc:
            return empty_result(self.name, error=f"latanime_exc:{type(exc).__name__}")

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1, **kwargs: Any
    ) -> Dict[str, Any]:
        try:
            return _resolve_tv(
                str(content_id),
                int(season or 1),
                int(episode or 1),
                title_hint=kwargs.get("title") or "",
            )
        except Exception as exc:
            print(f"[LATANIME] exc: {type(exc).__name__}: {exc}", flush=True)
            return empty_result(self.name, error=f"latanime_exc:{type(exc).__name__}")