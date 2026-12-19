"""
Provider EN: VidRift (embed.vidrift.net)

El embed SSR mete orionStreams en el HTML para títulos en caché:
  - HLS relativos: /api/orion/{hash}/master.m3u8  → https://embed.vidrift.net/...
  - MP4 absolutos: https://mb.vidrift.net/api/orion/{hash}/video.mp4

Preferimos MP4 directo cuando exista; si no, el primer HLS.
Solo TMDB numérico.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from streams import http_client

from streams.base import BaseProvider, empty_result, ok_result

_EMBED = "https://embed.vidrift.net"
# El embed exige huella TLS de navegador: con `requests` responde 403.
_SITE = "https://vidrift.net"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 16

# Prefer original English-ish labels first, then any MP4, then HLS.
_LANG_PREF = ("original", "english", "eng", "en")


def _headers() -> Dict[str, str]:
    return {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": f"{_SITE}/",
        "Origin": _SITE,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Sec-Fetch-Dest": "iframe",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "cross-site",
    }


def _abs(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if u.startswith("http"):
        return u
    return urljoin(_EMBED + "/", u.lstrip("/"))


def _parse_orion_streams(html: str) -> List[Dict[str, str]]:
    """Extrae entradas {url, type, name} desde orionStreams en el HTML."""
    out: List[Dict[str, str]] = []
    # Bloque orionStreams:[...]
    m = re.search(r'"orionStreams"\s*:\s*\[', html)
    if not m:
        # fallback: cualquier mb.vidrift /api/orion
        for u in re.findall(
            r'https://mb\.vidrift\.net/api/orion/[a-f0-9]+/video\.mp4', html
        ):
            out.append({"url": u, "type": "mp4", "name": "Orion"})
        for u in re.findall(r'/api/orion/[a-f0-9]+/master\.m3u8', html):
            out.append({"url": _abs(u), "type": "hls", "name": "Orion"})
        return out

    # Parse objects roughly: {"url":"...","type":"hls|mp4","name":"..."}
    start = m.end() - 1  # at '['
    depth = 0
    end = start
    for i, ch in enumerate(html[start:], start):
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    blob = html[start:end]
    for obj in re.finditer(
        r'\{\s*"index"\s*:\s*\d+\s*,\s*"url"\s*:\s*"([^"]+)"\s*,\s*"proxyUrl"\s*:\s*"[^"]*"\s*,\s*"type"\s*:\s*"([^"]+)"[^}]*?"name"\s*:\s*"([^"]*)"',
        blob,
    ):
        url, stype, name = obj.group(1), obj.group(2).lower(), obj.group(3)
        abs_u = _abs(url)
        if abs_u:
            out.append({"url": abs_u, "type": stype if stype in ("mp4", "hls") else "hls", "name": name or "Orion"})
    if not out:
        # looser: any url inside blob
        for u in re.findall(r'https://mb\.vidrift\.net/api/orion/[a-f0-9]+/video\.mp4', blob):
            out.append({"url": u, "type": "mp4", "name": "Orion"})
        for u in re.findall(r'/api/orion/[a-f0-9]+/master\.m3u8', blob):
            out.append({"url": _abs(u), "type": "hls", "name": "Orion"})
    return out


def _rank(entries: List[Dict[str, str]]) -> List[Dict[str, str]]:
    def score(e: Dict[str, str]) -> Tuple[int, int]:
        name = (e.get("name") or "").lower()
        st = e.get("type") or ""
        # prefer original/english label
        lang = 0
        for i, key in enumerate(_LANG_PREF):
            if key in name:
                lang = 10 - i
                break
        # prefer mp4 slightly for simple playback
        typ = 2 if st == "mp4" else 1 if st == "hls" else 0
        return (lang, typ)

    return sorted(entries, key=score, reverse=True)


def _resolve(tmdb: str, *, season: Optional[int] = None, episode: Optional[int] = None) -> Dict[str, Any]:
    is_tv = season is not None
    if is_tv:
        path = f"/embed/tv/{tmdb}/{int(season)}/{int(episode)}"
        label = f"tv {tmdb} S{season}E{episode}"
    else:
        path = f"/embed/movie/{tmdb}"
        label = f"movie {tmdb}"
    embed_url = f"{_EMBED}{path}"
    print(f"[VIDRIFT] resolve {label}", flush=True)
    try:
        r = http_client.get(embed_url, headers=_headers(), timeout=_TIMEOUT)
        if r.status_code != 200 or not r.text:
            return empty_result("vidrift", error=f"vidrift_http_{r.status_code}", ref_url=embed_url)
        html = r.text
    except Exception as exc:  # noqa: BLE001
        print(f"[VIDRIFT] fetch fail: {exc}", flush=True)
        return empty_result("vidrift", error=f"vidrift_fetch:{type(exc).__name__}", ref_url=embed_url)

    entries = _rank(_parse_orion_streams(html))
    if not entries:
        print("[VIDRIFT] no orion streams", flush=True)
        return empty_result("vidrift", error="vidrift_no_streams", ref_url=embed_url)

    candidates = [e["url"] for e in entries if e.get("url")]
    primary = candidates[0]
    stype = next((e["type"] for e in entries if e.get("url") == primary), None)
    print(f"[VIDRIFT] OK n={len(candidates)} type={stype} first={primary[:90]}", flush=True)
    return ok_result(
        "vidrift",
        primary,
        stream_type=stype,
        candidates=candidates,
        ref_url=embed_url,
        embed_url=embed_url,
    )


class VidRiftProvider(BaseProvider):
    name = "vidrift"
    langs = ("en",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result("vidrift", error="vidrift_needs_tmdb")
        return _resolve(tmdb)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result("vidrift", error="vidrift_needs_tmdb")
        return _resolve(tmdb, season=int(season), episode=int(episode))
