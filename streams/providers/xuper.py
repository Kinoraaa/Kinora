"""Provider ES: XuperTV (portal «masnew») por TMDB, sin hosters de por medio.

Flujo (reconstruido de `service/magis.js`, ver `streams/portal.py`):

  1) `v3/searchByName`        título → contentId de la ficha
  2) `v4/getItemData`         solo series: contentId del episodio pedido
  3) `v10/startPlayVOD`       pistas (calidad/audio) + `licenseList[0].license`
  4) `v15/getSlbInfo`         CDN de VOD libre (`cdn_list` tag=vod, url_list tag=free)
  5) URL final: `<cdn>/vod/<contentId>_media.mp4|ts` con headers
     `Content-Auth` (token firmado del paso 4), `Content-License` (paso 3),
     `App`/`App-Version` y el UA `Ranger/4.9.4-…`.

El CDN exige esos headers en CADA petición (playlist y segmentos), así que el
resultado trae `stream_headers`: el pipeline todavía no los reenvía
(`hls_local` solo propaga Referer/SNI).

Estado (dic-2026, probado desde la VM con `scripts/probe_xuper.py`): el portal
responde bien y el flujo entero tarda ~0.6-1.1 s (ficha, episodio, pista es y
licencia), pero el edge del CDN **devuelve 403 en TODAS las rutas**, incluida
`/`, tanto con `Content-Auth` (526 B) como sin él (928 B, otro cuerpo). El token
lleva `client_ip` = IP de la VM, `expired` del día siguiente y
`media_encrypted=0`, así que no es firma ni caducidad: es bloqueo por IP/ASN de
datacenter (el mismo patrón que dood). Por eso NO está en la cadena: haría
falta una IP residencial y, antes, enseñar `stream_headers` al proxy.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from streams import portal

from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import score_query_against_slug

_TIMEOUT = 20.0
_SEARCH_TTL = 1800.0
_PLAY_TTL = 60.0
_SLB_TTL = 300.0
_lock = threading.Lock()
_cache: Dict[str, Tuple[float, Any]] = {}


def _cached(key: str, ttl: float, factory) -> Any:
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = factory()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def _slb_bean() -> Dict[str, Any]:
    return {
        "hasPay": "0",
        "userIdentity": "1",
        "type": "merge",
        "appVer": portal.APK_VERSION,
        "lang": "es",
        "encMediaSupported": 1,
        "liveCodeList": ["masnew_live"],
        "appParams": "",
        "reserve1": portal.FIXED_RESERVE1,
        "pipFlag": "0",
    }


def _search(titles, *, is_tv: bool) -> Optional[str]:
    """contentId de la ficha que mejor puntúa contra las variantes del título."""
    year = getattr(titles, "year", None)
    variants = [t for t in titles if t]
    if not variants:
        return None
    candidates: List[Tuple[str, str]] = []
    for query in variants[:3]:
        data = portal.call(
            "v3/searchByName",
            {"value": query, "type": "1", "columnId": "", "filter": "", "pageNum": 1, "pageSize": 50},
            timeout=_TIMEOUT,
        )
        for group in (data or {}).get("searchItemList") or []:
            for item in (group or {}).get("itemList") or []:
                if not isinstance(item, dict):
                    continue
                content_id = str(item.get("contentId") or "").strip()
                name = str(item.get("name") or "").strip()
                if content_id and name:
                    candidates.append((content_id, name))
        if candidates:
            break
    best_id: Optional[str] = None
    best_score = 0
    for content_id, name in candidates:
        for title in variants:
            try:
                score = score_query_against_slug(title, name, year=year)
            except Exception:  # noqa: BLE001
                score = 0
            if score > best_score:
                best_score, best_id = score, content_id
    print(f"[XUPER] search is_tv={is_tv} candidatos={len(candidates)} score={best_score}", flush=True)
    return best_id if best_score > 0 else None


def _detail(content_id: str, *, is_tv: bool) -> Dict[str, Any]:
    return portal.call(
        "v4/getItemData",
        {
            "contentId": content_id,
            "type": "0" if is_tv else "1",
            "sortType": "0",
            "language": "en",
            "macAddr": portal.FIXED_MAC,
        },
        timeout=_TIMEOUT,
    ) or {}


def _episode_id(detail: Dict[str, Any], season: int, episode: int) -> Optional[str]:
    """contentId del episodio: `simpleProgramList[].seriesNumber` manda, si no el orden."""
    asset = detail.get("assetData") if isinstance(detail.get("assetData"), dict) else detail
    programs = [p for p in (asset.get("simpleProgramList") or []) if isinstance(p, dict)]
    if not programs:
        return None
    for entry in programs:
        number = entry.get("seriesNumber")
        if number is not None and str(number).strip().isdigit() and int(number) == int(episode):
            content_id = str(entry.get("contentId") or "").strip()
            if content_id:
                return content_id
    index = max(0, int(episode) - 1)
    if index < len(programs):
        return str(programs[index].get("contentId") or "").strip() or None
    return None


def _tracks(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    episodes = [e for e in (data.get("episodeList") or []) if isinstance(e, dict)]
    out: List[Dict[str, Any]] = []
    for episode in episodes[:1]:
        for group in episode.get("totalMovieList") or []:
            for track in (group or {}).get("movieList") or []:
                if isinstance(track, dict) and str(track.get("contentId") or "").strip():
                    out.append(track)
    return out


def _track_score(track: Dict[str, Any]) -> int:
    """Más alto = mejor: audio latino/español, luego altura y bitrate."""
    audio = str(track.get("audioInfo") or track.get("audio") or "").lower()
    if any(word in audio for word in ("latino", "latam", "español", "spanish")) or audio.startswith("es"):
        score = 500
    elif audio:
        score = 100
    else:
        score = 200
    try:
        score += int(float(track.get("videoHeight") or 0)) * 10
    except (TypeError, ValueError):
        pass
    try:
        score += int(float(track.get("videoBitrate") or 0)) // 100
    except (TypeError, ValueError):
        pass
    codec = str(track.get("encodeFormat") or "").lower()
    if "hevc" in codec or "h265" in codec:
        score -= 200  # compatibilidad del player
    return score


def _license_of(track: Dict[str, Any]) -> str:
    for entry in track.get("licenseList") or []:
        if isinstance(entry, dict):
            value = str(entry.get("license") or "").strip()
            if value:
                return value
    return ""


def _with_scheme(host: str) -> str:
    base = str(host or "").strip().rstrip("/")
    if not base:
        return ""
    if base.startswith("https://"):
        return base
    if base.startswith("http://"):
        return "https://" + base[len("http://") :]
    return "https://" + base


def _cdn() -> Dict[str, str]:
    """Primer CDN de VOD libre: base https + token firmado. Cacheado 5 min."""

    def fetch() -> Dict[str, str]:
        data = portal.call("v15/getSlbInfo", _slb_bean(), timeout=_TIMEOUT) or {}
        for cdn in data.get("cdn_list") or []:
            if not isinstance(cdn, dict) or str(cdn.get("tag") or "").strip() != "vod":
                continue
            for entry in cdn.get("url_list") or []:
                if not isinstance(entry, dict) or str(entry.get("tag") or "").strip() != "free":
                    continue
                auth = str(entry.get("url") or "").strip()
                if not auth:
                    continue
                for key in ("main_addr", "spared_addr"):
                    base = _with_scheme(cdn.get(key))
                    if base:
                        return {"base": base, "auth": auth}
        raise portal.PortalError("getSlbInfo sin CDN de vod libre", code="no_cdn")

    return _cached("slb", _SLB_TTL, fetch)


def _resolve(
    tmdb: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
    hint: str = "",
) -> Dict[str, Any]:
    label = f"tv {tmdb} S{season}E{episode}" if is_tv else f"movie {tmdb}"
    print(f"[XUPER] resolve {label}", flush=True)
    try:
        titles = BaseProvider.titles(tmdb, is_tv=is_tv, hint=hint)
    except Exception:  # noqa: BLE001
        titles = []
    key = f"id:{tmdb}:{int(is_tv)}"
    content_id = _cached(key, _SEARCH_TTL, lambda: _search(titles, is_tv=is_tv))
    if not content_id:
        return empty_result("xuper", error="xuper_no_match")

    series_id = ""
    play_id = content_id
    if is_tv:
        detail = _cached(f"detail:{content_id}", _SEARCH_TTL, lambda: _detail(content_id, is_tv=True))
        episode_id = _episode_id(detail, season, episode)
        if not episode_id:
            return empty_result("xuper", error="xuper_no_episode")
        series_id, play_id = content_id, episode_id

    play = _cached(
        f"play:{play_id}:{series_id}",
        _PLAY_TTL,
        lambda: portal.call(
            "v10/startPlayVOD",
            {
                "contentId": play_id,
                "seriesContentId": series_id,
                "startTime": 0,
                "type": "1",
                "columnId": 0,
                "authType": "",
            },
            timeout=_TIMEOUT,
        )
        or {},
    )
    tracks = _tracks(play)
    if not tracks:
        return empty_result("xuper", error="xuper_no_tracks")
    track = sorted(tracks, key=_track_score, reverse=True)[0]
    license_value = _license_of(track)
    if not license_value:
        return empty_result("xuper", error="xuper_no_license")
    try:
        cdn = _cdn()
    except portal.PortalError as exc:
        return empty_result("xuper", error=f"xuper_{exc.code or 'slb'}")

    container = "ts" if str(track.get("videoFormat") or "").strip().lower() == "ts" else "mp4"
    url = f"{cdn['base']}/vod/{str(track.get('contentId')).strip()}_media.{container}"
    headers = {
        "Content-Auth": cdn["auth"],
        "Content-License": license_value,
        "User-Agent": portal.UA_CDN,
        "App": portal.APP_ID,
        "App-Version": portal.APK_VERSION,
    }
    print(
        f"[XUPER] CDN {cdn['base']} -> {url.rsplit('/', 1)[-1]} "
        f"{track.get('quality') or ''} audio={track.get('audioInfo') or ''}",
        flush=True,
    )
    return ok_result(
        "xuper",
        url,
        stream_type="mp4" if container == "mp4" else "hls",
        candidates=[url],
        ref_url="https://xuper.tv/",
        stream_headers=headers,
        quality=str(track.get("quality") or ""),
        audio=str(track.get("audioInfo") or ""),
    )


class XuperProvider(BaseProvider):
    name = "xuper"
    langs = ("es",)
    lookup_timeout = _TIMEOUT

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="xuper_needs_tmdb")
        try:
            return _resolve(tmdb)
        except portal.PortalError as exc:
            print(f"[XUPER] {exc}", flush=True)
            return empty_result(self.name, error=f"xuper_{exc.code or 'portal'}")

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        tmdb = BaseProvider.tmdb_id(content_id)
        if not tmdb:
            return empty_result(self.name, error="xuper_needs_tmdb")
        try:
            return _resolve(tmdb, is_tv=True, season=season, episode=episode)
        except portal.PortalError as exc:
            print(f"[XUPER] {exc}", flush=True)
            return empty_result(self.name, error=f"xuper_{exc.code or 'portal'}")
