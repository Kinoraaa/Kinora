"""Provider PT-BR: Redecanais (redecanais.id) — catálogo PT por TMDB, sin navegador.

Flujo (reconstruido de la web, implementación propia):

  1) El catálogo público del sitio se descarga de `/final_mapafilmes.txt`
     (películas) o `/final_mapa.txt` (series): cada línea trae el título
     `(Dublado)`, `(Nacional)` o `(Legendado)`, el año y el enlace. Solo se
     usan entradas con doblaje brasileño. Para series el enlace es una página
     `browse-…` con los episodios; solo se toma el enlace marcado «Dublado».
  2) La página de la película (o del episodio) apunta a `/embed.php?vid=<id>`,
     y el embed a `/player3/server.php?...&server=S&subfolder=U&vid=V`.
  3) El reproductor arma un JSON `P` con el servidor, el vídeo y el embed, y lo
     envía como `3c91e7a4=<token>` a `POST /player3/serverforms.api`. El token
     es `[167] + clave(16 B) + XOR(P, tabla fija de 256 B, clave)`: ofuscación
     reversible, sin secreto de servidor. El service worker del sitio añade dos
     cabeceras obligatorias (`x-requested-with` y `h31ffadrg3bb7`); sin ellas
     el borde responde 521.
  4) La respuesta es un sobre `{rcEnvelope, key, data}`: base64 → XOR `key` →
     invertir bytes → JSON con `rctoken`. Se envía a
     `POST /player3/rc-player/player/dist/jquery.videojs.4.5.2.api` junto con
     `7e3a91` (36 bytes aleatorios) y contesta un JS en base64 con las
     constantes `VIDEO_URL_POST_BASE64_*`.
  5) Cada constante es un JSON con `vod` y `variants` (mismo proxy con
     `cc=y`/`fall=y`). Son MP4 directos; el CDN `*.null-null.shop` exige las
     mismas dos cabeceras del service worker, así que se entregan por el proxy
     de Kinora (`stream_headers`). La URL directa va firmada por IP y caduca.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import threading
import time
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from streams import http_client
from streams.base import BaseProvider, empty_result, ok_result
from streams.title_match import titles_for

_BASE = "https://redecanais.id"
_UA = http_client.UA
_TIMEOUT = 15.0
_SW_HEADERS = {
    "x-requested-with": "RC-Site-Requests",
    "h31ffadrg3bb7": "h31ffadrg3fj345a",
}
_PLAYER_FORMS = _BASE + "/player3/serverforms.api"
_PLAYER_DECODER = _BASE + "/player3/rc-player/player/dist/jquery.videojs.4.5.2.api"
_REF = _BASE + "/"

# Tabla fija de 256 B de la ofuscación del token (los 17 B de cabecera van aparte).
_TOKEN_VERSION = 167
_TOKEN_TABLE = bytes.fromhex(
    "11304f6e8daccbea0928476685a4c3e201203f5e7d9cbbdaf91837567594b3d2"
    "f1102f4e6d8cabcae90827466584a3c2e1001f3e5d7c9bbad9f81736557493b2d"
    "1f00f2e4d6c8baac9e80726456483a2c1e0ff1e3d5c7b9ab9d8f71635547392b1d"
    "0ef0e2d4c6b8aa9c8e70625446382a1c0dffe1d3c5b7a99b8d7f61534537291b0"
    "cfee0d2c4b6a89a8c7e60524436281a0bfdefd1c3b5a7998b7d6f51433527190a"
    "fceed0c2b4a6988a7c6e504234261809fbeddfc1b3a597897b6d5f4133251708"
    "faecdec0b2a496887a6c5e4032241607f9ebddcfb1a39587796b5d4f31231506"
    "f8eadcceb0a29486786a5c4e30221405f7e9dbcdbfa1938577695b4d3f2"
)

_FINGERPRINT = {
    "9d31": 800, "f0a8": 600, "2c74": 800, "b6e1": 600, "5f93": 1251,
    "e20d": 512, "7a4c": 100, "c18f": 24, "04b7": 24, "a6d2": "landscape-primary",
    "3e90": 300, "f54a": "pt-BR", "8c21": "pt-BR,pt;q=0.9,en;q=0.8",
    "d709": "Win32", "1b6e": "Google Inc.", "e842": 0, "6a0f": 0, "c793": 1,
    "2f15": 5, "9b4d": 2, "0e68": 0, "a359": 1, "7d02": "Google Inc. (Microsoft)",
    "e1c4": "ANGLE (Microsoft, Microsoft Basic Render Driver (0x0000008C) Direct3D11 vs_5_0 ps_5_0, D3D11)",
    "48b6": 1, "f92a": 8, "3c07": 320, "b51e": 2, "6d83": "visible", "0f24": "4g",
    "c967": 100, "4a1d": 160,
}

_CATALOG_TTL = 6 * 3600.0
_catalog_lock = threading.Lock()
_catalog_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


def _norm(text: str) -> str:
    raw = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in raw if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", " ", plain).strip()


_AUDIO_MARK = re.compile(r"\([^)]*(?:dublado|legendado|nacional)[^)]*\)", re.I)
_PAREN_YEAR = re.compile(r"\(((?:19|20)\d{2})\)")
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_QUALITY = re.compile(r"\b(?:\d{3,4}p|4k|f?hd|dvd\w*|sd|cam)\b", re.I)


def _split_title(title: str) -> Tuple[str, str]:
    """(nombre, resto): el año y la calidad van detrás de «(Dublado)», nunca en el nombre."""
    mark = _AUDIO_MARK.search(title or "")
    if not mark:
        return title or "", ""
    head, tail = title[:mark.start()], title[mark.end():]
    if re.search(r"[^\W\d_]{2,}", _QUALITY.sub(" ", _AUDIO_MARK.sub(" ", tail))):
        return f"{head} {tail}", tail  # «Bleach (Dublado) - Filme 01 - …»: es otra obra
    return head, tail


def _base_title(title: str) -> str:
    """Título sin la marca de audio ni el año/resolución del catálogo."""
    base = _PAREN_YEAR.sub(" ", _AUDIO_MARK.sub(" ", _split_title(title)[0]))
    return _norm(re.sub(r"\s+-\s+\d{4}\s+-\s+[^-]+$", "", base))


def _entry_year(title: str) -> Optional[int]:
    """Año declarado aparte del nombre: «1923 (Dublado)» se llama así, no es de 1923."""
    head, tail = _split_title(title)
    match = _YEAR.search(tail) or _PAREN_YEAR.search(head) or re.search(r"\s-\s((?:19|20)\d{2})(?:\s-\s|$)", head)
    return int(match.group(1)) if match else None


def _parse_catalog(text: str, *, is_tv: bool) -> List[Dict[str, Any]]:
    """Entradas del mapa del sitio: título, enlace, si es doblada y su año."""
    out: List[Dict[str, Any]] = []
    for line in (text or "").splitlines():
        match = re.match(r'^(.*?)<a\s+href="([^"]+)"', line, re.I)
        if not match:
            continue
        raw_title = re.sub(r"<[^>]*>", "", match.group(1))
        title = re.sub(r"-\s*$", "", raw_title).strip()
        url = match.group(2).strip()
        if not title or not url.startswith("/"):
            continue
        if url.startswith("/browse-") != is_tv:
            continue
        low = _norm(title)
        dubbed = bool(re.search(r"\b(dublado|nacional)\b", low))
        out.append(
            {
                "title": title,
                "url": url,
                "base": _base_title(title),
                "dubbed": dubbed,
                "year": _entry_year(title),
            }
        )
    return out


def _match_entry(
    entries: List[Dict[str, Any]],
    titles: List[str],
    *,
    year: Optional[int] = None,
    dubbed_only: bool = True,
) -> Optional[Dict[str, Any]]:
    wanted = {_norm(title) for title in titles or () if _norm(title)}
    if not wanted:
        return None
    hits = [
        entry for entry in entries
        if entry["base"] in wanted and (entry["dubbed"] or not dubbed_only)
    ]
    if not hits:
        return None
    # «One Piece: A Série» también se llama «One Piece»: manda el nombre más concreto.
    hits.sort(key=lambda entry: -len(entry["base"]))
    if year:
        exact = [e for e in hits if e["year"] == year]
        if exact:
            return exact[0]
        near = [e for e in hits if e["year"] and abs(e["year"] - year) <= 1]
        if near:
            return near[0]
        return next((e for e in hits if not e["year"]), None)
    return hits[0]


def _only_dubbed(title: str) -> bool:
    """La serie no tiene versión subtitulada: sus enlaces dicen «Assistir», sin más."""
    marks = " ".join(_AUDIO_MARK.findall(title or "")).lower()
    return bool(marks) and "legendado" not in marks


def _episode_href(html: str, season: int, episode: int, only_dubbed: bool = False) -> str:
    """Enlace «Dublado» del episodio pedido en una página `browse-…`."""
    label = "(?:Dublado|Nacional|Assistir)" if only_dubbed else "Dublado"
    for match in re.finditer(
        r'<a\s[^>]*href="(/[^"]+)"[^>]*>\s*(?:<strong>\s*)?' + label + r"\b", html or "", re.I
    ):
        href = match.group(1)
        if "legendado" in href.lower():
            continue
        found = re.search(r"-(\d+)a-temporada-episodio-(\d+)(?:-|_|\.)", href, re.I)
        if found and int(found.group(1)) == int(season) and int(found.group(2)) == int(episode):
            return href
    return ""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _token_payload(
    server: str,
    subfolder: str,
    vid: str,
    embed_vid: str,
    path: str,
    ts: str,
) -> str:
    obj = {
        "8f1c3a": 3,
        "2d7e9b": f"v1_{ts}_{secrets.token_hex(16)}",
        "c4a0f6": ts,
        "71b8d2": server,
        "e5c39f": subfolder,
        "0a6d84": vid,
        "b93f27": False,
        "4e1a75": path,
        "d8c602": f"{_BASE}/embed.php?vid={embed_vid}",
        "6f24b9": _UA,
        "a07e53": _FINGERPRINT,
    }
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _make_token(payload: str) -> str:
    """`[167] + clave(16 B) + XOR(UTF-8(P), tabla[j%256], clave[j%16])` en b64url."""
    raw = payload.encode("utf-8")
    key = secrets.token_bytes(16)
    out = bytearray([_TOKEN_VERSION]) + bytearray(key)
    for j, byte in enumerate(raw):
        out.append(byte ^ _TOKEN_TABLE[j % 256] ^ key[j % 16])
    return _b64url(bytes(out))


def _make_form(
    server: str,
    subfolder: str,
    vid: str,
    embed_vid: str,
    path: str,
    ts: Optional[str] = None,
) -> str:
    stamp = ts or str(int(time.time() * 1000))
    payload = _token_payload(server, subfolder, vid, embed_vid, path, stamp)
    return (
        "3c91e7a4=" + _make_token(payload)
        + "&7e3a91=" + _b64url(secrets.token_bytes(36))
        + "&rc_delivery=1&rc_release=1.6.1&cache=false"
    )


def _decode_envelope(body: Any) -> Optional[Dict[str, Any]]:
    """Sobre `{key, data}`: base64 → XOR key → invertir → JSON."""
    if not isinstance(body, dict):
        return None
    key = body.get("key")
    data = body.get("data")
    if not isinstance(key, int) or not isinstance(data, str) or not data:
        return None
    try:
        raw = base64.b64decode(data)
        plain = bytes(byte ^ (key & 0xFF) for byte in raw)[::-1]
        decoded = json.loads(plain.decode("utf-8"))
        return decoded if isinstance(decoded, dict) else None
    except Exception:  # noqa: BLE001 - sobre roto o cambiado
        return None


def _decode_decoder(text: str) -> List[Dict[str, Any]]:
    """JS en base64 → enteros → ``const VIDEO_URL_POST_BASE64_* = "{...}"``."""
    try:
        js = base64.b64decode((text or "").strip()).decode("utf-8", "replace")
        codes = re.search(r"\[([0-9,\s]+)\]", js)
        if not codes:
            return []
        left = "".join(chr(int(value)) for value in codes.group(1).split(",") if value.strip())
        consts = re.findall(
            r'const (VIDEO_URL_POST_BASE64_[A-Za-z0-9_]+) = "((?:[^"\\]|\\.)*)"', left
        )
    except Exception:  # noqa: BLE001 - respuesta no esperada
        return []
    out: List[Dict[str, Any]] = []
    for _name, literal in consts:
        try:
            inner = json.loads('"' + literal + '"')
            data = json.loads(inner)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, dict) and data.get("vod"):
            out.append(data)
    return out


def _direct_urls(payloads: List[Dict[str, Any]]) -> List[str]:
    urls: List[str] = []
    seen = set()
    for payload in payloads or []:
        candidates = [payload.get("vod")] + [
            variant.get("url") for variant in (payload.get("variants") or [])
            if isinstance(variant, dict)
        ]
        for value in candidates:
            url = str(value or "").strip()
            if url.startswith("//"):
                url = "https:" + url
            if not url.startswith("https://") or url in seen:
                continue
            seen.add(url)
            urls.append(url)
    return urls


def _browser_headers(referer: str = "") -> Dict[str, str]:
    headers = {
        "user-agent": _UA,
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "accept-language": "pt-BR,pt;q=0.9,en;q=0.8",
    }
    if referer:
        headers["referer"] = referer
    return headers


def _xhr_headers(referer: str, *, envelope: bool = False) -> Dict[str, str]:
    headers = {
        "pragma": "no-cache",
        "cache-control": "no-cache",
        "user-agent": _UA,
        "accept": "application/json, text/html;q=0.1" if envelope else "*/*",
        "accept-language": "pt-BR,pt;q=0.9;q=0.9,en;q=0.8;q=0.8",
        "origin": _BASE,
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
        "referer": referer,
        "priority": "u=1, i",
        **_SW_HEADERS,
    }
    if envelope:
        headers["x-rc-envelope"] = "1"
    return headers


def _catalog(session: Any, kind: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Mapa del sitio ya leído (son 3 MB: rehacerlo por búsqueda gastaba CPU). `kind`: ``movie`` o ``tv``."""
    now = time.time()
    with _catalog_lock:
        cached = _catalog_cache.get(kind)
        if cached and now - cached[0] < _CATALOG_TTL and cached[1]:
            return cached[1], None
    name = "final_mapafilmes.txt" if kind == "movie" else "final_mapa.txt"
    url = f"{_BASE}/{name}"
    try:
        response = session.get(url, headers=_browser_headers(_REF), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[REDECANAIS] catalogo fail: {type(exc).__name__}", flush=True)
        return [], "redecanais_request_failed"
    if getattr(response, "status_code", 0) != 200:
        return [], f"redecanais_http_{getattr(response, 'status_code', 0)}"
    entries = _parse_catalog(getattr(response, "text", "") or "", is_tv=kind == "tv")
    if entries:
        with _catalog_lock:
            _catalog_cache[kind] = (now, entries)
    return entries, None


def _get_html(session: Any, url: str, referer: str = "") -> Tuple[int, str]:
    try:
        response = session.get(url, headers=_browser_headers(referer), timeout=_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        print(f"[REDECANAIS] GET fail: {type(exc).__name__}", flush=True)
        return 0, ""
    return int(getattr(response, "status_code", 0) or 0), getattr(response, "text", "") or ""


def _embed_vid(page_html: str) -> str:
    match = re.search(r"embed\.php\?vid=([0-9a-fA-F]+)", page_html or "")
    return match.group(1) if match else ""


def _player_path(embed_html: str) -> str:
    match = re.search(r'src="(/player3/server\.php\?[^"]+)"', embed_html or "")
    return match.group(1).replace("&amp;", "&") if match else ""


def _episode_page(
    session: Any, browse_path: str, season: int, episode: int, only_dubbed: bool = False
) -> Tuple[str, Optional[str]]:
    """Página del episodio recorriendo las páginas del `browse-…`."""
    path = browse_path
    for page in range(1, 11):
        if page > 1:
            path = re.sub(r"-videos-\d+-date", f"-videos-{page}-date", browse_path)
        status, html = _get_html(session, _BASE + path, _REF)
        if status in (404, 410):
            break
        if status != 200:
            return "", f"redecanais_http_{status}"
        href = _episode_href(html, season, episode, only_dubbed)
        if href:
            return href, None
        if f"-videos-{page + 1}-date.html" not in html:
            break
    return "", None


def _resolve(
    content_id: str,
    *,
    is_tv: bool = False,
    season: int = 1,
    episode: int = 1,
) -> Dict[str, Any]:
    tmdb = str(content_id or "").strip()
    if not tmdb.isdigit():
        return empty_result("redecanais", error="redecanais_needs_tmdb", ref_url=_REF)
    titles = titles_for(tmdb, is_tv=is_tv)
    if not titles:
        return empty_result("redecanais", error="redecanais_needs_title", ref_url=_REF)
    year = getattr(titles, "year", None)
    session = http_client.session()
    try:
        entries, error = _catalog(session, "tv" if is_tv else "movie")
        if error:
            return empty_result("redecanais", error=error, ref_url=_REF)
        entry = _match_entry(entries, list(titles), year=year)
        if entry is None:
            if _match_entry(entries, list(titles), year=year, dubbed_only=False):
                return empty_result("redecanais", error="redecanais_no_dub", ref_url=_REF)
            return empty_result("redecanais", error="redecanais_not_found", ref_url=_REF)
        label = f"tmdb={tmdb}" + (f" S{season}E{episode}" if is_tv else "")
        if is_tv:
            page_path, error = _episode_page(
                session, entry["url"], int(season or 1), int(episode or 1), _only_dubbed(entry["title"])
            )
            if error:
                return empty_result("redecanais", error=error, ref_url=_REF)
            if not page_path:
                return empty_result("redecanais", error="redecanais_not_found", ref_url=_REF)
        else:
            page_path = entry["url"]
        page_url = _BASE + page_path
        status, page_html = _get_html(session, page_url, _REF)
        if status != 200:
            return empty_result("redecanais", error=f"redecanais_http_{status}", ref_url=_REF)
        embed_vid = _embed_vid(page_html)
        if not embed_vid:
            return empty_result("redecanais", error="redecanais_no_stream", ref_url=_REF)
        embed_url = f"{_BASE}/embed.php?vid={embed_vid}"
        status, embed_html = _get_html(session, embed_url, page_url)
        if status != 200:
            return empty_result("redecanais", error=f"redecanais_http_{status}", ref_url=_REF)
        path = _player_path(embed_html)
        if not path:
            return empty_result("redecanais", error="redecanais_no_stream", ref_url=_REF)
        query = {}
        for part in path.split("?", 1)[1].split("&") if "?" in path else []:
            key, _, value = part.partition("=")
            query[key] = value
        server = query.get("server", "")
        subfolder = query.get("subfolder", "")
        vid = query.get("vid", "")
        if not server or not vid:
            return empty_result("redecanais", error="redecanais_no_stream", ref_url=_REF)
        player_url = _BASE + path
        _get_html(session, player_url, embed_url)
        warm_headers = _browser_headers(player_url)
        warm_headers.update({"accept": "*/*", "sec-fetch-site": "same-origin",
                             "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"})
        for warm in (
            f"/player3/RedeCanaisVTTS/js/videojs.thumbnails.api?server={server}",
            "/player3/serverforms.api?css=1.6.1&modo=vod&cache=true",
            "/player3/serverforms.api?template=1.6.1&modo=vod&cache=true",
            "/player3/serverforms.api?p0=1.6.1&modo=vod&cache=true",
            "/player3/serverforms.api?core=1.6.1&modo=vod&cache=true",
        ):
            try:
                session.get(_BASE + warm, headers=warm_headers, timeout=_TIMEOUT)
            except Exception:  # noqa: BLE001 - calentar la sesión es opcional
                pass
        form = _make_form(server, subfolder, vid, embed_vid, path)
        headers = _xhr_headers(player_url, envelope=True)
        headers["content-type"] = "application/x-www-form-urlencoded;charset=UTF-8"
        response = session.post(_PLAYER_FORMS, data=form, headers=headers, timeout=_TIMEOUT)
        status = int(getattr(response, "status_code", 0) or 0)
        if status != 200:
            print(f"[REDECANAIS] forms {label} http={status}", flush=True)
            return empty_result("redecanais", error=f"redecanais_forms_http_{status}", ref_url=_REF)
        try:
            body = response.json()
        except Exception:  # noqa: BLE001
            body = None
        inner = _decode_envelope(body)
        rctoken = str((inner or {}).get("b83e14d9") or "")
        if not rctoken:
            return empty_result("redecanais", error="redecanais_bad_envelope", ref_url=_REF)
        decoder_headers = _xhr_headers(player_url)
        decoder_headers["content-type"] = "application/x-www-form-urlencoded;charset=UTF-8"
        decoder_body = "rctoken=" + rctoken + "&7e3a91=" + _b64url(secrets.token_bytes(36))
        response = session.post(
            _PLAYER_DECODER, data=decoder_body, headers=decoder_headers, timeout=_TIMEOUT
        )
        if int(getattr(response, "status_code", 0) or 0) != 200:
            status = int(getattr(response, "status_code", 0) or 0)
            return empty_result("redecanais", error=f"redecanais_decoder_http_{status}", ref_url=_REF)
        payloads = _decode_decoder(getattr(response, "text", "") or "")
        urls = _direct_urls(payloads)
        if not urls:
            return empty_result("redecanais", error="redecanais_no_stream", ref_url=_REF)
        print(
            f"[REDECANAIS] OK {label} server={server} n={len(urls)} url={urls[0][:85]}",
            flush=True,
        )
        return ok_result(
            "redecanais",
            urls[0],
            stream_type="mp4",
            candidates=urls,
            ref_url=_REF,
            audio="pt-BR",
            audio_label="Dublado",
            audio_by_url=dict.fromkeys(urls, "pt-BR"),
            stream_headers=dict(_SW_HEADERS),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[REDECANAIS] resolve fail: {type(exc).__name__}: {exc}", flush=True)
        return empty_result("redecanais", error="redecanais_request_failed", ref_url=_REF)
    finally:
        close = getattr(session, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                pass


class RedecanaisProvider(BaseProvider):
    name = "redecanais"
    langs = ("pt-BR",)
    lookup_timeout = 25.0

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        return _resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1) -> Dict[str, Any]:
        return _resolve(content_id, is_tv=True, season=int(season or 1), episode=int(episode or 1))
