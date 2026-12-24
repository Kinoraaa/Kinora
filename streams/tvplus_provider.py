"""Descubre la oferta pública de TV Plus y elige señales HLS aptas para Kinora."""
from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
from urllib.parse import urljoin, urlsplit

from streams import cancel, guarded_requests as requests, tv_health
from streams.concurrent_lookup import LookupPool
from streams.hls_local import _host_ok


ORIGIN = "https://www.tvplusgratis.org"
CATALOG = Path(__file__).resolve().parents[1] / "data" / "tvplus-channels.json"
_SITE_HOSTS = {"tvplusgratis.org", "www.tvplusgratis.org"}
_MEDIA_HOSTS = {"deportes.ksdjugfssddeports.com", "regionales.saohgdassregions.com"}
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CHANNEL = re.compile(r"/([a-z0-9]+(?:-[a-z0-9]+)*)-en-vivo\.php")
_CORE = re.compile(r"/live\d*/core\.php")
_HLS = re.compile(r"""https://[^\s"'<>\\]+?\.m3u8(?:\?[^\s"'<>\\]*)?""", re.I)
_CATEGORIES = {"deportes": "deportes", "regionales": "regionales"}
_RACE = LookupPool("tvplus-player", 8)
_RESOLVES = BoundedSemaphore(2)
_REFRESH_LOCK = Lock()
_REFRESH_SECONDS = 300
_RETRY_SECONDS = 60
_catalog_snapshot = None
_catalog_refreshing = False
_catalog_refresh_at = 0.0


def _url(base, value, hosts):
    if not value or any(char.isspace() or char == chr(92) for char in value):
        return ""
    try:
        url = urljoin(base, value)
        parts = urlsplit(url)
        if (
            parts.scheme == "https" and parts.hostname in hosts and parts.port in (None, 443)
            and parts.username is None and parts.password is None and not parts.fragment
        ):
            return url
    except ValueError:
        pass
    return ""


class _Page(HTMLParser):
    def __init__(self, markup, url):
        super().__init__()
        self.url = url
        self.channels = []
        self.pages = []
        self.players = []
        self.frames = []
        self._channel = None
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            href = _url(self.url, attrs.get("href") or "", _SITE_HOSTS)
            match = _CHANNEL.fullmatch(urlsplit(href).path)
            if href and "next" in (attrs.get("rel") or "").lower().split():
                self.pages.append(href)
            if match and "channel" in (attrs.get("class") or "").split():
                name = re.sub(r"\s+en vivo$", "", attrs.get("aria-label") or "", flags=re.I)
                self._channel = {
                    "slug": match[1], "name": name.strip(),
                    "category": (attrs.get("data-category") or "").strip(),
                }
        elif tag == "img" and self._channel is not None:
            self._channel["logo"] = _url(self.url, attrs.get("src") or "", _SITE_HOSTS)
            self._channel["name"] = (attrs.get("alt") or "").strip() or self._channel["name"]
        elif tag == "link" and "next" in (attrs.get("rel") or "").lower().split():
            href = _url(self.url, attrs.get("href") or "", _SITE_HOSTS)
            if href:
                self.pages.append(href)
        elif tag in {"iframe", "button"}:
            ref = attrs.get("data-src") or attrs.get("src") or ""
            option = _url(self.url, ref, _SITE_HOSTS)
            if option and _CORE.fullmatch(urlsplit(option).path):
                self.players.append(option)
            frame = _url(self.url, ref, _MEDIA_HOSTS)
            if tag == "iframe" and frame and urlsplit(frame).path == "/stream.php":
                self.frames.append(frame)

    def handle_endtag(self, tag):
        if tag == "a" and self._channel is not None:
            if self._channel["name"]:
                self.channels.append(self._channel)
            self._channel = None


