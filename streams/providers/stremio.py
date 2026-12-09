"""
Provider multi-addon: consume el protocolo de Stremio directamente.

Un addon HTTP expone, sin scraping ni navegador:

  GET {addon}/stream/movie/tt0137523.json
  GET {addon}/stream/series/tt0903747:1:1.json
  -> {"streams": [{"url": "...", "name": "...", "title": "...",
                   "behaviorHints": {"proxyHeaders": {"request": {"Referer": "..."}}}}]}

La URL llega ya resuelta y el Referer que el CDN exige viaja en el propio stream,
así que encaja con `ref_url` y el proxy de `hls_local`. Los addons que sólo
devuelven embeds (vixsrc, cuevana…) se guardan como último recurso en `iframes`.

Configuración (si está vacía, el provider no entra en ninguna cadena):

  STREMIO_ADDONS="https://addon1.example,Etiqueta=https://addon2.example/manifest.json"

No hay addons públicos por defecto: las instancias gratuitas (WebStreamrMBG)
contestaban 504 en dic-2026 y Torrentio sólo devuelve torrents. Para usar esto
hay que apuntarlo a una instancia propia o con debrid.

Sólo se usan addons HTTP: los de torrent (`infoHash`) y los que envuelven el
enlace en un proxy de MediaFlow sin configurar (`mfp.invalid`) se descartan; del
segundo se rescata el embed original del parámetro `d`.
"""
from __future__ import annotations

import os
import re
import time
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from streams import cancel as _cancel
from streams import http_client
from streams.concurrent_lookup import discovery

from streams.base import BaseProvider, empty_result, ok_result

# Los addons resuelven contra los sitios en el momento: ~12 s es normal.
TIMEOUT = 22.0
_TIMEOUT = TIMEOUT
_BUDGET = float(os.environ.get("STREMIO_BUDGET_SEC") or "20")
_MAX_STREAMS = 40
_IMDB = re.compile(r"tt\d{6,10}", re.I)
_QUALITY = re.compile(r"\b(2160|1440|1080|720|480|360)p\b", re.I)
_HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")
_PROXY_PLACEHOLDERS = ("mfp.invalid", "mediaflow.invalid", "proxy.invalid")


def _addons() -> List[Tuple[str, str]]:
    """[(label, base_url)] desde STREMIO_ADDONS, en el orden configurado."""
    raw = (os.environ.get("STREMIO_ADDONS") or "").strip()
    out: List[Tuple[str, str]] = []
    seen = set()
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        label, sep, url = item.partition("=")
        if not sep:
            label, url = "", label
        base = url.strip().rstrip("/")
        if base.lower().endswith("/manifest.json"):
            base = base[: -len("/manifest.json")]
        try:
            parts = urlsplit(base)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or not parts.hostname:
            continue
        if not _HOST.match((parts.hostname or "").lower()):
            continue
        if base in seen:
            continue
        seen.add(base)
        out.append((label.strip() or (parts.hostname or "").split(".")[0], base))
    return out


def _quality(text: str) -> int:
    found = _QUALITY.search(text or "")
    return int(found.group(1)) if found else 0


def _stream_type(url: str) -> str:
    low = url.lower()
    if "m3u8" in low:
        return "hls"
    if ".mp4" in low or ".mkv" in low:
        return "mp4"
    return "hls"


def _is_placeholder(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == name or host.endswith("." + name) for name in _PROXY_PLACEHOLDERS)


def _referer(stream: Dict[str, Any]) -> str:
    hints = stream.get("behaviorHints") or {}
    request = (hints.get("proxyHeaders") or {}).get("request") or {}
    for key, value in request.items():
        if str(key).lower() == "referer" and isinstance(value, str):
            return value.strip()
    headers = stream.get("headers") or {}
    if isinstance(headers, dict):
        for key, value in headers.items():
            if str(key).lower() == "referer" and isinstance(value, str):
                return value.strip()
    return ""


def _salvage_embed(url: str) -> str:
    """Addon envuelto en MediaFlow: el embed real viaja en `d`."""
    try:
        values = parse_qs(urlsplit(url).query).get("d") or []
    except ValueError:
        return ""
    inner = (values[0] if values else "").strip()
    return inner if inner.startswith("http") else ""


