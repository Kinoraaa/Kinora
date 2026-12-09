"""
Live TV: candyshop.st vía sofayshop / pirlotv (Capo Deportes y similares).

Patrón verificado en scrape:
  https://sofayshop.st/capopro.php?stream=CA2
  → m3u8 https://edge*.candyshop.st/live3/CA2/index.m3u8?st=...&e=...

content_id aceptados:
  - live:CA2 / live:ca4 / capo2 / capo-deportes-2
  - también resuelve si el id es solo el código (CA2)
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get as http_get

_REF = "https://pirlotv.la/"
_PLAYER_BASES = (
    "https://sofayshop.st/capopro.php?stream={code}",
    "https://sofayshop.st/capopro.php?stream={code}&autoplay=1",
)
_TIMEOUT = 14

# Catálogo inicial Capo / pirlotv (deportes LAT)
CHANNELS: Dict[str, Dict[str, str]] = {
    "CA1": {"name": "Capo Deportes 1", "tags": "deportes,futbol"},
    "CA2": {"name": "Capo Deportes 2", "tags": "deportes,futbol"},
    "CA3": {"name": "Capo Deportes 3", "tags": "deportes,futbol"},
    "CA4": {"name": "Capo Deportes 4", "tags": "deportes,futbol"},
    "CA5": {"name": "Capo Deportes 5", "tags": "deportes,futbol"},
    "CA6": {"name": "Capo Deportes 6", "tags": "deportes,futbol"},
}

_CODE_RE = re.compile(r"\b(CA\d{1,2})\b", re.I)
_M3U8_RE = re.compile(
    r"https?://[^\s'\"<>]*candyshop\.st[^\s'\"<>]*\.m3u8[^\s'\"<>]*",
    re.I,
)
_ANY_M3U8_RE = re.compile(r"https?://[^\s'\"<>]+\.m3u8[^\s'\"<>]*", re.I)


def list_channels() -> List[Dict[str, str]]:
    return [
        {"id": code, "code": code, "name": meta["name"], "tags": meta["tags"]}
        for code, meta in CHANNELS.items()
    ]


def _normalize_code(content_id: str) -> Optional[str]:
    raw = (content_id or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if low.startswith("live:"):
        raw = raw.split(":", 1)[1].strip()
        low = raw.lower()
    # capo-deportes-2 / capo2 / ca2
    m = re.search(r"(?:capo[_-]?deportes[_-]?|capo[_-]?)(\d{1,2})", low)
    if m:
        return f"CA{int(m.group(1))}"
    m = _CODE_RE.search(raw.upper())
    if m:
        return m.group(1).upper()
    return None


def _extract_m3u8(html: str) -> List[str]:
    found: List[str] = []
    for rx in (_M3U8_RE, _ANY_M3U8_RE):
        for u in rx.findall(html or ""):
            u = u.replace("\\/", "/").rstrip("\\")
            if "ping.gif" in u or "preroll" in u:
                continue
            if u not in found:
                found.append(u)
    # JW file: "..."
    for m in re.finditer(r"""file\s*[:=]\s*['"](https?://[^'"]+\.m3u8[^'"]*)['"]""", html or "", re.I):
        u = m.group(1)
        if u not in found:
            found.append(u)
    return found


def resolve_channel(code: str) -> Dict[str, Any]:
    code = (code or "").upper().strip()
    if code not in CHANNELS:
        return empty_result("candyshop", error="candyshop_no_code", ref_url=_REF)
    print(f"[CANDYSHOP] resolve {code}", flush=True)
    headers = browser_headers(Referer=_REF, Accept="text/html,application/xhtml+xml,*/*")
    last_err = "candyshop_no_stream"
    for tmpl in _PLAYER_BASES:
        page = tmpl.format(code=code)
        try:
            r = http_get(page, headers=headers, timeout=_TIMEOUT)
            if getattr(r, "status_code", 0) and r.status_code >= 400:
                last_err = f"candyshop_http_{r.status_code}"
                continue
            urls = _extract_m3u8(getattr(r, "text", "") or "")
            if urls:
                print(f"[CANDYSHOP] OK {code} -> {urls[0][:90]}", flush=True)
                return ok_result(
                    "candyshop",
                    urls[0],
                    stream_type="hls",
                    candidates=urls,
                    ref_url=page,
                    live=True,
                    channel=code,
                )
            last_err = "candyshop_no_m3u8"
        except Exception as exc:  # noqa: BLE001
            last_err = f"candyshop_{type(exc).__name__}"
            print(f"[CANDYSHOP] fail {page}: {exc}", flush=True)
    return empty_result("candyshop", error=last_err, ref_url=_REF)


class CandyShopProvider(BaseProvider):
    """Provider dual: live por código y no aplica a movie/tv TMDB."""

    name = "candyshop"
    langs = ("es", "es-MX", "es-ES", "en")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        code = _normalize_code(content_id)
        if not code:
            return empty_result(self.name, error="candyshop_live_only", ref_url=_REF)
        return resolve_channel(code)

    def resolve_tv(
        self,
        content_id: str,
        season: int = 1,
        episode: int = 1,
    ) -> Dict[str, Any]:
        code = _normalize_code(content_id)
        if not code:
            return empty_result(self.name, error="candyshop_live_only", ref_url=_REF)
        return resolve_channel(code)

    def resolve_live(self, channel_code: str) -> Dict[str, Any]:
        code = _normalize_code(channel_code) or (channel_code or "").upper()
        return resolve_channel(code)