def _impersonated(session):
    """Peticiones de media con huella TLS de navegador.

    El CDN de los canales (Flussonic) responde 403 «Streaming server» a
    `requests` aunque el token sea válido; con curl_cffi y el Referer de la
    página del player devuelve el manifiesto. Si curl_cffi no está, se usa la
    sesión normal (algunos hosts sí la aceptan).
    """
    try:
        from curl_cffi import requests as browser
    except Exception:  # noqa: BLE001
        return session.get
    return lambda url, **options: browser.get(url, impersonate="chrome131", **options)


def _read(session, url, *, headers=None, limit=1_500_000, get=None):
    cancel.check()
    if not _host_ok(url, catalog=True)[0]:
        return None
    # curl_cffi no implementa el protocolo de contexto en sus respuestas.
    response = (get or session.get)(url, headers=headers, timeout=3, stream=True, allow_redirects=False)
    try:
        if response.status_code not in (200, 206):
            return None
        binary = limit == 188
        body = bytearray()
        for chunk in response.iter_content(chunk_size=188 if binary else 16384):
            cancel.check()
            body.extend(chunk)
            if binary and len(body) >= limit:
                return bytes(body[:limit])
            if len(body) > limit:
                return None
        return bytes(body)
    finally:
        response.close()


def discover():
    """Sigue las páginas de catálogo anunciadas y devuelve sus fichas por categoría."""
    channels = {}
    pending = [ORIGIN + "/"]
    seen = set()
    with requests.Session() as session:
        for url in pending:
            if url in seen:
                continue
            if len(seen) >= 50:
                raise ValueError("demasiadas páginas en el catálogo de TV Plus")
            seen.add(url)
            markup = _read(session, url)
            if not markup:
                raise ValueError("TV Plus no devolvió una página de catálogo")
            page = _Page(markup.decode("utf-8", "replace"), url)
            for channel in page.channels:
                channels.setdefault(channel["slug"], channel)
            pending.extend(link for link in page.pages if link not in seen)
    if not channels:
        raise ValueError("el catálogo de TV Plus no contiene canales")
    groups = {}
    for slug, channel in channels.items():
        label = channel["category"] or "TV Plus"
        group_id = _CATEGORIES.get(label.casefold(), "tvplus")
        group = groups.setdefault(group_id, {"id": group_id, "label": label, "channels": []})
        group["channels"].append({
            "id": f"tvplus-{slug}", "slug": f"tvplus-{slug}", "name": channel["name"],
            "logo": channel.get("logo", ""), "language": "es",
        })
    return {"categories": list(groups.values())}


def watch_page(slug):
    return f"{ORIGIN}/{slug}-en-vivo.php" if _SLUG.fullmatch(slug) else ""


def catalog_snapshot():
    with _REFRESH_LOCK:
        return _catalog_snapshot


def _refresh_catalog():
    global _catalog_snapshot, _catalog_refresh_at, _catalog_refreshing
    fresh = None
    try:
        deadline = cancel.Token(time.monotonic() + 12)
        fresh = cancel.carry(discover, token=deadline)()
    except (OSError, ValueError, requests.RequestException, cancel.ChainCancelled):
        pass
    finally:
        with _REFRESH_LOCK:
            now = time.monotonic()
            if fresh:
                _catalog_snapshot = (now, fresh)
            _catalog_refresh_at = now + (_REFRESH_SECONDS if fresh else _RETRY_SECONDS)
            _catalog_refreshing = False


def refresh_catalog():
    """Las visitas solicitan actualizar, sin esperar a la red ni duplicar el trabajo."""
    global _catalog_refreshing
    with _REFRESH_LOCK:
        if _catalog_refreshing or time.monotonic() < _catalog_refresh_at:
            return
        _catalog_refreshing = True
        try:
            Thread(target=_refresh_catalog, name="tvplus-catalog", daemon=True).start()
        except RuntimeError:
            _catalog_refreshing = False


