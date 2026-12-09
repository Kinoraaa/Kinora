"""
Provider FR anime: FRAnime (franime.fr).

Flujo verificado (live 2026-11):
  1) GET api.franime.fr/api/animes → catálogo completo (sin endpoint de search:
     la web filtra en cliente), se indexa una vez y se cachea en memoria.
  2) GET /api/anime-by-id/{id} → saisons[].episodes[] con lang.vf / lang.vo
     y la lista de "lecteurs" (filemoon, sibnet, vidmoly, sendvid, uqload, vk…)
  3) GET /api/anime/{id}/{saison}/{episodio}/{lang}/{lecteur} devuelve en texto
     plano una URL https://franime.fr/watch2/?… cuyos parámetros son base64 de
     hex cifrado con XOR de un byte: probando las 256 claves sale el embed real.
  4) hosters.resolve_hoster_url(embed) → mp4/m3u8

Audio: se prefiere VF (francés) sobre VO, que es la versión original subtitulada.
"""
from __future__ import annotations

import base64
import binascii
import re
import string
import threading
import time
import urllib.parse
from typing import Any, Dict, List, Optional

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get
from streams.providers.hosters import looks_like_stream, resolve_hoster_url

_API = "https://api.franime.fr/api"
_ORIGIN = "https://franime.fr"
_PSEUDO = "https://franime.fr/anime/"
_TIMEOUT = 20
_CATALOGUE_TTL = 6 * 3600
# VF (audio francés) primero; VO (original subtitulado) después.
_LANG_PREF = ("vf", "vo")

_LOCK = threading.Lock()
_BY_SLUG: Optional[Dict[str, Dict[str, Any]]] = None
_CATALOGUE_AT = 0.0

_FOLD = {
    "à": "a", "â": "a", "ä": "a", "á": "a",
    "é": "e", "è": "e", "ê": "e", "ë": "e",
    "î": "i", "ï": "i", "í": "i",
    "ô": "o", "ö": "o", "ó": "o",
    "ù": "u", "û": "u", "ü": "u", "ú": "u",
    "ç": "c", "ñ": "n", "œ": "oe", "æ": "ae",
}


def _norm(text: Optional[str]) -> str:
    value = (text or "").casefold().strip()
    return "".join(_FOLD.get(ch, ch) for ch in value)


def _slug(text: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _norm(text)).strip("-")


def _headers() -> Dict[str, str]:
    h = browser_headers()
    h["Origin"] = _ORIGIN
    h["Referer"] = _ORIGIN + "/"
    h["Accept"] = "application/json, text/plain, */*"
    return h


def _catalogue() -> Dict[str, Dict[str, Any]]:
    """Índice slug → ficha (id + títulos) del catálogo FRAnime."""
    global _BY_SLUG, _CATALOGUE_AT
    with _LOCK:
        if _BY_SLUG is not None and time.time() - _CATALOGUE_AT < _CATALOGUE_TTL:
            return _BY_SLUG
    try:
        r = get(f"{_API}/animes", headers=_headers(), timeout=60)
        raw = r.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[FRANIME] catalogue fail: {exc}", flush=True)
        return _BY_SLUG or {}
    index: Dict[str, Dict[str, Any]] = {}
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        names = [item.get("title"), item.get("titleO")]
        names += list((item.get("titles") or {}).values())
        title = item.get("title") or item.get("titleO") or ""
        for name in names:
            slug = _slug(name)
            if len(slug) >= 3 and slug not in index:
                index[slug] = {"id": str(item["id"]), "title": title, "slug": slug}
    with _LOCK:
        _BY_SLUG = index
        _CATALOGUE_AT = time.time()
    print(f"[FRANIME] catálogo indexado: {len(index)}", flush=True)
    return index


def _titles(content_id: str, is_tv: bool) -> List[str]:
    from streams.title_match import titles_for

    try:
        return [t for t in (titles_for(str(content_id), is_tv) or []) if t]
    except Exception:
        return []


def _pick(titles: List[str]) -> Optional[Dict[str, Any]]:
    """Todas las variantes del título contra todo el catálogo (matching estricto)."""
    from streams.title_match import pick_search_result

    index = _catalogue()
    if not index or not titles:
        return None
    best = pick_search_result(titles, [_PSEUDO + slug for slug in index])
    if not best:
        return None
    return index.get(best.rsplit("/", 1)[-1])


