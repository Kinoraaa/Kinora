"""
Provider EN (multi): Cinejoy / Shegu.

Flujo documentado (Streamline / Nuvio):
  1. GET  https://api.shegu.st/servers
  2. Por cada server: GET target ?title&type&year&imdb&tmdb&server[&season&episode]
  3. GET  https://enc-dec.app/api/enc-cinejoy?url=<target>
  4. POST body binario a https://api.shegu.st/g
  5. POST https://enc-dec.app/api/dec-cinejoy  {text, state}
  6. stream.playlist / qualities → lightspeed.st | *.ferb.st | nebula | vidneo

Los m3u8 resultantes se verificaron vivos (200 application/vnd.apple.mpegurl)
en scrapes de cinejoy.pk (TMDB 146, 274, 3134, 1368337, TV 284833).
"""
from __future__ import annotations

import base64
import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlencode

from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import browser_headers, get as http_get, post as http_post
from streams.title_match import titles_for

_API = "https://api.shegu.st"
_ENC = "https://enc-dec.app/api"
_REF = "https://cinejoy.pk/"
_TIMEOUT = 16


def _b64url_decode(s: str) -> bytes:
    s = (s or "").replace("-", "+").replace("_", "/")
    pad = (-len(s)) % 4
    if pad:
        s += "=" * pad
    return base64.b64decode(s)


def _b64url_encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii").replace("+", "-").replace("/", "_").rstrip("=")


def _http_get(url: str, *, ref: str = _REF, accept: str = "*/*") -> tuple[int, str, bytes]:
    r = http_get(
        url,
        headers=browser_headers(
            Referer=ref,
            Origin="https://cinejoy.pk",
            Accept=accept,
        ),
        timeout=_TIMEOUT,
    )
    code = int(getattr(r, "status_code", 0) or 0)
    text = getattr(r, "text", "") or ""
    raw = getattr(r, "content", None) or text.encode("latin-1", errors="ignore")
    r.close()
    return code, text, raw


def _http_post_bytes(url: str, body: bytes, *, ref: str = _REF) -> bytes:
    headers = browser_headers(
        Referer=ref,
        Origin="https://cinejoy.pk",
        Accept="*/*",
        **{"Content-Type": "application/octet-stream"},
    )
    r = http_post(url, data=body, headers=headers, timeout=_TIMEOUT)
    try:
        r.raise_for_status()
        return r.content or b""
    finally:
        r.close()


def _http_post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    r = http_post(url, data=json.dumps(payload).encode("utf-8"),
                  headers={"Content-Type": "application/json"}, timeout=_TIMEOUT)
    try:
        r.raise_for_status()
        return r.json()
    finally:
        r.close()


def _servers() -> List[str]:
    code, text, _ = _http_get(f"{_API}/servers")
    if code >= 400 or not text or text.lstrip().startswith("<"):
        print(f"[CINEJOY] servers fail status={code}", flush=True)
        # fallback cluster names known from Tobuzz/Shegu docs
        return ["Lisbon", "Nebula", "Solara", "Athens", "Joy"]
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return ["Lisbon", "Nebula", "Solara", "Athens", "Joy"]
    raw = data.get("servers") if isinstance(data, dict) else data
    out: List[str] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                name = item.get("name") or item.get("id") or item.get("server")
                if name:
                    out.append(str(name))
    return out or ["Lisbon", "Nebula", "Solara", "Athens", "Joy"]