def _manifest(session, url, referer="", *, get=None):
    headers = {"Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    blob = _read(session, url, headers=headers, limit=512_000, get=get or _impersonated(session))
    if not blob or not blob.startswith(b"#EXTM3U"):
        return "", []
    content = blob.decode("utf-8", "replace")
    return content, [line.strip() for line in content.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _playable(session, url, referer=""):
    """Comprueba manifiesto + primer segmento con el Referer del player.

    El CDN valida ese Referer (sin él devuelve 403), así que la fuente solo es
    entregable a través de nuestro proxy: el navegador nunca lo enviaría.
    """
    get = _impersonated(session)
    content, paths = _manifest(session, url, referer, get=get)
    media_url = url
    master = "#EXT-X-STREAM-INF:" in content
    if master and paths:
        media_url = _url(url, paths[0], _MEDIA_HOSTS)
        if not media_url:
            return ""
        media, paths = _manifest(session, media_url, referer, get=get)
    else:
        media = content
    if not paths or "#EXTINF:" not in media or "#EXT-X-KEY:" in media:
        return ""
    segment = _url(media_url, paths[-1], _MEDIA_HOSTS)
    if not segment:
        return ""
    headers = {"Accept": "*/*", "Range": "bytes=0-187"}
    if referer:
        headers["Referer"] = referer
    chunk = _read(session, segment, headers=headers, limit=188, get=get)
    if not chunk:
        return ""
    if chunk.startswith((b"\x47", b"ID3")) or chunk[4:8] in (b"styp", b"moof", b"ftyp", b"mdat", b"sidx"):
        return url if master and "#EXT-X-MEDIA:" in content else media_url
    return ""


def _player(page, option):
    """Devuelve (url, referer) del primer player reproducible de una opción."""
    try:
        with requests.Session() as session:
            body = _read(session, option, headers={"Referer": page})
            if not body:
                return None
            markup = body.decode("utf-8", "replace")
            frames = _Page(markup, option).frames
            players = [(option, markup)]
            for frame in dict.fromkeys(frames):
                body = _read(session, frame, headers={"Referer": option})
                if body:
                    players.append((frame, body.decode("utf-8", "replace")))
            with requests.Session() as media:
                for player, markup in players:
                    for candidate in dict.fromkeys(_HLS.findall(markup)):
                        url = _url(player, candidate, _MEDIA_HOSTS)
                        if url and (winner := _playable(media, url, player)):
                            return winner, player
    except (OSError, requests.RequestException):
        return None


def _resolve(slug, deadline):
    page = watch_page(slug)
    try:
        with requests.Session() as session:
            markup = _read(session, page)
    except (OSError, requests.RequestException):
        return None
    if not markup:
        return None
    players = _Page(markup.decode("utf-8", "replace"), page).players
    return _RACE.first(lambda option: _player(page, option), dict.fromkeys(players),
                       limit=4, deadline=deadline)


def resolve(slug):
    """Devuelve {url, ref} de la primera señal válida y cancela sus competidoras.

    `ref` es la página del player del sitio: el CDN exige ese Referer, así que
    el stream solo se puede servir por nuestro proxy (que lo reenvía).
    """
    if not _SLUG.fullmatch(slug) or not tv_health.acquire(_RESOLVES):
        return None
    try:
        deadline = time.monotonic() + 10
        run = cancel.carry(_resolve, token=cancel.Token(deadline, parent=cancel.current()))
        found = run(slug, deadline)
        if not found:
            return None
        url, referer = found
        return {"url": url, "ref": referer}
    except cancel.ChainCancelled:
        return None
    finally:
        _RESOLVES.release()


def main():
    parser = argparse.ArgumentParser(description="Actualiza las fichas públicas de TV Plus.")
    parser.add_argument("--output", type=Path, default=CATALOG)
    args = parser.parse_args()
    try:
        catalog = discover()
    except (OSError, ValueError, requests.RequestException) as exc:
        parser.exit(1, f"No se pudo actualizar TV Plus ({type(exc).__name__}).\n")
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent,
                                         delete=False) as output:
            temp_path = Path(output.name)
            json.dump(catalog, output, ensure_ascii=False, indent=2)
            output.write("\n")
        os.replace(temp_path, args.output)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    print(f"TV Plus: {sum(len(group['channels']) for group in catalog['categories'])} canales.")


if __name__ == "__main__":
    main()
