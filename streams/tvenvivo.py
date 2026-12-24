"""TV en vivo de tvenvivo.org para la sección TV de Kinora.

Portado del plugin Apache-2.0 `xuper-plugin/kino-plugin-tvenvivo` (dic-2026).
El sitio no publica un manifiesto fijo; cada canal se resuelve al abrir:

  1) `GET https://www.tvenvivo.org/live/core.php?canal=<id>` (o `live2`, `live3`)
     devuelve la URL firmada del reproductor (`stream.php?...&sig=...`).
  2) `GET stream.php` entrega una página con el manifiesto HLS y su token.
  3) Se valida manifiesto + primer segmento y se sirve por `/api/hls`.

El catálogo es fijo (86 canales; se excluyen los 2 de adultos del plugin).
El token del manifiesto caduca, así que la URL se pide en cada `/api/tv/play`.
"""
from __future__ import annotations

import html
import re
from threading import BoundedSemaphore
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin

from streams import cancel, guarded_requests as requests, tv_health
from streams.hls_local import _host_ok

BASE = "https://www.tvenvivo.org"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
_TIMEOUT = 12
_RESOLVES = BoundedSemaphore(3)
_PLAYER_RE = re.compile(r'src="(https://[^"]+/stream\.php[^"]+)"')
_MANIFEST_RE = re.compile(r"https?://[^\"'\s<]+?\.m3u8(?:\?[^\"'\s<]*)?")
_BINARY = (b"\x47", b"ID3")

