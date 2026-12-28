"""Provider PT-BR: Pomfy (pomfy.my) — catálogo por TMDB, películas y series.

Su API (`api.pomfy.stream`) está pensada para incrustarse:

  1) GET `/filme/<tmdb>` o `/serie/<tmdb>/<temporada>/<episodio>` → HTML con
     `available` y un `statusToken`.
  2) GET `/api/play-token?t=<statusToken>` → JSON con sus dos servidores:
     `byseUrl` (casi siempre) y `flyfileUrl` (en torno a 1 de cada 5 títulos).
  3) Flyfile: GET `api.flyfile.app/api/streaming/assign/<código>` → `{url, token}`
     → `<url>/hls/<token>/master.m3u8`, con CORS abierto. La API exige el
     Referer del reproductor; el vídeo no.

El servidor Byse pide un captcha a la persona: NO se resuelve aquí. Su enlace se
anota y, si nadie da el doblaje, `streams.iframes` ofrece el reproductor de Byse.

Flyfile guarda archivos «dual» (inglés por defecto + portugués). A algunos les
falta la pista portuguesa o bloques enteros (503 «Source Error» a mitad de vídeo
aunque el principio funcione), así que se comprueban ambas cosas.
"""
from __future__ import annotations

import re
from contextlib import closing
from typing import Any, Dict, List
from urllib.parse import quote, urljoin, urlparse

from streams import cancel
from streams import guarded_requests as requests
from streams.audio import family, track_langs
from streams.base import BaseProvider, empty_result, ok_result
from streams.concurrent_lookup import discovery

_API = "https://api.pomfy.stream"
_SITE = "https://pomfy.my/"
_FLY_API = "https://api.flyfile.app/api"
_FLY_HOSTS = ("flyf.lat", "flyfile.app")
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 12.0
_PROBE_TIMEOUT = 3.0
# Flyfile guarda el vídeo en bloques y a veces falta alguno: se mira en varios puntos.
_AUDIO_SAMPLES = (0.1, 0.3, 0.5, 0.7, 0.9, 1.0)
_VIDEO_SAMPLES = (0.2, 0.45, 0.7, 0.95)
_EPISODE = re.compile(r"(?<![a-z0-9])[ts](\d{1,2})\s*[-_. ]?\s*e(\d{1,3})(?!\d)", re.I)


class _Stop(Exception):
    """Corta la búsqueda con un error con nombre."""


def _get(url: str, what: str, *, referer: str = "", **headers: str) -> Any:
    try:
        r = requests.get(
            url, timeout=_TIMEOUT,
            headers={"User-Agent": _UA, **({"Referer": referer} if referer else {}), **headers},
        )
    except cancel.ChainCancelled:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"[POMFY] {what}: {type(exc).__name__}", flush=True)
        raise _Stop("pomfy_request_failed") from None
    if r.status_code == 404:
        raise _Stop("pomfy_not_found")
    if r.status_code in (401, 403, 429):
        raise _Stop("pomfy_blocked")
    if r.status_code >= 500:
        raise _Stop("pomfy_unavailable")
    if r.status_code != 200:
        raise _Stop(f"pomfy_http_{r.status_code}")
    return r


def _json(response: Any) -> Dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise _Stop("pomfy_page_error")
    return data


def _on_host(url: str, hosts: tuple) -> bool:
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in hosts)


def _flyfile_embed(path: str) -> str:
    """URL del reproductor Flyfile del título, tal como la entrega Pomfy."""
    page = f"{_API}/{path}"
    html = _get(page, "ficha", referer=_SITE, **{"Sec-Fetch-Dest": "iframe"}).text or ""
    if re.search(r"\bavailable\s*=\s*false\b", html):
        raise _Stop("pomfy_not_found")
    token = re.search(r"\bstatusToken\s*=\s*[\"']([^\"']+)", html)
    if not token:
        raise _Stop("pomfy_page_error")
    servers = _json(_get(f"{_API}/api/play-token?t={quote(token.group(1), safe='')}", "servidores", referer=page))
    # Byse no se resuelve; si nadie más trae el doblaje, se ofrece su reproductor.
    cancel.note_embed(str(servers.get("byseUrl") or ""))
    embed = str(servers.get("flyfileUrl") or "")
    if not embed:
        raise _Stop("pomfy_no_flyfile")
    if not _on_host(embed, _FLY_HOSTS):
        raise _Stop("pomfy_page_error")
    return embed


def _other_episode(name: str, season: int, episode: int) -> bool:
    """¿El nombre del archivo dice que es otro capítulo? Sin número no se sabe."""
    found = _EPISODE.search(name or "")
    return bool(found) and (int(found.group(1)), int(found.group(2))) != (season, episode)


