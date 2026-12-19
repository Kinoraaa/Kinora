"""
Provider FR anime: Voiranime (voiranime.rip) — VOSTFR / VF.

Flujo verificado (live 2026-12, sitio nuevo):
  1) GET /search.php?q=<título> → tarjetas `class="card-base"` por temporada
     (ej. One Piece Saison 1 = /one-piece-1/, Saison 2 = /one-piece-saison-2/).
  2) /{card}/saison-{N}/episode-{E}/{vostfr|vf}/
     El {N} interno se lee del JSON-LD `containsSeason` de la ficha (algunas
     temporadas largas usan numeración interna distinta, p. ej. One Piece 2 → 29).
  3) La página trae `#epLecteurSelect` con <option value="https://..."> de cada
     lector (ansembed, voembed, vidmoly, sibnet…).
  4) ansembed/voembed: el id del vídeo vale en ambos mirrors y el embed expone
     el master.m3u8. Otros hosters se resuelven con hosters.resolve_hoster_url;
     Sibnet se extrae de su shell.
"""
from __future__ import annotations

import html as html_lib
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get
from streams.providers.hosters import resolve_hoster_url, resolve_voe
from streams.title_match import pick_search_result, titles_for

_ORIGIN = "https://voiranime.rip"
_LANG_PREF = ("vostfr", "vf")
_EMBED_MIRRORS = ("https://ansembed.net", "https://voembed.net")
_EMBED_HOSTS = ("ansembed", "asnembed", "voembed", "vidmoly", "uqload")
_MAX_OPTIONS = 6

_STREAM_RE = re.compile(r"https?://[^\"'\s<>]+\.m3u8[^\"'\s<>]*")
_FILE_RE = re.compile(
    r"(?:sources\s*:\s*\[\s*\{\s*file\s*:\s*['\"]|['\"]file['\"]\s*:\s*['\"])(https?://[^'\"]+)"
)
_OPTION_RE = re.compile(
    r'<select\b[^>]*\bid=["\']epLecteurSelect["\'][^>]*>(.*?)</select>', re.I | re.S
)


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


def _norm(text: str) -> str:
    s = (text or "").lower()
    rep = {"á": "a", "à": "a", "â": "a", "ä": "a", "é": "e", "è": "e", "ê": "e",
           "í": "i", "ì": "i", "î": "i", "ó": "o", "ò": "o", "ô": "o", "ö": "o",
           "ú": "u", "ù": "u", "û": "u", "ü": "u", "ç": "c", "ñ": "n"}
    s = "".join(rep.get(ch, ch) for ch in s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def _cards(query: str) -> List[Dict[str, str]]:
    """Tarjetas del buscador: {href, title}."""
    html = _get(f"{_ORIGIN}/search.php?q={urllib.parse.quote(query)}")
    if not html:
        return []
    out: List[Dict[str, str]] = []
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html, re.S | re.I):
        attrs, body = m.group(1), m.group(2)
        if "card-base" not in attrs:
            continue
        hm = re.search(r'href=["\']([^"\']+)["\']', attrs)
        if not hm:
            continue
        href = hm.group(1)
        if href.startswith("/"):
            href = _ORIGIN + href
        if href in {c["href"] for c in out}:
            continue
        title = html_lib.unescape(re.sub(r"<[^>]+>", " ", body))
        title = re.sub(r"\s+", " ", title).strip()
        out.append({"href": href, "title": title})
    return out


def _card_season(card: Dict[str, str]) -> Optional[int]:
    m = re.search(r"\bsaison\s+(\d+)\b", _norm(card.get("title")))
    if m:
        return int(m.group(1))
    slug = card.get("href", "").rstrip("/").rsplit("/", 1)[-1]
    m = re.search(r"-saison-(\d+)$", slug)
    if m:
        return int(m.group(1))
    return None


def _pick(titles: List[str], season: int) -> Optional[str]:
    """Elige la tarjeta de la serie para la temporada pedida."""
    for query in titles[:2]:
        cards = _cards(query)
        if not cards:
            continue
        scored: List[Tuple[int, str]] = []
        for card in cards:
            text_norm = _norm(card["title"])
            if text_norm.startswith("film") or "| film" in text_norm:
                continue
            title_norm = None
            for title in titles:
                tn = _norm(title)
                if tn and tn in text_norm:
                    title_norm = tn
                    break
            if not title_norm:
                continue
            score = 10
            if text_norm == title_norm or text_norm.startswith(title_norm + " saison"):
                score += 5
            cs = _card_season(card)
            if cs == int(season):
                score += 100
            elif cs is not None:
                score -= 50
            elif int(season) == 1:
                score += 20
            scored.append((score, card["href"]))
        if scored:
            scored.sort(key=lambda x: x[0], reverse=True)
            if scored[0][0] > 0:
                return scored[0][1]
        # Compatibilidad: enlace exacto por slug
        best = pick_search_result(titles, [c["href"] for c in cards])
        if best:
            return best
    return None