def parse_streams(payload: Any) -> Dict[str, Any]:
    """Separa streams directos (con su Referer) y embeds de la respuesta del addon."""
    streams = payload.get("streams") if isinstance(payload, dict) else None
    direct: List[Dict[str, Any]] = []
    embeds: List[str] = []
    seen = set()
    for stream in (streams or [])[:_MAX_STREAMS]:
        if not isinstance(stream, dict) or stream.get("infoHash") or stream.get("ytId"):
            continue
        url = str(stream.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        if _is_placeholder(url):
            inner = _salvage_embed(url)
            if inner and inner not in seen:
                seen.add(inner)
                embeds.append(inner)
            continue
        if url in seen:
            continue
        seen.add(url)
        label = f"{stream.get('name') or ''} {stream.get('title') or ''}"
        quality = _quality(label)
        stype = _stream_type(url)
        playable = "m3u8" in url.lower() or ".mp4" in url.lower() or ".mkv" in url.lower()
        if not playable:
            embeds.append(url)
            continue
        direct.append({
            "url": url,
            "ref": _referer(stream),
            "quality": quality,
            "type": stype,
        })
    return {"direct": direct, "embeds": embeds}


def _best(direct: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Mejor calidad; a igualdad, preferencia por MP4 (progresivo, sin segmentos)."""
    if not direct:
        return None
    return max(direct, key=lambda item: (item["quality"], item["type"] == "mp4"))


def _fetch(base: str, kind: str, addon_id: str) -> Optional[Dict[str, Any]]:
    url = f"{base}/stream/{kind}/{addon_id}.json"
    try:
        response = http_client.get(
            url,
            headers={"Accept": "application/json, */*", "Referer": f"{base}/"},
            timeout=_TIMEOUT,
        )
    except _cancel.ChainCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"[STREMIO] {base} fetch fail: {type(exc).__name__}", flush=True)
        return None
    if response.status_code != 200:
        print(f"[STREMIO] {base} http {response.status_code}", flush=True)
        return None
    try:
        return response.json()
    except Exception:  # noqa: BLE001
        return None


def _addon_ids(content_id: str, is_tv: bool, season: int, episode: int) -> List[str]:
    """IMDb primero (lo que esperan los addons); `tmdb:` sólo como alternativa."""
    cid = str(content_id or "").strip()
    ids: List[str] = []
    if _IMDB.fullmatch(cid):
        imdb = cid.lower()
    else:
        imdb = ""
        try:
            from streams import tmdb_metadata

            imdb = str(tmdb_metadata.details(cid, "tv" if is_tv else "movie").get("imdb_id") or "")
        except Exception:  # noqa: BLE001
            imdb = ""
    if _IMDB.fullmatch(imdb):
        ids.append(imdb + (f":{int(season)}:{int(episode)}" if is_tv else ""))
    if cid.isdigit():
        ids.append(f"tmdb:{cid}" + (f":{int(season)}:{int(episode)}" if is_tv else ""))
    return ids


def _resolve(content_id: str, *, is_tv: bool, season: int, episode: int) -> Dict[str, Any]:
    addons = _addons()
    if not addons:
        return empty_result("stremio", error="stremio_not_configured")
    ids = _addon_ids(content_id, is_tv, season, episode)
    if not ids:
        return empty_result("stremio", error="stremio_needs_imdb")
    kind = "series" if is_tv else "movie"
    if is_tv:
        print(f"[STREMIO] resolve series {ids[0]}", flush=True)
    else:
        print(f"[STREMIO] resolve movie {ids[0]}", flush=True)

    def from_addon(addon: Tuple[str, str]) -> Tuple[str, Dict[str, Any]]:
        label, base = addon
        payload = None
        for addon_id in ids:
            payload = _fetch(base, kind, addon_id)
            if payload and (payload.get("streams") or []):
                break
        return label, parse_streams(payload)

    embeds: List[str] = []
    found: List[Dict[str, Any]] = []
    # Los addons van en paralelo: cada uno tarda ~12 s y trae sus propios hosters.
    deadline = time.monotonic() + _BUDGET
    with closing(discovery.results(from_addon, addons, limit=3, deadline=deadline)) as results:
        for label, parsed in results:
            embeds.extend(parsed["embeds"])
            for item in parsed["direct"]:
                found.append(dict(item, addon=label))
            if parsed["direct"]:
                print(f"[STREMIO] {label}: {len(parsed['direct'])} directo(s)", flush=True)
            if time.monotonic() >= deadline:
                break

    best = _best(found)
    if best is None:
        ref = f"{addons[0][1]}/"
        result = empty_result("stremio", error="stremio_no_direct", ref_url=ref)
        if embeds:
            result["iframes"] = list(dict.fromkeys(embeds))[:3]
        return result

    # Un solo `ref_url` por resultado: sólo valen como espejo los que comparten Referer.
    # El ganador va primero para que se valide antes que sus espejos.
    candidates = [best["url"]] + [
        item["url"] for item in found
        if item["url"] != best["url"]
        and item["ref"] == best["ref"] and item["type"] == best["type"]
    ]
    print(
        f"[STREMIO] OK addon={best['addon']} type={best['type']} q={best['quality']} "
        f"cands={len(candidates)} ref={(best['ref'] or '-')[:60]}",
        flush=True,
    )
    return ok_result(
        "stremio",
        best["url"],
        stream_type=best["type"],
        candidates=candidates,
        ref_url=best["ref"],
        iframes=list(dict.fromkeys(embeds))[:3] or None,
        quality=best["quality"] or None,
    )


class StremioProvider(BaseProvider):
    name = "stremio"
    langs = ()
    # El addon resuelve en vivo; 16 s por intento no le alcanzan.
    lookup_timeout = 30.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False, season=1, episode=1)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=int(season), episode=int(episode))