def _portuguese_audio(master: str) -> str:
    """URI de la pista portuguesa del master ("" si no la declara)."""
    for line in master.splitlines():
        if line.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in line:
            attrs = dict(re.findall(r'(LANGUAGE|NAME|URI)="([^"]*)"', line))
            if (family(attrs.get("LANGUAGE")) or family(attrs.get("NAME"))) == "pt" and attrs.get("URI"):
                return attrs["URI"]
    return ""


def _uris(playlist: str) -> List[str]:
    return [line.strip() for line in playlist.splitlines() if line.strip() and not line.startswith("#")]


def _segments(track: tuple) -> List[str]:
    """Segmentos repartidos por toda la pista ([] si no se puede leer)."""
    url, samples = track
    try:
        uris = _uris(_get(url, "pista").text or "")
    except _Stop:
        return []
    return list(dict.fromkeys(urljoin(url, uris[int((len(uris) - 1) * at)]) for at in samples)) if uris else []


def _present(url: str) -> bool:
    """¿Existe el segmento? Uno que tarda está «frío» en origen, no perdido."""
    try:
        with closing(requests.get(
            url, timeout=_PROBE_TIMEOUT, stream=True,
            headers={"User-Agent": _UA, "Range": "bytes=0-187"},
        )) as r:
            return r.status_code in (200, 206)
    except cancel.ChainCancelled:
        raise
    except requests.exceptions.Timeout:
        return True
    except Exception:  # noqa: BLE001
        return False


def _complete(audio: str, variants: List[str]) -> bool:
    """¿Está entero el archivo, y no solo el principio, en todas sus pistas?"""
    tracks = [(audio, _AUDIO_SAMPLES), *((url, _VIDEO_SAMPLES) for url in variants)]
    with closing(discovery.results(_segments, tracks, limit=len(tracks))) as results:
        samples = list(results)
    if len(samples) < len(tracks) or not all(samples):
        return False
    urls = [url for group in samples for url in group]
    checked = 0
    with closing(discovery.results(_present, urls, limit=8)) as results:
        for present in results:
            if not present:
                return False
            checked += 1
    return checked == len(urls)


def _flyfile_stream(embed: str, episode: tuple = ()) -> str:
    """Master HLS del archivo, ya comprobado: audio portugués y vídeo entero."""
    code = quote(urlparse(embed).path.rstrip("/").rsplit("/", 1)[-1], safe="")
    if not code:
        raise _Stop("pomfy_page_error")
    # Como un navegador: solo el dominio. Con la ruta entera contesta DIRECT_ACCESS_BLOCKED.
    player = f"https://{urlparse(embed).hostname}/"
    if episode:
        info = _json(_get(f"{_FLY_API}/public/file/{code}", "archivo", referer=player))
        if _other_episode(str(info.get("name") or ""), *episode):
            raise _Stop("pomfy_wrong_episode")
    server = _json(_get(f"{_FLY_API}/streaming/assign/{code}", "vídeo", referer=player))
    base, token = str(server.get("url") or "").rstrip("/"), str(server.get("token") or "")
    if not token or not _on_host(base, _FLY_HOSTS):
        raise _Stop("pomfy_no_stream")
    url = f"{base}/hls/{quote(token, safe='')}/master.m3u8"
    master = _get(url, "master").text or ""
    audio = _portuguese_audio(master)
    if not audio:
        print(f"[POMFY] sin pista portuguesa: {track_langs(master, 'AUDIO') or 'sin declarar'}", flush=True)
        raise _Stop("pomfy_no_dub")
    variants = [urljoin(url, uri) for uri in dict.fromkeys(_uris(master))]
    if not variants or not _complete(urljoin(url, audio), variants):
        raise _Stop("pomfy_incomplete_file")
    return url


def _resolve(content_id: str, episode: tuple = ()) -> Dict[str, Any]:
    tmdb = str(content_id or "").strip()
    if not tmdb.isdigit():
        return empty_result("pomfy", error="pomfy_needs_tmdb")
    path = "/".join(("serie", tmdb, *map(str, episode))) if episode else f"filme/{tmdb}"
    try:
        url = _flyfile_stream(_flyfile_embed(path), episode)
    except _Stop as stop:
        print(f"[POMFY] {path}: {stop}", flush=True)
        return empty_result("pomfy", error=str(stop), ref_url=f"{_API}/{path}")
    print(f"[POMFY] OK {path} host={urlparse(url).hostname}", flush=True)
    return ok_result(
        "pomfy", url, stream_type="hls", candidates=[url],
        audio="pt-BR", audio_by_url={url: "pt-BR"},
    )


class PomfyProvider(BaseProvider):
    name = "pomfy"
    langs = ("pt-BR",)
    # Los bloques que nadie ha pedido hace poco tardan varios segundos en abrirse.
    lookup_timeout = 25.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, (int(season or 1), int(episode or 1)))
