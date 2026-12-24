"""Provider VOD: Bettix Full FHD (Cinebetix, catálogo propio de ~42.000 títulos).

Flujo por TMDB reconstruido del frontend `bfhd.js` (dic-2026):

  1) GET /api/bfhd/by-tmdb?tmdbId=<tmdb>&tipo=movie|tv
       -> {id, isSeries, partes}
  2) Series: GET /api/bfhd/title?id=<id> -> seasons[{season, contentId,
     episodes[{n, label}]}]. Si `partes` trae más ids, se piden también por si
     hacen falta (una parte secundaria que falla se omite y se sigue con las
     demás). La temporada 1 repartida en arcos se concatena solo entre
     entradas `season: 1`; nunca se mezcla con la temporada 2.
  3) GET /api/bfhd/play?id=<contentId>&episode=<n>
       -> {qualities:[{label, height, url, urlVps}], primaryAudio, tracks,
           subtitles}

Exige la cookie de Epic TV (`bx_web`) y cabeceras de XHR de navegador (sin
`Sec-Fetch-*` el borde responde 403 HTML). Ademas usa `streams.http_client`
(curl_cffi con UA Chrome de escritorio): `requests` plano o UA movil reciben 401
aunque `bx_web` sea valida. El catalogo solo responde con un pase `bx_web`
vigente; reproducir exige ademas `bx_humano` (dura ~4 h), que entrega la misma
verificacion Turnstile del navegador y que `scripts/epic_cookie_sync.py` guarda
junto con `bx_web` (24 h). Si falta o vencio, `/api/bfhd/play` responde 403
`HUMANO_REQUERIDO` y el provider devuelve `bettixfullhd_human_required`. No se
salta Turnstile. Interruptor `KINORA_BETTIXFULLHD_VOD_ENABLED`, apagado por
defecto hasta confirmarlo.
"""
from __future__ import annotations

import json
import os
from threading import BoundedSemaphore
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urljoin, urlsplit

from streams import cancel, epic_tv, http_client
from streams.base import BaseProvider, empty_result, ok_result
from streams.hls_local import _host_ok

BASE = "https://cinebetix.com"
_UA = http_client.UA
_TIMEOUT = 12
_RESOLVES = BoundedSemaphore(4)
_MAX_JSON = 2_000_000
_MAX_PARTS = 8
_MAX_CANDIDATES = 6


def enabled() -> bool:
    flag = (os.environ.get("KINORA_BETTIXFULLHD_VOD_ENABLED") or "0").strip().lower()
    return flag not in ("0", "false", "no", "off", "")


def _api(path: str, params: Optional[Dict[str, Any]] = None) -> str:
    return BASE + path + (("?" + urlencode(params)) if params else "")


def _headers(cookie: str) -> Dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
        "User-Agent": _UA,
        "Referer": BASE + "/",
        "Origin": BASE,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    if cookie:
        headers["Cookie"] = cookie
    return headers


