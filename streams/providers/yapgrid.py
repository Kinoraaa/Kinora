"""
Provider multi-idioma: yapgrid.com + fallback vsembed.ru / stellarconductornexus.

Patrón (scrape filmatrend / sflix):
  embed: https://yapgrid.com/embed/movie/{tmdb}?lang=xx
         https://yapgrid.com/embed/tv/{tmdb}/{s}/{e}?lang=xx
  API:   POST https://yapgrid.com/player/api/extract
  fallback: https://vsembed.ru/vs_src.php?type=movie&id={tmdb}
            https://vsembed.ru/embed/movie/{tmdb}

Devuelve HLS/MP4 cuando el extract o el player JSON los expone.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse
from typing import Any, Dict, List, Optional

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get as http_get, post as http_post
from streams.providers.hosters import looks_like_stream

_YG = "https://yapgrid.com"
_VS = "https://vsembed.ru"
_TIMEOUT = 14
_M3U8_RE = re.compile(r"https?://[^\s'\"<>]+\.m3u8[^\s'\"<>]*", re.I)
_MP4_RE = re.compile(r"https?://[^\s'\"<>]+\.mp4[^\s'\"<>]*", re.I)


def _tmdb_id(content_id: str) -> Optional[str]:
    cid = (content_id or "").strip()
    if cid.isdigit():
        return cid
    # a veces viene "tmdb:123"
    if cid.lower().startswith("tmdb:"):
        n = cid.split(":", 1)[1].strip()
        if n.isdigit():
            return n
    return None


def _collect_media(text: str) -> List[str]:
    out: List[str] = []
    if not text:
        return out
    text = text.replace("\\/", "/")
    for rx in (_M3U8_RE, _MP4_RE):
        for m in rx.findall(text):
            u = m.replace("\\/", "/").rstrip("\\),;")
            if any(x in u for x in ("preroll", "ping.gif", "demo-video", "blank.mp4")):
                continue
            if u not in out:
                out.append(u)
    # JSON-ish
    for m in re.finditer(
        r'"(?:file|src|url|stream|hls|source)"\s*:\s*"(https?://[^"]+)"',
        text,
    ):
        u = m.group(1).replace("\\/", "/")
        if (".m3u8" in u or ".mp4" in u) and u not in out:
            if "preroll" not in u and "demo" not in u:
                out.append(u)
    return out


def _http_get(url: str, ref: str, accept: str = "*/*") -> tuple[int, str]:
    r = http_get(
        url,
        headers=browser_headers(
            Referer=ref,
            Origin="https://" + urlparse(ref).netloc if ref else _YG,
            Accept=accept,
        ),
        timeout=_TIMEOUT,
    )
    try:
        return int(getattr(r, "status_code", 0) or 0), (getattr(r, "text", "") or "")
    finally:
        r.close()


def _http_post_json(url: str, payload: Dict[str, Any], ref: str) -> tuple[int, str]:
    """POST JSON con curl_cffi si hay, si no requests."""
    body = json.dumps(payload)
    headers = browser_headers(
        Referer=ref,
        Origin=_YG,
        Accept="application/json,text/plain,*/*",
        **{"Content-Type": "application/json"},
    )
    r = http_post(url, data=body, headers=headers, timeout=_TIMEOUT)
    try:
        return int(r.status_code or 0), r.text or ""
    finally:
        r.close()


def _from_yapgrid(tmdb: str, media: str, season: int, episode: int, lang: str) -> List[str]:
    if media == "tv":
        embed = f"{_YG}/embed/tv/{tmdb}/{season}/{episode}?lang={lang}"
    else:
        embed = f"{_YG}/embed/movie/{tmdb}?lang={lang}"
    streams: List[str] = []
    # 1) página embed
    try:
        st, html = _http_get(embed, ref=f"{_YG}/", accept="text/html,*/*")
        print(f"[YAPGRID] embed {st} {embed}", flush=True)
        streams.extend(_collect_media(html))
    except Exception as exc:  # noqa: BLE001
        print(f"[YAPGRID] embed fail: {exc}", flush=True)
    if streams:
        return streams
    # 2) POST extract
    payloads = [
        {"type": media, "id": int(tmdb), "lang": lang, "server": "y"},
        {"type": media, "id": int(tmdb), "lang": lang, "server": "x"},
        {"tmdb": int(tmdb), "type": media, "season": season, "episode": episode},
    ]
    if media == "tv":
        for p in payloads:
            p.setdefault("season", season)
            p.setdefault("episode", episode)
    for payload in payloads:
        try:
            st, body = _http_post_json(f"{_YG}/player/api/extract", payload, ref=embed)
            print(f"[YAPGRID] extract {st} keys={list(payload.keys())}", flush=True)
            streams.extend(_collect_media(body))
            if streams:
                return streams
            # parse JSON sources
            try:
                data = json.loads(body)
                raw = data.get("sources") or data.get("stream") or data.get("url") or data.get("data")
                if isinstance(raw, str) and raw.startswith("http"):
                    streams.append(raw)
                elif isinstance(raw, list):
                    for item in raw:
                        if isinstance(item, str) and item.startswith("http"):
                            streams.append(item)
                        elif isinstance(item, dict):
                            for k in ("file", "src", "url", "stream"):
                                v = item.get(k)
                                if isinstance(v, str) and v.startswith("http"):
                                    streams.append(v)
                elif isinstance(raw, dict):
                    for k in ("file", "src", "url", "stream"):
                        v = raw.get(k)
                        if isinstance(v, str) and v.startswith("http"):
                            streams.append(v)
            except Exception:  # noqa: BLE001
                pass
            if streams:
                return streams
        except Exception as exc:  # noqa: BLE001
            print(f"[YAPGRID] extract err: {exc}", flush=True)
    return streams


def _from_vsembed(tmdb: str, media: str, season: int, episode: int) -> List[str]:
    streams: List[str] = []
    if media == "tv":
        pages = [
            f"{_VS}/embed/tv/{tmdb}?season={season}&episode={episode}&autoplay=1",
            f"{_VS}/vs_src.php?type=tv&id={tmdb}&season={season}&episode={episode}&autoplay=1",
        ]
    else:
        pages = [
            f"{_VS}/embed/movie/{tmdb}?autoplay=1",
            f"{_VS}/vs_src.php?type=movie&id={tmdb}&autoplay=1",
        ]
    for url in pages:
        try:
            st, body = _http_get(url, ref=f"{_VS}/", accept="application/json,text/html,*/*")
            print(f"[YAPGRID] vsembed {st} {url[:80]}", flush=True)
            streams.extend(_collect_media(body))
            if streams:
                return streams
            try:
                data = json.loads(body)
                for key in ("src", "file", "url", "stream", "source"):
                    v = data.get(key) if isinstance(data, dict) else None
                    if isinstance(v, str) and v.startswith("http"):
                        streams.append(v)
                sources = data.get("sources") if isinstance(data, dict) else None
                if isinstance(sources, list):
                    for item in sources:
                        if isinstance(item, str) and item.startswith("http"):
                            streams.append(item)
                        elif isinstance(item, dict):
                            for k in ("file", "src", "url"):
                                v = item.get(k)
                                if isinstance(v, str) and v.startswith("http"):
                                    streams.append(v)
            except Exception:  # noqa: BLE001
                pass
            if streams:
                return streams
        except Exception as exc:  # noqa: BLE001
            print(f"[YAPGRID] vsembed fail: {exc}", flush=True)
    return streams


def _resolve(tmdb: str, media: str, season: int = 1, episode: int = 1, lang: str = "en") -> Dict[str, Any]:
    print(f"[YAPGRID] resolve {media} tmdb={tmdb} S{season}E{episode} lang={lang}", flush=True)
    streams = _from_yapgrid(tmdb, media, season, episode, lang)
    if not streams and lang == "en":
        streams = _from_vsembed(tmdb, media, season, episode)
    # El JSON de vsembed puede traer `src` = página del embed (403 HTML), no un
    # stream: sin este filtro el provider "ganaba" la cadena con un enlace que
    # el player no puede reproducir.
    uniq: List[str] = []
    for u in streams:
        if u not in uniq and looks_like_stream(u):
            uniq.append(u)
    if not uniq:
        err = "yapgrid_no_playable" if streams else "yapgrid_no_stream"
        return empty_result("yapgrid", error=err, ref_url=_YG + "/")
    return ok_result("yapgrid", uniq[0], candidates=uniq, ref_url=_YG + "/")


class YapGridProvider(BaseProvider):
    name = "yapgrid"
    langs = ("en", "es", "es-MX", "es-ES", "pt", "pt-BR", "fr")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = _tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="yapgrid_needs_tmdb", ref_url=_YG + "/")
        # probar langs útiles
        last = empty_result(self.name, error="yapgrid_no_stream", ref_url=_YG + "/")
        from streams.cancel import audio_language
        requested = audio_language.get()
        for lang in ({"es-MX": "es", "es-ES": "es", "pt-BR": "pt"}.get(requested, requested),):
            last = _resolve(tmdb, "movie", lang=lang)
            if last.get("stream_url"):
                return last
        return last

    def resolve_tv(
        self,
        content_id: str,
        season: int = 1,
        episode: int = 1,
    ) -> Dict[str, Any]:
        tmdb = _tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="yapgrid_needs_tmdb", ref_url=_YG + "/")
        last = empty_result(self.name, error="yapgrid_no_stream", ref_url=_YG + "/")
        from streams.cancel import audio_language
        requested = audio_language.get()
        for lang in ({"es-MX": "es", "es-ES": "es", "pt-BR": "pt"}.get(requested, requested),):
            last = _resolve(tmdb, "tv", season=season, episode=episode, lang=lang)
            if last.get("stream_url"):
                return last
        return last