# (slug, id de canal en el sitio, nombre, grupo, archivo de logo)
CHANNELS: List[Tuple[str, str, str, str, str]] = [
    ("bein-sports-xtra", "beinsportsxtra", "Bein Sports Xtra", "deportes", "beinsportsxtra"),
    ("liga-1", "liga1", "Liga 1", "deportes", "liga1"),
    ("liga-1-max", "liga1max", "Liga 1 Max", "deportes", "liga1max"),
    ("tudn", "tudn", "TUDN", "deportes", "tudn"),
    ("sky-sports-la-liga", "skysportslaliga", "Sky Sports La Liga", "deportes", "skysportslaliga"),
    ("fox-sports-premium", "foxsportspremium", "Fox Sports Premium", "deportes", "foxsportspremium"),
    ("tyc-sports", "tycsports", "TyC Sports", "deportes", "tycsports"),
    ("movistar-la-liga", "movistarlaliga", "Movistar La Liga", "deportes", "movistarlaliga"),
    ("movistar-liga-campeones", "movistarligadecampeones", "Movistar Liga de Campeones", "deportes", "movistarligadecampeones"),
    ("directv-sports", "directvsports", "Directv Sports", "deportes", "directvsports"),
    ("directv-sports-2", "directvsports2", "Directv Sports 2", "deportes", "directvsports2"),
    ("directv-sports-plus", "directvsportsplus", "Directv Sports Plus", "deportes", "directvsportsplus"),
    ("espn-premium-latino-america", "espnpremiumlat", "ESPN Premium Usa", "deportes", "espnpremium"),
    ("espn-premium-argentina", "espnpremiumar", "ESPN Premium Argentina", "deportes", "espnpremium"),
    ("espn-colombia", "espn", "ESPN Colombia", "deportes", "espn"),
    ("espn-argentina", "espnar", "ESPN Argentina", "deportes", "espn"),
    ("espn-2", "espn2", "ESPN 2", "deportes", "espn2"),
    ("espn-3", "espn3", "ESPN 3", "deportes", "espn3"),
    ("espn-4", "espn4", "ESPN 4", "deportes", "espn4"),
    ("espn-5", "espn5", "ESPN 5", "deportes", "espn5"),
    ("espn-6", "espn6", "ESPN 6", "deportes", "espn6"),
    ("espn-7", "espn7", "ESPN 7", "deportes", "espn7"),
    ("espn-mexico", "espnmexico", "ESPN Mexico", "deportes", "espnmexico"),
    ("espn-2-mexico", "espn2mexico", "ESPN 2 Mexico", "deportes", "espn2mexico"),
    ("espn-3-mexico", "espn3mexico", "ESPN 3 Mexico", "deportes", "espn3mexico"),
    ("espn-4-mexico", "espn4mexico", "ESPN 4 Mexico", "deportes", "espn4mexico"),
    ("espn-5-mexico", "espn5mexico", "ESPN 5 Mexico", "deportes", "espn5mexico"),
    ("fox-sports", "foxsports", "Fox Sports", "deportes", "foxsports"),
    ("fox-sports-2", "foxsports2", "Fox Sports 2", "deportes", "foxsports2"),
    ("fox-sports-3", "foxsports3", "Fox Sports 3", "deportes", "foxsports3"),
    ("fox-sports-mexico", "foxsportsmexico", "Fox Sports Mexico", "deportes", "foxsportsmx"),
    ("fox-sports-2-mexico", "foxsports2mexico", "Fox Sports 2 Mexico", "deportes", "foxsports2mx"),
    ("fox-sports-3-mexico", "foxsports3mexico", "Fox Sports 3 Mexico", "deportes", "foxsports3mexico"),
    ("telefe", "telefe", "Telefe", "ar", "telefe"),
    ("el-trece", "eltrece", "El Trece", "ar", "eltrece"),
    ("telemundo-51", "telemundo51", "Telemundo 51", "us", "telemundo51"),
    ("telemundo-puerto-rico", "telemundopuertorico", "Telemundo Puerto Rico", "us", "telemundopuertorico"),
    ("univision", "univision", "Univision", "us", "univision"),
    ("pasiones", "pasiones", "Pasiones", "novelas", "pasiones"),
    ("tlnovelas", "tlnovelas", "Tlnovelas", "novelas", "tlnovelas"),
    ("las-estrellas", "lasestrellas", "Las Estrellas", "mx", "lasestrellas"),
    ("antena-3", "antena3", "Antena 3", "intl", "antena3"),
    ("dw-espanol", "dwespanol", "DW Español", "intl", "dwespanol"),
    ("caracol", "caracol", "Caracol", "co", "caracol"),
    ("rcn", "rcn", "RCN", "co", "rcn"),
    ("latina", "latina", "Latina", "pe", "latina"),
    ("america-tv", "americatv", "América TV", "pe", "americatv"),
    ("atv", "atv", "ATV", "pe", "atv"),
    ("unicable", "unicable", "Unicable", "mx", "unicable"),
    ("imagen-tv", "imagentv", "Imagen TV", "mx", "imagentv"),
    ("azteca-7", "azteca7", "Azteca 7", "mx", "azteca7"),
    ("azteca-uno", "aztecauno", "Azteca Uno", "mx", "aztecauno"),
    ("canal-5", "canal5", "Canal 5", "mx", "canal5"),
    ("tnt-novelas", "tntnovelas", "TNT Novelas", "novelas", "tntnovelas"),
    ("disney-channel", "disneychannel", "Disney Channel", "infantil", "disneychannel"),
    ("cartoon-network", "cartoonnetwork", "Cartoon Network", "infantil", "cartoonnetwork"),
    ("tooncast", "tooncast", "Tooncast", "infantil", "tooncast"),
    ("discovery-channel", "discoverychannel", "Discovery Channel", "docs", "discoverychannel"),
    ("id-investigation", "idinvestigation", "ID Investigation", "docs", "idinvestigation"),
    ("discovery-hh", "discoveryhyh", "Discovery H&H", "docs", "discoveryhyh"),
    ("history", "history", "History", "docs", "history"),
    ("history-2", "history2", "History 2", "docs", "history2"),
    ("animal-planet", "animalplanet", "Animal Planet", "docs", "animalplanet"),
    ("nat-geo", "natgeo", "Nat Geo", "docs", "natgeo"),
    ("universal-channel", "universaltv", "Universal Channel", "cine", "universalchannel"),
    ("tnt", "tnt", "TNT", "cine", "tnt"),
    ("tnt-series", "tntseries", "TNT Series", "cine", "tntseries"),
    ("star-channel", "starchannel", "Star Channel", "cine", "starchannel"),
    ("cinemax", "cinemax", "Cinemax", "cine", "cinemax"),
    ("space", "space", "Space", "cine", "space"),
    ("warner-channel", "warnerchannel", "Warner Channel", "cine", "warnerbrostv"),
    ("cinecanal", "cinecanal", "Cinecanal", "cine", "cinecanal"),
    ("fx", "fx", "FX", "cine", "fx"),
    ("axn", "axn", "AXN", "cine", "axn"),
    ("amc", "amc", "AMC", "cine", "amc"),
    ("studio-universal", "studiouniversal", "Studio Universal", "cine", "studiouniversal"),
    ("multipremier", "multipremier", "Multipremier", "cine", "multipremier"),
    ("golden", "golden", "Golden", "cine", "golden"),
    ("golden-plus", "goldenplus", "Golden Plus", "cine", "goldenplus"),
    ("golden-edge", "goldenedge", "Golden Edge", "cine", "goldenedge"),
    ("golden-premier", "goldenpremier", "Golden Premier", "cine", "goldenpremier"),
    ("canal-sony", "canalsony", "Canal Sony", "cine", "canalsony"),
    ("fm-hot-movies", "fmhotmovies", "FM Hot Movies", "cine", "fmhotmovies"),
    ("fm-hot-kids", "fmhotkids", "FM Hot Kids", "infantil", "fmhotkids"),
    ("extrema-tv", "extrematv", "Extrema TV", "cine", "extrematv"),
    ("distrito-comedia", "distritocomedia", "Distrito Comedia", "cine", "distritocomedia"),
]
_GROUPS = [
    ("deportes", "Deportes"),
    ("co", "Colombia"),
    ("mx", "México"),
    ("pe", "Perú"),
    ("ar", "Argentina"),
    ("us", "Estados Unidos"),
    ("intl", "Internacional"),
    ("novelas", "Novelas"),
    ("infantil", "Infantil"),
    ("docs", "Documentales"),
    ("cine", "Cine y series"),
]
_BY_SLUG = {slug: canal for slug, canal, _name, _group, _logo in CHANNELS}