def _is_cinebetix(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host == "cinebetix.com" or host.endswith(".cinebetix.com")


def _stream_headers(url: str, cookie: str) -> Dict[str, str]:
    headers = {
        "Accept": "*/*",
        "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
        "User-Agent": _UA,
        "Referer": BASE + "/",
    }
    if _is_cinebetix(url):
        headers["Origin"] = BASE
        headers["Sec-Fetch-Dest"] = "empty"
        headers["Sec-Fetch-Mode"] = "cors"
        headers["Sec-Fetch-Site"] = "same-origin"
        if cookie:
            headers["Cookie"] = cookie
    return headers


def _ok_url(value: Any) -> str:
    url = str(value or "").strip()
    if not url:
        return ""
    if url.startswith("/"):
        url = BASE + url
    if not url.startswith("https://") or not _host_ok(url, catalog=True)[0]:
        return ""
    return url


def _request_json(url: str, cookie: str) -> Tuple[int, Any]:
    """GET con tope de saltos; devuelve el JSON también en respuestas de error."""
    target = url
    try:
        for _hop in range(4):
            cancel.check()
            if not _host_ok(target, catalog=True)[0]:
                return 0, None
            response = http_client.get(
                target, headers=_headers(cookie), timeout=_TIMEOUT, allow_redirects=False,
            )
            try:
                status = int(response.status_code)
                if status in (301, 302, 303, 307, 308):
                    nxt = urljoin(target, response.headers.get("Location") or "")
                    if not nxt or nxt == target:
                        return status, None
                    target = nxt
                    continue
                raw = response.content[:_MAX_JSON]
                try:
                    return status, json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    return status, None
            finally:
                response.close()
        return 0, None
    except cancel.ChainCancelled:
        raise
    except Exception:  # noqa: BLE001 - red/TLS/respuesta rota: sin respuesta
        return 0, None


def _status_error(status: int, data: Any, stage: str) -> Dict[str, Any]:
    code = str(data.get("code") or "") if isinstance(data, dict) else ""
    if status == 401 or code == "HUMAN_VERIFICATION_REQUIRED":
        return empty_result("bettixfullhd", error="bettixfullhd_cookie_expired", ref_url=BASE + "/")
    if status == 403:
        error = "bettixfullhd_human_required" if code == "HUMANO_REQUERIDO" else "bettixfullhd_blocked"
        return empty_result("bettixfullhd", error=error, ref_url=BASE + "/")
    if status == 0:
        return empty_result("bettixfullhd", error="bettixfullhd_unavailable", ref_url=BASE + "/")
    return empty_result("bettixfullhd", error=f"bettixfullhd_{stage}_http_{status}", ref_url=BASE + "/")


def _norm_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _season_list(data: Any) -> List[Dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    seasons = data.get("seasons") or []
    return [s for s in seasons if isinstance(s, dict)] if isinstance(seasons, list) else []


def _season_episodes(season_obj: Dict[str, Any]) -> List[Any]:
    eps = season_obj.get("episodes")
    return eps if isinstance(eps, list) else []


def _pick_episode(season_obj: Dict[str, Any], position: int) -> Optional[Tuple[str, int]]:
    """Devuelve (contentId, episodio) para la posición 1-based pedida."""
    content_id = str(season_obj.get("contentId") or "").strip()
    eps = _season_episodes(season_obj)
    if not content_id or position < 1:
        return None
    if eps and position > len(eps):
        return None
    ep_n = position
    if eps:
        item = eps[position - 1]
        if isinstance(item, dict):
            number = _norm_int(item.get("n"), 0)
            if number > 0:
                ep_n = number
    return content_id, ep_n


def _locate_episode(
    season_groups: List[List[Dict[str, Any]]], season: int, episode: int,
) -> Optional[Tuple[str, int]]:
    """Devuelve (contentId, episodio) para la temporada/episodio de TMDB pedidos.

    La temporada 1 puede estar repartida en arcos o partes con `season: 1`:
    se concatenan solo esas entradas (nunca la temporada 2). Para las demás
    temporadas se usa la primera entrada con ese número, sin adivinar offsets.
    """
    groups = [group for group in (season_groups or []) if group]
    seasons = [
        season_obj for group in groups for season_obj in group
        if isinstance(season_obj, dict)
    ]
    if not seasons:
        return None
    wanted_s = max(1, _norm_int(season, 1))
    wanted_e = max(1, _norm_int(episode, 1))
    same = [
        season_obj for season_obj in seasons
        if _norm_int(season_obj.get("season"), -1) == wanted_s
    ]
    if wanted_s == 1:
        if len(same) > 1:
            rest = wanted_e
            for season_obj in same:
                count = len(_season_episodes(season_obj))
                if count <= 0:
                    continue
                if rest <= count:
                    return _pick_episode(season_obj, rest)
                rest -= count
            if not any(_season_episodes(x) for x in same):
                return _pick_episode(same[0], wanted_e)
            return None
        if same:
            return _pick_episode(same[0], wanted_e)
        # Bloque único con temporada sin número (datos viejos): solo si es el único.
        if len(seasons) == 1 and _norm_int(seasons[0].get("season"), 0) in (0, 1):
            return _pick_episode(seasons[0], wanted_e)
        return None
    if same:
        return _pick_episode(same[0], wanted_e)
    return None


def _stream_urls(play: Dict[str, Any]) -> List[str]:
    """URLs de la mejor calidad primero; los candidatos comparten política de cookie."""
    qualities = play.get("qualities")
    items = [q for q in qualities if isinstance(q, dict)] if isinstance(qualities, list) else []
    items.sort(key=lambda q: _norm_int(q.get("height"), 0), reverse=True)
    options: List[str] = []
    for quality in items:
        for field in ("url", "urlVps"):
            url = _ok_url(quality.get(field))
            if url and url not in options:
                options.append(url)
    if not options:
        return []
    same_origin = _is_cinebetix(options[0])
    return [u for u in options if _is_cinebetix(u) == same_origin][:_MAX_CANDIDATES]


def _resolve(content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1) -> Dict[str, Any]:
    if not enabled():
        return empty_result("bettixfullhd", error="bettixfullhd_disabled", ref_url=BASE + "/")
    tmdb = BaseProvider.tmdb_id(str(content_id), allow_prefix=True)
    if not tmdb:
        return empty_result("bettixfullhd", error="bettixfullhd_needs_tmdb", ref_url=BASE + "/")
    cookie = epic_tv.cookie()
    if not cookie:
        return empty_result("bettixfullhd", error="bettixfullhd_no_cookie", ref_url=BASE + "/")
    if not _RESOLVES.acquire(blocking=False):
        return empty_result("bettixfullhd", error="bettixfullhd_busy", ref_url=BASE + "/")
    try:
        kind = "tv" if is_tv else "movie"
        status, hit = _request_json(_api("/api/bfhd/by-tmdb", {"tmdbId": tmdb, "tipo": kind}), cookie)
        if status != 200:
            return _status_error(status, hit, "by_tmdb")
        if not isinstance(hit, dict) or not str(hit.get("id") or "").strip():
            return empty_result("bettixfullhd", error="bettixfullhd_no_match", ref_url=BASE + "/")
        title_id = str(hit.get("id")).strip()
        if bool(hit.get("isSeries")) != bool(is_tv):
            return empty_result("bettixfullhd", error="bettixfullhd_no_source", ref_url=BASE + "/")

        target_id = title_id
        episode_number = 0
        if is_tv:
            status, first = _request_json(_api("/api/bfhd/title", {"id": title_id}), cookie)
            if status != 200:
                return _status_error(status, first, "title")
            groups = [_season_list(first)]
            located = _locate_episode(groups, season, episode)
            partes = hit.get("partes")
            part_ids: List[str] = []
            if not located and isinstance(partes, list):
                for value in partes[:_MAX_PARTS]:
                    if isinstance(value, (dict, list)):
                        continue
                    pid = str(value or "").strip()
                    if pid and pid != title_id and pid not in part_ids:
                        part_ids.append(pid)
            for pid in part_ids:
                cancel.check()
                try:
                    part_status, part = _request_json(
                        _api("/api/bfhd/title", {"id": pid}), cookie,
                    )
                except cancel.ChainCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001 - una parte mala no corta las demás
                    print(
                        f"[bettixfullhd] parte {pid} omitida ({type(exc).__name__})",
                        flush=True,
                    )
                    continue
                if part_status != 200:
                    print(
                        f"[bettixfullhd] parte {pid} omitida (HTTP {part_status})",
                        flush=True,
                    )
                    continue
                groups.append(_season_list(part))
                located = _locate_episode(groups, season, episode)
                if located:
                    break
            if not located:
                return empty_result("bettixfullhd", error="bettixfullhd_no_episode", ref_url=BASE + "/")
            target_id, episode_number = located

        status, play = _request_json(
            _api("/api/bfhd/play", {"id": target_id, "episode": episode_number}), cookie,
        )
        if status != 200:
            return _status_error(status, play, "play")
        if not isinstance(play, dict):
            return empty_result("bettixfullhd", error="bettixfullhd_no_source", ref_url=BASE + "/")
        urls = _stream_urls(play)
        if not urls:
            return empty_result("bettixfullhd", error="bettixfullhd_no_source", ref_url=BASE + "/")
        url = urls[0]
        print(
            f"[bettixfullhd] ok tmdb={tmdb} tipo=mp4 candidatos={len(urls)} "
            f"audio={str(play.get('primaryAudio') or '')[:30]}",
            flush=True,
        )
        return ok_result(
            "bettixfullhd", url, stream_type="mp4", candidates=urls,
            ref_url=BASE + "/", stream_headers=_stream_headers(url, cookie),
        )
    finally:
        _RESOLVES.release()


class BettixFullHDProvider(BaseProvider):
    name = "bettixfullhd"
    langs = ("es", "es-MX")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=False)

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1,
    ) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=season, episode=episode)
