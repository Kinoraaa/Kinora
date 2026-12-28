"""
Provider ES: pelisforte.se → hosters mp4.nu / okhd.nu / n1mwq.org / byseraguci.com.

Flujo (sale de los scrapes de la ficha real):
  1. Buscar título en www2.pelisforte.se/?s= (el buscador no encuentra frases
     largas: se prueban variantes y palabras sueltas).
  2. Abrir ficha /pelicula/{slug} y sacar los iframes `mp4.nu/?h=`.
  3. `mp4.nu/r.php?h=<token>` responde 302 a un embed: `okhd.nu/embed-<code>.html`
     u `byseraguci.com/e/<code>/<file>.mp4`.
  4. En los de okhd el `master.m3u8` (con token fresco) está dentro del packer de
     jwplayer: se desempaqueta y se devuelve.

Los de byseraguci son Byse: `hosters.resolve_byse` está apagado salvo que se
ponga `STREAM_BYSE=1`. n1mwq.org sigue pidiendo un captcha
que no se puede resolver sin navegador.

También acepta content_id = código corto (bno5au9a5765) para debug.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get as http_get
from streams.providers.hosters import byse_enabled, looks_like_stream, unpack_packer
from streams.title_match import titles_for, pick_search_result

_BASE = "https://www2.pelisforte.se"
_REF = _BASE + "/"
_TIMEOUT = 14
_CODE_RE = re.compile(r"^[a-z0-9]{10,16}$", re.I)
_MP4NU_TOKEN_RE = re.compile(r"https?://mp4\.nu/\?h=([A-Za-z0-9_\-=]+)", re.I)
_OKHD_EMBED_RE = re.compile(r"https?://[a-z0-9.-]*okhd\.nu/embed-([a-z0-9]+)\.html", re.I)
# El buscador de pelisforte no devuelve nada con frases largas: se prueban
# también las palabras significativas por separado.
_STOPWORDS = {
    "el", "la", "los", "las", "un", "una", "de", "del", "y", "o", "a", "al", "en",
    "the", "of", "and", "to", "in", "on", "le", "les", "der", "die", "das", "und",
}
_M3U8_RE = re.compile(r"https?://[^\s'\"<>]+\.m3u8[^\s'\"<>]*", re.I)
_MP4_RE = re.compile(r"https?://[^\s'\"<>]+\.mp4[^\s'\"<>]*", re.I)
_HOSTER_IFRAME_RE = re.compile(
    r"""(?:src|data-src|href)=["'](https?://(?:n1mwq\.org|byseraguci\.com|mp4\.nu|filemoon\.[a-z]+|streamwish\.[a-z]+)[^"']+)["']""",
    re.I,
)
_N1_CODE_RE = re.compile(
    r"(?:n1mwq\.org|byseraguci\.com)/(?:yhw|s9lix|xa8l|e)/([a-z0-9]{8,16})",
    re.I,
)


def _get(url: str, ref: str = _REF) -> Tuple[int, str]:
    r = http_get(
        url,
        headers=browser_headers(Referer=ref, Accept="text/html,application/json,*/*"),
        timeout=_TIMEOUT,
    )
    code = int(getattr(r, "status_code", 0) or 0)
    text = getattr(r, "text", "") or ""
    r.close()
    return code, text


def _search_variants(query: str) -> List[str]:
    """Variantes de búsqueda: frase, sin año, sin stopwords y palabras sueltas."""
    q = (query or "").strip()
    out: List[str] = []

    def add(v: str) -> None:
        v = re.sub(r"\s{2,}", " ", (v or "").strip())
        if v and v.lower() not in {x.lower() for x in out}:
            out.append(v)

    no_year = re.sub(r"\b(19|20)\d{2}\b", "", q).strip()
    words = [w for w in re.split(r"[^\w]+", no_year) if w]
    significant = [w for w in words if len(w) > 2 and w.lower() not in _STOPWORDS]
    add(q)
    add(no_year)
    add(" ".join(significant))
    # Con dos palabras ya devuelve 0 resultados, así que se prueban sueltas
    # (la más larga primero) y `pick_search_result` filtra el ruido.
    for w in sorted(significant, key=len, reverse=True)[:2]:
        add(w)
    return out


def _search_pelisforte(query: str) -> List[str]:
    links: List[str] = []
    for variant in _search_variants(query):
        url = f"{_BASE}/?s={quote(variant)}"
        status, html = _get(url)
        if status >= 400 or not html:
            continue
        for m in re.finditer(
            r'href=["\'](https?://www2\.pelisforte\.se/pelicula/[^"\']+)["\']',
            html,
            re.I,
        ):
            u = m.group(1).split("#")[0]
            if u not in links:
                links.append(u)
        for m in re.finditer(r'href=["\'](/pelicula/[^"\']+)["\']', html, re.I):
            u = urljoin(_BASE, m.group(1).split("#")[0])
            if u not in links:
                links.append(u)
        if len(links) >= 24:
            break
    return links


def _get_no_redirect(url: str, ref: str) -> Tuple[int, str]:
    """GET sin seguir redirecciones: devuelve (status, Location)."""
    r = http_get(
        url,
        headers=browser_headers(Referer=ref, Accept="text/html,*/*"),
        timeout=_TIMEOUT,
        allow_redirects=False,
    )
    code = int(getattr(r, "status_code", 0) or 0)
    loc = getattr(r, "headers", {}).get("Location") or ""
    r.close()
    return code, loc


def _mp4nu_embeds(html: str) -> List[str]:
    """Sigue `mp4.nu/r.php?h=<token>` (302) hasta el embed final."""
    embeds: List[str] = []
    for token in dict.fromkeys(_MP4NU_TOKEN_RE.findall(html or "")):
        url = f"https://mp4.nu/r.php?h={token}"
        ref = f"https://mp4.nu/?h={token}"
        for _ in range(4):
            try:
                status, loc = _get_no_redirect(url, ref)
            except Exception as exc:  # noqa: BLE001
                print(f"[N1MWQ] mp4nu {token[:8]}: {exc}", flush=True)
                break
            if status in (301, 302, 303, 307, 308) and loc:
                url = loc if loc.startswith("http") else urljoin("https://mp4.nu/", loc.lstrip("/"))
                continue
            break
        if url not in embeds:
            embeds.append(url)
    return embeds


def _resolve_okhd(embed_url: str) -> List[str]:
    """El embed de okhd lleva el `master.m3u8` dentro del packer de jwplayer."""
    try:
        status, body = _get(embed_url, ref="https://mp4.nu/")
    except Exception as exc:  # noqa: BLE001
        print(f"[N1MWQ] okhd fail: {exc}", flush=True)
        return []
    if status >= 400 or not body:
        return []
    text = body
    if "function(p,a,c,k,e" in body:
        try:
            text = unpack_packer(body) or body
        except Exception as exc:  # noqa: BLE001
            print(f"[N1MWQ] unpack fail: {exc}", flush=True)
    out: List[str] = []
    for rx in (_M3U8_RE, _MP4_RE):
        for m in rx.findall(text):
            u = m.replace("\\/", "/")
            if looks_like_stream(u) and u not in out:
                out.append(u)
    return out


def _score_link(url: str, query: str) -> int:
    slug = url.rstrip("/").split("/")[-1].lower()
    q = BaseProvider.slug(query)
    score = 0
    if q and q in slug:
        score += 50
    for part in q.split("-"):
        if len(part) > 2 and part in slug:
            score += 5
    # prefer year-ish
    if re.search(r"19\d{2}|20\d{2}", slug):
        score += 2
    return score


def _pick_best(links: List[str], query: str) -> Optional[str]:
    if not links:
        return None
    ranked = sorted(links, key=lambda u: _score_link(u, query), reverse=True)
    return ranked[0]


def _extract_hoster_urls(html: str) -> List[str]:
    out: List[str] = []
    for m in _HOSTER_IFRAME_RE.finditer(html or ""):
        u = m.group(1)
        if u not in out:
            out.append(u)
    for m in re.finditer(r"https?://n1mwq\.org/[^\s'\"<>]+", html or "", re.I):
        if m.group(0) not in out:
            out.append(m.group(0))
    for m in re.finditer(r"https?://byseraguci\.com/[^\s'\"<>]+", html or "", re.I):
        if m.group(0) not in out:
            out.append(m.group(0))
    return out


def _codes_from_urls(urls: List[str]) -> List[str]:
    codes: List[str] = []
    for u in urls:
        m = _N1_CODE_RE.search(u)
        if m:
            c = m.group(1)
            if c not in codes:
                codes.append(c)
        # /e/CODE/filename
        m2 = re.search(r"/e/([a-z0-9]{8,16})/", u, re.I)
        if m2:
            c = m2.group(1)
            if c not in codes:
                codes.append(c)
    return codes


def _resolve_n1_code(code: str) -> List[str]:
    """Intenta sacar m3u8 fresco del API / página del hoster."""
    found: List[str] = []
    # n1mwq.org y byseraguci son la misma red (Byse): sin resolverla en el servidor
    # solo queda su reproductor, y las siete rutas de abajo no traen ningún vídeo.
    cancel.note_embed(f"https://byseraguci.com/e/{code}")
    if not byse_enabled():
        return found
    try:
        from streams.providers.hosters import resolve_byse

        found = resolve_byse(f"https://byseraguci.com/e/{code}", _REF)
        if found:
            return found
    except Exception:  # noqa: BLE001 - Byse caído: seguir con las rutas viejas
        pass
    paths = [
        f"https://n1mwq.org/yhw/{code}",
        f"https://n1mwq.org/s9lix/{code}",
        f"https://n1mwq.org/xa8l/{code}",
        f"https://byseraguci.com/e/{code}",
        f"https://n1mwq.org/api/videos/{code}/embed/playback",
        f"https://n1mwq.org/api/videos/{code}/embed/details",
        f"https://byseraguci.com/api/videos/{code}/embed/details",
    ]
    for url in paths:
        try:
            status, body = _get(url, ref=f"https://n1mwq.org/yhw/{code}")
            if status >= 400 and status != 405:
                continue
            for rx in (_M3U8_RE, _MP4_RE):
                for m in rx.findall(body):
                    u = m.replace("\\/", "/")
                    if "ping.gif" in u or "preroll" in u:
                        continue
                    if u not in found:
                        found.append(u)
            # JSON source fields
            for m in re.finditer(
                r'"(?:file|src|source|url|hls|stream)"\s*:\s*"(https?://[^"]+)"',
                body,
            ):
                u = m.group(1).replace("\\/", "/")
                if (".m3u8" in u or ".mp4" in u) and u not in found:
                    found.append(u)
            if found:
                break
        except Exception as exc:  # noqa: BLE001
            print(f"[N1MWQ] code {code} {url}: {exc}", flush=True)
    return found


def _resolve_mp4nu(embed_url: str) -> List[str]:
    try:
        status, body = _get(embed_url, ref=_REF)
        if status >= 400:
            return []
        out: List[str] = []
        for rx in (_M3U8_RE, _MP4_RE):
            for m in rx.findall(body):
                u = m.replace("\\/", "/")
                if u not in out:
                    out.append(u)
        for m in re.finditer(
            r'["\'](https?://[^"\']+\.(?:m3u8|mp4)[^"\']*)["\']', body, re.I
        ):
            u = m.group(1)
            if u not in out:
                out.append(u)
        return out
    except Exception as exc:  # noqa: BLE001
        print(f"[N1MWQ] mp4nu fail: {exc}", flush=True)
        return []


def _resolve_from_page(page_url: str) -> List[str]:
    status, html = _get(page_url)
    if status >= 400 or not html:
        return []
    streams: List[str] = []
    # Camino que funciona: mp4.nu/?h= → r.php (302) → okhd.nu/embed-*.html,
    # donde el packer trae el master.m3u8 con token recién generado.
    embeds = _mp4nu_embeds(html)
    print(f"[N1MWQ] page embeds={len(embeds)}", flush=True)
    for embed in embeds:
        if _OKHD_EMBED_RE.search(embed):
            streams = _resolve_okhd(embed)
            if streams:
                print(f"[N1MWQ] okhd OK {embed.split('/')[-1][:40]}", flush=True)
                return streams

    hosters = _extract_hoster_urls(html)
    print(f"[N1MWQ] page hosters={len(hosters)}", flush=True)
    codes = _codes_from_urls(hosters)
    for code in codes:
        streams.extend(_resolve_n1_code(code))
        if streams:
            return streams
    for h in hosters:
        if "mp4.nu" in h:
            streams.extend(_resolve_mp4nu(h))
            if streams:
                return streams
        if "byseraguci" in h:
            from streams.providers.hosters import resolve_byse

            streams.extend(resolve_byse(h, page_url))
            if streams:
                return streams
        if byse_enabled() and ("n1mwq" in h or "byseraguci" in h):
            try:
                st, body = _get(h, ref=page_url)
                for rx in (_M3U8_RE, _MP4_RE):
                    for m in rx.findall(body):
                        u = m.replace("\\/", "/")
                        if u not in streams:
                            streams.append(u)
                if streams:
                    return streams
            except Exception:  # noqa: BLE001
                pass
    # direct media on page
    for rx in (_M3U8_RE, _MP4_RE):
        for m in rx.findall(html):
            u = m.replace("\\/", "/")
            if "ping.gif" not in u and u not in streams:
                streams.append(u)
    return streams


def _pick(links: List[str], titles) -> Optional[str]:
    """`pick_search_result` sin el id del post del slug.

    Las fichas de pelisforte terminan en un id numérico (`obsesion-2026-1780442391`)
    que el scorer cuenta como palabra extra del título y descarta la ficha buena.
    """
    best = pick_search_result(titles, links)
    if best:
        return best
    cleaned: Dict[str, str] = {}
    for u in links:
        cleaned.setdefault(re.sub(r"-\d{6,}(?=/|$)", "", u), u)
    hit = pick_search_result(titles, list(cleaned))
    return cleaned.get(hit) if hit else None


def _resolve_by_query(
    query: str,
    titles=None,
    seen_pages: Optional[set] = None,
) -> Dict[str, Any]:
    print(f"[N1MWQ] search {query!r}", flush=True)
    links = _search_pelisforte(query)
    if not links:
        return empty_result("n1mwq", error="n1mwq_not_in_catalog", ref_url=_REF)
    best = _pick(links, titles or [query])
    if not best:
        return empty_result("n1mwq", error="n1mwq_no_match", ref_url=_REF)
    print(f"[N1MWQ] pick {best}", flush=True)
    # Varias variantes del mismo título acaban en la misma ficha: no repetir el scrape.
    if seen_pages is not None:
        if best in seen_pages:
            return empty_result("n1mwq", error="n1mwq_no_stream", ref_url=best)
        seen_pages.add(best)
    streams = _resolve_from_page(best)
    if not streams:
        return empty_result("n1mwq", error="n1mwq_no_stream", ref_url=best)
    return ok_result(
        "n1mwq",
        streams[0],
        candidates=streams,
        ref_url=best,
    )


class N1mwqProvider(BaseProvider):
    name = "n1mwq"
    # El sitio no dice el audio de cada enlace: solo se usa para latino.
    langs = ("es-MX",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        cid = (content_id or "").strip()
        if _CODE_RE.match(cid) and not cid.isdigit():
            urls = _resolve_n1_code(cid)
            if urls:
                return ok_result(self.name, urls[0], candidates=urls, ref_url=_REF)
            return empty_result(self.name, error="n1mwq_code_fail", ref_url=_REF)
        titles = titles_for(cid, is_tv=False)
        if not titles:
            return empty_result(self.name, error="needs_title", ref_url=_REF)
        last = empty_result(self.name, error="n1mwq_no_stream", ref_url=_REF)
        seen: set = set()
        for query in list(titles)[:4]:
            last = _resolve_by_query(query, titles, seen)
            if last.get("stream_url"):
                return last
        return last

    def resolve_tv(
        self,
        content_id: str,
        season: int = 1,
        episode: int = 1,
    ) -> Dict[str, Any]:
        return empty_result(self.name, error="tv_unsupported", ref_url=_REF)