def _decrypt_watch2(watch2_url: str) -> Optional[str]:
    """XOR de un byte sobre base64(hex(url)): se prueban las 256 claves."""
    try:
        params = urllib.parse.parse_qs(urllib.parse.urlparse(watch2_url).query)
    except Exception:
        return None
    for values in params.values():
        if not values:
            continue
        try:
            decoded = base64.b64decode(values[0]).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if not decoded or len(decoded) % 2 or not all(c in string.hexdigits for c in decoded):
            continue
        encrypted = bytes.fromhex(decoded)
        for key in range(256):
            try:
                candidate = bytes(b ^ key for b in encrypted).decode("utf-8")
            except UnicodeDecodeError:
                continue
            if candidate.startswith(("http://", "https://")) and all(
                c in string.printable for c in candidate
            ):
                return candidate.strip()
    return None


def _players(anime_id: str, season_idx: int, episode_idx: int, lang: str, count: int) -> List[str]:
    """Resuelve y descifra los embeds de un episodio en un idioma."""
    embeds: List[str] = []
    for idx in range(min(count, 6)):
        try:
            r = get(
                f"{_API}/anime/{anime_id}/{season_idx}/{episode_idx}/{lang}/{idx}",
                headers=_headers(),
                timeout=_TIMEOUT,
            )
            text = (r.text or "").strip()
        except Exception as exc:  # noqa: BLE001
            print(f"[FRANIME] lecteur {lang}/{idx} fail: {exc}", flush=True)
            continue
        if "watch2" not in text:
            continue
        embed = _decrypt_watch2(text)
        if embed and embed not in embeds:
            embeds.append(embed)
    return embeds


def _resolve(content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    titles = _titles(content_id, is_tv)
    if not titles:
        return empty_result("franime", error="franime_needs_title")
    print(f"[FRANIME] resolve q={titles[:3]!r} tv={is_tv} s={season} e={episode}", flush=True)

    hit = _pick(titles)
    if not hit:
        return empty_result("franime", error="franime_not_found", ref_url=_ORIGIN + "/")

    anime_id = hit["id"]
    try:
        data = get(f"{_API}/anime-by-id/{anime_id}", headers=_headers(), timeout=_TIMEOUT).json()
    except Exception as exc:  # noqa: BLE001
        print(f"[FRANIME] anime-by-id fail {anime_id}: {exc}", flush=True)
        return empty_result("franime", error="franime_no_data", ref_url=_ORIGIN + "/")

    saisons = data.get("saisons") if isinstance(data, dict) else None
    if not isinstance(saisons, list) or not saisons:
        return empty_result("franime", error="franime_no_seasons", ref_url=_ORIGIN + "/")

    s_idx = season - 1 if 0 <= season - 1 < len(saisons) else 0
    episodes = (saisons[s_idx] or {}).get("episodes") or []
    if not isinstance(episodes, list) or not episodes:
        return empty_result("franime", error="franime_no_episode", ref_url=_ORIGIN + "/")

    e_idx = episode - 1 if 0 <= episode - 1 < len(episodes) else 0
    ep = episodes[e_idx] if isinstance(episodes[e_idx], dict) else {}
    langs = ep.get("lang") or {}
    if not isinstance(langs, dict) or not langs:
        return empty_result("franime", error="franime_no_langs", ref_url=_ORIGIN + "/")

    ref = f"{_ORIGIN}/watch2/?anime={anime_id}&saison={s_idx + 1}&episode={e_idx + 1}"
    for lang in _LANG_PREF:
        info = langs.get(lang) or {}
        lecteurs = info.get("lecteurs") or []
        if not lecteurs:
            continue
        embeds = _players(anime_id, s_idx, e_idx, lang, len(lecteurs))
        print(f"[FRANIME] {hit['title']} s{s_idx + 1}e{e_idx + 1} {lang} embeds={len(embeds)}", flush=True)
        streams: List[str] = []
        for embed in embeds:
            if looks_like_stream(embed):
                streams.append(embed)
                continue
            try:
                found = resolve_hoster_url(embed, referer=_ORIGIN + "/")
            except Exception:
                found = []
            streams.extend([u for u in (found or []) if looks_like_stream(u)])
            if streams:
                break
        streams = list(dict.fromkeys(streams))
        if streams:
            low = streams[0].lower().split("?")[0]
            return ok_result(
                "franime",
                streams[0],
                stream_type="mp4" if low.endswith(".mp4") else "hls",
                candidates=streams,
                ref_url=ref,
                audio=lang,
            )

    return empty_result("franime", error="franime_no_stream", ref_url=ref)


class FranimeProvider(BaseProvider):
    name = "franime"
    langs = ("fr",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