def _season_numbers(card_url: str) -> List[int]:
    """Números de temporada internos que enlaza la ficha (JSON-LD)."""
    html = _get(card_url, card_url)
    if not html:
        return []
    nums: List[int] = []
    for m in re.finditer(r"https://voiranime\.rip/[^\"\\]*?/saison-(\d+)/", html):
        n = int(m.group(1))
        if n not in nums:
            nums.append(n)
    return nums


def _episode_pages(series: str, season: int, episode: int) -> List[str]:
    """URLs del episodio por preferencia de audio; se prueban en orden."""
    base = series.rstrip("/")
    season = max(1, int(season or 1))
    episode = max(1, int(episode or 1))
    nums = _season_numbers(series)
    if season in nums:
        internal = season
    elif len(nums) == 1:
        internal = nums[0]
    elif nums:
        internal = nums[0]
    else:
        internal = season
    out: List[str] = []
    for lang in _LANG_PREF:
        for url in (
            f"{base}/saison-{internal}/episode-{episode}/{lang}/",
            f"{base}/saison-{season}/episode-{episode}/{lang}/",
            f"{base}/episode-{episode}/{lang}/",
        ):
            if url not in out:
                out.append(url)
    return out


def _options(html: str) -> List[str]:
    """URLs de `#epLecteurSelect` (cada lector del episodio)."""
    m = _OPTION_RE.search(html or "")
    block = m.group(1) if m else html
    out = []
    for val in re.findall(r'<option[^>]*\bvalue=["\']([^"\']+)["\']', block, re.I):
        val = html_lib.unescape(val).strip()
        if val.startswith("http") and val not in out:
            out.append(val)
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


def _resolve_sibnet(url: str, ref: str) -> List[str]:
    """video.sibnet.ru/shell.php?videoid=... → mp4 directo si el shell responde."""
    try:
        r = get(url, headers=_headers(ref), timeout=8)
    except Exception:  # noqa: BLE001
        return []
    if r.status_code != 200:
        return []
    html = r.text or ""
    patterns = (
        r"""file\s*:\s*["'](https?://[^"']+)["']""",
        r"""src\s*:\s*["'](https?://[^"']+\.mp4[^"']*)["']""",
        r"""(https?://video\.sibnet\.ru/[^"'\s<>]+\.mp4[^"'\s<>]*)""",
        r"""(https?://[^"'\s<>]+\.mp4[^"'\s<>]*)""",
    )
    out: List[str] = []
    for pat in patterns:
        for u in re.findall(pat, html, re.I):
            u = html_lib.unescape(u).replace("\\/", "/")
            if u.startswith("http") and u not in out:
                out.append(u)
        if out:
            break
    return out


def _streams_from_option(url: str, ref: str) -> List[str]:
    low = url.lower()
    if any(h in low for h in _EMBED_HOSTS):
        m = re.search(r"/(?:embed-|w/)([a-zA-Z0-9_-]{6,24})", url)
        if m and ("ansembed" in low or "asnembed" in low or "voembed" in low):
            streams = _streams_from_embed(m.group(1), ref)
            if streams:
                return streams
    if "sibnet" in low:
        return _resolve_sibnet(url, ref)
    if ".m3u8" in low or ".mp4" in low:
        return [url]
    # Dominios rotativos de VOE (p. ej. allisonargueworker.com/e/ID).
    if re.search(r"/e/[A-Za-z0-9]{6,}", url) and not any(h in low for h in _EMBED_HOSTS):
        try:
            streams = resolve_voe(url, referer=ref)
            if streams:
                return streams
        except Exception:  # noqa: BLE001
            pass
    try:
        streams = resolve_hoster_url(url, referer=ref) or []
        return [u for u in streams if "test-videos.co.uk" not in u]
    except Exception:  # noqa: BLE001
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

    picked = _pick(titles, int(season))
    series: List[str] = []
    if picked and picked not in series:
        series.append(picked)
    if not series:
        # El slug del sitio es predecible; último recurso.
        for title in titles[:1]:
            slug = BaseProvider.slug(title)
            if len(slug) >= 3:
                series.append(f"{_ORIGIN}/{slug}/")
    if not series:
        return empty_result("voiranime", error="voiranime_not_found", ref_url=_ORIGIN + "/")

    for name in series:
        print(f"[VOIRANIME] serie={name}", flush=True)
        for page in _episode_pages(name, season, episode):
            html = _get(page, name)
            if not html:
                continue
            options = _options(html)
            if not options:
                continue
            audio = _audio_of(page)
            streams: List[str] = []
            for opt in options[:_MAX_OPTIONS]:
                for url in _streams_from_option(opt, page):
                    if url not in streams:
                        streams.append(url)
                if streams:
                    break
            if not streams:
                print(f"[VOIRANIME] {page} sin stream ({len(options)} opciones)", flush=True)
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
