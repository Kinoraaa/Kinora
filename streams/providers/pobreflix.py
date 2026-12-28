"""Provider PT-BR: Pobreflix (pobreflixz.live) — catálogo por TMDB, sin navegador.

La ficha de Pobreflix arma el reproductor con `/wp-json/api/v1/player-provider`
(devuelve iframes `myembed.biz` y `superflixapi.boats`). El scrape de la página
muestra que el stream doblado sale del reproductor directo `v2.watchplay.shop`
(«MyPlayer»), que se puede pedir por TMDB:

  1) Película: GET `https://v2.watchplay.shop/movie/<tmdb>`
  2) Serie:    GET `https://v2.watchplay.shop/tvshow/<tmdb>/<temporada>/<episodio>`
  3) El HTML trae `window.MyPlayerAudio="Dublado"` y
     `createMyPlayer({..., url:"https://<cdn>/.../playlist.m3u8?md5=…&expires=…"})`.
  4) Se devuelve el HLS con `ref_url` de watchplay: su CDN exige
     `Referer: https://v2.watchplay.shop/` (sin él responde 403). El navegador no
     puede mandarlo: sale siempre por el proxy (`service._REFERER_REQUIRED`).

Cada título trae una sola versión. «Legendado» (casi todo el anime) es el audio
original con los subtítulos en portugués dentro de la imagen: se entrega como
reserva `vo`, detrás de cualquier doblaje.

`vidrift` (el otro embed del scrape) es audio inglés con subtítulos en
portugués (`lang: "en"`, `orionDubs: []`), así que no entra en `pt-BR`.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

from streams import guarded_requests as requests

from streams.base import BaseProvider, empty_result, ok_result

_BASE = "https://v2.watchplay.shop"
_REF = _BASE + "/"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 15.0
_DUB_WORDS = ("dub", "portug", "pt-br", "ptbr", "nacional")
_SUB_WORDS = ("legend", "leg.")


def _headers() -> Dict[str, str]:
    return {
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.5",
        "Referer": "https://pobreflixz.live/",
    }


def _js_string(literal: str) -> str:
    """Desescapa un literal JS de cadena (`\\/`, `\\u0026`, comillas)."""
    raw = (literal or "").strip()
    if len(raw) >= 2 and raw[0] in ("'", '"') and raw[-1] == raw[0]:
        if raw[0] == '"':
            try:
                return str(json.loads(raw))
            except Exception:  # noqa: BLE001
                pass
        return raw[1:-1].replace("\\/", "/").replace("\\'", "'").replace('\\"', '"')
    return raw


def _parse_player(html: str) -> Dict[str, str]:
    """Lee `url`, `type` y `MyPlayerAudio` del createMyPlayer del HTML."""
    out = {"url": "", "type": "", "audio": ""}
    url = re.search(r'url\s*:\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')', html or "")
    if url:
        out["url"] = _js_string(url.group(1)).strip()
    kind = re.search(r'type\s*:\s*["\']([^"\']+)["\']', html or "")
    if kind:
        out["type"] = kind.group(1).strip().lower()
    audio = re.search(r'MyPlayerAudio\s*=\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')', html or "")
    if audio:
        out["audio"] = _js_string(audio.group(1)).strip()
    return out


def _stream_type(url: str, kind: str) -> str:
    low = url.split("?", 1)[0].lower()
    if kind == "mp4" or low.endswith(".mp4"):
        return "mp4"
    return "hls"


def _resolve(
    tmdb: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    tmdb = str(tmdb or "").strip()
    if not tmdb.isdigit():
        return empty_result("pobreflix", error="pobreflix_needs_tmdb")
    if is_tv:
        page = f"{_BASE}/tvshow/{tmdb}/{int(season or 1)}/{int(episode or 1)}"
        label = f"tv {tmdb} S{season}E{episode}"
    else:
        page = f"{_BASE}/movie/{tmdb}"
        label = f"movie {tmdb}"
    print(f"[POBREFLIX] resolve {label} page={page}", flush=True)
    try:
        r = requests.get(page, headers=_headers(), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[POBREFLIX] GET fail: {type(exc).__name__}", flush=True)
        return empty_result("pobreflix", error="pobreflix_request_failed")
    if r.status_code == 404:
        return empty_result("pobreflix", error="pobreflix_not_found", ref_url=page)
    if r.status_code != 200:
        return empty_result("pobreflix", error=f"pobreflix_http_{r.status_code}", ref_url=page)

    player = _parse_player(r.text or "")
    url = player["url"]
    if not url.startswith("https://"):
        return empty_result("pobreflix", error="pobreflix_no_stream", ref_url=page)
    audio = player["audio"]
    dubbed = not audio or any(word in audio.lower() for word in _DUB_WORDS)
    if not dubbed and not any(word in audio.lower() for word in _SUB_WORDS):
        print(f"[POBREFLIX] audio no doblado: {audio!r}", flush=True)
        return empty_result("pobreflix", error="pobreflix_no_dub", ref_url=page)

    kind = _stream_type(url, player["type"])
    print(
        f"[POBREFLIX] OK {label} type={kind} audio={audio or '?'} url={url[:90]}",
        flush=True,
    )
    spoken = "pt-BR" if dubbed else "vo"
    return ok_result(
        "pobreflix",
        url,
        stream_type=kind,
        candidates=[url],
        ref_url=_REF,
        audio=spoken,
        audio_by_url={url: spoken},
        audio_label=audio,
        **({} if dubbed else {"subs_lang": "pt-BR", "lang_fallback": True}),
    )


class PobreflixProvider(BaseProvider):
    name = "pobreflix"
    langs = ("pt-BR",)
    lookup_timeout = 20.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=int(season or 1), episode=int(episode or 1))