def _pick_streams(stream_obj: Any) -> List[str]:
    urls: List[str] = []
    items = stream_obj if isinstance(stream_obj, list) else [stream_obj]
    for st in items:
        if not isinstance(st, dict):
            if isinstance(st, str) and st.startswith("http") and (".m3u8" in st or ".mp4" in st):
                urls.append(st)
            continue
        pl = st.get("playlist") or st.get("url") or st.get("file") or st.get("src")
        if isinstance(pl, str) and pl.startswith("http"):
            urls.append(pl)
        quals = st.get("qualities") or st.get("files") or {}
        if isinstance(quals, dict):
            # prefer higher quality keys first
            keys = sorted(
                quals.keys(),
                key=lambda k: int(re.sub(r"\D", "", str(k)) or "0"),
                reverse=True,
            )
            for k in keys:
                u = quals[k]
                if isinstance(u, str) and u.startswith("http"):
                    urls.append(u)
    # dedupe keep order
    seen = set()
    out: List[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _resolve_server(
    *,
    title: str,
    media: str,
    tmdb: str,
    year: str = "",
    imdb: str = "",
    server: str,
    season: int = 1,
    episode: int = 1,
) -> List[str]:
    type_ = "series" if media == "tv" else "movie"
    params = {
        "title": title,
        "type": type_,
        "year": year or "",
        "imdb": imdb or "",
        "tmdb": tmdb,
        "server": server,
    }
    if media == "tv":
        params["season"] = str(season)
        params["episode"] = str(episode)
    target = f"{_API}/?{urlencode(params)}"
    print(f"[CINEJOY] server={server} target tmdb={tmdb}", flush=True)

    # 1) encrypt
    enc_url = f"{_ENC}/enc-cinejoy?url={quote(target, safe='')}"
    code, text, _ = _http_get(enc_url, ref="https://enc-dec.app/", accept="application/json,*/*")
    if code >= 400 or not text:
        print(f"[CINEJOY] enc fail {code}", flush=True)
        return []
    try:
        enc = json.loads(text)
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEJOY] enc json: {exc}", flush=True)
        return []
    result = enc.get("result") if isinstance(enc, dict) else None
    if not isinstance(result, dict):
        result = enc if isinstance(enc, dict) else {}
    data_b64 = result.get("data")
    state = result.get("state")
    if not data_b64:
        return []

    # 2) POST /g
    try:
        body = _b64url_decode(str(data_b64))
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEJOY] b64 decode: {exc}", flush=True)
        return []
    try:
        g_raw = _http_post_bytes(f"{_API}/g", body)
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEJOY] /g fail: {exc}", flush=True)
        return []
    if not g_raw:
        return []

    # 3) decrypt
    payload = _b64url_encode(g_raw)
    try:
        dec = _http_post_json(
            f"{_ENC}/dec-cinejoy",
            {"text": payload, "state": state},
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEJOY] dec fail: {exc}", flush=True)
        return []
    result2 = (dec.get("result") if isinstance(dec, dict) else None) or {}
    data2 = result2.get("data") if isinstance(result2, dict) else None
    if not isinstance(data2, dict):
        # sometimes stream at top level
        data2 = result2 if isinstance(result2, dict) else {}
    stream_obj = data2.get("stream") if isinstance(data2, dict) else None
    if stream_obj is None and isinstance(data2, dict):
        stream_obj = data2.get("streams") or data2.get("sources")
    urls = _pick_streams(stream_obj)
    if urls:
        print(f"[CINEJOY] OK server={server} streams={len(urls)} first={urls[0][:80]}", flush=True)
    return urls


def _meta_for(tmdb: str, is_tv: bool) -> Dict[str, str]:
    titles = []
    variants = None
    year = ""
    try:
        variants = titles_for(tmdb, is_tv=is_tv)
        titles = list(variants or [])
    except Exception as exc:  # noqa: BLE001
        print(f"[CINEJOY] titles_for: {exc}", flush=True)
    title = titles[0] if titles else tmdb
    year = str(getattr(variants, "year", "") or "")
    return {"title": title, "year": year, "titles": titles}


def _resolve(
    tmdb: str,
    media: str,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    meta = _meta_for(tmdb, is_tv=(media == "tv"))
    title = meta["title"]
    year = meta.get("year") or ""
    servers = _servers()
    print(f"[CINEJOY] resolve {media} tmdb={tmdb} title={title!r} servers={servers[:5]}", flush=True)
    all_urls: List[str] = []
    for srv in servers[:6]:
        try:
            urls = _resolve_server(
                title=title,
                media=media,
                tmdb=tmdb,
                year=year,
                server=str(srv),
                season=season,
                episode=episode,
            )
            for u in urls:
                if u not in all_urls:
                    all_urls.append(u)
            if all_urls:
                break  # first working server is enough
        except Exception as exc:  # noqa: BLE001
            print(f"[CINEJOY] server {srv}: {exc}", flush=True)
            continue
    if not all_urls:
        return empty_result("cinejoy", error="cinejoy_no_stream", ref_url=_REF)
    return ok_result(
        "cinejoy",
        all_urls[0],
        candidates=all_urls,
        ref_url=_REF,
    )


class CineJoyProvider(BaseProvider):
    name = "cinejoy"
    langs = ("en",)

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id, allow_prefix=True)
        if not tmdb:
            return empty_result(self.name, error="cinejoy_needs_tmdb", ref_url=_REF)
        return _resolve(tmdb, "movie")

    def resolve_tv(
        self,
        content_id: str,
        season: int = 1,
        episode: int = 1,
    ) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id, allow_prefix=True)
        if not tmdb:
            return empty_result(self.name, error="cinejoy_needs_tmdb", ref_url=_REF)
        return _resolve(tmdb, "tv", season=season, episode=episode)