def _clean(value: Any) -> str:
    return str(value or "").replace("\\/", "/").strip()


def _fetch(
    session,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    *,
    limit: int,
    timeout: float = _TIMEOUT,
    redirects: int = 2,
) -> bytes:
    for _hop in range(redirects + 1):
        cancel.check()
        if not _host_ok(url, catalog=True)[0]:
            return b""
        response = session.get(
            url, headers=headers or {}, timeout=timeout, stream=True, allow_redirects=False,
        )
        try:
            if response.status_code in (301, 302, 303, 307, 308):
                target = urljoin(url, response.headers.get("Location") or "")
                if not target or target == url:
                    return b""
                url = target
                continue
            if response.status_code not in (200, 206):
                return b""
            body = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                cancel.check()
                body.extend(chunk)
                if len(body) >= limit:
                    break
            return bytes(body[:limit])
        finally:
            response.close()
    return b""


def _playable(session, url: str, headers: Dict[str, str]) -> str:
    blob = _fetch(session, url, headers, limit=512_000, timeout=6)
    if not blob.startswith(b"#EXTM3U"):
        return ""
    text = blob.decode("utf-8", "replace")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return ""
    media_url = url
    if "#EXT-X-STREAM-INF:" in text:
        media_url = urljoin(url, lines[0])
        blob = _fetch(session, media_url, headers, limit=512_000, timeout=6)
        if not blob.startswith(b"#EXTM3U"):
            return ""
        text = blob.decode("utf-8", "replace")
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not lines:
            return ""
    if "#EXTINF:" not in text or "#EXT-X-KEY:" in text:
        return ""
    segment = urljoin(media_url, lines[-1])
    chunk = _fetch(session, segment, {**headers, "Range": "bytes=0-1023"}, limit=1024, timeout=6)
    if not chunk:
        return ""
    if chunk.startswith(_BINARY) or chunk[4:8] in (b"styp", b"moof", b"ftyp", b"mdat", b"sidx"):
        return url
    return ""


def _manifest_from(markup: str) -> str:
    match = _MANIFEST_RE.search(_clean(markup))
    if not match:
        return ""
    url = match.group(0)
    if not url.startswith("https://") or not _host_ok(url, catalog=True)[0]:
        return ""
    return url


def _via_source(session, canal: str, source: str) -> str:
    directory = "live" if source == "1" else f"live{source}"
    core = _fetch(
        session,
        f"{BASE}/{directory}/core.php?canal={quote(canal)}",
        {"User-Agent": _UA, "Referer": BASE + "/"},
        limit=400_000,
        timeout=8,
    )
    if not core:
        return ""
    player = _PLAYER_RE.search(core.decode("utf-8", "replace"))
    if not player:
        return ""
    player_url = html.unescape(player.group(1))
    page = _fetch(
        session,
        player_url,
        {"User-Agent": _UA, "Referer": BASE + "/", "Accept": "*/*"},
        limit=2_000_000,
        timeout=12,
    )
    if not page:
        return ""
    manifest = _manifest_from(page.decode("utf-8", "replace"))
    if not manifest:
        return ""
    headers = {"User-Agent": _UA, "Accept": "*/*"}
    return _playable(session, manifest, headers)


def catalog() -> Dict[str, Any]:
    categories: List[Dict[str, Any]] = []
    for group_id, label in _GROUPS:
        channels = []
        for slug, _canal, name, group, logo in CHANNELS:
            if group != group_id:
                continue
            channels.append({
                "id": f"tvv-{slug}",
                "slug": f"tvv-{slug}",
                "name": name,
                "logo": f"{BASE}/imge/{logo}.webp",
                "language": "es",
                "type": "hls",
            })
        if channels:
            categories.append({
                "id": f"tvv-{group_id}",
                "label": f"TV en Vivo · {label}",
                "channels": channels,
            })
    return {"categories": categories}


def catalog_snapshot() -> Tuple[float, Dict[str, Any]]:
    return (1.0, catalog())


def resolve(slug: str) -> Optional[Dict[str, str]]:
    key = str(slug or "").strip()
    if key.startswith("tvv-"):
        key = key[4:]
    canal = _BY_SLUG.get(key)
    if not canal or not tv_health.acquire(_RESOLVES):
        return None
    try:
        with requests.Session() as session:
            for source in ("1", "2", "3"):
                url = _via_source(session, canal, source)
                if url:
                    print(f"[tvenvivo] {key} ok", flush=True)
                    return {"url": url, "ref": ""}
        print(f"[tvenvivo] {key} sin señal", flush=True)
        return None
    except (OSError, requests.RequestException, cancel.ChainCancelled):
        print(f"[tvenvivo] {key} sin señal", flush=True)
        return None
    finally:
        _RESOLVES.release()
