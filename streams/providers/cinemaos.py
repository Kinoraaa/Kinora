"""Provider EN/FR: Cinemaos (cinemaos.in, espejo sin Turnstile de cinemaos.tech).

Flujo (reconstruido de la web, implementación propia):

  1) La ficha `/watch/movie/<tmdb>` o `/watch/tv/<tmdb>?season=S&episode=E`
     trae en el RSC de Next.js el `scrapeToken` (`<epoch>.<hex>`) y el
     `imdb_id` del título. La web solo muestra `scraper=mb2`, pero el
     reproductor pide en paralelo varios scrapers a `/api/relay/scrape`:
     `mb2` (MovieBox MP4), `f8` (Bolt HLS), `nx` (Nxsha HLS/DASH), etc.
  2) Cada petición lleva `secret`: HMAC-SHA256 encadenado sobre
     `tmdbId:<id>[|imdbId:<tt>][|seasonId:<s>|episodeId:<e>]` y `_st` con el
     token de la ficha. La respuesta trae `data` cifrado.
  3) El sobre se descifra como en el cliente: PBKDF2-HMAC-SHA256 (100.000
     iteraciones, `salt`, clave pública del cliente) → AES-256-GCM (`cin` es
     el IV y `encrypted + mao` el texto cifrado con etiqueta).
  4) Se queda solo con fuentes reproducibles (HLS o MP4; DASH no lo soporta
     el reproductor) cuyo audio sea el pedido: en inglés por la etiqueta
     (`langCode= en/eng` o `language= English`); en francés por la pista
     `LANGUAGE="fr"` del master HLS (Nxsha multi-audio) o por «OST/Original»
     cuando la obra se rodó en francés.
  5) Los hosts de los CDN no están en la allowlist de Kinora y el de MovieBox
     (`bcdnt.hakunaymatata.com`) responde 429 si recibe cualquier `Referer`;
     por eso el resultado no propone `ref_url` y `hls_local` omite el
     `Referer` para ese CDN. El proxy usa las cabeceras de navegador.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from streams import http_client
from streams.audio import family, original_language, track_langs
from streams.base import BaseProvider, empty_result, ok_result
from streams.cancel import audio_language
from streams.concurrent_lookup import discovery
from streams.title_match import titles_for

_BASE = (os.environ.get("CINEMAOS_BASE_URL") or "https://cinemaos.in").rstrip("/")
_REF = _BASE + "/"
_TIMEOUT = 12.0
_API_TIMEOUT = 16.0
_MASTER_TIMEOUT = 5.0

# Scrapers que el reproductor consulta y que aportan audio inglés/francés.
_SCRAPERS: Tuple[str, ...] = ("mb2", "f8", "nx")
_SCRAPER_ORDER = {"mb2": 0, "f8": 1, "nx": 2}

# Claves públicas del cliente (misma pareja que usa la web para `secret`).
_SECRET_KEY_1 = "a7f3b9c2e8d4f1a6b5c9e2d7f4a8b3c6e1d9f7a4b2c8e5d3f9a6b4c1e7d2f8a5"
_SECRET_KEY_2 = "d3f8a5b2c9e6d1f7a4b8c5e2d9f3a6b1c7e4d8f2a9b5c3e7d4f1a8b6c2e9d5f3"
_CONTENT_KEY = b"a1b2c3d4e4f6477658455678901477567890abcdef1234567890abcdef123456"

_NEUTRAL_LABELS = ("", "multi", "original", "ost", "auto")
_MAX_CANDIDATES = 12

_TOKEN_RE = re.compile(r'scrapeToken\\?":\\?"([0-9]+\.[0-9a-f]+)')
_IMDB_RE = re.compile(r'imdb_id\\?":\\?"(tt\d{6,})')
_RES_RE = re.compile(r"(\d{3,4})")


def _headers(referer: str = "") -> Dict[str, str]:
    h = {
        "User-Agent": http_client.UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if referer:
        h["Referer"] = referer
    return h


def _page_url(tmdb: str, is_tv: bool, season: Any = "", episode: Any = "") -> str:
    path = f"/watch/{'tv' if is_tv else 'movie'}/{tmdb}"
    if is_tv:
        path += f"?season={int(season or 1)}&episode={int(episode or 1)}"
    return _BASE + path


def _parse_page(html: str) -> Tuple[str, str]:
    """`scrapeToken` e `imdb_id` del HTML de la ficha (RSC de Next.js)."""
    token = _TOKEN_RE.search(html or "")
    if not token:
        return "", ""
    imdb = _IMDB_RE.search(html or "")
    return token.group(1), (imdb.group(1) if imdb else "")


def _secret(tmdb: Any, imdb: str = "", season: Any = "", episode: Any = "") -> str:
    """HMAC encadenado que firma la petición de scrape."""
    parts = ["tmdbId:" + str(tmdb)]
    if imdb:
        parts.append("imdbId:" + str(imdb))
    if season not in ("", None):
        parts.append("seasonId:" + str(season))
    if episode not in ("", None):
        parts.append("episodeId:" + str(episode))
    first = hmac.new(
        _SECRET_KEY_1.encode("ascii"), "|".join(parts).encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return hmac.new(
        _SECRET_KEY_2.encode("ascii"), first.encode("ascii"), hashlib.sha256
    ).hexdigest()


def _scrape_url(
    scraper: str,
    *,
    kind: str,
    tmdb: Any,
    title: str,
    year: Any,
    imdb: str,
    token: str,
    season: Any = "",
    episode: Any = "",
) -> str:
    params: List[Tuple[str, str]] = [("type", kind), ("tmdbId", str(tmdb))]
    if imdb:
        params.append(("imdbId", imdb))
    if kind == "tv":
        params += [("seasonId", str(season)), ("episodeId", str(episode))]
    params.append(("t", str(title or "")))
    if year:
        params.append(("ry", str(year)))
    params.append((
        "secret",
        _secret(
            tmdb, imdb,
            season if kind == "tv" else "",
            episode if kind == "tv" else "",
        ),
    ))
    params.append(("_st", token))
    params.append(("scraper", scraper))
    return f"{_BASE}/api/relay/scrape?" + urlencode(params)


def _decrypt_payload(payload: Any) -> Optional[Dict[str, Any]]:
    """PBKDF2-SHA256 (100k) → AES-256-GCM: JSON de fuentes del scraper."""
    if not isinstance(payload, dict) or not payload.get("encrypted"):
        return None
    try:
        # La app de TV solo trae AESGCM de `cryptography`: la clave sale de hashlib.
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        salt = bytes.fromhex(str(payload.get("salt") or ""))
        iv = bytes.fromhex(str(payload.get("cin") or ""))
        body = (
            bytes.fromhex(str(payload.get("encrypted") or ""))
            + bytes.fromhex(str(payload.get("mao") or ""))
        )
        key = hashlib.pbkdf2_hmac("sha256", _CONTENT_KEY, salt, 100000, 32)
        plain = AESGCM(key).decrypt(iv, body, None)
        data = json.loads(plain.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001 - sobre roto o algoritmo cambiado
        print(f"[CINEMAOS] decrypt fail: {type(exc).__name__}", flush=True)
        return None


def _fetch_scraper(
    scraper: str, url: str, headers: Dict[str, str]
) -> Tuple[str, Optional[Dict[str, Any]], Optional[str]]:
    try:
        response = http_client.get(url, headers=headers, timeout=_API_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEMAOS] {scraper} fail: {type(exc).__name__}", flush=True)
        return scraper, None, "request"
    status = int(getattr(response, "status_code", 0) or 0)
    if status != 200:
        return scraper, None, f"http_{status}"
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        return scraper, None, "bad_json"
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, dict) and data.get("encrypted"):
        out = _decrypt_payload(data)
    elif isinstance(data, dict):
        out = data
    elif isinstance(body, dict):
        out = body
    else:
        out = None
    if not isinstance(out, dict):
        return scraper, None, "bad_payload"
    return scraper, out, None


def _iter_sources(scraper: str, payload: Any):
    sources = (payload or {}).get("sources")
    if not isinstance(sources, dict):
        return
    for key, src in sources.items():
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        if url.startswith("//"):
            url = "https:" + url
        if not url.startswith("https://"):
            continue
        kind = str(src.get("type") or "").lower()
        if kind not in ("hls", "mp4"):
            continue  # DASH no lo reproduce el player de Kinora
        qualities = src.get("qualities")
        yield {
            "scraper": scraper,
            "key": str(key),
            "url": url,
            "type": kind,
            "quality": src.get("quality"),
            "qualities": qualities if isinstance(qualities, dict) else {},
            "language": str(src.get("language") or ""),
            "langCode": str(src.get("langCode") or ""),
        }


def _explicit_lang(entry: Dict[str, Any]) -> str:
    code = str(entry.get("langCode") or "").strip()
    if code:
        found = family(code)
        if found:
            return found
    return family(entry.get("language") or "")


def _is_neutral(entry: Dict[str, Any]) -> bool:
    if str(entry.get("langCode") or "").strip():
        return False
    label = str(entry.get("language") or "").strip().lower()
    return label in _NEUTRAL_LABELS or label.startswith(("multi", "original", "ost"))


def _looks_original(entry: Dict[str, Any]) -> bool:
    label = str(entry.get("language") or "").strip().lower()
    return label in ("ost", "original") or label.startswith(("ost ", "original ", "original audio"))


def _probe_master(
    entry: Dict[str, Any]
) -> Tuple[Dict[str, Any], Tuple[str, ...], Optional[str]]:
    try:
        response = http_client.get(
            entry["url"],
            headers={"User-Agent": http_client.UA, "Accept": "*/*"},
            timeout=_MASTER_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001
        return entry, (), type(exc).__name__
    if int(getattr(response, "status_code", 0) or 0) != 200:
        return entry, (), f"http_{getattr(response, 'status_code', 0)}"
    playlist = getattr(response, "text", "") or ""
    return entry, track_langs(playlist, "AUDIO"), None


def _collect(
    scraped: Dict[str, Dict[str, Any]], want: str, tmdb: str, is_tv: bool
) -> List[Dict[str, Any]]:
    """Fuentes reproducibles con el audio pedido (sin mezclar idiomas)."""
    selected: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []
    seen = set()
    for scraper in _SCRAPERS:
        payload = scraped.get(scraper)
        if not payload:
            continue
        for entry in _iter_sources(scraper, payload):
            if entry["url"] in seen:
                continue
            lang = _explicit_lang(entry)
            if lang == want:
                seen.add(entry["url"])
                selected.append(entry)
                continue
            if lang:
                continue  # etiqueta explícita de otro idioma
            if entry["type"] == "hls" and _is_neutral(entry):
                pending.append(entry)

    original_candidates: List[Dict[str, Any]] = []
    if pending:
        with closing(
            discovery.results(lambda entry: _probe_master(entry), pending, limit=min(4, len(pending)))
        ) as results:
            for entry, langs, _err in results:
                if want in langs:
                    if entry["url"] not in seen:
                        seen.add(entry["url"])
                        selected.append(entry)
                elif not langs and _looks_original(entry):
                    original_candidates.append(entry)

    if original_candidates:
        try:
            original = (original_language(tmdb, is_tv) or "").lower()
        except Exception:  # noqa: BLE001
            original = ""
        if original == want:
            for entry in original_candidates:
                if entry["url"] not in seen:
                    seen.add(entry["url"])
                    selected.append(entry)
    return selected


def _height(text: Any) -> int:
    s = str(text or "").strip().lower()
    if not s:
        return 0
    if "4k" in s or "2160" in s:
        return 2160
    match = _RES_RE.search(s)
    if match:
        value = int(match.group(1))
        if 144 <= value <= 4320:
            return value
    return 0


def _entry_height(entry: Dict[str, Any]) -> int:
    heights = [_height(entry.get("quality"))]
    for key in (entry.get("qualities") or {}).keys():
        heights.append(_height(key))
    return max(heights or [0])


def _variant_rows(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    main = entry["url"]
    kind = entry["type"]
    rows = [{"url": main, "type": kind, "height": _height(entry.get("quality")) or _entry_height(entry)}]
    seen = {main}
    extras: List[Tuple[int, str, str]] = []
    for key, value in (entry.get("qualities") or {}).items():
        if not isinstance(value, dict):
            continue
        url = str(value.get("url") or "").strip()
        if not url.startswith("https://") or url in seen:
            continue
        variant_type = str(value.get("type") or kind).lower()
        if variant_type not in ("hls", "mp4"):
            continue
        extras.append((_height(key) or _entry_height(entry), url, variant_type))
    extras.sort(key=lambda row: row[0], reverse=True)
    for height, url, variant_type in extras:
        if url in seen:
            continue
        seen.add(url)
        rows.append({"url": url, "type": variant_type, "height": height})
    return rows


def _candidates(selected: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    order = 0
    for entry in selected:
        priority = _SCRAPER_ORDER.get(entry["scraper"], 9)
        for variant in _variant_rows(entry):
            rows.append({**variant, "priority": priority, "order": order})
            order += 1
    rows.sort(key=lambda row: (-int(row["height"] or 0), int(row["priority"]), int(row["order"])))
    out: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        if row["url"] in seen:
            continue
        seen.add(row["url"])
        out.append(row)
        if len(out) >= _MAX_CANDIDATES:
            break
    return out


def _resolve(
    content_id: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    tmdb = str(content_id or "").strip()
    if not tmdb.isdigit():
        return empty_result("cinemaos", error="cinemaos_needs_tmdb", ref_url=_REF)
    titles = titles_for(tmdb, is_tv=is_tv)
    if not titles:
        return empty_result("cinemaos", error="cinemaos_needs_title", ref_url=_REF)
    want = str(audio_language.get() or "en").strip().lower()
    if want not in ("en", "fr"):
        want = "en"
    title = str(getattr(titles, "original_title", "") or (titles[0] if titles else "") or "").strip()
    year = getattr(titles, "year", None)
    page_url = _page_url(tmdb, is_tv, season, episode)
    try:
        response = http_client.get(page_url, headers=_headers(), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEMAOS] page fail: {type(exc).__name__}", flush=True)
        return empty_result("cinemaos", error="cinemaos_request_failed", ref_url=_REF)
    status = int(getattr(response, "status_code", 0) or 0)
    if status != 200:
        return empty_result("cinemaos", error=f"cinemaos_http_{status}", ref_url=_REF)
    token, imdb = _parse_page(getattr(response, "text", "") or "")
    if not token:
        return empty_result("cinemaos", error="cinemaos_no_token", ref_url=_REF)

    kind = "tv" if is_tv else "movie"
    season_s = str(int(season or 1)) if is_tv else ""
    episode_s = str(int(episode or 1)) if is_tv else ""
    urls = {
        scraper: _scrape_url(
            scraper, kind=kind, tmdb=tmdb, title=title, year=year, imdb=imdb,
            token=token, season=season_s, episode=episode_s,
        )
        for scraper in _SCRAPERS
    }
    api_headers = {**_headers(page_url), "Accept": "*/*", "Origin": _BASE, "Referer": page_url}
    scraped: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []
    try:
        with closing(
            discovery.results(
                lambda scraper: _fetch_scraper(scraper, urls[scraper], api_headers),
                _SCRAPERS,
                limit=len(_SCRAPERS),
            )
        ) as results:
            for scraper, payload, error in results:
                if payload:
                    scraped[scraper] = payload
                elif error:
                    errors.append(f"{scraper}:{error}")
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEMAOS] scrape fail: {type(exc).__name__}", flush=True)
    if not scraped:
        print(f"[CINEMAOS] sin fuentes {kind}={tmdb} {','.join(errors)[:120]}", flush=True)
        return empty_result("cinemaos", error="cinemaos_no_stream", ref_url=_REF)

    selected = _collect(scraped, want, tmdb, is_tv)
    rows = _candidates(selected)
    if not rows:
        print(
            f"[CINEMAOS] {want} {kind}={tmdb} sin candidatos scrapers={','.join(sorted(scraped))}",
            flush=True,
        )
        return empty_result("cinemaos", error="cinemaos_no_stream", ref_url=_REF)

    cand_urls = [row["url"] for row in rows]
    try:
        from streams.hls_local import trust_host

        for url in cand_urls:
            trust_host(url)
    except Exception:  # noqa: BLE001 - sin proxy se sigue sirviendo igual
        pass

    label = f"tmdb={tmdb}" + (f" S{season_s}E{episode_s}" if is_tv else "")
    print(
        f"[CINEMAOS] OK {label} lang={want} n={len(cand_urls)} scrapers={','.join(sorted(scraped))}",
        flush=True,
    )
    first = rows[0]
    return ok_result(
        "cinemaos",
        first["url"],
        stream_type=first["type"],
        candidates=cand_urls,
        # Sin ref_url: el proxy no debe mandar Referer a los CDN de Cinemaos.
        ref_url="",
        audio=want,
        audio_by_url=dict.fromkeys(cand_urls, want),
        heights={row["url"]: row["height"] for row in rows},
    )


class CinemaosProvider(BaseProvider):
    name = "cinemaos"
    langs = ("en", "fr")
    lookup_timeout = 22.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(
            content_id, is_tv=True, season=int(season or 1), episode=int(episode or 1)
        )
