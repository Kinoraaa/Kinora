#!/usr/bin/env python3
"""Servidor Kinora: sirve ./dist, proxy TMDB y resolución de streams.

Endpoints TMDB: /api/search, /api/detail, /api/season, /api/home, ...
Streams:        /api/stream, /api/providers

Variables de entorno:
  TMDB_API_KEY, STREAM_SIGN_KEY, STREAM_WORKER_BASE, ENABLE_UNLIMPLAY
"""

import gzip
import hmac
import html as html_lib
import io
import json
import os
import re
import sqlite3
import sys
import threading
import time
import zlib
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from itertools import zip_longest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web.shared_json import SharedJson  # noqa: E402

DIST = ROOT / "dist"
_PUBLIC_FILES = frozenset({
    "/index.html", "/privacy.html", "/terms.html", "/auth/desktop.html", "/auth/discord-callback.html",
    "/ads.txt", "/ba2d90b99a29b308083e.txt", "/flag.txt", "/humans.txt",
    "/llms.txt", "/robots.txt", "/security.txt", "/.well-known/security.txt", "/sitemap.xml",
})
_PUBLIC_ASSET_TYPES = frozenset({".js", ".css", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".gif", ".woff", ".woff2", ".mp3"})
_STATIC_PREFIXES = frozenset({"api", "assets", "achievements", "auth", "ws", "og", "motor"})
# Proveedores firmados para las apps de PC y TV (python desktop/publicar.py --proveedores).
_APP_ENGINE_FILE = re.compile(r"/motor/proveedores(?:-tv)?(?:\.json|-\d{14}\.zip)")
# Algunos entornos exportan PORT=0 (puerto aleatorio) y el servidor quedaria
# inalcanzable: solo se respeta un puerto explicito y valido.
_port = os.environ.get("PORT", "")
PORT = int(_port) if _port.isdigit() and int(_port) > 0 else 8000
# ── Anti-scraping ────────────────────────────────────────────────
# Nada de esto impide que un usuario con DevTools vea SU propia sesión;
# sirve para que la API no entregue el catálogo de proveedores ni URLs de CDN
# en claro, y para encarecer el scraping masivo.
_RATE_LIMITS = {
    "/api/admin/provider-metrics": 12,
    "/api/admin/play-stats": 12,
    "/api/users/search": 90,
    "/api/events": 60,
    "/api/events/view": 120,
    "/api/stream": 40,
    "/api/tv/catalog": 60,
    # Zapping: pasar canales rápido llegaba a 24/min y bloqueaba a gente real.
    "/api/tv/play": 90,
    "/api/prefetch": 40,
    "/api/subs": 20,
    "/api/subs/download": 10,
    "/api/download": 12,
    "/api/app-downloads": 120,
    "/api/tv/guide": 120,
    "/api/tv/favorites": 60,
    "/api/progress": 60,
    "/api/saved": 60,
    "/api/search": 60,
    # Cada una puede gastar cupo de la IA.
    "/api/smart-search": 12,
    "/api/browse": 60,
    "/api/genres": 60,
    "/api/detail": 120,
    "/api/where": 60,
    "/api/engine/title": 60,
    "/api/season": 120,
    "/api/home": 60,
    "/api/home/recommendations": 30,
    "/api/episode_video": 60,
    # Chat: el WebSocket no pasa por aquí (tiene su propio límite de conexiones).
    "/api/chat/info": 240,
    "/api/chat/share": 30,
    # Long-polling: una petición larga cada ~20 s por pestaña.
    "/api/chat/poll": 300,
}
_RATE_WINDOW = 60.0
_MEDIA_START_PATHS = frozenset({"/api/stream", "/api/prefetch", "/api/tv/play"})
_MEDIA_BOOTSTRAP = "/api/session/bootstrap"
_MEDIA_VERIFY = "/api/session/verify"
_MEDIA_FEEDBACK = "/api/stream/feedback"
_MEDIA_STARTED = "/api/stream/started"
_MEDIA_RENEW = "/api/stream/backup"
_TV_REPORT = "/api/tv/report"
_MEDIA_PROXY_PATHS = frozenset({"/api/hls", "/api/download"})
_CAST_MEDIA = "/api/cast"
_CAST_START = "/api/cast/start"
_WORKER_RESTRICTED_PATHS = _MEDIA_START_PATHS | _MEDIA_PROXY_PATHS | {
    _MEDIA_BOOTSTRAP, _MEDIA_VERIFY, _MEDIA_FEEDBACK, _MEDIA_STARTED, _MEDIA_RENEW, _TV_REPORT, "/api/home", "/api/browse", "/api/search", "/api/smart-search", "/api/detail", "/api/season",
    "/api/tv/catalog", "/api/subs", "/api/subs/download",
}
_DESKTOP_AUTH_LIMITS = {
    "/api/auth/desktop/start": 10,
    "/api/auth/desktop/approve": 20,
    "/api/auth/desktop/redeem": 45,
}
# El celular como control del televisor (streams/tv_remote.py): una petición por toque.
_REMOTE_LIMITS = {"/api/remote/tv": 400, "/api/remote/send": 400}


def _request_url(raw_path):
    url = urlparse(raw_path)
    rooms_api = "/api/live-rooms"
    if url.path == rooms_api or url.path.startswith(rooms_api + "/"):
        # Las dos rutas comparten permisos, límites y política de caché.
        return url._replace(path="/api/events" + url.path[len(rooms_api):])
    return url


# Vite pone la huella del contenido en el nombre: ese archivo no cambia nunca.
_HASHED_ASSET = re.compile(r"/assets/[\w.-]+-[\w-]{8}\.(?:js|css|woff2?)")
# El navegador (o Cloudflare) acepta Brotli; «br;q=0» significa que no.
_TAKES_BROTLI = re.compile(r"(?:^|,)\s*br\s*(?:;\s*q=(?!0(?:\.0*)?\s*(?:,|$))[\d.]+\s*)?(?:,|$)", re.I)


def _is_public_asset(path):
    return path in _PUBLIC_FILES or bool(_APP_ENGINE_FILE.fullmatch(path)) or (
        path.startswith(("/assets/", "/achievements/"))
        and Path(path).suffix.lower() in _PUBLIC_ASSET_TYPES
        and all(part and not part.startswith(".") for part in path.split("/")[1:])
    )

# UAs de librerías/scrapers. Los buscadores quedan exentos (SEO).
_BOT_UA = (
    "python-requests", "python-urllib", "aiohttp", "httpx", "curl/", "wget/",
    "scrapy", "go-http-client", "okhttp", "java/", "libwww-perl",
    "node-fetch", "axios/", "undici", "headlesschrome", "phantomjs",
    "selenium", "puppeteer", "playwright", "httpclient", "postmanruntime",
)
_BOT_ALLOW = (
    "googlebot", "bingbot", "duckduckbot", "yandex", "applebot",
    "baiduspider", "facebookexternalhit", "twitterbot", "whatsapp",
    "telegrambot", "slackbot", "discordbot",
)


# Catálogo y subtítulos solo para la web (o con sesión). Un cliente que copia
# las cabeceras del navegador sin cargar la página no tiene la cookie de visita.
_WEB_ONLY_API = frozenset({
    "/api/home", "/api/browse", "/api/search", "/api/smart-search", "/api/detail", "/api/season",
    "/api/tv/catalog", "/api/subs", "/api/subs/download",
})
# Chromium que no manda Client Hints: WebView, navegadores de TV, Electron.
_NO_CLIENT_HINTS = (
    "; wv)", "version/4.0", "duckduckgo/", "samsungbrowser", "silk/", "web0s", "webos",
    "tizen", "smart-tv", "smarttv", "crkey", "electron/",
)
_CHROME_MAJOR = re.compile(r"(?:chrome|chromium)/(\d+)")
_HINTS_LOGGED_AT = 0.0

# Al plugin que imita al navegador se le responde con un aviso en vez de un 403
# (con 403 solo muestra «Kinora rechazó la sesión»). El plugin oculta las
# fichas cuyo id TMDB no está en su catálogo, así que van ids de clásicos.
PLUGIN_NOTICE = "kinora.com.co"
_PLUGIN_NOTICE_IDS = (550, 27205, 157336, 155, 299534, 603, 238, 680, 13, 122, 120, 24428)


def _plugin_notice_items() -> list:
    return [
        {
            "id": tmdb_id, "media": "movie", "kind": "movie",
            "title": PLUGIN_NOTICE,
            "overview": PLUGIN_NOTICE,
            "poster": f"{SITE_URL}/assets/kinora-logo.png",
            "backdrop": f"{SITE_URL}/assets/og-kinora.jpg",
        }
        for tmdb_id in _PLUGIN_NOTICE_IDS
    ]


def _plugin_notice_payload(path: str):
    """Respuesta con el aviso para el plugin, o None si la ruta no lo muestra."""
    items = _plugin_notice_items()
    if path == "/api/home":
        return {"notice": True, "hero": items[:6], "rows": [{"key": "kinora", "title": PLUGIN_NOTICE, "items": items}]}
    if path in ("/api/search", "/api/smart-search"):
        return {"results": items, "next_cursor": None}
    if path == "/api/browse":
        return {"notice": True, "items": items, "next_cursor": None}
    return None


def _missing_client_hints(headers) -> bool:
    """Chrome 100+ manda siempre Sec-CH-UA con su versión; un imitador solo el User-Agent."""
    ua = (headers.get("User-Agent") or "").lower()
    match = _CHROME_MAJOR.search(ua)
    if not match or int(match.group(1)) < 100 or any(marker in ua for marker in _NO_CLIENT_HINTS):
        return False
    return f'v="{match.group(1)}"' not in (headers.get("Sec-CH-UA") or "")


def _env_flag(name: str, default: str = "1") -> bool:
    return (os.environ.get(name) or default).strip().lower() not in (
        "0", "false", "no", "off",
    )


class _RateLimiter:
    """Ventana deslizante por IP+ruta (en memoria, suficiente para un VPS)."""

    def __init__(self) -> None:
        self._hits: dict = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window: float = _RATE_WINDOW) -> bool:
        now = time.time()
        with self._lock:
            dq = self._hits.get(key)
            if dq is None:
                if len(self._hits) >= 50000:
                    stale = now - max(window, _RATE_WINDOW)
                    for k in [k for k, values in self._hits.items() if not values or values[-1] < stale]:
                        self._hits.pop(k, None)
                    if len(self._hits) >= 50000:
                        return False
                dq = deque()
                self._hits[key] = dq
            cutoff = now - window
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            return True


_RL = _RateLimiter()
_MEDIA_HOURLY = _RateLimiter()


class _BytesLRU:
    """Caché en memoria con tope de bytes (GIFs del chat; nada va al disco)."""

    def __init__(self, budget: int):
        self.budget = budget
        self.size = 0
        self.items: "OrderedDict[str, bytes]" = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            data = self.items.get(key)
            if data is not None:
                self.items.move_to_end(key)
            return data

    def put(self, key, data):
        with self.lock:
            old = self.items.pop(key, None)
            if old is not None:
                self.size -= len(old)
            self.items[key] = data
            self.size += len(data)
            while self.size > self.budget and self.items:
                _, dropped = self.items.popitem(last=False)
                self.size -= len(dropped)


_GIF_MAX_BYTES = 4 * 1024 * 1024
_GIF_CACHE = _BytesLRU(48 * 1024 * 1024)

# Campos que el navegador necesita; fuera provider, tried, ref_url y worker_base.
_STREAM_PUBLIC_KEYS = {
    "ok", "lang", "requested_lang", "available_langs", "stream_type",
    "streams", "expires_in", "error", "error_class", "error_lang",
    "message", "lang_fallback", "sibling_es", "subs_lang", "external_subs", "lang_mismatch", "volatile",
    "cached", "alt_token", "playback_ttl", "embeds",
}


def _provider_choice_token(used, result, content, binding):
    from streams.playback_access import MAX_AGE_SECONDS
    from streams.signing import sign_blob

    payload = {"x": used[-12:]}
    if result.get("ok") and result.get("provider") and result.get("lang"):
        payload["selected"] = {
            "provider": result["provider"], "lang": result["lang"],
            "content": content, "binding": binding, "expires": int(time.time()) + MAX_AGE_SECONDS,
        }
    return sign_blob(payload)


def _grant_sources(items):
    """Lo que autoriza el permiso: cada fuente y sus otras calidades, en ese orden."""
    from streams.playback_access import MAX_SOURCES
    from streams.quality import with_options

    return [
        (item["url"], item.get("ref") or "", item["headers"]) if item.get("headers")
        else (item["url"], item.get("ref") or "")
        for item in with_options(items, MAX_SOURCES)
    ]


def _playable_streams(result):
    from streams.playback_access import MAX_SOURCES

    return [
        item for item in (result.get("streams") or [])
        if isinstance(item, dict) and (
            str(item.get("url") or "").startswith("https://")
            # TeleLatino solo tiene http; el navegador lo recibe por el proxy.
            or item.get("type") == "ts" and str(item.get("url") or "").startswith("http://")
        )
    ][:MAX_SOURCES]


def _direct_source_url(url):
    """Allow browser delivery of HTTPS media on a named host."""
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").rstrip(".")
        return (
            parsed.scheme == "https" and parsed.username is None and parsed.port in (None, 443)
            and not any(character.isspace() or character == chr(92) for character in url)
            and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z][a-z0-9-]*", host) is not None
            and not re.search(r"\.(?:localhost|local|internal|0x[0-9a-f]+)$", host)
        )
    except ValueError:
        return False


def _public_stream_payload(result, grant, *, allow_direct=True, direct_only=False, ip=None):
    """Entrega las fuentes autorizadas sin exponer datos internos del proveedor.

    Cada fuente decide su propio camino: si el navegador puede alcanzar el CDN
    se marca `direct` y viaja junto a su `proxy_url` como respaldo inmediato
    (el player prefiere directo y cae al proxy de esa misma fuente). Los hosters
    que exigen Referer propio, o que ya fallaron en directo en esta red, salen
    solo por el proxy. No hay un "todo directo" global que rompa títulos.
    """
    from streams.direct_routes import direct_usable
    from streams.playback_access import MAX_SOURCES, START_SECONDS, root_url
    from streams.quality import max_height, with_options
    from streams.service import direct_delivery_allowed

    if not isinstance(result, dict):
        return {"ok": False, "error": "unavailable", "streams": []}
    out = {k: v for k, v in result.items() if k in _STREAM_PUBLIC_KEYS}
    if "embeds" in out:
        from streams.iframes import embed_url

        # Solo reproductores de hosters revisados, nunca una URL arbitraria.
        embeds = [embed_url(url) for url in out["embeds"] or () if isinstance(url, str)]
        # Junto a un vídeo que suena, solo si ese vídeo no trae el audio pedido.
        wanted = not result.get("ok") or result.get("lang_fallback")
        out["embeds"] = [url for url in embeds if url][:3] if wanted else []
    for key in ("error", "error_class"):
        value = out.get(key)
        if value and not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(value)):
            out[key] = "unavailable"
    playable = _playable_streams(result) if grant or direct_only else []
    position = {id(s): index for index, s in enumerate(with_options(playable, MAX_SOURCES))}

    def public(s):
        if direct_only and not _direct_source_url(s["url"]) or id(s) not in position:
            return None
        direct = direct_only or (
            allow_direct
            and _direct_source_url(s["url"])
            and direct_delivery_allowed(s["url"])
            and (ip is None or direct_usable(s["url"], ip))
        )
        item = {"type": s.get("type"), "direct": bool(direct)}
        if grant:
            item["proxy_url"] = root_url(grant, position[id(s)])
        if direct:
            item["url"] = s["url"]
            # En directo el navegador ve todas las calidades del CDN: el tope lo pone él.
            item["max_height"] = max_height()
        if s.get("height"):
            item["height"] = s["height"]
        if s.get("codec"):
            item["codec"] = s["codec"]
        # FR: "vf" (doblado) vs "vostfr" (VO subtitulada). Sin esto el usuario
        # pone la peli, oye inglés y cree que el proveedor está roto.
        if s.get("audio"):
            item["audio"] = s.get("audio")
        options = [option for option in map(public, s.get("qualities") or ()) if option]
        if options:
            item["qualities"] = options
        return item

    streams = [item for item in map(public, playable) if item]
    out["streams"] = streams
    if grant and streams:
        out["playback_ttl"] = START_SECONDS
    if direct_only:
        out["direct_only"] = True
    if not streams and out.get("ok"):
        out.update(ok=False, error="no_direct_source" if direct_only else "media_delivery_failed")
    return out


POSTER = "https://image.tmdb.org/t/p/w500"
BACKDROP = "https://image.tmdb.org/t/p/w1280"
STILL = "https://image.tmdb.org/t/p/w300"

# TMDB no traduce todos los generos de TV en es-MX; se normalizan aqui.
GENRES_ES = {
    28: "Acción", 12: "Aventura", 16: "Animación", 35: "Comedia", 80: "Crimen",
    99: "Documental", 18: "Drama", 10751: "Familia", 14: "Fantasía", 36: "Historia",
    27: "Terror", 10402: "Música", 9648: "Misterio", 10749: "Romance",
    878: "Ciencia ficción", 10770: "Película de TV", 53: "Suspense", 10752: "Guerra",
    37: "Western", 10759: "Acción y aventura", 10762: "Infantil", 10763: "Noticias",
    10764: "Reality", 10765: "Ciencia ficción y fantasía", 10766: "Telenovela",
    10767: "Programa de entrevistas", 10768: "Guerra y política",
}


def load_env():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


# Caché en memoria de respuestas TMDB (JSON comprimido, LRU). Cada consulta dura según
# lo que cambia: una ficha, horas; una búsqueda, `TMDB_CACHE_TTL`. Lo vencido se queda
# hasta que falte sitio, por si TMDB no responde cuando toca renovarlo.
_TMDB_CACHE = OrderedDict()
_TMDB_CACHE_LOCK = threading.Lock()
_TMDB_CACHE_MAX = 2000


def _tmdb_cache_ttl() -> float:
    try:
        return max(0.0, float(os.environ.get("TMDB_CACHE_TTL", "600")))
    except ValueError:
        return 600.0


def _tmdb_ttl_for(path, base):
    """Segundos que vale una respuesta de TMDB; con `TMDB_CACHE_TTL=0` no se guarda nada."""
    if not base or path.startswith("search/"):
        return base
    if path.startswith("genre/"):
        return max(base, 86400)
    if re.match(r"tv/\d+/season/", path):  # episodios recién anunciados
        return max(base, 3600)
    if re.match(r"(?:movie|tv)/\d+", path):
        return max(base, 6 * 3600)
    return max(base, 3600)  # tendencias, populares y listados con filtros


def tmdb(path, **params):
    key = os.environ.get("TMDB_API_KEY", "")
    if not key:
        raise RuntimeError("Falta TMDB_API_KEY en el archivo .env")
    ttl = _tmdb_ttl_for(path, _tmdb_cache_ttl())
    raw = old = None
    cache_key = f"{path}?{urlencode(sorted(params.items()))}"
    if ttl:
        now = time.monotonic()
        with _TMDB_CACHE_LOCK:
            hit = _TMDB_CACHE.get(cache_key)
            if hit:
                old = hit[1]
                if hit[0] > now:
                    _TMDB_CACHE.move_to_end(cache_key)
                    raw = old
        if raw is not None:
            return json.loads(zlib.decompress(raw))
    try:
        data = _tmdb_fetch(path, key, params)
    except Exception as exc:
        if old is None or (isinstance(exc, HTTPError) and exc.code == 404):
            raise
        print(f"[tmdb] {type(exc).__name__}: se usa la copia anterior", flush=True)
        return json.loads(zlib.decompress(old))
    if ttl:
        raw = zlib.compress(json.dumps(data, separators=(",", ":")).encode(), 1)
        with _TMDB_CACHE_LOCK:
            _TMDB_CACHE[cache_key] = (time.monotonic() + ttl, raw)
            _TMDB_CACHE.move_to_end(cache_key)
            while len(_TMDB_CACHE) > _TMDB_CACHE_MAX:
                _TMDB_CACHE.popitem(last=False)
    return data


def _tmdb_fetch(path, key, params):
    params = dict(params)
    headers = {"Accept": "application/json"}
    if key.startswith("eyJ"):  # token de acceso v4
        headers["Authorization"] = f"Bearer {key}"
    else:  # API key v3
        params["api_key"] = key
    url = f"https://api.themoviedb.org/3/{path}?{urlencode(params)}"
    # Un 429 o un corte de TMDB no debe llegar al usuario como 502 sin más:
    # se reintenta una vez antes de rendirse.
    for attempt in range(2):
        try:
            with urlopen(Request(url, headers=headers), timeout=10) as r:
                return json.load(r)
        except HTTPError as exc:
            if attempt or exc.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(0.6)
        except URLError:
            if attempt:
                raise
            time.sleep(0.4)
    raise RuntimeError("TMDB no respondio")


def _record_playback_miss(media, mid, lang, result, season=None, episode=None, *, user=None, browser=""):
    from streams import play_stats
    from streams.catalog_misses import record_playback
    from streams.registry import NO_SOURCE, normalize_audio_lang

    if media not in ("movie", "tv") or not re.fullmatch(r"[1-9][0-9]{0,9}", mid):
        return
    if result.get("ok") or result.get("error") != "no_stream":
        return
    if not any(
        row.get("error_class") == NO_SOURCE and row.get("error") not in ("needs_id", "needs_tmdb", "needs_imdb")
        for row in result.get("tried") or ()
    ):
        return
    try:
        def number(value):
            text = str(value or "")
            return int(text) if text.isdecimal() and 0 < len(text) <= 4 else 0

        record_playback(
            media, mid, normalize_audio_lang(lang), lambda: tmdb(f"{media}/{mid}", language="es-MX"),
            season=number(season), episode=number(episode),
            who=play_stats.person((user or {}).get("id", ""), browser, "sin-fuente"),
        )
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        print(f"[playback-misses] Error al guardar: {type(exc).__name__}", flush=True)


def wanted_audio(raw):
    """Normaliza el filtro de audio: 'all', 'sub' o 'dub'."""
    parts = {p.strip().lower() for p in (raw or "").split(",") if p.strip()}
    if "dub" in parts and "sub" not in parts:
        return "dub"
    if "sub" in parts and "dub" not in parts:
        return "sub"
    return "all"


# --- Idioma de los metadatos: lo decide la UI, no el filtro de audio ---
UI_TMDB_LANG = {
    'en': 'en-US', 'es': 'es-MX', 'pt': 'pt-BR', 'fr': 'fr-FR',
    'de': 'de-DE', 'it': 'it-IT', 'ru': 'ru-RU', 'ja': 'ja-JP',
    'ko': 'ko-KR', 'zh': 'zh-CN', 'ar': 'ar-SA', 'hi': 'hi-IN',
    'tr': 'tr-TR', 'id': 'id-ID', 'vi': 'vi-VN',
}


def ui_tmdb_lang(ui_lang=None, audio='all'):
    # Idioma de las fichas = idioma de la interfaz. No depende del audio:
    # sub/dub elige cadena de reproduccion, no el idioma de los metadatos.
    raw = str(ui_lang or '').strip().lower().replace('_', '-')
    base = raw.split('-')[0]
    if base == 'es':
        return 'es-ES' if raw in ('es-es', 'castellano') else 'es-MX'
    if base in UI_TMDB_LANG:
        return UI_TMDB_LANG[base]
    # Cliente antiguo sin ui_lang: comportamiento anterior.
    return 'en-US' if audio == 'sub' else 'es-MX'


def audio_tags(row, wanted):
    """TMDB no dice si un titulo trae doblaje o subtitulos, asi que lo aproximamos.

    Con un filtro explicito mostramos ese audio; con "Todos" marcamos ambos en
    los titulos populares (los que suelen llegar doblados) y solo subtitulos en
    el resto.
    """
    if wanted == "dub":
        return ["dub"]
    if wanted == "sub":
        return ["sub"]
    return ["sub", "dub"] if row.get("vote_count", 0) >= 500 else ["sub"]


def poster_url(path):
    return POSTER + path if path else None


def backdrop_url(path):
    return BACKDROP + path if path else None


def media_item(r, media, audio):
    """Normaliza un resultado de TMDB para que el frontend pinte tarjetas."""
    if media not in ("movie", "tv") or not r.get("poster_path"):
        return None
    # TMDB no tiene categoria "anime": animacion (16) + idioma original japones
    is_anime = 16 in r.get("genre_ids", []) and r.get("original_language") == "ja"
    date = r.get("release_date") or r.get("first_air_date") or ""
    return {
        "id": r["id"],
        "title": r.get("title") or r.get("name") or "",
        "kind": "anime" if is_anime else media,
        "media": media,
        "year": date[:4],
        "date": date,
        "original_language": r.get("original_language") or "",
        "rating": round(r.get("vote_average") or 0, 1),
        "votes": r.get("vote_count") or 0,
        "poster": poster_url(r["poster_path"]),
        "backdrop": backdrop_url(r.get("backdrop_path")),
        "overview": r.get("overview") or "",
        "audio": audio_tags(r, audio),
        # Filtro original: define el idioma de la ficha, no solo las etiquetas.
        "audio_filter": audio,
        # Señales para el control parental (se filtran en el servidor).
        "adult": bool(r.get("adult")),
        "genre_ids": [g for g in (r.get("genre_ids") or []) if isinstance(g, int)],
        "url": f"https://www.themoviedb.org/{media}/{r['id']}",
    }


# Control parental: lo violento/sexual se aproxima con la marca adult de TMDB,
# el género terror y la certificación de la ficha (R, NC-17, TV-MA, +18…).
PARENTAL_GENRES = {27}
MATURE_CERTIFICATIONS = {
    "R", "NC-17", "TV-MA", "X", "18", "18+", "A18", "B18", "C18", "D18", "E18", "VM18",
    # México: C y D son solo para adultos; B-15 (15+) se permite.
    "C", "D",
}
# Techo de clasificación que se pide ya en la consulta (TMDB ordena
# G < PG < PG-13 < R < NC-17 y, en TV, … < TV-14 < TV-MA).
SAFE_CERT_CEILING = {"movie": "R", "tv": "TV-14"}
SAFE_CERT_COUNTRY = "US"

# Géneros que el modo seguro excluye ya en la propia consulta a TMDB. Filtrar
# después de recibir la página deja huecos en la rejilla; así llegan 20 fichas
# y todas aptas.
PARENTAL_WITHOUT_GENRES = ",".join(str(g) for g in sorted(PARENTAL_GENRES))


def _safe_discover(params, media="movie"):
    """Filtro del modo seguro en la propia consulta: género y clasificación.

    Filtrar después de recibir la página deja huecos y, sobre todo, deja pasar
    títulos para adultos que no llevan el género terror. TMDB acepta el techo
    de clasificación en `discover`, así que se pide ya filtrado.
    """
    params["without_genres"] = PARENTAL_WITHOUT_GENRES
    params["include_adult"] = "false"
    params.setdefault("certification_country", SAFE_CERT_COUNTRY)
    params.setdefault("certification.lte", SAFE_CERT_CEILING.get(media, "R"))
    return params


_CERT_CACHE: dict = {}
_CERT_LOCK = threading.Lock()


def _title_certification(mid, media) -> dict:
    """Clasificaciones {país: cert} de un título suelto, con caché (las listas no la traen)."""
    base = "tv" if media == "tv" else "movie"
    key = (base, str(mid))
    with _CERT_LOCK:
        if key in _CERT_CACHE:
            return _CERT_CACHE[key]
    extra = "content_ratings" if base == "tv" else "release_dates"
    cert: dict = {}
    try:
        cert = _certifications(tmdb(f"{base}/{mid}", append_to_response=extra), base)
    except Exception as exc:  # noqa: BLE001
        # Sin clasificación no se bloquea nada: mejor mostrar de más que
        # esconder medio catálogo si TMDB falla.
        print(f"[parental] sin clasificación para {base}/{mid}: {type(exc).__name__}", flush=True)
        # Un fallo puntual no se recuerda: así se reintenta en la próxima carga.
        return {}
    with _CERT_LOCK:
        if len(_CERT_CACHE) > 8000:
            _CERT_CACHE.clear()
        _CERT_CACHE[key] = cert
    return cert


def _rating_ok(mid, media) -> bool:
    if parental_allowed(mid, media):
        return True
    return not _mature_certifications(_title_certification(mid, media))


def _parental_rating_prune(items, enabled=True, limit=24):
    """Quita de una lista los títulos con clasificación para adultos.

    Las respuestas de TMDB no traen la clasificación en las listas (sólo en la
    ficha), así que se consulta en paralelo y se cachea. El servidor sigue
    respondiendo rápido: como mucho `limit` fichas por lista.
    """
    if not enabled or not items:
        return items or []
    pending = [item for item in items[:limit] if isinstance(item, dict) and item.get("id")]
    if not pending:
        return items
    verdict: dict = {}
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = {(item.get("media") or "movie", item["id"]) for item in pending}
            futures = {pool.submit(_rating_ok, mid, media): (media, mid) for media, mid in keys}
            for future, key in futures.items():
                try:
                    verdict[key] = future.result(timeout=12)
                except Exception:  # noqa: BLE001
                    verdict[key] = True
    except Exception as exc:  # noqa: BLE001
        print(f"[parental] filtro por clasificación falló: {type(exc).__name__}: {exc}", flush=True)
        return items
    return [item for item in items if verdict.get((item.get("media") or "movie", item.get("id")), True)]


def _parental_blocked(item):
    if not isinstance(item, dict):
        return False
    if parental_allowed(item.get("id"), item.get("media")):
        return False
    if item.get("adult"):
        return True
    return bool(PARENTAL_GENRES.intersection(item.get("genre_ids") or []))


def _parental_prune(items, enabled=True):
    if not enabled:
        return items or []
    return [item for item in (items or []) if not _parental_blocked(item)]


def _parental_rating_verdicts(lists, limit=140):
    """{(media, id): apta?} para varias listas a la vez, con una sola tanda de consultas."""
    keys = []
    for lst in lists:
        for item in lst or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            key = ("tv" if item.get("media") == "tv" else "movie", item["id"])
            if key not in keys and len(keys) < limit:
                keys.append(key)
    verdict: dict = {}
    if not keys:
        return verdict
    try:
        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = {pool.submit(_rating_ok, mid, media): (media, mid) for media, mid in keys}
            for future, key in futures.items():
                try:
                    verdict[key] = future.result(timeout=15)
                except Exception:  # noqa: BLE001
                    verdict[key] = True
    except Exception as exc:  # noqa: BLE001
        print(f"[parental] filtro por clasificación falló: {type(exc).__name__}: {exc}", flush=True)
    return verdict


def _safe_mark(safe):
    """Dice al navegador que la respuesta es la del modo seguro: la guarda aparte."""
    return {"X-Kinora-Safe": "1"} if safe else None


def _parental_payload(data, enabled):
    """Quita títulos restringidos de home, browse y shelves.

    Primero lo que ya se ve en la propia ficha de la lista (marca adult y terror)
    y después la clasificación por edad, con la misma regla que usa la ficha:
    así lo que se oculta en Explorar o en Recomendados coincide con lo que la
    ficha bloquea.
    """
    if not enabled or not isinstance(data, dict):
        return data
    holders = []  # (contenedor, clave) de cada lista
    for key in ("items", "results", "hero"):
        if isinstance(data.get(key), list):
            data[key] = _parental_prune(data[key])
            holders.append((data, key))
    for key in ("rows", "shelves"):
        for row in data.get(key) or []:
            if isinstance(row, dict) and isinstance(row.get("items"), list):
                row["items"] = _parental_prune(row["items"])
                holders.append((row, "items"))
    verdict = _parental_rating_verdicts([box[k] for box, k in holders])
    for box, k in holders:
        box[k] = [
            item
            for item in box[k]
            if verdict.get(("tv" if item.get("media") == "tv" else "movie", item.get("id")), True)
        ]
    for key in ("rows", "shelves"):
        if isinstance(data.get(key), list):
            data[key] = [row for row in data[key] if not (isinstance(row, dict) and "items" in row and not row["items"])]
    return data


def _resolve_suggestion(entry, lang, audio):
    """Ficha real de TMDB para un título propuesto por la IA, o None si no existe."""
    from streams.catalog_search import normalize, title_score

    media, year = entry["media"], entry["year"]
    wanted = normalize(entry["title"])
    if not wanted:
        return None
    path = f"search/{media}"
    params = {"query": entry["title"], "include_adult": "false", "page": 1}

    def row_year(row):
        value = (row.get("release_date") or row.get("first_air_date") or "")[:4]
        return int(value) if value.isdecimal() else 0

    def pick(names):
        exact = [row for row in names if title_score(wanted, row) == 0]
        near = [row for row in exact if year and abs(row_year(row) - year) <= 1]
        if near:
            # Una ficha casi sin votos suele ser un homónimo desconocido.
            return min(near, key=lambda row: (
                (row.get("vote_count") or 0) < 20, abs(row_year(row) - year), -(row.get("popularity") or 0)))
        # El modelo puede fallar algo el año, pero solo se acepta si no hay homónimos.
        single = exact[0] if len(exact) == 1 else None
        return single if single and (not year or abs(row_year(single) - year) <= 3) else None

    try:
        rows = tmdb(path, language=lang, **params).get("results") or []
        row = pick(rows)
        if (row is None or (row.get("vote_count") or 0) < 20) and rows and lang != "en-US":
            # Con la interfaz en otro idioma, la ficha no trae el título en inglés.
            english = pick(tmdb(path, language="en-US", **params).get("results") or [])
            if english:
                row = next((item for item in rows if item.get("id") == english.get("id")), english)
    except (HTTPError, URLError, RuntimeError, OSError):
        return None
    return media_item(row, media, audio) if row else None


_SMART_MAX = 60
# Géneros que TMDB no tiene en series: se buscan como palabra clave.
_TV_GENRE_KEYWORDS = {27: "horror", 53: "thriller", 10749: "romance", 36: "history", 10402: "music"}


def _fresh_match(q, locale, lang, audio):
    """Estreno actual que coincide con un título mal escrito (la IA no los conoce).

    Se compara aquí y no se le pasa la lista al modelo: la copiaba como respuesta.
    """
    from streams.catalog_search import normalize, title_score

    query = normalize(q)
    if len(query) < 4 or len(query.split()) > 5:
        return None
    best = None
    for path, media in (("movie/upcoming", "movie"), ("movie/now_playing", "movie"), ("trending/all/week", None)):
        try:
            rows = tmdb(path, language=lang, page=1).get("results") or []
        except (HTTPError, URLError, RuntimeError, OSError):
            continue
        for row in rows:
            # «domsday» debe dar con «Avengers: Doomsday»: también cuenta cada parte del título.
            names = {row.get(key) or "" for key in ("title", "name", "original_title", "original_name")}
            parts = {part.strip() for name in names for part in re.split(r":| - ", name) if len(part.strip()) > 3}
            scores = [title_score(query, {"title": part}, locale) for part in parts]
            score = min((value for value in scores if value is not None), default=None)
            item = media_item(row, media or row.get("media_type"), audio) if score is not None else None
            if item and (best is None or score < best[0]):
                best = (score, item)
    return best[1] if best else None


def _keyword_ids(words):
    ids = []
    for word in words:
        try:
            rows = tmdb("search/keyword", query=word, page=1).get("results") or []
        except (HTTPError, URLError, RuntimeError, OSError):
            continue
        ids.extend(str(row["id"]) for row in rows if (row.get("name") or "").lower() == word)
    return ids


def _smart_discover(filters, media, lang, audio, safe):
    """Fichas de TMDB que cumplen los filtros de la IA; [] si no se pueden aplicar todos."""
    genres = list(filters["genres"])
    words = list(filters["keywords"])
    if media == "tv":
        missing = [_TV_GENRE_KEYWORDS[genre] for genre in genres if genre in _TV_GENRE_KEYWORDS]
        # El género que falta pesa más que los matices.
        words = missing[:1] or words
        genres = [_TV_SEARCH_GENRES.get(genre, genre) for genre in genres if genre not in _TV_GENRE_KEYWORDS]
    start, end = filters["year_from"], filters["year_to"]
    if not (genres or words or start or end or filters["language"]):
        return []
    params = {"language": lang, "include_adult": "false"}
    queries = [("", True)]
    if words:
        ids = _keyword_ids(words)
        if not ids:
            return []
        # Todas a la vez; solo si casi nada las cumple se sueltan de una en una y, por
        # último, el género (un «navideñas de 2025» da muy pocas con él).
        queries = [(",".join(ids[:size]), True) for size in range(len(ids), 0, -1)] + [(ids[0], False)]
    if genres:
        params["with_genres"] = ",".join(map(str, dict.fromkeys(genres)))
    if filters["language"]:
        params["with_original_language"] = filters["language"]
    field = "primary_release_date" if media == "movie" else "first_air_date"
    if start:
        params[field + ".gte"] = f"{start}-01-01"
    params[field + ".lte"] = min(f"{end}-12-31" if end else "9999", date.today().isoformat())
    recent = start >= date.today().year - 1
    if filters["popularity"] == "hidden":
        params.update({"sort_by": "vote_average.desc", "vote_count.gte": 60, "vote_count.lte": 900})
    elif filters["popularity"] == "acclaimed":
        params.update({"sort_by": "vote_average.desc", "vote_count.gte": 20 if recent else 300})
    else:
        params.update({"sort_by": "popularity.desc" if recent else "vote_count.desc", "vote_count.gte": 5 if recent else 30})
    if safe:
        _safe_discover(params, media)
    if genres and 16 not in genres:
        # Sin pedirla, la animación infantil copaba acción, aventura o comedia.
        params["without_genres"] = ",".join(filter(None, (params.get("without_genres"), "16")))
    rows = []
    for query, with_genres in queries:
        if query:
            params["with_keywords"] = query
        if not with_genres:
            params.pop("with_genres", None)
        for page in (1, 2):
            try:
                data = tmdb(f"discover/{media}", page=page, **params)
            except (HTTPError, URLError, RuntimeError, OSError):
                break
            rows.extend(data.get("results") or [])
            if page >= (data.get("total_pages") or 1):
                break
        if len(rows) >= 6:
            break
    # Primero las obras que son sobre todo de ese género, no las que solo lo rozan.
    rows.sort(key=lambda row: len(set(row.get("genre_ids") or ()) - set(genres)) > 1 if genres else False)
    return media_rows(rows, media, audio)


def _smart_fits(item, filters):
    """La propuesta respeta lo que el usuario pidió expresamente (tipo, época, idioma)."""
    year = int(item["year"]) if item["year"].isdecimal() else 0
    return (
        (not filters["media"] or item["media"] == filters["media"])
        and (not filters["language"] or item["original_language"] == filters["language"])
        and (not filters["year_from"] or year >= filters["year_from"])
        and (not filters["year_to"] or 0 < year <= filters["year_to"])
        # Las series no usan los mismos géneros y TMDB los rellena peor.
        and (item["media"] == "tv" or not filters["genres"]
             or not set(filters["genres"]).isdisjoint(item["genre_ids"]))
        and (filters["popularity"] != "hidden" or item["votes"] <= 4000)
    )


def _smart_related(items, lang, audio):
    """Recomendaciones de TMDB para el título buscado."""
    for item in items[:1]:
        try:
            data = tmdb(f"{item['media']}/{item['id']}/recommendations", language=lang, page=1)
        except (HTTPError, URLError, RuntimeError, OSError):
            return []
        return media_rows(data.get("results") or [], item["media"], audio)
    return []


def smart_search(q, kind, audio, ui_lang=None, safe=False, use_ai=True):
    """Recomendaciones de la IA confirmadas y ampliadas con TMDB; sin IA, la búsqueda normal."""
    from streams.catalog_search import normalize, parse_intent, title_score
    from streams.smart_search import suggest

    lang = ui_tmdb_lang(ui_lang, audio)
    locale = lang.split("-")[0]

    def allowed(items):
        items = _parental_prune(items, safe)
        return _parental_rating_prune(items, safe, limit=len(items))

    with ThreadPoolExecutor(max_workers=8) as pool:
        plain = pool.submit(search, q, kind, audio, 1, ui_lang, safe)
        plan = suggest(q, lang, kind, safe) if use_ai else None
        picks, more, fresh = [], [], None
        if plan:
            filters = plan["filters"]
            if kind in ("movie", "tv"):
                filters = {**filters, "media": kind}
            by_title = plan["mode"] == "title"
            medias = (filters["media"],) if filters["media"] else ("movie", "tv")
            jobs = [] if by_title else [
                pool.submit(_smart_discover, filters, media, lang, audio, safe) for media in medias]
            latest = pool.submit(_fresh_match, q, locale, lang, audio) if by_title else None
            picks = [item for item in pool.map(lambda entry: _resolve_suggestion(entry, lang, audio), plan["titles"]) if item]
            if by_title:
                fresh = latest.result()
                more = _smart_related([fresh] if fresh else picks, lang, audio)
            else:
                picks = [item for item in picks if _smart_fits(item, filters)]
                # Alterna cine y series para que una no tape a la otra.
                more = [item for pair in zip_longest(*(job.result() for job in jobs)) for item in pair if item]
                if plan["mode"] == "similar":
                    # «Como Interestelar» no debe recomendar Interestelar.
                    asked = f" {normalize(q)} "
                    picks, more = ([item for item in rows if f" {normalize(item['title'])} " not in asked]
                                   for rows in (picks, more))
        try:
            direct = plain.result()[0]
        except (HTTPError, URLError, RuntimeError, OSError):
            if plan is None:
                raise
            direct = []
    if plan is None:
        return {"ai": False, "message": "", "refine": [], "results": allowed(direct)}

    if locale not in ("ja", "ko", "zh", "ru", "ar", "hi"):
        # Relleno sin título traducido (ideogramas, cirílico…): no se puede leer.
        more = [item for item in more if re.search(r"[A-Za-zÀ-ɏ]", item["title"])]

    # Un título escrito tal cual va primero aunque el modelo no lo conozca.
    exact = []
    if by_title and not parse_intent(q, locale):
        query = normalize(q)
        exact = [item for item in direct if title_score(query, {"title": item["title"]}) == 0][:1]
    unique = {}
    for item in exact + [fresh] + picks + more:
        if item and (kind not in ("movie", "tv") or item["media"] == kind) and (
            kind != "anime" or item["kind"] == "anime"
        ):
            unique.setdefault((item["media"], item["id"]), item)
    found = list(unique.values())[:_SMART_MAX]
    # Nada confirmado: mejor la búsqueda normal que una rejilla vacía.
    results = allowed(found or direct)
    return {"ai": True, "message": plan["message"], "refine": plan["refine"], "results": results,
            "parental_filtered": len(results) < len(found)}


def media_rows(rows, media, audio):
    out = []
    for r in rows:
        item = media_item(r, r.get("media_type") or media, audio)
        if item:
            out.append(item)
    return out



def _strip_accents(text: str) -> str:
    import unicodedata
    nk = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in nk if unicodedata.category(ch) != "Mn")


# TMDB combina algunos géneros de cine al catalogar series.
_TV_SEARCH_GENRES = {12: 10759, 28: 10759, 14: 10765, 878: 10765, 10752: 10768}
_RECENT_SEARCH_DAYS = 120
_CHRISTMAS_KEYWORD = "207317"
_ROMANCE_KEYWORD = "9840"


def _discover_search(intent, kind, audio, page, lang, safe):
    media = kind if kind in ("movie", "tv") else intent.media
    medias = (media,) if media else ("movie", "tv")
    anime = kind == "anime" or intent.anime
    today = date.today()
    results = []
    pages = []
    error = None
    for media in medias:
        genres = set(intent.genres)
        keywords = [_CHRISTMAS_KEYWORD] if intent.christmas else []
        if anime:
            genres.add(16)
        if media == "tv":
            if 10749 in genres:
                genres.remove(10749)
                keywords.append(_ROMANCE_KEYWORD)
            genres = {_TV_SEARCH_GENRES.get(genre, genre) for genre in genres}
        elif 10762 in genres:
            genres = (genres - {10762}) | {10751}

        params = {
            "language": lang,
            "include_adult": "false",
            "sort_by": "vote_average.desc" if intent.top_rated else "popularity.desc",
            "page": page,
        }
        if genres:
            params["with_genres"] = ",".join(str(genre) for genre in sorted(genres))
        if keywords:
            params["with_keywords"] = ",".join(keywords)
        if intent.recent or intent.this_year:
            field = "primary_release_date" if media == "movie" else "first_air_date"
            start = today - timedelta(days=_RECENT_SEARCH_DAYS) if intent.recent else date.min
            if intent.this_year:
                start = max(start, date(today.year, 1, 1))
            params[field + ".gte"] = start.isoformat()
            params[field + ".lte"] = today.isoformat()
        if intent.top_rated or not (intent.recent or intent.this_year):
            params["vote_count.gte"] = 20
        if anime:
            params["with_original_language"] = "ja"
        if safe:
            _safe_discover(params, media)
        try:
            data = tmdb(f"discover/{media}", **params)
        except (HTTPError, URLError, RuntimeError) as exc:
            error = exc
            continue
        pages.append(data.get("total_pages", 1))
        sort_key = "vote_average" if intent.top_rated else "popularity"
        results.extend((row.get(sort_key) or 0, media, row) for row in data.get("results", []))
    if not pages and error is not None:
        raise error
    results.sort(key=lambda entry: entry[0], reverse=True)
    return [
        item for _, media, row in results
        if (item := media_item(row, media, audio)) and (not anime or item["kind"] == "anime")
    ], {"page": page, "total_pages": min(500, max(pages, default=1))}


def search(q, kind, audio, page=1, ui_lang=None, safe=False, title_only=False):
    """Busca títulos o explora géneros y estrenos con el idioma de la interfaz."""
    from streams.catalog_search import normalize, parse_intent, title_probes, title_score, title_year

    lang = ui_tmdb_lang(ui_lang, audio)
    intent = parse_intent(q, lang.split("-")[0]) if not title_only and len(q) <= 160 else None
    if intent:
        query = normalize(q)
        exact = []
        # Una consulta corta de género también puede ser el nombre de una obra.
        if (page == 1 and len(query.split()) <= 3 and (intent.genres or intent.christmas)
                and not (intent.recent or intent.this_year or intent.top_rated)):
            media = kind if kind in ("movie", "tv") else None
            try:
                direct = tmdb(f"search/{media or 'multi'}", query=q, language=lang, include_adult="false", page=1)
            except (HTTPError, URLError, RuntimeError):
                direct = {}
            rows = (row for row in direct.get("results", []) if title_score(query, row) == 0)
            exact = [item for item in media_rows(rows, media, audio)
                     if kind != "anime" or item["kind"] == "anime"]
        try:
            items, data = _discover_search(intent, kind, audio, page, lang, safe)
        except (HTTPError, URLError, RuntimeError):
            if not exact:
                raise
            return exact, {"page": 1, "total_pages": 1}
        if exact:
            unique = {}
            for item in exact + items:
                unique.setdefault((item["media"], item["id"]), item)
            items = list(unique.values())
        return items, data

    base = kind if kind in ("movie", "tv") else None
    endpoint = f"search/{base or 'multi'}"
    params = {"language": lang, "include_adult": "false", "page": page}
    data = tmdb(endpoint, query=q, **params)
    if page != 1 or len(q) > 160:
        items = media_rows(data.get("results", []), base, audio)
        return [item for item in items if kind != "anime" or item["kind"] == "anime"], data

    query = normalize(q)
    locale = "" if title_only else lang.split("-", 1)[0]
    title_query, year = title_year(query) if locale else (query, None)
    original = []
    rows = data.get("results")
    complete = isinstance(rows, list)
    total_pages = data.get("total_pages", 1)

    def collect(rows, probe="", method="direct"):
        matches = []
        for row in rows:
            item = media_item(row, row.get("media_type") or base, audio)
            if not item or (kind == "anime" and item["kind"] != "anime"):
                continue
            score = title_score(query, row, locale, phonetic_only=method == "sound") if query else None
            rewrite_score = title_score(probe, row) if method == "rewrite" else None
            if method == "rewrite" and rewrite_score not in (0, 1):
                continue
            if year:
                row_year = (row.get("release_date") or row.get("first_air_date") or "")[:4]
                if row_year != str(year) and not (method == "direct" and score == 0):
                    continue
                # TMDB puede encontrar un título alternativo que no devuelve
                # en la ficha localizada. Con el año verificado, es evidencia.
                if method == "literal" and score != 0:
                    if len(title_query.split()) == 1:
                        score = 20
                    elif score is None:
                        score = 40
            if rewrite_score == 0 and score is not None:
                score = min(score, 2)
            if score is not None:
                matches.append((score, item))
            if method == "direct":
                original.append(item)
        return matches

    probe_budget = 0

    def probe_rows(path, probe, **overrides):
        nonlocal complete, probe_budget
        probe_budget -= 1
        try:
            chunk = tmdb(path, query=probe, **{**params, **overrides})
        except (HTTPError, URLError, RuntimeError):
            complete = False
            return []
        probe_results = chunk.get("results")
        if not isinstance(probe_results, list):
            complete = False
            return []
        return probe_results

    ranked = collect(rows if complete else [])
    if year and not any(score == 0 for score, _ in ranked):
        # Las páginas de la consulta literal no respetan el año interpretado.
        total_pages = 1
        data = {**data, "total_pages": total_pages}
    corrected = []
    if not any(score <= 1 for score, _ in ranked):
        probes = title_probes(query, locale, raw=q)
        can_search_collections = kind not in ("tv", "anime") and any(method == "collection" for _, method in probes)
        probe_budget = 3 if year or can_search_collections else 2
        if year and probes:
            first_probe, first_method = probes[0]
            year_kinds = (base,) if base else ("tv",) if kind == "anime" else ("movie", "tv")
            attempts = [(first_probe, first_method, year_kinds[0], lang)]
            if lang != "en-US" and re.fullmatch(r"[a-z0-9 ]+", first_probe):
                attempts.append((first_probe, first_method, year_kinds[0], "en-US"))
            attempts.extend((first_probe, first_method, media, lang) for media in year_kinds[1:])
            attempts.extend((probe, method, year_kinds[0], lang) for probe, method in probes[1:])
            for probe, method, media, probe_lang in attempts:
                if not probe_budget:
                    break
                if corrected and method == "fragment":
                    continue
                date_filter = {"year" if media == "movie" else "first_air_date_year": year}
                rows = probe_rows(f"search/{media}", probe, language=probe_lang, **date_filter)
                # Las búsquedas específicas de TMDB no incluyen media_type.
                if method == "literal" and len(title_query.split()) == 1:
                    rows = sorted(rows, key=lambda row: row.get("popularity") or 0, reverse=True)
                corrected.extend(collect(({**row, "media_type": media} for row in rows), probe, method))
                if any(score == 0 or (method == "rewrite" and score <= 2) for score, _ in corrected):
                    break
        else:
            for probe, method in probes:
                if not probe_budget:
                    break
                if method in ("fragment", "collection", "sound") and (ranked or total_pages > 1):
                    continue
                if method == "collection":
                    if probe_budget < 2 or kind in ("tv", "anime"):
                        continue
                    roots = []
                    for row in probe_rows("search/collection", probe, language="en-US"):
                        root = normalize(row.get("name") or "").removesuffix(" collection")
                        score = title_score(query, {"title": root}, locale)
                        if score is not None and score <= 10:
                            roots.append((score, root))
                    if not roots:
                        continue
                    _, probe = min(roots)
                    method = "rewrite"
                overrides = {"language": "en-US"} if method == "first_part" else {}
                if method == "first_part" and kind == "tv":
                    overrides = {}
                matches = collect(probe_rows(endpoint, probe, **overrides), probe, method)
                if matches:
                    corrected = matches
                    if method == "rewrite":
                        original = []
                        ranked = []
                    break

    if corrected:
        ranked += corrected
        if not original or year:
            total_pages = 1

    if not ranked:
        if not title_only and complete and query and not original and (year or total_pages <= 1):
            data = {**data, "catalog_miss": True}
        return original, data
    ordered = [item for _, item in sorted(ranked, key=lambda entry: entry[0])] + original
    unique = {}
    for item in ordered:
        unique.setdefault((item["media"], item["id"]), item)
    return list(unique.values()), {**data, "total_pages": max(1, total_pages)}


def _safe_shelf(media, sort_by, audio, lang, page=1, extra=None, votes=40):
    """Una fila ya filtrada por género y clasificación desde TMDB."""
    params = {
        "language": lang,
        "page": page,
        "sort_by": sort_by,
        "vote_count.gte": str(votes),
    }
    params.update(extra or {})
    _safe_discover(params, media)
    data = tmdb(f"discover/{media}", **params)
    return media_rows(data.get("results", []), media, audio)[:20]


def home(audio, ui_lang=None, safe=False):
    """Portada del sitio: hero y filas, todo desde TMDB."""
    lang = ui_tmdb_lang(ui_lang, audio)
    trending = tmdb("trending/all/week", language=lang)

    trend_items = media_rows(trending.get("results", []), None, audio)
    if safe:
        # En modo seguro el hero y las filas salen de `discover`: es el único
        # endpoint que deja pedir «nada de terror y nada para adultos» antes
        # de recibir la página, así que no quedan huecos ni fichas dudosas.
        trend_items = _parental_prune(trend_items, True)
        hero = [item for item in trend_items if item.get("backdrop")][:6] or trend_items[:6]
        # El hero sale de «trending», que no acepta filtro por clasificación:
        # se revisan sus seis fichas (con caché) para no dejar una R arriba.
        hero = _parental_rating_prune(hero, True, limit=6)
        rows = [
            {"key": "trending", "title": "Tendencias de hoy", "items": _safe_shelf("movie", "popularity.desc", audio, lang)},
            {"key": "tv", "title": "Series en tendencia", "items": _safe_shelf("tv", "popularity.desc", audio, lang)},
            {"key": "popular", "title": "Más populares", "items": _safe_shelf("movie", "popularity.desc", audio, lang, page=2)},
            {"key": "top", "title": "Mejor valoradas", "items": _safe_shelf("movie", "vote_average.desc", audio, lang, votes=400)},
        ]
        return {"hero": hero, "rows": [row for row in rows if row["items"]]}

    popular = tmdb("movie/popular", language=lang)
    series = tmdb("trending/tv/week", language=lang)
    top = tmdb("movie/top_rated", language=lang)
    hero = [item for item in trend_items if item.get("backdrop")][:6] or trend_items[:6]
    return {
        "hero": hero,
        "rows": [
            {"key": "trending", "title": "Tendencias de hoy", "items": trend_items[:20]},
            {"key": "popular", "title": "Más populares", "items": media_rows(popular.get("results", []), "movie", audio)[:20]},
            {"key": "tv", "title": "Series en tendencia", "items": media_rows(series.get("results", []), "tv", audio)[:20]},
            {"key": "top", "title": "Mejor valoradas", "items": media_rows(top.get("results", []), "movie", audio)[:20]},
        ],
    }


SORT_BY = {
    "popularity": "popularity.desc",
    "rating": "vote_average.desc",
    "newest": "primary_release_date.desc",
    "oldest": "primary_release_date.asc",
    "votes": "vote_count.desc",
}

# Catálogo de géneros TMDB que el filtro expone (los ids son los de TMDB).
BROWSE_GENRES = {
    "movie": {
        28: "Acción", 12: "Aventura", 16: "Animación", 35: "Comedia", 80: "Crimen",
        99: "Documental", 18: "Drama", 10751: "Familia", 14: "Fantasía", 36: "Historia",
        27: "Terror", 10402: "Música", 9648: "Misterio", 10749: "Romance",
        878: "Ciencia ficción", 53: "Suspense", 10752: "Guerra", 37: "Western",
    },
    "tv": {
        10759: "Acción y aventura", 16: "Animación", 35: "Comedia", 80: "Crimen",
        99: "Documental", 18: "Drama", 10751: "Familia", 10762: "Infantil",
        9648: "Misterio", 10764: "Reality", 10765: "Ciencia ficción y fantasía",
        10766: "Telenovela", 10767: "Programa de entrevistas", 10768: "Guerra y política",
        37: "Western",
    },
}


def _year_range(raw):
    """'2024' | '1990s' | '1990-1999' → (desde, hasta)."""
    text = str(raw or "").strip().lower()
    if not text:
        return None, None
    if text.endswith("s") and text[:4].isdigit():
        start = int(text[:4])
        return f"{start}-01-01", f"{start + 9}-12-31"
    if "-" in text:
        a, _, b = text.partition("-")
        if a.strip().isdigit() and b.strip().isdigit():
            return f"{int(a)}-01-01", f"{int(b)}-12-31"
    if text.isdigit() and len(text) == 4:
        return f"{text}-01-01", f"{text}-12-31"
    return None, None


def _catalog_batch(fetch_page, cursor, prepare):
    """Combine upstream pages without discarding the remainder of a page."""
    value = re.fullmatch(r"([1-9]\d{0,2}):(\d{1,2})", cursor or "")
    page, offset = map(int, value.groups()) if value else (1, 0)
    items = []
    seen = set()
    miss = False
    total = 0
    # Keep filtered searches bounded even when matches are scattered.
    for _ in range(5):
        if page > 500:
            break
        rows, data = fetch_page(page)
        miss = miss or bool(data.get("catalog_miss"))
        total = min(500, int(data.get("total_pages") or 0))
        rows = prepare(rows)
        while offset < len(rows) and len(items) < 44:
            item = rows[offset]
            offset += 1
            key = (item["media"], item["id"])
            if key not in seen:
                seen.add(key)
                items.append(item)
        if offset >= len(rows):
            page, offset = page + 1, 0
        if len(items) == 44 or page > total:
            break
    return items, f"{page}:{offset}" if page <= total else None, miss


def _search_result_filters(params):
    genres = {int(g) for g in str(params.get("genre") or "").split(",")[:4]
              if re.fullmatch(r"\d{1,5}", g)}
    year_from, year_to = _year_range(params.get("year"))
    try:
        rating = float(params.get("rating") or 0)
    except ValueError:
        rating = 0
    lang = params.get("lang")

    def matches(item):
        wanted = genres
        if item["media"] == "tv":
            wanted = {_TV_SEARCH_GENRES.get(g, g) for g in genres}
        return (
            (not wanted or not wanted.isdisjoint(item["genre_ids"]))
            and (not year_from or year_from[:4] <= item["year"] <= year_to[:4])
            and (not rating or item["rating"] >= rating)
            and (not lang or item["original_language"] == lang)
        )

    return matches


def _sort_search_batch(items, sort):
    if sort == "rating":
        return sorted(items, key=lambda item: (item["rating"], item["votes"]), reverse=True)
    if sort in ("oldest", "newest"):
        known = [item for item in items if item["date"]]
        return sorted(known, key=lambda item: item["date"], reverse=sort == "newest") + [
            item for item in items if not item["date"]
        ]
    return items


# Listas de TMDB que se piden tal cual. `now_playing` en series lo arma `_airing_tv`.
_BROWSE_LISTS = {
    "movie": ("popular", "top_rated", "upcoming", "now_playing"),
    "tv": ("popular", "top_rated", "on_the_air"),
}


def _airing_tv(lang, page, safe=False):
    """Series con episodios en las últimas semanas, de la más popular a la menos.

    `tv/on_the_air` viene llena de telenovelas diarias, noticieros y concursos.
    """
    today = time.time()
    params = {
        "language": lang,
        "page": page,
        "sort_by": "popularity.desc",
        "air_date.gte": time.strftime("%Y-%m-%d", time.localtime(today - 45 * 86400)),
        "air_date.lte": time.strftime("%Y-%m-%d", time.localtime(today + 7 * 86400)),
        "vote_count.gte": "150",
    }
    if safe:
        _safe_discover(params, "tv")
    skip = [g for g in (params.get("without_genres"), "10763,10764,10766,10767") if g]
    params["without_genres"] = ",".join(skip)
    return tmdb("discover/tv", **params)


def browse(media, category, page, audio, filters=None, ui_lang=None, safe=False):
    """Listados completos para los botones "Ver todos" y la navegacion.

    Sin filtros usa los endpoints clásicos de TMDB (popular, top_rated…). Con
    cualquier filtro activo pasa a `discover`, que es el único que permite
    combinar género + año + nota + orden + idioma original.
    """
    filters = filters or {}
    media = "tv" if media == "tv" else "movie"
    lang = ui_tmdb_lang(ui_lang, audio)

    genres = [g.strip() for g in str(filters.get("genre") or "").split(",") if g.strip().isdigit()]
    year_from, year_to = _year_range(filters.get("year"))
    rating = str(filters.get("rating") or "").strip()
    try:
        rating_min = float(rating) if rating else 0.0
    except ValueError:
        rating_min = 0.0
    sort_key = str(filters.get("sort") or "popularity").strip().lower()
    orig_lang = str(filters.get("lang") or "").strip().lower()
    orig_lang = orig_lang if len(orig_lang) == 2 and orig_lang.isalpha() else ""

    # El chip «Estrenos» del frontend llega como "now".
    if category == "now":
        category = "on_the_air" if media == "tv" else "upcoming"
    if media == "tv" and category == "now_playing":
        data = _airing_tv(lang, page, safe)
        return {
            "items": media_rows(data.get("results", []), media, audio),
            "page": data.get("page", page),
            "total_pages": min(int(data.get("total_pages") or 1), 500),
        }
    # La categoría sola usa la lista de TMDB; por eso se mira antes de tocar el orden.
    has_filters = bool(genres or year_from or rating_min > 0 or orig_lang or sort_key != "popularity")
    # Sin un orden explícito, el chip de categoría decide el orden del discover
    # para que siga teniendo efecto al combinarlo con otros filtros.
    if has_filters and sort_key == "popularity" and category in ("top_rated", "upcoming", "on_the_air"):
        sort_key = "rating" if category == "top_rated" else "newest"

    # Modo seguro sin filtros: discover en vez de los endpoints clásicos, para
    # poder dejar fuera el terror en la propia consulta y no perder fichas.
    if safe and not has_filters:
        safe_sort = {
            "top_rated": "vote_average.desc",
            "upcoming": "primary_release_date.desc",
            "on_the_air": "first_air_date.desc",
        }.get(category, "popularity.desc")
        safe_params = {
            "language": lang,
            "page": page,
            "sort_by": safe_sort,
            "vote_count.gte": "80" if category == "top_rated" else "40",
        }
        if media == "tv" and safe_params["sort_by"].startswith("primary_release_date"):
            safe_params["sort_by"] = safe_params["sort_by"].replace("primary_release_date", "first_air_date")
        data = tmdb(f"discover/{media}", **_safe_discover(safe_params))
        return {
            "items": media_rows(data.get("results", []), media, audio),
            "page": data.get("page", page),
            "total_pages": min(int(data.get("total_pages") or 1), 500),
        }

    if not has_filters:
        if category == "trending":
            data = tmdb(f"trending/{media}/week", language=lang, page=page)
        else:
            category = category if category in _BROWSE_LISTS[media] else "popular"
            data = tmdb(f"{media}/{category}", language=lang, page=page)
        return {
            "items": media_rows(data.get("results", []), media, audio),
            "page": data.get("page", page),
            "total_pages": data.get("total_pages", 1),
        }

    params = {
        "language": lang,
        "page": page,
        "include_adult": "false",
        "sort_by": SORT_BY.get(sort_key, "popularity.desc"),
    }
    if media == "tv" and params["sort_by"].startswith("primary_release_date"):
        params["sort_by"] = params["sort_by"].replace("primary_release_date", "first_air_date")
    if genres:
        params["with_genres"] = "|".join(genres[:4])
    if year_from and year_to:
        key = "first_air_date" if media == "tv" else "primary_release_date"
        params[f"{key}.gte"] = year_from
        params[f"{key}.lte"] = year_to
    if rating_min > 0:
        params["vote_average.gte"] = f"{rating_min:g}"
        params["vote_count.gte"] = "80" if rating_min >= 6 else "20"
    if sort_key == "rating" and "vote_count.gte" not in params:
        params["vote_count.gte"] = "150"
    if sort_key == "newest":
        # «Más recientes» son estrenos, no proyectos anunciados para 2038 sin un solo voto.
        key = "first_air_date" if media == "tv" else "primary_release_date"
        today = time.strftime("%Y-%m-%d")
        params[f"{key}.lte"] = min(params.get(f"{key}.lte", today), today)
        params.setdefault("vote_count.gte", "5")
    if orig_lang:
        params["with_original_language"] = orig_lang
    if safe:
        _safe_discover(params)

    try:
        data = tmdb(f"discover/{media}", **params)
    except Exception as exc:  # noqa: BLE001
        # Un filtro inválido no debe romper el listado: se cae a popular.
        print(f"[browse] discover fallo ({exc}); fallback popular", flush=True)
        data = tmdb(f"{media}/popular", language=lang, page=page)
    return {
        "items": media_rows(data.get("results", []), media, audio),
        "page": data.get("page", page),
        "total_pages": min(int(data.get("total_pages") or 1), 500),
    }



def title_shelves(media, audio, exclude_id=None, ui_lang=None, safe=False):
    """Filas extra en la ficha: Top 10, joyas, estrenos, comedia, top rated.

    Sin `exclude_id` sirven para cualquier ficha: cada fila trae un título de más y la
    web quita el que se está viendo.
    """
    spare = 0 if exclude_id else 1
    lang = ui_tmdb_lang(ui_lang, audio)
    media = "tv" if media == "tv" else "movie"
    exclude_id = str(exclude_id) if exclude_id is not None else None

    def take(rows, n=20):
        out = []
        for item in rows:
            if exclude_id and str(item.get("id")) == exclude_id:
                continue
            if safe and _parental_blocked(item):
                continue
            out.append(item)
            if len(out) >= n + spare:
                break
        return out

    def collect(fetch, media_key, n=20, pages=(1, 2, 3)):
        """Junta `n` fichas aptas pidiendo más páginas si la primera viene corta.

        Los endpoints clásicos (tendencias, estrenos, mejor valoradas) no
        aceptan `without_genres`, así que en modo seguro hay que descartar el
        terror ficha a ficha; sin pedir páginas extra la fila quedaría a medias.
        """
        out = []
        seen = set()
        for page in pages:
            try:
                batch = media_rows(fetch(page).get("results", []), media_key, audio)
            except Exception:
                break
            for item in batch:
                key = (item.get("kind"), item.get("id"))
                if key in seen:
                    continue
                if exclude_id and str(item.get("id")) == exclude_id:
                    continue
                if safe and _parental_blocked(item):
                    continue
                seen.add(key)
                out.append(item)
                if len(out) >= n + spare:
                    return out
            if len(batch) < 10:
                break
        return out

    def safe_fetch(media_key, sort_by, extra=None):
        """Fetcher de `discover` con el filtro del modo seguro ya puesto."""

        def inner(page):
            params = {"language": lang, "page": page, "sort_by": sort_by}
            params.update(extra or {})
            _safe_discover(params, media_key)
            return tmdb(f"discover/{media_key}", **params)

        return inner

    shelves = []
    try:
        top10_fetch = (
            safe_fetch(media, "popularity.desc")
            if safe
            else lambda pg: tmdb(f"trending/{media}/week", language=lang, page=pg)
        )
        shelves.append({
            "key": "top10",
            "title": "Top 10",
            "items": collect(top10_fetch, media, 10),
        })
    except Exception as exc:
        print(f"[shelves] top10: {exc}")

    try:
        gems_params = {
            "language": lang,
            "include_adult": "false",
            "sort_by": "vote_average.desc",
            "page": 1,
            "vote_count.gte": 300,
            "vote_average.gte": 7.2,
        }
        gems_params["vote_count.gte"] = 300
        gems_params["vote_average.gte"] = 7.2
        if safe:
            _safe_discover(gems_params, media)
        gems = tmdb(f"discover/{media}", **gems_params)
        shelves.append({
            "key": "gems",
            "title": "Joyas para descubrir",
            "items": take(media_rows(gems.get("results", []), media, audio), 20),
        })
    except Exception as exc:
        print(f"[shelves] gems: {exc}")

    try:
        if media == "movie":
            path_new, media_new, title = "movie/now_playing", "movie", "Películas nuevas"
            path_alt, media_alt, title_alt = "tv/on_the_air", "tv", "Series nuevas"
            key_alt = "new_tv"
        else:
            path_new, media_new, title = "tv/on_the_air", "tv", "Series nuevas"
            path_alt, media_alt, title_alt = "movie/now_playing", "movie", "Películas nuevas"
            key_alt = "new_movies"
        recent_key = "first_air_date" if media_new == "tv" else "primary_release_date"
        recent_since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 120 * 86400))
        shelves.append({
            "key": "new",
            "title": title,
            "items": collect(
                safe_fetch(media_new, f"{recent_key}.desc", {f"{recent_key}.gte": recent_since})
                if safe
                else lambda pg: tmdb(path_new, language=lang, page=pg),
                media_new,
                20,
            ),
        })
        # complementary: always offer both new movies and new series when space allows
        alt_key = "first_air_date" if media_alt == "tv" else "primary_release_date"
        shelves.append({
            "key": key_alt,
            "title": title_alt,
            "items": collect(
                safe_fetch(media_alt, f"{alt_key}.desc", {f"{alt_key}.gte": recent_since})
                if safe
                else lambda pg: tmdb(path_alt, language=lang, page=pg),
                media_alt,
                20,
            ),
        })
    except Exception as exc:
        print(f"[shelves] new: {exc}")

    try:
        comedy_params = {
            "language": lang,
            "include_adult": "false",
            "sort_by": "popularity.desc",
            "page": 1,
            "with_genres": "35",
        }
        comedy_params["vote_count.gte"] = 80
        if safe:
            _safe_discover(comedy_params, media)
        comedy = tmdb(f"discover/{media}", **comedy_params)
        shelves.append({
            "key": "comedy",
            "title": "Comedia",
            "items": take(media_rows(comedy.get("results", []), media, audio), 20),
        })
    except Exception as exc:
        print(f"[shelves] comedy: {exc}")

    try:
        shelves.append({
            "key": "top_rated",
            "title": "Mejor valoradas",
            "items": collect(
                safe_fetch(media, "vote_average.desc", {"vote_count.gte": "300"})
                if safe
                else lambda pg: tmdb(f"{media}/top_rated", language=lang, page=pg),
                media,
                20,
            ),
        })
    except Exception as exc:
        print(f"[shelves] top_rated: {exc}")

    return [sh for sh in shelves if sh.get("items")]


_RELATED_CACHE = OrderedDict()
_RELATED_CACHE_LOCK = threading.Lock()
_RELATED_TTL = 30 * 60
_HOME_RECOMMENDATION_SEEDS = 3
_HOME_RECOMMENDATION_LIMIT = 6


def _related_rows(mid, media, lang):
    key = (media, mid, lang)
    with _RELATED_CACHE_LOCK:
        cached = _RELATED_CACHE.get(key)
        if cached is not None and cached[0] > time.monotonic():
            _RELATED_CACHE.move_to_end(key)
            return cached[1]
    rows = tmdb(f"{media}/{mid}/recommendations", language=lang).get("results", [])[:20]
    with _RELATED_CACHE_LOCK:
        _RELATED_CACHE[key] = (time.monotonic() + _RELATED_TTL, rows)
        _RELATED_CACHE.move_to_end(key)
        if len(_RELATED_CACHE) > 128:
            _RELATED_CACHE.popitem(last=False)
    return rows


def related(mid, media, audio, ui_lang=None, safe=False):
    base = "tv" if media == "tv" else "movie"
    lang = ui_tmdb_lang(ui_lang, audio)
    items = media_rows(_related_rows(mid, base, lang), base, audio)
    # Las recomendaciones no traen clasificación: se consulta ficha a ficha
    # (con caché) para que el modo seguro también las limpie.
    return _parental_rating_prune(items, safe)


def home_recommendations(uid, audio, ui_lang=None, safe=False):
    from streams.profiles import watched_titles

    history = watched_titles(uid)
    seen = set(history)
    groups = []
    for media, mid in history[:_HOME_RECOMMENDATION_SEEDS]:
        try:
            groups.append(related(mid, media, audio, ui_lang=ui_lang))
        except (HTTPError, URLError, RuntimeError):
            continue

    items = []
    for row in zip_longest(*groups):
        for item in row:
            if not item or not item["title"] or item["adult"]:
                continue
            key = (item["media"], item["id"])
            if key not in seen:
                seen.add(key)
                items.append(item)
    items = _parental_prune(items, safe)[:2 * _HOME_RECOMMENDATION_LIMIT]
    return _parental_rating_prune(items, safe, limit=len(items))[:_HOME_RECOMMENDATION_LIMIT]


def trailer_for(base, mid, lang):
    for language in (lang, "en-US"):
        data = tmdb(f"{base}/{mid}/videos", language=language)
        clips = [
            v
            for v in data.get("results", [])
            if v.get("site") == "YouTube" and v.get("key") and v.get("type") in ("Trailer", "Teaser")
        ]
        if clips:
            best = max(clips, key=lambda v: (v.get("type") == "Trailer", bool(v.get("official"))))
            return {
                "name": best.get("name") or "Trailer",
                "url": f"https://www.youtube.com/watch?v={best['key']}",
                "key": best["key"],
            }
    return None


def season_list(data):
    """Temporadas normales (sin especiales) para el selector T1, T2, ..."""
    next_episode = data.get("next_episode_to_air") or {}
    premiere_season = next_episode.get("season_number") if next_episode.get("episode_number") == 1 else None
    return [
        {
            "number": s.get("season_number"),
            "name": s.get("name") or "",
            "count": s.get("episode_count") or 0,
            "poster": poster_url(s.get("poster_path")),
            "air_date": s.get("air_date") or (
                next_episode.get("air_date") if s.get("season_number") == premiere_season else None
            ) or "",
        }
        for s in data.get("seasons", [])
        if (s.get("season_number") or 0) > 0
    ]


def season(mid, number, audio, ui_lang=None):
    lang = ui_tmdb_lang(ui_lang, audio)
    data = tmdb(f"tv/{mid}/season/{number}", language=lang)
    out = []
    for e in data.get("episodes", []):
        still = e.get("still_path")
        out.append({
            "number": e.get("episode_number"),
            "name": e.get("name") or f"Episodio {e.get('episode_number')}",
            "overview": (e.get("overview") or "")[:220],
            "still": STILL + still if still else None,
            "runtime": e.get("runtime"),
            "air_date": (e.get("air_date") or "")[:10],
        })
    return {"name": data.get("name") or f"Temporada {number}", "episodes": out}


def episode_video(mid, season, episode, lang):
    """Video de un episodio concreto; si TMDB no tiene, devuelve None."""
    for language in (lang, "en-US"):
        try:
            data = tmdb(f"tv/{mid}/season/{season}/episode/{episode}/videos", language=language)
        except HTTPError as e:
            if e.code == 404:
                return None
            raise
        clips = [
            v
            for v in data.get("results", [])
            if v.get("site") == "YouTube" and v.get("key") and v.get("type") in ("Trailer", "Teaser", "Clip")
        ]
        if clips:
            best = max(clips, key=lambda v: (v.get("type") == "Trailer", bool(v.get("official"))))
            return {
                "name": best.get("name") or "Video",
                "key": best["key"],
                "url": f"https://www.youtube.com/watch?v={best['key']}",
            }
    return None


def first_review(base, mid, lang):
    data = tmdb(f"{base}/{mid}/reviews", language=lang)
    for r in data.get("results", []):
        content = (r.get("content") or "").strip()
        if len(content) < 80:
            continue
        return {
            "author": r.get("author") or "TMDB",
            "content": content[:600].rstrip() + ("…" if len(content) > 600 else ""),
        }
    return None


def _certification(data, media):
    """Certificación por edad de la ficha, empezando por la región del sitio.

    El orden importa: la R estadounidense es mucho más amplia que la mexicana
    o la española, así que una película como Amélie (B en México, R en EE. UU.)
    no debe caer en el modo cristiano por una clasificación ajena.
    """
    countries = ("CO", "MX", "ES", "AR", "CL", "US")
    if media == "movie":
        entries = (data.get("release_dates") or {}).get("results") or []
        for wanted in countries + (None,):
            for entry in entries:
                if wanted and entry.get("iso_3166_1") != wanted:
                    continue
                for row in entry.get("release_dates") or []:
                    cert = str(row.get("certification") or "").strip().upper()
                    if cert:
                        return cert
        return ""
    entries = (data.get("content_ratings") or {}).get("results") or []
    for wanted in countries + (None,):
        for entry in entries:
            if wanted and entry.get("iso_3166_1") != wanted:
                continue
            rating = str(entry.get("rating") or "").strip().upper()
            if rating:
                return rating
    return ""


# Países cuya clasificación decide el modo cristiano. Basta con que uno la
# marque como adulta: así una película violenta con B en México pero 16 en
# España o R en EE. UU. (p. ej. «La Odisea», 2026) queda oculta.
PARENTAL_CERT_COUNTRIES = ("CO", "MX", "ES", "AR", "CL", "US")
PARENTAL_MIN_AGE = 16


def _certifications(data, media) -> dict:
    """{país: primera clasificación no vacía} de los países de PARENTAL_CERT_COUNTRIES."""
    out = {}
    if media == "movie":
        for entry in (data.get("release_dates") or {}).get("results") or []:
            country = entry.get("iso_3166_1")
            if country not in PARENTAL_CERT_COUNTRIES or country in out:
                continue
            for row in entry.get("release_dates") or []:
                cert = str(row.get("certification") or "").strip().upper()
                if cert:
                    out[country] = cert
                    break
        return out
    for entry in (data.get("content_ratings") or {}).get("results") or []:
        country = entry.get("iso_3166_1")
        rating = str(entry.get("rating") or "").strip().upper()
        if country in PARENTAL_CERT_COUNTRIES and rating and country not in out:
            out[country] = rating
    return out


def _mature_certifications(certs) -> bool:
    for cert in (certs or {}).values():
        if _mature_certification(cert):
            return True
        age = re.search(r"(\d{1,2})", cert)
        if age and int(age.group(1)) >= PARENTAL_MIN_AGE:
            return True
    return False


def _mature_certification(cert: str) -> bool:
    cert = str(cert or "").strip().upper()
    if not cert:
        return False
    if cert in MATURE_CERTIFICATIONS:
        return True
    numeric = re.match(r"^\+?\s*(\d{1,2})\s*\+?$", cert)
    return bool(numeric and int(numeric.group(1)) >= 18)


_PARENTAL_ALLOW: dict = {}


def parental_allowed(mid, media) -> bool:
    """Títulos que el control parental nunca oculta (la saga La Biblia).

    La lista la comparte el frontend: src/lib/parentalAllow.json.
    """
    if not _PARENTAL_ALLOW:
        try:
            raw = json.loads((ROOT / "src" / "lib" / "parentalAllow.json").read_text(encoding="utf-8"))
            _PARENTAL_ALLOW.update({k: {int(i) for i in raw.get(k, [])} for k in ("movie", "tv")})
        except (OSError, ValueError, TypeError):
            _PARENTAL_ALLOW.update({"movie": set(), "tv": set()})
    try:
        return int(mid) in _PARENTAL_ALLOW["tv" if media == "tv" else "movie"]
    except (TypeError, ValueError):
        return False


def title_restricted(mid, media) -> bool:
    """Chequeo ligero (1 llamada) antes de resolver un stream con parental on."""
    if parental_allowed(mid, media):
        return False
    base = "tv" if media == "tv" else "movie"
    extra = "release_dates" if base == "movie" else "content_ratings"
    data = tmdb(f"{base}/{mid}", append_to_response=extra)
    genres = [g.get("id") for g in data.get("genres", []) if g.get("id")]
    return (
        bool(data.get("adult"))
        or bool(PARENTAL_GENRES.intersection(genres))
        or _mature_certifications(_certifications(data, base))
    )


def detail(mid, media, audio, ui_lang=None):
    from streams.content_descriptors import content_descriptors
    from streams.title_release import public_release_date

    base = "tv" if media == "tv" else "movie"
    lang = ui_tmdb_lang(ui_lang, audio)
    extra = "release_dates" if base == "movie" else "content_ratings"
    data = tmdb(f"{base}/{mid}", language=lang, append_to_response=f"{extra},keywords,external_ids")
    date = data.get("release_date") or data.get("first_air_date") or ""
    runtimes = data.get("episode_run_time") or []
    imdb_id = ((data.get("external_ids") or {}).get("imdb_id") or "").strip()
    return {
        "id": data.get("id", mid),
        "imdb_id": imdb_id or None,
        "kind": base,
        "title": data.get("title") or data.get("name") or "",
        "year": date[:4],
        "public_release_date": public_release_date(data, base),
        "tagline": data.get("tagline") or "",
        "overview": data.get("overview") or "",
        "rating": round(data.get("vote_average") or 0, 1),
        "votes": data.get("vote_count") or 0,
        "poster": poster_url(data.get("poster_path")),
        "backdrop": backdrop_url(data.get("backdrop_path")) or poster_url(data.get("poster_path")),
        "genres": [GENRES_ES.get(g.get("id")) or g.get("name") for g in data.get("genres", []) if g.get("name")],
        "genre_ids": [g.get("id") for g in data.get("genres", []) if g.get("id")],
        "certification": _certification(data, base),
        "us_certification": _certifications(data, base).get("US", ""),
        "content_descriptors": content_descriptors(data, imdb_id),
        "adult": bool(data.get("adult")),
        "runtime": data.get("runtime") or (runtimes[0] if runtimes else None),
        "seasons": season_list(data) if base == "tv" else [],
        "audio": audio_tags(data, audio),
        "review": first_review(base, mid, lang),
        "trailer": trailer_for(base, mid, lang),
        "url": f"https://www.themoviedb.org/{base}/{mid}",
    }


# ── SEO de fichas ─────────────────────────────────────────────────
# El cliente ya actualiza title/meta al navegar, pero un crawler (o un enlace
# compartido en WhatsApp/X) solo ve el HTML inicial. Aquí se reescriben las
# etiquetas de la ficha antes de servir dist/index.html.
SITE_URL = (os.environ.get("PUBLIC_ORIGIN") or "https://kinora.com.co").rstrip("/")
SITE_NAME = "Kinora"

# Palabras que en los diccionarios de la app nombran Series (routes.js).
_SERIES_WORDS = (
    "series", "serie", "séries", "series", "serien", "serie", "shows", "show",
    "tv", "séries", "séríes", "serialy", "seriály", "diziler", "sra", "シリーズ",
    "시리즈", "剧集", "مسلسلات", "धारावाहिक",
)
# Las mismas de src/lib/appDownloads.js: abren la portada con el panel de descargas.
_DOWNLOAD_WORDS = ("descarga", "descargas", "download", "downloads")
_NOINDEX_PREFIX = ("buscar", "historial", "history", "mi-lista", "my-list", "sala", "control", "embed")

# Géneros localizados por TMDB (los usa el filtro de Películas/Series).
_GENRE_CACHE: dict = {}
_GENRE_CACHE_LOCK = threading.Lock()


_SEO_CACHE: dict = {}
_SEO_CACHE_LOCK = threading.Lock()
_SEO_TTL = 900.0
_INDEX_RAW = {"path": None, "mtime": 0.0, "html": ""}


def _slugify(text: str) -> str:
    norm = _strip_accents(str(text or "")).lower()
    norm = re.sub(r"['’\"\u2019]", "", norm)
    norm = re.sub(r"[^\w]+|_+", "-", norm, flags=re.UNICODE)
    return norm.strip("-")[:90]


def _index_raw_html() -> str:
    """dist/index.html con caché por mtime (se relee tras cada build)."""
    f = DIST / "index.html"
    if not f.exists():
        return ""
    try:
        mtime = f.stat().st_mtime
    except OSError:
        return ""
    if _INDEX_RAW["html"] and _INDEX_RAW["mtime"] == mtime:
        return _INDEX_RAW["html"]
    try:
        raw = f.read_text(encoding="utf-8")
    except OSError:
        return ""
    _INDEX_RAW.update({"path": str(f), "mtime": mtime, "html": raw})
    return raw


def _replace_meta(html: str, patterns) -> str:
    for pattern, replacement in patterns:
        html = re.sub(pattern, lambda _: replacement, html, count=1, flags=re.IGNORECASE | re.DOTALL)
    return html


def _jsonld_script(data: dict, script_id: str = "") -> str:
    # The HTML parser still recognizes a closing tag inside a JSON-LD script.
    encoded = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    # Mismos ids que src/lib/seo.js: la app reemplaza el bloque en vez de duplicarlo.
    attr = f' id="{script_id}"' if script_id else ""
    return f'<script type="application/ld+json"{attr}>{encoded}</script>'


def _seo_title_meta(media: str, slug: str):
    """slug de ficha → meta de la ficha (o None si TMDB no la encuentra).

    Si TMDB falla, lanza RuntimeError: no es lo mismo que «el título no existe».
    """
    words = re.sub(r"[-_.]+", " ", slug or "").strip()
    if not words:
        return None
    failed = False
    for try_media in (media, "tv" if media == "movie" else "movie"):
        try:
            found = search(words, try_media, "all", 1, title_only=True)
        except Exception:
            failed = True
            continue
        # `search()` devuelve (filas, data), no un dict: al tratarlo como dict
        # toda ficha reventaba y servía el index sin metas OG (el enlace
        # compartido salía sin portada).
        rows = found[0] if isinstance(found, tuple) else (found or {}).get("results")
        results = rows or []
        if not results:
            continue
        hit = next(
            (r for r in results if _slugify(r.get("title")) == _slugify(slug)),
            results[0],
        )
        mid = hit.get("id")
        if not mid:
            continue
        try:
            data = detail(mid, try_media, "all")
        except Exception:
            data = hit
        return {
            "media": "tv" if try_media == "tv" else "movie",
            "id": mid,
            "title": data.get("title") or hit.get("title") or words.title(),
            "year": data.get("year") or hit.get("year") or "",
            "overview": (data.get("overview") or hit.get("overview") or "").strip(),
            "poster": data.get("poster") or hit.get("poster") or "",
            "backdrop": data.get("backdrop") or hit.get("backdrop") or "",
            "rating": data.get("rating") or hit.get("rating") or "",
            "genres": data.get("genres") or [],
            "slug": _slugify(data.get("title") or slug),
            "runtime": data.get("runtime") or None,
        }
    if failed:
        raise RuntimeError("tmdb_unavailable")
    return None


_SAGA_NAMES: dict = {}
_SAGA_ENTRY_RE = re.compile(
    r"^\s+'?([a-z0-9-]+)'?: \{ name: '((?:[^'\\]|\\.)*)', description: '((?:[^'\\]|\\.)*)' \}", re.M
)


def _saga_names() -> dict:
    """{slug: (nombre, descripción)} de las sagas, leído de los textos en español.

    Las sagas viven en el frontend (src/lib/sagas.js). Si src/ no está (imagen
    Docker solo con dist/), queda vacío y se usa el slug como nombre.
    """
    if not _SAGA_NAMES:
        try:
            text = (ROOT / "src" / "i18n" / "locales" / "es.js").read_text(encoding="utf-8")
            block = text[text.index("  sagas: {"):]
            block = block[block.index("    entries: {"):block.index("\n  },")]
            for slug, name, desc in _SAGA_ENTRY_RE.findall(block):
                _SAGA_NAMES[slug] = (name.replace("\\'", "'"), desc.replace("\\'", "'"))
        except (OSError, ValueError):
            pass
    return _SAGA_NAMES


def _saga_seo(parts, base) -> dict:
    """/sagas y /sagas/<slug>. Antes caían en la búsqueda de películas: /sagas/dune
    se indexaba como «Dűne (2020)» y /sagas/la-biblia como «La biblia negra»."""
    if len(parts) == 1:
        base.update({
            "title": f"Sagas completas en orden — {SITE_NAME}",
            "description": "Las grandes sagas del cine y la televisión con todas sus películas y series, "
                           "en orden de estreno o cronológico.",
            "canonical": f"{SITE_URL}/sagas",
        })
        return base
    slug = _slugify(parts[1])
    names = _saga_names()
    base["canonical"] = f"{SITE_URL}/sagas/{slug}"
    if names and slug not in names:
        base["robots"] = "noindex, follow"
    name, desc = names.get(slug) or (slug.replace("-", " ").capitalize(), "")
    base["title"] = f"{name}: todas las películas y series en orden — {SITE_NAME}"
    base["description"] = desc or f"La saga {name} completa en Kinora, en orden de estreno o cronológico."
    return base


def _seo_for_path(path: str) -> dict:
    """Devuelve {title, description, robots, canonical, image, jsonld} para la ruta."""
    clean = "/" + path.strip("/")
    parts = [p for p in clean.split("/") if p]
    base = {
        "title": f"{SITE_NAME} — Películas, series y anime online",
        "description": (
            "Kinora: mira películas, series y anime online en español latino e inglés. "
            "Catálogo actualizado, subtítulos y reproducción rápida."
        ),
        "robots": "index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1",
        "canonical": f"{SITE_URL}/",
        "image": f"{SITE_URL}/assets/og-kinora.jpg?v=1",
        "jsonld": None,
    }
    if not parts:
        return base

    first = _slugify(parts[0])
    if first in _TV_WORDS:
        return _tv_seo(parts, base)
    if first == "sagas":
        return _saga_seo(parts, base)
    if first in _DOWNLOAD_WORDS and len(parts) == 1:
        english = first.startswith("download")
        base["title"] = "Download Kinora — Windows and Android TV apps" if english else \
            "Descargar Kinora — Apps para Windows y Android TV"
        base["description"] = "Get the official Kinora app for your computer or TV." if english else \
            "Descarga la app oficial de Kinora para tu computador o tu televisor."
        base["canonical"] = f"{SITE_URL}/descarga"
        return base
    if first in _NOINDEX_PREFIX:
        base["robots"] = "noindex, follow"
        base["canonical"] = f"{SITE_URL}/{parts[0]}"
        return base

    is_watch = len(parts) >= 3 and _slugify(parts[2]) == "watch"
    media = "tv" if first in _SERIES_WORDS else "movie"

    if len(parts) == 1:
        is_series = media == "tv"
        kind = "Series" if is_series else "Películas"
        base.update(
            {
                "title": f"{kind} online — {SITE_NAME}",
                "description": (
                    f"Explora todas las {kind.lower()} disponibles en Kinora: populares, "
                    "mejor valoradas y estrenos, con subtítulos y doblaje."
                ),
                "canonical": f"{SITE_URL}/{parts[0]}",
            }
        )
        return base

    slug = parts[1]
    key = f"{media}:{slug}:{1 if is_watch else 0}"
    now = time.time()
    with _SEO_CACHE_LOCK:
        cached = _SEO_CACHE.get(key)
        if cached and now - cached[0] < _SEO_TTL:
            return cached[1]

    try:
        meta = _seo_title_meta(media, slug)
    except RuntimeError:
        # Fallo pasajero de TMDB: un noindex aquí sacaría de Google una ficha real.
        base["title"] = f"{slug.replace('-', ' ').title()} — {SITE_NAME}"
        base["canonical"] = f"{SITE_URL}/{parts[0]}/{slug}"
        if is_watch:
            base["robots"] = "noindex, follow"
        return base
    if not meta:
        base["robots"] = "noindex, follow"
        base["title"] = f"{slug.replace('-', ' ').title()} — {SITE_NAME}"
        # Sin datos de TMDB la ficha no se indexa, pero el canonical no debe
        # apuntar a la portada: eso manda una señal contradictoria.
        base["canonical"] = f"{SITE_URL}/{parts[0]}/{slug}"
        with _SEO_CACHE_LOCK:
            _SEO_CACHE[key] = (now, base)
        return base

    kind_label = "Serie" if meta["media"] == "tv" else "Película"
    year_txt = f" ({meta['year']})" if meta.get("year") else ""
    title = f"{meta['title']}{year_txt} — Ver online en {SITE_NAME}"
    overview = overview_full = re.sub(r"\s+", " ", meta.get("overview") or "").strip()
    if len(overview) > 155:
        overview = overview[:152].rsplit(" ", 1)[0] + "…"
    description = overview or (
        f"Mira {meta['title']}{year_txt} online en {SITE_NAME} con subtítulos y doblaje, "
        f"sin esperas. Ficha completa de esta {kind_label.lower()}."
    )
    path_title = f"/{parts[0]}/{meta['slug']}"
    # Portada PNG propia si TMDB no trae imagen: WhatsApp no pinta SVG.
    image = (
        meta.get("backdrop")
        or meta.get("poster")
        or f"{SITE_URL}/og/title/{meta['media']}/{meta['id']}.png"
    )
    jsonld = {
        "@context": "https://schema.org",
        "@type": "TVSeries" if meta["media"] == "tv" else "Movie",
        "name": meta["title"],
        "url": f"{SITE_URL}{path_title}",
        "description": overview or description,
        "image": image,
        "inLanguage": ["es", "en"],
        "sameAs": f"https://www.themoviedb.org/{'tv' if meta['media'] == 'tv' else 'movie'}/{meta['id']}",
    }
    if meta.get("year"):
        jsonld["datePublished"] = str(meta["year"])
    # Sin aggregateRating: la nota es de TMDB, y Google no admite valoraciones
    # agregadas de otros sitios (además el ratingCount era inventado).
    if meta.get("genres"):
        jsonld["genre"] = meta["genres"]
    result = {
        "title": title,
        "description": description,
        "robots": "noindex, follow" if is_watch else base["robots"],
        "canonical": f"{SITE_URL}{path_title}",
        "image": image,
        "jsonld": jsonld,
        "og_type": "video.tv_show" if meta["media"] == "tv" else "video.movie",
        # La app abre la ficha con esto si no puede consultar /api/search (Google
        # ejecuta la página pero robots.txt le veda /api/). Ver src/lib/pageTitle.js.
        "item": None if is_watch else {
            "slug": _slugify(slug), "id": meta["id"], "media": meta["media"], "kind": meta["media"],
            "title": meta["title"], "year": meta.get("year") or "", "overview": overview_full,
            "poster": meta.get("poster") or None, "backdrop": meta.get("backdrop") or None,
            "rating": meta.get("rating") or None, "genres": meta.get("genres") or [],
        },
        "page": {
            "heading": f"{meta['title']}{year_txt}",
            "kind": kind_label,
            "genres": [str(g) for g in (meta.get("genres") or [])][:6],
            "overview": re.sub(r"\s+", " ", meta.get("overview") or "").strip(),
            "poster": meta.get("poster") or "",
            "section": {"name": "Series" if meta["media"] == "tv" else "Películas", "href": f"/{parts[0]}"},
        },
        "breadcrumb": [
            {"@type": "ListItem", "position": 1, "name": "Inicio", "item": f"{SITE_URL}/"},
            {
                "@type": "ListItem",
                "position": 2,
                "name": "Series" if meta["media"] == "tv" else "Películas",
                "item": f"{SITE_URL}/{parts[0]}",
            },
            {"@type": "ListItem", "position": 3, "name": meta["title"], "item": f"{SITE_URL}{path_title}"},
        ],
    }
    with _SEO_CACHE_LOCK:
        if len(_SEO_CACHE) > 400:
            _SEO_CACHE.clear()
        _SEO_CACHE[key] = (now, result)
    return result


def _render_index(path: str) -> str:
    """index.html con las etiquetas de la ruta pedida."""
    raw = _index_raw_html()
    if not raw:
        return ""
    meta = _seo_for_path(path)
    esc = lambda value: html_lib.escape(str(value or ""), quote=True)
    title = esc(meta["title"])
    desc = esc(meta["description"])
    canon = esc(meta["canonical"])
    image = esc(meta["image"])
    raw = _replace_meta(
        raw,
        [
            (r"<title>.*?</title>", f"<title>{title}</title>"),
            (
                r'<meta\s+name="description"[^>]*>',
                f'<meta name="description" content="{desc}" />',
            ),
            (r'<meta\s+name="robots"[^>]*>', f'<meta name="robots" content="{esc(meta["robots"])}" />'),
            (r'<link\s+rel="canonical"[^>]*>', f'<link rel="canonical" href="{canon}" />'),
            (r'<meta\s+property="og:title"[^>]*>', f'<meta property="og:title" content="{title}" />'),
            (
                r'<meta\s+property="og:description"[^>]*>',
                f'<meta property="og:description" content="{desc}" />',
            ),
            (r'<meta\s+property="og:url"[^>]*>', f'<meta property="og:url" content="{canon}" />'),
            (r'<meta\s+property="og:image"[^>]*>', f'<meta property="og:image" content="{image}" />'),
            (r'<meta\s+name="twitter:title"[^>]*>', f'<meta name="twitter:title" content="{title}" />'),
            (
                r'<meta\s+name="twitter:description"[^>]*>',
                f'<meta name="twitter:description" content="{desc}" />',
            ),
            (r'<meta\s+name="twitter:image"[^>]*>', f'<meta name="twitter:image" content="{image}" />'),
            (
                r'<meta\s+property="og:type"[^>]*>',
                f'<meta property="og:type" content="{esc(meta.get("og_type") or "website")}" />',
            ),
        ],
    )
    body = _ssr_body(meta, path)
    if body:
        raw = raw.replace('<div id="root"></div>', f'<div id="root">{body}</div>', 1)
    blocks = []
    if meta.get("jsonld"):
        blocks.append(_jsonld_script(meta["jsonld"], "kinora-jsonld-route"))
    if meta.get("breadcrumb"):
        blocks.append(
            _jsonld_script(
                {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": meta["breadcrumb"]},
                "kinora-jsonld-breadcrumb",
            )
        )
    if meta.get("item"):
        encoded = json.dumps(meta["item"], ensure_ascii=False).replace("<", r"\u003c")
        blocks.append(f'<script type="application/json" id="kinora-page-title">{encoded}</script>')
    if blocks:
        raw = raw.replace("</head>", "".join(blocks) + "\n</head>", 1)
    return raw


# ── HTML previo al arranque de React ──────────────────────────────
# `createRoot` reemplaza este contenido al montar, pero los crawlers que no
# ejecutan JS (y Google antes de renderizar) ven un <h1>, la sinopsis y enlaces
# internos reales en vez de un <div> vacío. Es el mismo texto que pinta la app.
# Oculto a la vista (patrón «solo lectores»): el usuario no ve el destello de
# texto sin estilos mientras carga React; buscadores y lectores sí lo leen.
_SSR_STYLE = (
    "position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;"
    "clip:rect(0 0 0 0);clip-path:inset(50%);white-space:nowrap;border:0"
)


def _ssr_links(items, limit=40) -> str:
    esc = lambda value: html_lib.escape(str(value or ""), quote=True)
    links = []
    for item in items[:limit]:
        links.append(f'<li><a href="{esc(item["path"])}">{esc(item["title"])}</a></li>')
    if not links:
        return ""
    return '<ul>' + "".join(links) + "</ul>"


def _ssr_body(meta: dict, path: str) -> str:
    esc = lambda value: html_lib.escape(str(value or ""), quote=True)
    if "noindex" in str(meta.get("robots") or ""):
        return ""
    page = meta.get("page")
    if page:
        poster = ""
        if page.get("poster"):
            poster = (
                f'<img src="{esc(page["poster"])}" alt="{esc(page["heading"])}" width="200" height="300" '
                'loading="lazy" decoding="async" />'
            )
        genres = ", ".join(page.get("genres") or [])
        facts = " · ".join(x for x in (page.get("kind"), genres) if x)
        section = page.get("section") or {}
        return (
            f'<main style="{_SSR_STYLE}"><nav><a href="/">Kinora</a> › '
            f'<a href="{esc(section.get("href"))}">{esc(section.get("name"))}</a></nav>'
            f'<article>{poster}<h1>{esc(page["heading"])}</h1>'
            f'<p>{esc(facts)}</p><p>{esc(page.get("overview"))}</p></article></main>'
        )
    clean = path.strip("/")
    first = _slugify(clean.split("/")[0]) if clean else ""
    if clean and "/" in clean:
        return ""
    entries = _sitemap_entries(wait=False)
    if first in _SERIES_WORDS:
        items, heading = [e for e in entries if e["media"] == "tv"], "Series online"
    elif first and first not in _TV_WORDS:
        items, heading = [e for e in entries if e["media"] == "movie"], "Películas online"
    elif not first:
        items, heading = entries, "Kinora — Películas, series y anime online"
    else:
        return ""
    return (
        f'<main style="{_SSR_STYLE}"><h1>{esc(heading)}</h1>'
        f'<p>{esc(meta.get("description"))}</p>'
        '<nav><a href="/peliculas">Películas</a> · '
        '<a href="/series">Series</a> · '
        '<a href="/tv">TV en vivo</a></nav>'
        f"{_ssr_links(items)}</main>"
    )


# ── sitemap.xml dinámico ──────────────────────────────────────────
# El estático solo listaba 3 URLs: ninguna ficha llegaba a Google salvo por
# enlaces externos. Se arma con los listados de TMDB (mismo idioma y mismo
# slug que resuelve `_seo_for_path`) y se refresca en segundo plano.
_SITEMAP_TTL = 6 * 3600
_SITEMAP_PAGES = 5
_SITEMAP = {"at": 0.0, "entries": [], "xml": b"", "busy": False}
_SITEMAP_LOCK = threading.Lock()


def _build_sitemap_entries():
    jobs = [
        (media, category, page)
        for media in ("movie", "tv")
        for category in ("trending", "popular", "top_rated", "now")
        for page in range(1, _SITEMAP_PAGES + 1)
    ]

    def fetch(job):
        media, category, page = job
        try:
            return media, browse(media, category, page, "all").get("items") or []
        except Exception:  # noqa: BLE001
            return media, []

    seen, entries = set(), []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for media, items in pool.map(fetch, jobs):
            section = "series" if media == "tv" else "peliculas"
            for item in items:
                slug = _slugify(item.get("title"))
                path = f"/{section}/{slug}"
                if not slug or path in seen:
                    continue
                seen.add(path)
                entries.append({"media": media, "title": item.get("title"), "path": path})
    return entries


def _sitemap_xml(entries) -> bytes:
    esc = lambda value: html_lib.escape(str(value), quote=True)
    static = [("/", "hourly", "1.0"), ("/peliculas", "daily", "0.8"), ("/series", "daily", "0.8"), ("/tv", "daily", "0.7"),
              ("/sagas", "weekly", "0.7"), ("/descarga", "monthly", "0.6")]
    static += [(f"/sagas/{slug}", "monthly", "0.6") for slug in _saga_names()]
    rows = [
        f"<url><loc>{esc(SITE_URL + loc)}</loc><changefreq>{freq}</changefreq><priority>{prio}</priority></url>"
        for loc, freq, prio in static
    ]
    rows += [
        f"<url><loc>{esc(SITE_URL + quote(e['path']))}</loc><changefreq>weekly</changefreq><priority>0.6</priority></url>"
        for e in entries
    ]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(rows) + "\n</urlset>\n"
    ).encode("utf-8")


def _refresh_sitemap():
    try:
        entries = _build_sitemap_entries()
        if entries:
            with _SITEMAP_LOCK:
                _SITEMAP.update({"at": time.time(), "entries": entries, "xml": _sitemap_xml(entries)})
    except Exception as exc:  # noqa: BLE001
        print(f"[sitemap] fallo al regenerar: {type(exc).__name__}", flush=True)
    finally:
        with _SITEMAP_LOCK:
            _SITEMAP["busy"] = False


def _sitemap_entries(wait: bool = False):
    """Fichas del sitemap; si caducó lo regenera (en segundo plano salvo `wait`)."""
    with _SITEMAP_LOCK:
        fresh = _SITEMAP["entries"] and time.time() - _SITEMAP["at"] < _SITEMAP_TTL
        start = not fresh and not _SITEMAP["busy"]
        if start:
            _SITEMAP["busy"] = True
    if start:
        if wait and not _SITEMAP["entries"]:
            _refresh_sitemap()
        else:
            threading.Thread(target=_refresh_sitemap, daemon=True).start()
    with _SITEMAP_LOCK:
        return list(_SITEMAP["entries"])


def sitemap_document():
    """Bytes del sitemap dinámico o None (entonces se sirve el estático)."""
    _sitemap_entries(wait=True)
    with _SITEMAP_LOCK:
        return _SITEMAP["xml"] or None


# ── Sección TV: catálogo, SEO y portadas Open Graph ───────────────
# El catálogo (data/tv-channels.json) lo comparten la app y este servidor:
# el crawler ve el nombre del canal y una portada ya compuesta con la marca.
_TV_WORDS = ("tv", "television", "envivo", "en-vivo", "canales", "live-tv")
_TV_FILES = {
    "es": ROOT / "data" / "tv-channels.json",
    "en": ROOT / "data" / "tv-channels-en.json",
    "intl": ROOT / "data" / "tv-channels-intl.json",
}
_TVPLUS_FILE = ROOT / "data" / "tvplus-channels.json"
_TVPLUS_EXISTING_CHANNELS = {
    "las-estrellas": "las-estrellas",
    "azteca-uno": "m3u-xx-azteca-uno",
    "latina": "m3u-pe-latina",
}
_TV_CACHE = {}
_TV_CACHE_LOCK = threading.Lock()



def _tv_catalog(language="es"):
    """Categorías normalizadas a partir del catálogo vigente."""
    snapshot = None
    if language == "pluto":
        from streams import pluto_tv

        snapshot = pluto_tv.catalog_snapshot()
        if not snapshot:
            return []
        path = pluto_tv.CACHE_FILE
    else:
        path = _TVPLUS_FILE if language in (
            "tvplus", "futbol", "zico", "xuper", "epic", "tvenvivo", "cablevision", "nuvio",
        ) else _TV_FILES[language]
    if language == "tvplus":
        from streams.tvplus_provider import catalog_snapshot

        snapshot = catalog_snapshot()
    if language == "futbol":
        # Deportes de Fútbol Libre: lista fija, el enlace se resuelve al abrir.
        from streams import futbol_libre

        snapshot = futbol_libre.catalog_snapshot()
    if language == "zico":
        # Deportes de ZicoTV: canales fijos y partidos del día, enlace al abrir.
        from streams import zicotv

        snapshot = zicotv.catalog_snapshot()
    if language == "xuper":
        # TV en vivo del portal «masnew»: el listado lo da el portal.
        from streams import xuper_live

        snapshot = xuper_live.catalog_snapshot()
    if language == "epic":
        # Epic TV (Cinebetix): canales por columna y partidos del día.
        from streams import epic_tv

        snapshot = epic_tv.catalog_snapshot()
    if language == "tvenvivo":
        # TV en Vivo (tvenvivo.org): catálogo fijo de canales.
        from streams import tvenvivo

        snapshot = tvenvivo.catalog_snapshot()
    if language == "cablevision":
        # CablevisionHD: portada del sitio con opciones de señal por canal.
        from streams import cablevisionhd

        snapshot = cablevisionhd.catalog_snapshot()
    if language == "nuvio":
        # Nuvio Sports: eventos y canales deportivos del addon Stremio.
        from streams import nuvio_sports

        snapshot = nuvio_sports.catalog_snapshot()
    try:
        version = ("live", snapshot[0]) if snapshot else path.stat().st_mtime_ns
    except OSError:
        return []
    with _TV_CACHE_LOCK:
        cached = _TV_CACHE.get(language)
        if cached and cached[0] == version:
            return cached[1]
    try:
        raw = snapshot[1] if snapshot else json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[tv] catálogo ilegible: {exc}", flush=True)
        return []
    from streams import tv_groups

    # Las categorías de cada fuente se reparten en las pocas de `tv_groups`.
    groups = {}
    for cat in raw.get("categories") or []:
        source_label = str(cat.get("label") or cat.get("name") or cat.get("id") or "").strip()
        source_id = str(cat.get("id") or _slugify(source_label)).strip()
        for entry in cat.get("channels") or []:
            if not isinstance(entry, dict):
                continue
            name = str(
                entry.get("name") or entry.get("title") or entry.get("tvg-name") or ""
            ).strip()
            if not name:
                continue
            channel_id = str(entry.get("id") or entry.get("tvg-id") or _slugify(name))
            country = str(entry.get("country") or tv_groups.country_of(source_id) or "").upper().strip()
            cid = tv_groups.group_of(source_id, source_label, name)
            label = tv_groups.GROUPS[cid]
            groups.setdefault(cid, []).append(
                {
                    "id": channel_id,
                    "name": name,
                    "logo": str(
                        entry.get("logo") or entry.get("tvg-logo") or entry.get("logo_url") or ""
                    ).strip(),
                    "url": str(entry.get("url") or entry.get("stream") or "").strip(),
                    "alternates": [link for link in (entry.get("alternates") or []) if isinstance(link, str)],
                    "type": entry.get("type") or "hls",
                    "tags": (["TV Plus"] if language == "tvplus" else [])
                    + [tag for tag in (entry.get("tags") or []) if isinstance(tag, str)],
                    "color": str(entry.get("color") or ""),
                    "slug": _slugify(entry.get("slug")) or (channel_id if channel_id.startswith(("en-", "intl-")) else _slugify(name)),
                    "language": entry.get("language") or language,
                    "country": country if re.fullmatch(r"[A-Z]{2}", country) else "",
                    "category": label,
                    "categoryId": cid,
                    **({"tvplus_slug": channel_id.removeprefix("tvplus-")} if language == "tvplus" else {}),
                    **({"futbol_slug": channel_id.removeprefix("fl-")} if language == "futbol" else {}),
                    **({"zico_slug": channel_id.removeprefix("zc-")} if language == "zico" else {}),
                    **({"xuper_slug": channel_id.removeprefix("xu-")} if language == "xuper" else {}),
                    **({"epic_slug": str(entry.get("epic_slug") or channel_id.removeprefix("epic-"))} if language == "epic" else {}),
                    **({"tvenvivo_slug": channel_id.removeprefix("tvv-")} if language == "tvenvivo" else {}),
                    **({"cablevision_slug": channel_id.removeprefix("cvh-")} if language == "cablevision" else {}),
                    **({"nuvio_slug": channel_id.removeprefix("ns-")} if language == "nuvio" else {}),
                }
            )
    categories = [
        {"id": cid, "label": label, "channels": groups[cid]}
        for cid, label in tv_groups.GROUPS.items() if cid in groups
    ]
    with _TV_CACHE_LOCK:
        _TV_CACHE[language] = (version, categories)
    return categories


_PLUTO_ID_IN_URL = re.compile(r"/channel/([0-9a-f]{24})/")


def _pluto_extra(feed):
    """Canales de Pluto TV por país que el catálogo fijo aún no tiene.

    Se descartan los que ya están (mismo canal de Pluto en la URL o mismo slug)
    para no mostrar dos veces la misma señal.
    """
    existing_ids = set()
    existing_slugs = set()
    for cat in feed:
        for channel in cat["channels"]:
            existing_slugs.add(channel["slug"])
            for url in (channel["url"], *channel["alternates"]):
                match = _PLUTO_ID_IN_URL.search(url or "")
                if match:
                    existing_ids.add(match[1])
    extra = []
    for cat in _tv_catalog("pluto"):
        channels = [
            channel for channel in cat["channels"]
            if channel["slug"] not in existing_slugs and channel["id"].removeprefix("pluto-") not in existing_ids
        ]
        if channels:
            extra.append({**cat, "channels": channels})
    return extra


def _without_gone_pluto(feed):
    """Quita las señales de Pluto TV cuyo canal ya no existe en el índice de Pluto.

    Pluto elimina canales (p. ej. «641 Corazón Turco») y su URL pasa a dar 404.
    Si al canal le queda otra señal, se conserva con esa; si no, se oculta.
    """
    from streams import pluto_tv

    def pluto_id(url):
        match = _PLUTO_ID_IN_URL.search(url or "")
        host = (urlparse(url or "").hostname or "").lower()
        return match[1] if match and (host == "pluto.tv" or host.endswith(".pluto.tv")) else None

    ids = [
        cid for cat in feed for channel in cat["channels"]
        for cid in map(pluto_id, (channel["url"], *channel["alternates"])) if cid
    ]
    removed = pluto_tv.gone_ids(ids) if ids else frozenset()
    if not removed:
        return feed

    def gone(url):
        return pluto_id(url) in removed

    out = []
    for cat in feed:
        channels = []
        for channel in cat["channels"]:
            urls = [url for url in (channel["url"], *channel["alternates"]) if url]
            alive = [url for url in urls if not gone(url)]
            if len(alive) == len(urls):
                channels.append(channel)
            elif alive:
                channels.append({**channel, "url": alive[0], "alternates": alive[1:]})
        if channels:
            out.append({**cat, "channels": channels})
    return out


def _tv_language_catalog(language):
    if language == "intl":
        # Ya viene agrupado y sin duplicados de otras fuentes.
        return _without_gone_pluto(_tv_catalog("intl"))
    feed = _tv_catalog("es")
    if language in ("all", "en"):
        feed = feed + _tv_catalog("en")
    if language == "all":
        feed = feed + _tv_catalog("intl")
    if language in ("all", "es") and _env_flag("KINORA_TVPLUS_ENABLED"):
        feed = feed + _tv_catalog("tvplus")
    if language in ("all", "es"):
        # Partidos y canales deportivos de ZicoTV.
        feed = feed + _tv_catalog("zico")
    if language in ("all", "es") and _env_flag("KINORA_XUPER_LIVE_ENABLED", "0"):
        # Vivo del portal «masnew» (XuperTV); requiere semilla en data/.
        feed = feed + _tv_catalog("xuper")
    if language in ("all", "es") and _env_flag("KINORA_EPIC_TV_ENABLED"):
        # Epic TV (Cinebetix): solo aporta con la cookie bx_web configurada.
        feed = feed + _tv_catalog("epic")
    if language in ("all", "es") and _env_flag("KINORA_TVENVIVO_ENABLED"):
        feed = feed + _tv_catalog("tvenvivo")
    if language in ("all", "es") and _env_flag("KINORA_CABLEVISION_ENABLED"):
        feed = feed + _tv_catalog("cablevision")
    if language in ("all", "es") and _env_flag("KINORA_NUVIO_SPORTS_ENABLED"):
        feed = feed + _tv_catalog("nuvio")
    if language in ("all", "es"):
        # Fútbol Libre va al final: sus dos reproductores no dan señal desde dic-2026.
        feed = feed + _tv_catalog("futbol")
        # Se compara contra todos los catálogos fijos para que "es" y "all" muestren los mismos.
        known = _tv_catalog("es") + _tv_catalog("en") + _tv_catalog("intl")
        if _env_flag("KINORA_TVPLUS_ENABLED"):
            known = known + _tv_catalog("tvplus")
        known = known + _tv_catalog("futbol") + _tv_catalog("zico")
        if _env_flag("KINORA_XUPER_LIVE_ENABLED", "0"):
            known = known + _tv_catalog("xuper")
        if _env_flag("KINORA_EPIC_TV_ENABLED"):
            known = known + _tv_catalog("epic")
        if _env_flag("KINORA_TVENVIVO_ENABLED"):
            known = known + _tv_catalog("tvenvivo")
        if _env_flag("KINORA_CABLEVISION_ENABLED"):
            known = known + _tv_catalog("cablevision")
        if _env_flag("KINORA_NUVIO_SPORTS_ENABLED"):
            known = known + _tv_catalog("nuvio")
        feed = feed + _pluto_extra(known)
    feed = _without_gone_pluto(feed)
    groups = {}
    for cat in feed:
        group = groups.setdefault(cat["id"], {"id": cat["id"], "label": cat["label"], "channels": {}})
        for channel in cat["channels"]:
            if language == "all" or channel["language"] == language:
                group["channels"].setdefault(channel["id"], channel)
    from streams.tv_groups import ORDER

    taken = set()
    return [
        {**group, "channels": [_with_own_slug(channel, taken) for channel in group["channels"].values()]}
        for group in sorted(groups.values(), key=lambda group: ORDER[group["id"]]) if group["channels"]
    ]


def _with_own_slug(channel, taken):
    """«UFC» y «UFC☆» quedan con el mismo slug: sin distinguirlos, uno abría el otro."""
    slug, number = channel["slug"], 2
    while slug in taken:
        slug, number = f"{channel['slug'][:85]}-{number}", number + 1
    taken.add(slug)
    return channel if slug == channel["slug"] else {**channel, "slug": slug}


def _tv_channels(language="es"):
    return [channel for cat in _tv_language_catalog(language) for channel in cat["channels"]]


_TV_PUBLIC_FIELDS = ("id", "name", "logo", "slug", "language", "country", "categoryId", "tags", "color")
_TV_SOURCE_FIELDS = ("url", "tvplus_slug", "futbol_slug", "zico_slug", "xuper_slug", "epic_slug",
                     "tvenvivo_slug", "cablevision_slug", "nuvio_slug")


def _public_tv_channel(channel):
    return {**{key: channel[key] for key in _TV_PUBLIC_FIELDS},
            "playable": any(channel.get(key) for key in _TV_SOURCE_FIELDS)}


def _public_tv_catalog(language):
    from streams import tv_health

    # Los que fallan a varios usuarios no se listan; su enlace directo sigue vivo.
    hidden = tv_health.hidden()
    return {"categories": [
        {"id": cat["id"], "label": cat["label"], "channels": [
            _public_tv_channel(channel) for channel in cat["channels"] if channel["id"] not in hidden
        ]}
        for cat in _tv_language_catalog(language)
    ]}


def _build_tv_catalog(language):
    if _env_flag("KINORA_TVPLUS_ENABLED"):
        from streams.tvplus_provider import refresh_catalog

        refresh_catalog()
    if language in ("all", "es"):
        from streams import pluto_tv

        pluto_tv.refresh_catalog()
    return _public_tv_catalog(language)


# La misma lista para todas las visitas: se arma como mucho una vez por minuto.
_TV_PAGE = SharedJson(_build_tv_catalog, keep=lambda data: data["categories"])
_TV_LISTED = {}


def _tv_listed(channel_id):
    """Canal tal como sale en la página, o None. Lee la copia ya armada: rehacer la
    lista puede esperar a fuentes lentas y dejaba el corazón varios segundos sin guardar."""
    prefix = channel_id.partition("-")[0]
    first = prefix if prefix in ("en", "intl") else "es"
    for language in sorted(("es", "en", "intl"), key=lambda name: name != first):
        etag, body = _TV_PAGE.get(language)
        known = _TV_LISTED.get(language)
        if not known or known[0] != etag:
            known = etag, {channel["id"]: channel for category in json.loads(gzip.decompress(body))["categories"]
                           for channel in category["channels"]}
            _TV_LISTED[language] = known
        if channel_id in known[1]:
            return known[1][channel_id]
    return None


def _tv_favorites(user_id):
    """Canales favoritos de la cuenta, de cualquier idioma, listos para la interfaz."""
    from streams.tv_favorites import channel_ids

    # Los que hoy no están (partido terminado, canal caído) siguen guardados por si vuelven.
    return [channel for channel in map(_tv_listed, channel_ids(user_id)) if channel]


def _tv_channel_id_ok(value):
    """Los ids de algunas fuentes llevan espacios, «&» o «☆»: decide el catálogo, no el alfabeto."""
    return 0 < len(value) <= 160 and value.isprintable()


def _tv_find(value):
    wanted = _slugify(value)
    if not wanted:
        return None
    prefix = wanted.partition("-")[0]
    language = prefix if prefix in {"en", "intl"} else "es"
    similar = None
    for catalog in ((language, "en") if language == "es" else (language,)):
        for channel in _tv_channels(catalog):
            if channel["id"] == value:
                return channel
            if not similar and (channel["slug"] == wanted or _slugify(channel["id"]) == wanted):
                similar = channel
        if similar:
            return similar
    return None


def _tv_seo(parts, base):
    """SEO de /tv y /tv/<canal>."""
    if len(parts) == 1:
        total = sum(len(_tv_channels(language)) for language in _TV_FILES)
        base.update(
            {
                "title": f"TV en vivo — {SITE_NAME}",
                "description": (
                    "Deportes, caricaturas, novelas, noticias y cine en vivo. "
                    f"{total} canales ordenados por categoría en {SITE_NAME}."
                ),
                "canonical": f"{SITE_URL}/tv",
            }
        )
        return base
    channel = _tv_find(parts[1])
    if not channel:
        base["robots"] = "noindex, follow"
        base["title"] = f"{parts[1].replace('-', ' ').title()} — {SITE_NAME}"
        base["canonical"] = f"{SITE_URL}/tv/{parts[1]}"
        return base
    image = f"{SITE_URL}/og/channel/{quote(channel['id'], safe='')}.png"
    url = f"{SITE_URL}/tv/{channel['slug']}"
    base.update(
        {
            "title": f"{channel['name']} en vivo — {SITE_NAME}",
            "description": (
                f"Mira {channel['name']} en vivo ({channel['category']}) en {SITE_NAME}: "
                "canales de TV gratis, sin instalar nada."
            ),
            "canonical": url,
            "image": image,
            "jsonld": {
                "@context": "https://schema.org",
                "@type": "TelevisionChannel",
                "name": channel["name"],
                "url": url,
                "image": image,
                **({"inLanguage": channel["language"]} if channel["language"] != "intl" else {}),
                "broadcastDisplayName": channel["name"],
            },
            "breadcrumb": [
                {"@type": "ListItem", "position": 1, "name": "Inicio", "item": f"{SITE_URL}/"},
                {"@type": "ListItem", "position": 2, "name": "TV", "item": f"{SITE_URL}/tv"},
                {"@type": "ListItem", "position": 3, "name": channel["name"], "item": url},
            ],
        }
    )
    return base


from web.og import (  # noqa: E402  (portadas OG, ver web/og.py)
    _OG_CACHE, _OG_CACHE_LOCK, _OG_SIZE, _OG_TTL, _OG_UA,
    _og_brand_layer, _og_channel_image, _og_cover, _og_download, _og_encode,
    _og_fallback_png, _og_font, _og_logo_path,
)


def _og_title_image(media: str, tmdb_id: int) -> bytes:
    """Portada del título con la marca Kinora arriba a la izquierda."""
    from PIL import Image

    base = "tv" if media == "tv" else "movie"
    data = tmdb(f"{base}/{tmdb_id}")
    path = data.get("backdrop_path") or data.get("poster_path")
    if not path:
        raise RuntimeError("sin imagen")
    raw = _og_download(f"https://image.tmdb.org/t/p/w1280{path}")
    canvas = _og_cover(Image.open(io.BytesIO(raw)).convert("RGB"), _OG_SIZE).convert("RGBA")
    canvas = Image.alpha_composite(canvas, Image.new("RGBA", _OG_SIZE, (2, 8, 26, 70)))
    canvas = Image.alpha_composite(canvas, _og_brand_layer(_OG_SIZE))
    return _og_encode(canvas)



class Handler(SimpleHTTPRequestHandler):

    # Silenciar ruido de scanners (/.env, /wp-*, terraform, etc.)
    _QUIET_404 = (
        ".env", ".git", "wp-", "phpinfo", "phpmyadmin", "actuator",
        "terraform", "docker-compose", "serverless", "aws.yml", "aws.yaml",
        "credentials", "config.json", ".aws", "symfony", "cgi-bin",
        "admin/", "debug", "actuator", "vendor/", "node_modules",
    )

    def log_message(self, fmt, *args):
        try:
            msg = fmt % args if args else str(fmt)
        except Exception:
            msg = str(fmt)
        # 404 de paths típicos de bots → no loguear
        if "404" in msg:
            path = (self.path or "").split("?", 1)[0].lower()
            if any(x in path for x in self._QUIET_404):
                return
            if path.count("/") > 3 and not path.startswith("/api/") and not path.startswith("/assets/"):
                # rutas raras profundas
                return
        return super().log_message(fmt, *args)

    def log_request(self, code="-", size="-"):
        if _env_flag("KINORA_LOG_ERRORS_ONLY", "0") and str(int(code) if isinstance(code, int) else code) < "400":
            return
        # Los parámetros de enlaces y callbacks pueden contener credenciales efímeras.
        self.log_message('"%s %s %s" %s %s', self.command, urlparse(self.path).path, self.request_version, code, size)

    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(DIST), **k)

    def parse_request(self):
        self._access_denied = False
        self._ban_check_unavailable = False
        self._media_document = False
        self._file_cache = ""
        if not super().parse_request():
            return False
        if _env_flag("KINORA_REQUIRE_TRUSTED_PROXY", "0") and not self._proxy_client_ip():
            self._access_denied = True
            self.send_error(403)
            return False
        if self._reject_public_host():
            return False
        if self._ip_ban_reject():
            status = 503 if self._ban_check_unavailable else 403
            if _request_url(self.path).path.startswith("/api/") and self.command != "HEAD":
                self.send_json(status, {"ok": False, "error": "unavailable" if status == 503 else "ip_banned"})
            else:
                self._access_denied = True
                self.send_error(status, "Servicio temporalmente no disponible" if status == 503 else "Acceso bloqueado")
            return False
        return True

    def send_head(self):
        """SPA: una ruta como /peliculas o /series/dune sirve index.html.

        Sin esto, recargar una ficha devolvía 404 y el flujo se perdía. Cuando
        es una ficha o un listado se reescriben antes las etiquetas SEO, para
        que el crawler (y el preview de los enlaces) vea el título correcto.
        """
        path = unquote(urlparse(self.path).path)
        if not path.startswith("/") or "\\" in path or any(ord(char) < 32 for char in path):
            return self.send_error(404)
        root = Path(self.directory).resolve()
        # El iframe público de la API aterriza aquí: página mínima con el reproductor real.
        if path == "/embed" or path.startswith("/embed/"):
            embed = root / "embed.html"
            if embed.is_symlink() or not embed.is_file():
                return self.send_error(404)
            raw = embed.read_bytes()
            self._media_document = True
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "private, no-store")
            self.end_headers()
            return io.BytesIO(raw)
        if path == "/sitemap.xml":
            xml = None
            try:
                xml = sitemap_document()
            except Exception as exc:  # noqa: BLE001
                print(f"[sitemap] {type(exc).__name__}", flush=True)
            if xml:
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(xml)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                return io.BytesIO(xml)
        if path == "/":
            # La portada también lleva el HTML previo con enlaces a fichas.
            index = root / "index.html"
            rendered = None
            if index.is_file() and not index.is_symlink():
                try:
                    rendered = _render_index("/")
                except Exception as exc:  # noqa: BLE001
                    print(f"[seo] fallo al renderizar: {type(exc).__name__}", flush=True)
            if rendered:
                self._media_document = True
                raw = rendered.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "private, no-store")
                self.end_headers()
                return io.BytesIO(raw)
            self.path = path = "/index.html"
        if _is_public_asset(path):
            try:
                target = Path(self.translate_path(self.path)).resolve()
            except (OSError, RuntimeError):
                return self.send_error(404)
            if (
                target.is_relative_to(root)
                and _is_public_asset("/" + target.relative_to(root).as_posix())
                and target.is_file()
            ):
                self._media_document = path == "/index.html"
                if path.startswith(("/assets/", "/achievements/")):
                    self._file_cache = (
                        "public, max-age=31536000, immutable" if _HASHED_ASSET.fullmatch(path)
                        else "public, max-age=86400"
                    )
                return self._brotli_copy(path, target) or super().send_head()
            return self.send_error(404)

        parts = path.strip("/").split("/")
        if parts[0] in _STATIC_PREFIXES or any(part.startswith(".") for part in parts) or "." in parts[-1]:
            return self.send_error(404)
        # La SPA usa el index público. Evita que un alias de filesystem cambie su origen.
        index = root / "index.html"
        if index.is_symlink() or not index.is_file():
            return self.send_error(404)
        self._media_document = True
        rendered = None
        try:
            rendered = _render_index(path)
        except Exception as exc:  # noqa: BLE001
            print(f"[seo] fallo al renderizar: {type(exc).__name__}", flush=True)
        if not rendered:
            self.path = "/index.html"
            return super().send_head()
        raw = rendered.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "private, no-store")
        self.end_headers()
        return io.BytesIO(raw)

    def _brotli_copy(self, path, target):
        """El JS o CSS que `scripts/brotli-assets.mjs` dejó comprimido al compilar, o None."""
        if not _HASHED_ASSET.fullmatch(path) or not _TAKES_BROTLI.search(self.headers.get("Accept-Encoding") or ""):
            return None
        try:
            body = open(f"{target}.br", "rb")
        except OSError:
            return None
        info = os.fstat(body.fileno())
        self.send_response(200)
        self.send_header("Content-Type", self.guess_type(str(target)))
        self.send_header("Content-Encoding", "br")
        self.send_header("Content-Length", str(info.st_size))
        self.send_header("Last-Modified", self.date_time_string(info.st_mtime))
        self.end_headers()
        return body

    # Ocultar la versión de Python en el header Server.
    server_version = "Kinora"
    sys_version = ""

    def send_response(self, code, message=None):
        super().send_response(code, message)
        # Solo si el archivo se entrega: un 404 guardado un año dejaría la página rota.
        cache, self._file_cache = getattr(self, "_file_cache", ""), ""
        if cache and code in (200, 304):
            self.send_header("Cache-Control", cache)
            if "immutable" in cache:
                # El mismo archivo sale con o sin Brotli: que nadie guarde uno por el otro.
                self.send_header("Vary", "Accept-Encoding")

    def end_headers(self):
        if getattr(self, "_media_document", False):
            self._media_document = False
            if (getattr(self, "command", "") == "GET" and not self._local_preview()
                    and self._issues_visit_cookie() and not self._external_worker()):
                from streams.playback_access import document_visit_cookie

                raw_path = urlparse(self.path).path
                is_embed = raw_path == "/embed" or raw_path.startswith("/embed/")
                cookie = document_visit_cookie(
                    self.headers, ip=self._client_ip(), origin=self._media_target(), embed=is_embed
                )
                if cookie:
                    self.send_header("Set-Cookie", cookie)
        if (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https":
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        path = _request_url(self.path).path
        if (getattr(self, "_access_denied", False)
                or (path in _PUBLIC_FILES and path.endswith(".html") and path != "/auth/desktop.html")):
            self.send_header("Cache-Control", "private, no-store")
        elif path in ("/motor/proveedores.json", "/motor/proveedores-tv.json"):
            self.send_header("Cache-Control", "no-store")
        if path in _MEDIA_START_PATHS or path in _MEDIA_PROXY_PATHS or path in (_MEDIA_BOOTSTRAP, _MEDIA_VERIFY, _MEDIA_FEEDBACK, _MEDIA_RENEW, "/api/subs/download"):
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Vary", "Origin")
            origin = self.headers.get("Origin")
            if origin and origin == self._media_origin():
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Credentials", "true")
        if path == _CAST_MEDIA:
            # Lo lee el receptor de Google Cast desde otro origen y sin cookies: el
            # permiso va en el enlace (ver playback_access.issue_cast).
            self.send_header("Cross-Origin-Resource-Policy", "cross-origin")
            self.send_header("Access-Control-Allow-Origin", "*")
        frames = "'self'"
        raw_path = urlparse(self.path).path
        is_embed = raw_path == "/embed" or raw_path.startswith("/embed/")
        if raw_path == "/auth/desktop.html":
            frames = "'none'"
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
        elif is_embed:
            # El embed se inserta en páginas de terceros; sin X-Frame-Options.
            frames = "*"
        else:
            self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Content-Security-Policy", f"object-src 'none'; base-uri 'none'; frame-ancestors {frames}")
        super().end_headers()

    def send_json(self, code, body, headers=None):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        path = _request_url(self.path).path
        sensitive = path.startswith(
            ("/api/stream", "/api/tv/play", "/api/cast", "/api/prefetch", "/api/providers", "/api/subs", "/api/room", "/api/chat", "/api/social",
             "/api/site/", "/api/events", "/api/feedback", "/api/admin/", "/api/mod/")
        ) or path in ("/_kinora/local-preview", "/api/session", _MEDIA_BOOTSTRAP, _MEDIA_VERIFY, "/api/comments", "/api/notifications", "/api/settings", "/api/progress", "/api/saved", "/api/home/recommendations",
                      "/api/app-downloads", "/api/admin/app-downloads", *_DESKTOP_AUTH_LIMITS, *_REMOTE_LIMITS)
        # El catálogo cambia según la cuenta: con sesión abierta el modo
        # cristiano recorta filas, y una copia pública en caché se le servía
        # igual al que acababa de activarlo. Con cookie, nada se reutiliza.
        personalized = code < 400 and bool(self._session_user())
        if personalized:
            sensitive = True
        self.send_header(
            "Cache-Control",
            "private, no-store" if personalized else (
                "no-store" if sensitive or code >= 400
                # Una caché compartida (Cloudflare) se saltaría la cookie de visita.
                else "private, max-age=60" if path in _WEB_ONLY_API else "public, max-age=60"
            ),
        )
        if personalized:
            self.send_header("Vary", "Cookie")
        if path in ("/api/session", "/api/providers") or path.startswith(("/api/admin/", "/api/mod/", "/api/feedback")):
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self._write_raw(raw)

    def send_shared_json(self, etag, body):
        """Respuesta de `SharedJson`; 304 si el navegador ya la tiene."""
        known = [tag.strip().removeprefix("W/") for tag in (self.headers.get("If-None-Match") or "").split(",")]
        unchanged = etag in known
        packed = "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
        self.send_response(304 if unchanged else 200)
        self.send_header("ETag", etag)
        # `private`: una caché compartida (Cloudflare) se saltaría la cookie de visita.
        self.send_header("Cache-Control", "private, max-age=60, stale-while-revalidate=600")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        if unchanged:
            return self.end_headers()
        if packed:
            self.send_header("Content-Encoding", "gzip")
        else:
            body = gzip.decompress(body)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_raw(body)

    def _write_raw(self, raw: bytes) -> bool:
        """Escribe el cuerpo tolerando que el cliente ya se haya ido.

        El chat usa long-polling: al cerrar la sala o salir de la ficha el
        navegador corta la conexión mientras el evento viaja, y `wfile.write`
        lanzaba BrokenPipeError dentro del hilo del servidor. Es una salida
        normal, no un fallo, así que se ignora sin ruido en el log.
        """
        try:
            self.wfile.write(raw)
            return True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            self.close_connection = True
            return False

    def send_rate_limited(self, retry: int = 60):
        raw = json.dumps({"ok": False, "error": "rate_limit"}).encode()
        self.send_response(429)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Retry-After", str(int(retry)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_raw(raw)

    def _proxy_client_ip(self) -> str:
        # Solo el proxy local puede proporcionar la dirección del visitante.
        peer = (self.client_address or ("",))[0]
        if peer not in ("127.0.0.1", "::1"):
            return ""
        forwarded = (self.headers.get("X-Real-IP") or "").strip()
        if "%" in forwarded:
            return ""
        try:
            return str(ip_address(forwarded))
        except ValueError:
            return ""

    def _client_ip(self) -> str:
        return self._proxy_client_ip() or (self.client_address or ("",))[0]

    def _direct_local(self) -> bool:
        """Petición hecha en la propia VM (Vite en desarrollo), sin pasar por nginx."""
        peer = (self.client_address or ("",))[0]
        if peer not in ("127.0.0.1", "::1"):
            return False
        return not any(
            self.headers.get(name) for name in ("X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP")
        )

    def _local_preview(self) -> bool:
        try:
            host = urlparse("//" + (self.headers.get("Host") or "")).hostname
        except ValueError:
            return False
        return host in ("localhost", "127.0.0.1", "::1") and (
            self._direct_local() or _env_flag("KINORA_LOCAL_PREVIEW", "0")
        )

    def _reject_public_host(self) -> bool:
        if not _env_flag("KINORA_PUBLIC_HOST_ONLY", "0"):
            return False
        canonical = urlparse(SITE_URL)
        if (self.headers.get("Host") or "").lower() == canonical.netloc or self._local_preview():
            return False
        path = urlparse(self.path).path
        if (self.command in ("GET", "HEAD") and path.startswith("/") and not path.startswith("//")
                and not path.startswith(("/api/", "/assets/", "/ws/"))):
            self.send_response(308)
            self.send_header("Location", SITE_URL + quote(path, safe="/%:@!$&'()*+,;=-._~"))
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        else:
            self.send_error(421)
        return True

    def _playback_budget(self) -> bool:
        from streams.playback_access import browser_id, client_network

        bridge = self._activity_bridge()
        if bridge:
            # Todo el puente sale por una IP: el presupuesto va por usuario de Discord.
            return _RL.allow(f"media-start:{bridge}", 12)
        ip = self._client_ip()
        if not _RL.allow(f"media-network:{client_network(ip)}", 24):
            return False
        browser = browser_id(self.headers, ip=ip)
        return not browser or _RL.allow(f"media-start:{browser}", 12)

    def _media_target(self):
        from streams.playback_access import request_origin

        scheme = "http" if self._local_preview() and not self._cookie_secure() else "https"
        target = request_origin(f"{scheme}://{self.headers.get('Host', '')}")
        if self._local_preview() and target:
            return target
        raw = (os.environ.get("KINORA_ORIGINS") or "").replace(";", ",")
        origins = {request_origin(SITE_URL)}
        for value in raw.split(","):
            value = value.strip()
            if value:
                origins.add(request_origin(value if "://" in value else "https://" + value))
        return target if target.startswith("https://") and target in origins else ""

    def _media_origin(self, *, allow_native=False):
        from streams.playback_access import request_origin

        target = self._media_target()
        if not target:
            return ""
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site in ("cross-site", "same-site"):
            return ""
        provided = False
        for header in ("Origin", "Referer"):
            value = self.headers.get(header)
            if value is None:
                continue
            actual = request_origin(value, referer=header == "Referer")
            if actual != target:
                if not (self._local_preview() and urlparse(actual).hostname in ("localhost", "127.0.0.1", "::1")):
                    return ""
            provided = True
        if provided or site == "same-origin" or self._local_preview():
            return target
        return target if allow_native and _env_flag("KINORA_MEDIA_ALLOW_HEADERLESS", "0") else ""

    def _trusted_hosts(self):
        hosts = set()
        raw = (os.environ.get("KINORA_ORIGINS") or "").replace(";", ",")
        for part in raw.split(","):
            part = part.strip().lower()
            if not part:
                continue
            h = urlparse(part).netloc.lower() if "://" in part else part
            if h:
                hosts.add(h)
        h = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        if h:
            hosts.add(h)
            hosts.add("www." + h)
        return hosts

    def _external_worker(self) -> bool:
        worker_zone = (self.headers.get("CF-Worker") or "").strip().lower()
        return bool(worker_zone and worker_zone != urlparse(SITE_URL).hostname
                    and _env_flag("KINORA_BLOCK_MEDIA_WORKERS"))

    def _activity_bridge(self) -> str:
        """Usuario (`discord:<id>`) si la petición viene del puente de la Discord Activity.

        El puente ("kinora bot") ya verificó al usuario con Discord y se identifica con
        KINORA_SERVICE_TOKEN; solo él se salta los filtros pensados para el navegador
        (cookie de visita, User-Agent, Client Hints). Sin la variable queda desactivado.
        """
        expected = (os.environ.get("KINORA_SERVICE_TOKEN") or "").strip()
        headers = getattr(self, "headers", None)
        if len(expected) < 32 or headers is None:
            return ""
        given = (headers.get("X-Kinora-Service") or "").strip()
        if not given or not hmac.compare_digest(expected.encode(), given.encode()):
            return ""
        user = (headers.get("X-Kinora-User") or "").strip()
        if not re.fullmatch(r"discord:\d{1,20}", user):
            return ""
        # Solo los servidores de Discord autorizados (lista vacía = sin restricción).
        guilds = {g.strip() for g in (os.environ.get("KINORA_ACTIVITY_GUILDS") or "").split(",") if g.strip()}
        guild = (headers.get("X-Kinora-Guild") or "").strip()
        if guilds and guild not in guilds:
            return ""
        return user

    def _issues_visit_cookie(self) -> bool:
        return _env_flag("KINORA_MEDIA_REQUIRE_WEB_VISIT") or _env_flag("KINORA_API_REQUIRE_WEB_VISIT")

    def _embed_request(self) -> bool:
        """¿La petición sale del reproductor /embed/ (iframe de terceros)?"""
        if (self.headers.get("X-Kinora-Embed") or "").strip() == "1":
            return True
        ref = urlparse(self.headers.get("Referer") or "").path
        return ref == "/embed" or ref.startswith("/embed/")

    def _web_only_reject(self, path: str) -> str:
        """Motivo de rechazo para las API de la web, o "" si pasa."""
        if path not in _WEB_ONLY_API or self._local_preview() or self._direct_local() or self._activity_bridge():
            return ""
        ua = (self.headers.get("User-Agent") or "").lower()
        if any(bot in ua for bot in _BOT_ALLOW):
            return ""
        if _env_flag("KINORA_API_REQUIRE_CLIENT_HINTS") and _missing_client_hints(self.headers):
            global _HINTS_LOGGED_AT
            if time.time() - _HINTS_LOGGED_AT > 60:  # un aviso por minuto para vigilar falsos positivos
                _HINTS_LOGGED_AT = time.time()
                print(f"[guard] sin client hints {path} ua={ua[:120]!r}", flush=True)
            return "forbidden"
        if not _env_flag("KINORA_API_REQUIRE_WEB_VISIT") or self._session_user():
            return ""
        from streams.playback_access import has_document_visit

        if has_document_visit(self.headers, ip=self._client_ip(), origin=self._media_target()):
            return ""
        return "visit_required"

    def _guest_media_visit(self, origin: str) -> bool:
        if self._local_preview() or self._activity_bridge() or not _env_flag("KINORA_MEDIA_REQUIRE_WEB_VISIT"):
            return True
        from streams.playback_access import has_document_visit

        return has_document_visit(self.headers, ip=self._client_ip(), origin=origin)

    def _scrape_reject(self) -> bool:
        """Rechaza solicitudes ajenas a los flujos de la web."""
        if self._activity_bridge():
            return False
        path = _request_url(self.path).path
        if path in _WORKER_RESTRICTED_PATHS and self._external_worker():
            return True
        ua = (self.headers.get("User-Agent") or "").strip()
        low = ua.lower()
        if _env_flag("KINORA_BLOCK_BOTS", "1"):
            if any(g in low for g in _BOT_ALLOW):
                pass
            elif not low and path.startswith("/api/"):
                return True
            elif any(b in low for b in _BOT_UA):
                return True
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if site == "cross-site":
            return True
        # En local (Vite en :5173 → proxy :8000) no aplicar chequeo de origen.
        if self._direct_local():
            return False
        allowed = self._trusted_hosts()
        for hdr in ("Origin", "Referer"):
            val = self.headers.get(hdr)
            if not val:
                continue
            try:
                h = urlparse(val).netloc.lower()
            except Exception:
                h = ""
            if h and h not in allowed:
                return True
        return False

    def _admin_ok(self) -> bool:
        expected = (os.environ.get("KINORA_ADMIN_TOKEN") or "").strip()
        if not expected:
            return False
        got = (self.headers.get("X-Kinora-Admin") or "").strip()
        try:
            return hmac.compare_digest(got.encode(), expected.encode())
        except Exception:
            return False

    def _admin_user(self):
        """Cuenta con permiso de administracion, o None."""
        if self._admin_ok():
            return {"id": "admin-token"}
        user = self._session_user()
        if not user:
            return None
        from streams.comments import is_admin

        return user if is_admin(str(user.get("id") or "")) else None

    def _ip_ban_reject(self) -> bool:
        """Sólo la credencial operativa del servidor permite recuperar la moderación."""
        if _request_url(self.path).path.startswith("/api/admin/") and self._admin_ok():
            return False
        try:
            from streams.admin import ip_banned

            return bool(ip_banned(self._client_ip()))
        except (OSError, sqlite3.Error):
            self._ban_check_unavailable = True
            return True

    def _mod_ok(self) -> bool:
        if self._admin_ok():
            return True
        user = self._session_user()
        if not user:
            return False
        from streams.comments import is_admin

        return is_admin(str(user.get("id") or ""))

    @staticmethod
    def _celebrate_full_room(result):
        """Sala de «Ver con amigos» llena: logro para todas las cuentas presentes."""
        full = result.pop("full_house", None) if isinstance(result, dict) else None
        if not full:
            return
        try:
            from streams.comments import unlock_achievements

            unlock_achievements(full, "full_room")
        except (OSError, sqlite3.Error):
            pass

    # ── Amigos y chat global (streams/social.py) ───────────────────────
    _SOCIAL_POST_LIMITS = {
        "/api/social/request": 20,
        "/api/social/respond": 60,
        "/api/social/cancel": 30,
        "/api/social/remove": 20,
        "/api/social/send": 90,
        "/api/social/react": 120,
        "/api/social/read": 240,
        "/api/social/delete": 40,
        "/api/social/report": 20,
        "/api/social/mute": 30,
    }

    def _social_get(self, path, p):
        from streams import social

        if path not in ("/api/social/state", "/api/social/messages", "/api/social/wait"):
            return self.send_json(404, {"ok": False, "error": "not_found"})
        if self._scrape_reject():
            return self.send_json(403, {"ok": False, "error": "forbidden"})
        user = self._session_user()
        if not user:
            return self.send_json(401, {"ok": False, "error": "auth_required"})
        uid = user["id"]
        try:
            if path == "/api/social/wait":
                if not _RL.allow(f"social-wait:{uid}", 120):
                    return self.send_rate_limited()
                result = social.wait(uid, p.get("v"), want_global=p.get("g") == "1")
                return self.send_json(200 if result.get("ok") else 429, result)
            if not _RL.allow(f"social-read:{uid}", 240):
                return self.send_rate_limited()
            if path == "/api/social/state":
                return self.send_json(200, social.state(uid))
            result = social.messages(uid, p.get("with"), p.get("before"))
            return self.send_json(200 if result.get("ok") else 404, result)
        except (OSError, sqlite3.Error) as exc:
            print(f"[social] {path} {type(exc).__name__}", flush=True)
            return self.send_json(503, {"ok": False, "error": "unavailable"})

    def _social_post(self, path):
        from streams import social

        limit = self._SOCIAL_POST_LIMITS.get(path)
        if not limit:
            return self.send_json(404, {"ok": False, "error": "not_found"})
        if self._scrape_reject() or not self._media_origin():
            return self.send_json(403, {"ok": False, "error": "forbidden"})
        user = self._session_user()
        if not user:
            return self.send_json(401, {"ok": False, "error": "auth_required"})
        uid = user["id"]
        if not _RL.allow(f"{path}:{uid}", limit):
            return self.send_rate_limited()
        try:
            body = json.loads(self._read_body().decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            body = {}
        if not isinstance(body, dict):
            body = {}
        try:
            if path == "/api/social/request":
                result = social.send_request(uid, body.get("username"))
            elif path == "/api/social/respond":
                result = social.respond(uid, body.get("id"), body.get("accept"))
            elif path == "/api/social/cancel":
                result = social.cancel_request(uid, body.get("id"))
            elif path == "/api/social/remove":
                result = social.remove_friend(uid, body.get("key"))
            elif path == "/api/social/send":
                result = social.send(uid, body.get("to"), body.get("text"), body.get("gif"), body.get("reply_to"))
            elif path == "/api/social/react":
                result = social.react(uid, body.get("id"), body.get("emoji"))
            elif path == "/api/social/read":
                result = social.mark_read(uid, body.get("with"), body.get("id"))
            elif path == "/api/social/delete":
                result = social.delete(uid, body.get("id"))
            elif path == "/api/social/report":
                result = social.report(uid, body.get("id"))
            else:
                result = social.mute(uid, body.get("id"), body.get("minutes"))
        except (OSError, sqlite3.Error) as exc:
            print(f"[social] {path} {type(exc).__name__}", flush=True)
            return self.send_json(503, {"ok": False, "error": "unavailable"})
        if result.get("ok"):
            return self.send_json(200, result)
        error = result.get("error")
        code = {"auth_required": 401, "forbidden": 403, "banned": 403, "not_found": 404, "not_friends": 404,
                "slow_down": 429, "muted": 403}.get(error, 400)
        return self.send_json(code, result)

    def _social_gif(self, gif_id, size):
        """GIFs del chat servidos desde Kinora: GIPHY nunca ve la IP de quien mira."""
        if not _RL.allow(f"{self._client_ip()}:/api/sgif", 400):
            return self.send_rate_limited()
        data = _GIF_CACHE.get(f"{gif_id}/{size}")
        if data is None:
            try:
                import requests

                r = requests.get(f"https://media.giphy.com/media/{gif_id}/{size}.webp", timeout=8, stream=True)
                if r.status_code != 200 or "image" not in (r.headers.get("Content-Type") or ""):
                    return self.send_error(404)
                chunks, total = [], 0
                for chunk in r.iter_content(64 * 1024):
                    total += len(chunk)
                    if total > _GIF_MAX_BYTES:
                        return self.send_error(413)
                    chunks.append(chunk)
                data = b"".join(chunks)
            except Exception as exc:  # noqa: BLE001
                print(f"[sgif] {type(exc).__name__}", flush=True)
                return self.send_error(502)
            # Se sirve como image/webp: solo si de verdad lo es.
            if not (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
                return self.send_error(502)
            _GIF_CACHE.put(f"{gif_id}/{size}", data)
        self.send_response(200)
        self.send_header("Content-Type", "image/webp")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
        self.end_headers()
        self.wfile.write(data)
        return None

    def _session_user(self):
        """Perfil desde la cookie firmada; None si no hay sesión válida."""
        from streams.auth_session import read_cookie

        user = read_cookie(self)
        if user:
            try:
                from streams.admin import touch_ip

                touch_ip(str(user.get("id") or ""), self._client_ip())
            except Exception:
                pass
        return user

    def _viewer_settings(self):
        user = self._session_user()
        if not user:
            return None
        from streams.comments import get_settings

        return get_settings(user["id"])

    def _parental_enabled(self) -> bool:
        settings = self._viewer_settings()
        return bool(settings and settings.get("parental"))

    def _cookie_secure(self) -> bool:
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        try:
            host = urlparse("//" + (self.headers.get("Host") or "").strip()).hostname or ""
        except ValueError:
            return True
        return proto == "https" or host not in ("", "localhost", "127.0.0.1", "::1")

    def _read_body(self) -> bytes:
        """Cuerpo de un POST, venga con Content-Length o en *chunked*.

        Algunos proxies (el túnel de previsualización, nginx con buffering
        desactivado) reenvían el cuerpo troceado sin Content-Length. Leer solo
        la cabecera dejaba el JSON en `{}`: el chat entraba como invitado y
        los mensajes o los controles de la sala llegaban vacíos.
        """
        encoding = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in encoding:
            parts: list[bytes] = []
            total = 0
            while True:
                line = self.rfile.readline(65536)
                if not line:
                    break
                try:
                    size = int(line.split(b";")[0].strip() or b"0", 16)
                except ValueError:
                    break
                if size <= 0:
                    self.rfile.readline(65536)  # CRLF final
                    break
                # El tamaño lo declara el cliente: sin este tope un solo bloque
                # de 1 GB se leía entero en memoria antes de mirar el total.
                if total + size > 2_000_000:
                    self.close_connection = True
                    return b"{}"
                chunk = self.rfile.read(size)
                if not chunk:
                    break
                parts.append(chunk)
                total += len(chunk)
                self.rfile.readline(65536)  # CRLF del bloque
                if total > 2_000_000:
                    break
            return b"".join(parts) or b"{}"
        length = int(self.headers.get("Content-Length") or 0)
        if length > 2_000_000:
            self.close_connection = True
            return b"{}"
        return self.rfile.read(length) if length > 0 else b"{}"

    def send_error_json(self, e):
        # Sin esta traza el 502 llegaba al navegador y en el log no aparecia
        # nada: imposible saber si fue cuota, red o una ficha inexistente.
        print(
            f"[api] {getattr(self, 'command', '?')} {urlparse(self.path).path} -> "
            f"{type(e).__name__}" + (f" ({e.code})" if isinstance(e, HTTPError) else ""),
            flush=True,
        )
        if isinstance(e, HTTPError):
            if e.code == 404:
                return self.send_json(404, {"error": "TMDB no encontro ese titulo."})
            if e.code == 429:
                return self.send_json(
                    502, {"error": "TMDB esta limitando las consultas. Reintenta en unos segundos."}
                )
            return self.send_json(502, {"error": "El catálogo no está disponible ahora. Reintenta en unos segundos."})
        if isinstance(e, (URLError, TimeoutError)):
            return self.send_json(
                502, {"error": "TMDB no respondio a tiempo. Reintenta en unos segundos."}
            )
        return self.send_json(500, {"error": "No se pudo completar la solicitud."})

    def _serve_og(self, path: str):
        """Portada PNG para og:image (/og/title/<media>/<id>.png, /og/channel/<id>.png)."""
        parts = [unquote(piece) for piece in path.split("/") if piece]
        key = ""
        builder = None
        if len(parts) == 4 and parts[1] == "title":
            media = "tv" if parts[2] in ("tv", "serie", "series") else "movie"
            raw_id = re.sub(r"\.png$", "", parts[3], flags=re.IGNORECASE)
            if raw_id.isdigit():
                key = f"title:{media}:{raw_id}"
                builder = lambda: _og_title_image(media, int(raw_id))  # noqa: E731
        elif len(parts) == 3 and parts[1] in ("channel", "canal"):
            raw_id = re.sub(r"\.png$", "", parts[2], flags=re.IGNORECASE)
            channel = _tv_find(raw_id)
            if channel:
                key = f"channel:{channel['id']}"
                builder = lambda: _og_channel_image(channel)  # noqa: E731
        if not key or builder is None:
            return self.send_error(404)

        now = time.time()
        with _OG_CACHE_LOCK:
            hit = _OG_CACHE.get(key)
        if hit and now - hit[0] < _OG_TTL:
            png = hit[1]
        else:
            try:
                png = builder()
            except Exception as exc:  # noqa: BLE001
                print(f"[og] fallo {key}: {exc}", flush=True)
                png = _og_fallback_png()
            with _OG_CACHE_LOCK:
                _OG_CACHE.pop(key, None)
                _OG_CACHE[key] = (now, png)
                # Cada imagen pasa de 1 MB: el tope va por peso, no por cantidad.
                while len(_OG_CACHE) > 1 and sum(len(kept) for _, kept in _OG_CACHE.values()) > 24 * 1024 * 1024:
                    del _OG_CACHE[next(iter(_OG_CACHE))]

        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(png)))
        self.send_header("Cache-Control", "public, max-age=604800")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.end_headers()
        self._write_raw(png)

    def do_OPTIONS(self):
        origin = (self.headers.get("Origin") or "").strip()
        path = _request_url(self.path).path
        if path == _CAST_MEDIA:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
            return self.end_headers()
        media = path in _MEDIA_START_PATHS or path in _MEDIA_PROXY_PATHS or path == "/api/subs/download"
        allowed = bool(origin and origin == self._media_origin())
        self.send_response(204 if allowed else 403)
        self.send_header("Cache-Control", "no-store")
        if not media:
            self.send_header("Vary", "Origin")
        if allowed:
            if not media:
                self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS" if media else "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Range, Content-Type" if media else "Content-Type, X-Kinora-Admin")
        self.end_headers()

    def _turnstile_error(self, browser, ip, origin, user):
        from streams import media_turnstile

        if self._activity_bridge():
            return ""  # El puente ya verificó al usuario con Discord (OAuth).
        config = media_turnstile.configuration(user, media_turnstile.visitor_agent(self.headers))
        if config is not None and not all(config):
            return "media_turnstile_unavailable"
        values = dict(browser=browser, ip=ip, origin=origin, config=config)
        if config and not media_turnstile.verified(self.headers, **values):
            return media_turnstile.verify(self.headers, **values)
        return ""

    def _guest_title_allowed(self, user, browser, ip, origin, title, purpose="play"):
        """Cupo de títulos de un invitado; con sesión ya hay un tope por cuenta."""
        if user or self._activity_bridge() or self._local_preview():
            return True
        from streams import media_turnstile
        from streams.playback_access import allow_guest_title

        # Con el captcha apagado nadie puede verificarse: cupo completo para todos.
        config = media_turnstile.configuration(None)
        verified = not config or media_turnstile.verified(
            self.headers, browser=browser, ip=ip, origin=origin, config=config)
        return allow_guest_title(ip, title, verified=verified, purpose=purpose)

    def _prefetch_verified(self, user, browser, ip, origin):
        """Adelantar una búsqueda cuesta lo mismo que reproducir: exige la misma verificación."""
        from streams import media_turnstile

        if self._activity_bridge() or self._local_preview():
            return True
        config = media_turnstile.configuration(user, media_turnstile.visitor_agent(self.headers))
        return not config or all(config) and media_turnstile.verified(
            self.headers, browser=browser, ip=ip, origin=origin, config=config)

    def _cast_start(self):
        """Cambia el permiso del navegador por un enlace que la TV puede abrir sola."""
        from streams.playback_access import CAST_PATH, browser_request, client_network, issue_cast, subtitles_allowed

        origin = self._media_origin()
        if self._scrape_reject() or not browser_request(self.headers, origin, local=self._local_preview()):
            return self.send_json(403, {"ok": False, "error": "media_browser"})
        ip = self._client_ip()
        if not _RL.allow(f"{_CAST_START}:{client_network(ip)}", 12):
            return self.send_rate_limited()
        try:
            body = json.loads(self._read_body().decode("utf-8") or "{}")
            grant, slot = str(body["p"]), int(body["k"])
            subtitle = int(body.get("sub") or 0)
        except (AttributeError, KeyError, TypeError, ValueError):
            return self.send_json(400, {"ok": False, "error": "invalid_cast"})
        if not 0 <= subtitle < 10**12:
            return self.send_json(400, {"ok": False, "error": "invalid_cast"})
        if subtitle and not subtitles_allowed(self.headers, ip=ip):
            subtitle = 0
        token = issue_cast(self.headers, ip=ip, origin=origin, grant=grant, slot=slot, subtitle=subtitle)
        if not token:
            return self.send_json(403, {"ok": False, "error": "playback_expired"})
        base = f"{origin}{CAST_PATH}?p={token}"
        return self.send_json(200, {"ok": True, "url": f"{base}&k=0",
                                    "subtitles": f"{base}&sub=1" if subtitle else ""})

    def _cast_media(self, query):
        """Listas, segmentos y subtítulos que pide la TV."""
        if self._external_worker():
            return self.send_json(403, {"ok": False, "error": "forbidden"})
        if "sub" not in query:
            from streams.hls_local import handle_hls

            return handle_hls(self, query, cast=True)
        from streams.playback_access import cast_subtitle
        from streams.subtitles import download_sub

        file_id = cast_subtitle(query.get("p", ""), ip=self._client_ip())
        if not file_id:
            return self.send_json(403, {"ok": False, "error": "playback_expired"})
        result = download_sub(file_id)
        if not result.get("ok"):
            return self.send_json(502, {"ok": False, "error": "subtitles_unavailable"})
        raw = (result.get("vtt") or "").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/vtt; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "private, no-store")
        self.end_headers()
        self._write_raw(raw)

    def _site_verify(self):
        """Turnstile una sola vez al entrar: deja la cookie que acepta el reproductor."""
        from streams import media_turnstile

        origin = self._media_origin()
        if self._scrape_reject() or not origin:
            return self.send_json(403, {"ok": False, "error": "site_origin"})
        if not _RL.allow(f"site-verify:{self._client_ip()}", 20):
            return self.send_rate_limited()
        config = media_turnstile.site_configuration(media_turnstile.visitor_agent(self.headers))
        if not config:
            return self.send_json(200, {"ok": True})
        if not all(config):
            return self.send_json(503, {"ok": False, "error": "site_turnstile_unavailable"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(max(length, 0), 4096)) or b"{}")
        except (ValueError, OSError):
            body = {}
        error = media_turnstile.site_verify(body.get("token") if isinstance(body, dict) else "", origin, config)
        if error:
            return self.send_json(503 if error.endswith("_unavailable") else 403, {"ok": False, "error": error})
        cookie = media_turnstile.site_cookie(
            origin, secure=self._cookie_secure(), embed=self._embed_request()
        )
        return self.send_json(200, {"ok": True}, headers={"Set-Cookie": cookie})

    def _media_control(self, path):
        from streams import direct_routes
        from streams.playback_access import browser_id, browser_request, client_network, consume_challenge

        origin = self._media_origin()
        if self._scrape_reject() or not browser_request(self.headers, origin, local=self._local_preview()):
            return self.send_json(403, {"ok": False, "error": "media_browser"})
        ip = self._client_ip()
        browser = browser_id(self.headers, ip=ip)
        if not browser:
            return self.send_json(401, {"ok": False, "error": "media_session"})
        if not _RL.allow(f"{path}:{client_network(ip)}", 12 if path == _MEDIA_RENEW else 30):
            return self.send_rate_limited()
        if path == _MEDIA_RENEW:
            return self._renew_direct_backup(browser, ip, origin)
        if path == _MEDIA_STARTED:
            from streams import play_stats

            play_stats.record((self._session_user() or {}).get("id", ""), browser)
            return self.send_json(200, {"ok": True})
        if path == _TV_REPORT:
            return self._tv_report(client_network(ip))
        if path == _MEDIA_VERIFY:
            user = self._session_user()
            if not user or not consume_challenge(self.headers, browser=browser, ip=ip, origin=origin):
                return self.send_json(403, {"ok": False, "error": "media_challenge"})
            error = self._turnstile_error(browser, ip, origin, user)
            if error:
                return self.send_json(503 if error.endswith("_unavailable") else 403, {"ok": False, "error": error})
            from streams.playback_access import allow_subtitles

            # Con el motor local el video no pasa por /api/stream: con cuenta y la misma
            # comprobación que allí se pide, también puede buscar subtítulos.
            allow_subtitles(self.headers, ip=ip)
        else:
            ticket = self.headers.get("X-Kinora-Route", "")
            played = self.headers.get("X-Kinora-Played", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{24}", ticket) or played not in ("0", "1"):
                return self.send_json(400, {"ok": False, "error": "invalid_feedback"})
            if not direct_routes.record(ticket, played == "1", browser=browser, ip=ip, origin=origin):
                return self.send_json(403, {"ok": False, "error": "invalid_feedback"})
        return self.send_json(200, {"ok": True})

    def _tv_report(self, network):
        """El reproductor cuenta si el canal cargó. Solo vale si se le entregó señal."""
        from streams import tv_health

        value = unquote(self.headers.get("X-Kinora-Channel", ""))
        played = self.headers.get("X-Kinora-Played", "")
        if not _tv_channel_id_ok(value) or played not in ("0", "1"):
            return self.send_json(400, {"ok": False, "error": "invalid_report"})
        channel = _tv_find(value)
        if channel and tv_health.was_opened(channel["id"], network):
            if played == "1":
                tv_health.worked(channel["id"])
            else:
                tv_health.failed(channel["id"], network, (self._session_user() or {}).get("id", ""),
                                 event=channel["categoryId"] == "partidos")
        return self.send_json(200, {"ok": True})

    def _renew_direct_backup(self, browser, ip, origin):
        from streams import backup_links, direct_routes
        from streams.playback_access import renewal_binding
        from streams.service import refresh_direct_backup

        if not _env_flag("KINORA_MEDIA_DIRECT_ONLY", "0") or not _env_flag("KINORA_MEDIA_BACKUP_RENEWAL"):
            return self.send_json(404, {"ok": False, "error": "not_found"})
        ticket = self.headers.get("X-Kinora-Backup", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{24}", ticket):
            return self.send_json(400, {"ok": False, "error": "invalid_backup"})
        user = self._session_user()
        binding = renewal_binding(self.headers, browser=browser, ip=ip, origin=origin, user_id=(user or {}).get("id", ""))
        permission, code = backup_links.claim(ticket, binding)
        if permission is None:
            return self.send_json(code, {"ok": False, "error": "backup_unavailable"})
        selected = None
        try:
            sources = refresh_direct_backup(permission.provider, permission.params)
            by_url = {}
            for stream in sources:
                url = stream["url"]
                if not _direct_source_url(url) or urlsplit(url).hostname == permission.primary_host:
                    continue
                if (stream.get("audio") or "") != permission.audio:
                    continue
                expires = backup_links.expiry(url)
                if expires is not None and expires <= max(time.time() + 2, permission.expires or 0):
                    continue
                by_url[url] = stream
            result = direct_routes.rank_urls(by_url, ip)
            if result:
                selected = by_url[result[0]]
        except Exception as exc:
            print(f"[stream] renovación de respaldo: {type(exc).__name__}", flush=True)
        finally:
            renewal = backup_links.finish(ticket, permission, url=selected["url"] if selected else None)
        if selected is None:
            return self.send_json(503, {"ok": False, "renewal": renewal, "error": "backup_unavailable"})
        payload = _public_stream_payload({"ok": True, "streams": [selected]}, "", direct_only=True)
        source = payload["streams"][0]
        source["feedback"] = direct_routes.issue(
            source["url"], browser=browser, ip=ip, origin=origin, provider=permission.provider,
        )
        payload["renewal"] = renewal
        return self.send_json(200, payload)

    def _direct_playback_race(self, params, *, browser, ip, origin, user_id="", direct_only=False, content=""):
        from streams import backup_links, direct_routes, resolve_stream
        from streams.playback_access import renewal_binding
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "private, no-store, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.close_connection = True
        self.end_headers()
        sent_providers = list(params.get("exclude") or ())
        primary_host = ""
        binding = renewal_binding(self.headers, browser=browser, ip=ip, origin=origin, user_id=user_id)

        def frame(event, data):
            return self._write_raw((json.dumps({"event": event, "data": data}, separators=(",", ":")) + "\n").encode())

        def emit(event, data):
            nonlocal primary_host
            if event == "waiting":
                return frame(event, None)
            provider = data.get("provider")
            if direct_only:
                payload = _public_stream_payload(data, "", direct_only=True)
            else:
                # Cada candidato sale con su proxy firmado: si el navegador
                # rechaza el CDN, el player sigue por el proxy sin otra búsqueda.
                from streams.playback_access import issue

                candidates = _playable_streams(data)
                payload = _public_stream_payload(
                    data,
                    issue(
                        self.headers, "vod", ip=ip, origin=origin,
                        sources=_grant_sources(candidates),
                        user_id=user_id,
                    ),
                    ip=ip,
                )
            if provider and provider not in sent_providers:
                sent_providers.append(provider)
            payload["alt_token"] = _provider_choice_token(sent_providers, data, content, binding)
            for source in payload["streams"]:
                url = source.get("url")
                if not url:
                    continue
                source["feedback"] = direct_routes.issue(
                    url, browser=browser, ip=ip, origin=origin, provider=provider,
                )
                if event == "primary":
                    primary_host = urlsplit(url).hostname or ""
                elif direct_only and provider and _env_flag("KINORA_MEDIA_BACKUP_RENEWAL"):
                    target = {key: params[key] for key in ("media", "tmdb_id", "imdb_id", "season", "episode")}
                    target["lang"] = data.get("lang") or params["lang"]
                    renewal = backup_links.issue(
                        url, binding=binding, provider=provider, params=target,
                        primary_host=primary_host, audio=source.get("audio") or "",
                    )
                    if renewal:
                        payload["renewal"] = renewal
            return frame(event, payload)

        race = direct_routes.Race(emit, _direct_source_url, ip=ip)
        try:
            result = resolve_stream(**params, race=race)
            if not race.finished:
                if not race.hosts and not direct_only:
                    # Nadie dio un enlace apto para ir directo: vale el que solo
                    # puede salir por el proxy (http o un puerto poco común).
                    race.valid_url = lambda url: True
                race.offer(result)
        except Exception as exc:
            print(f"[stream] carrera directa: {type(exc).__name__}", flush=True)
            result = {"ok": False, "error": "resolve_exception", "streams": []}
        finally:
            race.close()
        if race.hosts:
            frame("done", None)
            return dict(result, ok=True)
        if result.get("ok"):
            result = dict(
                result, ok=False,
                error="no_direct_source" if direct_only else "media_delivery_failed",
                streams=[],
            )
        frame("error", _public_stream_payload(result, "", direct_only=direct_only))
        return result

    def do_POST(self):
        u = _request_url(self.path)
        if u.path in _DESKTOP_AUTH_LIMITS:
            return self._desktop_auth(u.path)
        if u.path in _REMOTE_LIMITS:
            return self._tv_remote(u.path)
        if u.path in (_MEDIA_VERIFY, _MEDIA_FEEDBACK, _MEDIA_STARTED, _MEDIA_RENEW, _TV_REPORT):
            return self._media_control(u.path)
        if u.path.startswith("/api/social/"):
            return self._social_post(u.path)
        if u.path == _CAST_START:
            return self._cast_start()
        if u.path == "/api/site/verify":
            return self._site_verify()
        if u.path == _MEDIA_BOOTSTRAP:
            from streams import media_turnstile
            from streams.playback_access import bootstrap, browser_id, browser_request, client_network

            origin = self._media_origin()
            if self._scrape_reject() or not browser_request(self.headers, origin, local=self._local_preview()):
                return self.send_json(403, {"ok": False, "error": "media_browser"})
            user = self._session_user()
            if not self._guest_media_visit(origin) and not user:
                return self.send_json(403, {"ok": False, "error": "media_visit"})
            ip = self._client_ip()
            if not _RL.allow(f"media-bootstrap:{client_network(ip)}", 30):
                return self.send_rate_limited()
            config = media_turnstile.configuration(user, media_turnstile.visitor_agent(self.headers))
            if config is not None and not all(config):
                return self.send_json(503, {"ok": False, "error": "media_turnstile_unavailable"})
            options = {}
            widget = {}
            if config and not media_turnstile.verified(
                self.headers, browser=browser_id(self.headers, ip=ip), ip=ip, origin=origin, config=config,
            ):
                options["challenge_seconds"] = media_turnstile.CHALLENGE_SECONDS
                widget = {"turnstile": {"sitekey": config[0], "action": media_turnstile.ACTION, "guest": not user}}
            nonce, headers = bootstrap(
                self.headers, ip=ip, secure=self._cookie_secure(), origin=origin,
                embed=self._embed_request(), **options
            )
            return self.send_json(200, {"ok": True, "challenge": nonce, **widget}, headers=headers)
        if u.path not in (
            "/api/room",
            "/api/room/create",
            "/api/room/presence",
            "/api/chat/session",
            "/api/chat/share",
            "/api/chat/send",
            "/api/chat/voice",
            "/api/chat/signal",
            "/api/chat/playback",
            "/api/chat/leave",
            "/api/session",
            "/api/settings",
            "/api/profile",
            "/api/profile/watched",
            "/api/comments",
            "/api/comments/moderate",
            "/api/feedback",
            "/api/mod/feedback",
            "/api/mod/comments",
            "/api/room/code",
            "/api/room/join",
            "/api/notifications/read",
            "/api/achievements/seen",
            "/api/achievements/tv",
            "/api/tv/favorites",
            "/api/progress",
            "/api/saved",
            "/api/events",
            "/api/events/update",
            "/api/events/moderate",
            "/api/events/access",
            "/api/events/end",
            "/api/admin/app-downloads",
            "/api/admin/announcements",
            "/api/admin/users",
            "/api/admin/media/revoke",
        ) and not re.fullmatch(r"/api/comments/\d+/(vote|report|react)", u.path):
            self.send_error(404)
            return
        raw = self._read_body()
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        p = {k: ("" if v is None else str(v)) for k, v in body.items()}

        if u.path in ("/api/feedback", "/api/mod/feedback"):
            if not self._media_origin() or self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            from streams import feedback

            if u.path == "/api/mod/feedback":
                if not self._mod_ok():
                    return self.send_json(404, {"ok": False, "error": "not_found"})
                try:
                    status, result = feedback.set_status(body.get("id"), body.get("status"))
                except (OSError, sqlite3.Error):
                    return self.send_json(503, {"ok": False, "error": "unavailable"})
                return self.send_json(status, result)

            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"feedback:{user['id']}", 6):
                return self.send_rate_limited()
            language = ui_tmdb_lang(body.get("ui_lang"))

            def lookup(media, item_id):
                try:
                    row = tmdb(f"{media}/{item_id}", language=language)
                except HTTPError as exc:
                    if exc.code == 404:
                        return None
                    raise
                return feedback.catalog_item(row, media) if row.get("id") == item_id else None

            try:
                status, result = feedback.submit(user, body, lookup=lookup)
            except (HTTPError, URLError, OSError, RuntimeError, ValueError, sqlite3.Error):
                return self.send_json(503, {"ok": False, "error": "unavailable"})
            if status == 201:
                try:
                    from streams.comments import unlock_achievements

                    unlock_achievements(user["id"], "feedback")
                except (OSError, sqlite3.Error):
                    pass
            return self.send_json(status, result)

        # ── Sesión y comentarios ────────────────────────────────────
        if u.path == "/api/session":
            if not _RL.allow(f"{self._client_ip()}:/api/session", 12):
                return self.send_rate_limited()
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            from streams.auth_session import cookie_header, issue_session, verify_provider
            from streams.comments import upsert_user

            token = str(body.get("token") or "").strip()
            provider = str(body.get("provider") or "").strip().lower()
            if provider == "discord" and body.get("code"):
                from streams.auth_session import exchange_discord_code

                redirect = str(body.get("redirect_uri") or "")
                host = urlparse(redirect).hostname or ""
                if not redirect.endswith("/auth/discord-callback.html") or host not in self._trusted_hosts():
                    return self.send_json(400, {"ok": False, "error": "bad_redirect"})
                token = exchange_discord_code(
                    str(body.get("code") or ""), str(body.get("verifier") or ""), redirect
                )
                if not token:
                    return self.send_json(401, {"ok": False, "error": "invalid_token"})
            if len(token) > 4096:
                return self.send_json(400, {"ok": False, "error": "bad_token"})
            profile = verify_provider(provider, token)
            if not profile:
                return self.send_json(401, {"ok": False, "error": "invalid_token"})
            try:
                upsert_user(profile)
                sess = issue_session(profile, provider)
            except (OSError, sqlite3.Error):
                return self.send_json(503, {"ok": False, "error": "unavailable"})
            from streams.comments import fresh_session_user

            return self.send_json(
                200,
                {
                    "ok": True,
                    "user": fresh_session_user(
                        {
                            "id": profile["id"],
                            "name": profile["name"],
                            "avatar": profile.get("avatar") or "",
                            "provider": provider,
                        }
                    ),
                },
                headers={"Set-Cookie": cookie_header(sess, self._cookie_secure())},
            )

        if u.path == "/api/settings":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:settings:{user['id']}", 20):
                return self.send_rate_limited()
            from streams.comments import save_settings

            result = save_settings(user["id"], body)
            return self.send_json(200 if result.get("ok") else 400, result)

        if u.path == "/api/progress":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:progress:{user['id']}", 60):
                return self.send_rate_limited()
            from streams import watch_progress

            saved = (watch_progress.clear(user["id"], body["clear"]) if "clear" in body
                     else watch_progress.save(user["id"], body.get("items")))
            return self.send_json(200 if saved else 400, {"ok": saved})

        if u.path == "/api/saved":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:saved:{user['id']}", 60):
                return self.send_rate_limited()
            from streams import saved_titles

            done = (saved_titles.remove(user["id"], body["remove"]) if "remove" in body
                    else saved_titles.add(user["id"], body.get("add")))
            return self.send_json(200 if done else 400, {"ok": done})

        if u.path == "/api/profile/watched":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:watched:{user['id']}", 20):
                return self.send_rate_limited()
            from streams.profiles import add_watched

            result = add_watched(user["id"], body.get("items"), clear=body.get("clear") is True)
            return self.send_json(200 if result.get("ok") else 400, result)

        if u.path == "/api/profile":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:profile:{user['id']}", 12):
                return self.send_rate_limited()
            from streams.profiles import update_profile

            result = update_profile(user["id"], body)
            if result.get("error") == "forbidden":
                return self.send_json(403, result)
            return self.send_json(200 if result.get("ok") else 400, result)

        if u.path == "/api/comments":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:comment:{user['id']}", 10):
                return self.send_rate_limited(30)
            from streams.comments import add_comment

            result = add_comment(
                user,
                body.get("title_key"),
                body.get("body"),
                body.get("tags"),
                body.get("parent_id"),
                body.get("gif"),
            )
            code = 200
            if not result.get("ok"):
                code = {
                    "auth_required": 401,
                    "banned": 403,
                    "forbidden": 403,
                    "daily_limit": 429,
                }.get(result.get("error"), 400)
            return self.send_json(code, result)

        if u.path in ("/api/room/code", "/api/room/join"):
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if not _RL.allow(f"{self._client_ip()}:{u.path}", 20):
                return self.send_rate_limited()
            from streams.rooms import join_by_code, register_code

            if u.path == "/api/room/code":
                result = register_code(p.get("id"), p.get("s"), p.get("code"), p.get("verifier"), p.get("blob"))
            else:
                result = join_by_code(p.get("code"), p.get("verifier"))
            code = 200
            if not result.get("ok"):
                code = {"code_taken": 409, "bad_code": 404, "locked": 429}.get(result.get("error"), 400)
            return self.send_json(code, result)

        if u.path == "/api/mod/comments":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if not self._mod_ok():
                return self.send_json(404, {"ok": False, "error": "not_found"})
            # La cookie es SameSite=Lax: un subdominio podría enviarla. Solo desde la propia web.
            if not self._admin_ok() and not self._media_origin():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            from streams.comments import moderate

            result = moderate(body.get("id"), body.get("action"), body.get("body"))
            return self.send_json(200 if result.get("ok") else 400, result)

        if u.path == "/api/admin/media/revoke":
            if not self._media_origin() or not self._admin_user():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if not _RL.allow(f"{self._client_ip()}:{u.path}", 10):
                return self.send_rate_limited()
            prefix = p.get("prefix", "")
            user_id = p.get("user_id", "")
            if ((not prefix and not user_id) or (prefix and user_id)
                    or (prefix and not re.fullmatch(r"[0-9a-f]{8,32}", prefix))
                    or (user_id and not re.fullmatch(r"(?:google|discord):[0-9]{1,40}", user_id))):
                return self.send_json(400, {"ok": False, "error": "invalid_selector"})
            from streams.playback_access import revoke

            return self.send_json(200, {"ok": True, "revoked": revoke(prefix=prefix, user_id=user_id)})

        if u.path == "/api/admin/app-downloads":
            if self._scrape_reject() or not self._admin_user():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if not self._admin_ok() and not self._media_origin():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if self.headers.get_content_type() != "application/json":
                return self.send_json(415, {"ok": False, "error": "invalid_request"})
            if not _RL.allow(f"{self._client_ip()}:{u.path}", 20):
                return self.send_rate_limited()
            from streams.app_downloads import save_download

            try:
                status, result = save_download(body)
            except sqlite3.Error:
                return self.send_json(503, {"ok": False, "error": "unavailable"})
            return self.send_json(status, result)

        if u.path == "/api/admin/announcements":
            # Solo administradores, desde la propia web (no formularios de otro sitio).
            if self._scrape_reject() or not self._admin_user():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if not self._admin_ok() and not self._media_origin():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if self.headers.get_content_type() != "application/json":
                return self.send_json(415, {"ok": False, "error": "invalid_request"})
            if not _RL.allow(f"{self._client_ip()}:{u.path}", 20):
                return self.send_rate_limited()
            from streams import announcements

            action = {"publish": announcements.publish, "delete": announcements.delete}.get(body.get("action"))
            if action is None:
                return self.send_json(400, {"ok": False, "error": "invalid_request"})
            try:
                status, result = action(body)
            except sqlite3.Error:
                return self.send_json(503, {"ok": False, "error": "unavailable"})
            return self.send_json(status, result)

        if u.path == "/api/admin/users":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            admin = self._admin_user()
            if not admin or (not self._admin_ok() and not self._media_origin()):
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            if not _RL.allow(f"{self._client_ip()}:/api/admin/users", 60):
                return self.send_rate_limited()
            from streams.admin import ban_ip, list_bans, online_now, set_profile_effects_access, unban_ip

            action = str(body.get("action") or "").lower()
            if action == "set_profile_effects_access":
                try:
                    status, result = set_profile_effects_access(body.get("uid"), body.get("enabled"))
                except sqlite3.Error:
                    return self.send_json(503, {"ok": False, "error": "unavailable"})
                return self.send_json(status, result, headers={"Cache-Control": "no-store"})
            if action == "ban_ip":
                result = ban_ip(body.get("ip"), body.get("hours") or 0, admin.get("id") or "", body.get("reason"))
            elif action == "unban_ip":
                result = unban_ip(body.get("ip"))
            else:
                result = {"ok": False, "error": "bad_action"}
            result["bans"] = list_bans()
            result["online"] = online_now()
            return self.send_json(200 if result.get("ok") else 400, result)

        if u.path in ("/api/events", "/api/events/update", "/api/events/moderate", "/api/events/access", "/api/events/end"):
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "login_required"})
            if not _RL.allow(f"{self._client_ip()}:{u.path}:{user['id']}", 60):
                return self.send_rate_limited(20)
            from streams.events import (
                create_event,
                end_event,
                grant,
                grants,
                install_hooks,
                is_owner,
                moderate,
                revoke,
                update_event,
            )

            try:
                install_hooks()
            except sqlite3.Error:
                return self.send_json(503, {"ok": False, "error": "db_busy"})

            if u.path == "/api/events":
                # create_event checks permissions inside its protected operation.
                # A second check here could close the socket on SQLite errors.
                result = create_event(
                    user["id"],
                    title=body.get("title"),
                    description=body.get("description"),
                    starts_at=body.get("starts_at"),
                    screens=body.get("screens"),
                )
                code = 200 if result.get("ok") else {
                    "forbidden": 403,
                    "db_busy": 503,
                }.get(result.get("error"), 400)
                return self.send_json(code, result)

            if u.path == "/api/events/update":
                result = update_event(str(body.get("id") or ""), user["id"], body)
                code = 200 if result.get("ok") else 403 if result.get("error") == "forbidden" else 400
                return self.send_json(code, result)

            if u.path == "/api/events/moderate":
                result = moderate(str(body.get("id") or ""), user["id"], body)
                code = 200 if result.get("ok") else 403 if result.get("error") == "forbidden" else 400
                return self.send_json(code, result)

            # Finalizar = quemar el enlace: se borra el evento y su sala.
            if u.path == "/api/events/end":
                result = end_event(str(body.get("id") or ""), user["id"])
                code = 200 if result.get("ok") else 403 if result.get("error") == "forbidden" else 404
                return self.send_json(code, result)

            # Permisos: solo el dueño del sitio reparte el acceso a Eventos.
            if not is_owner(user["id"]):
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            action = str(body.get("action") or "list").lower()
            if action == "add":
                result = grant(body.get("ident"), user["id"])
            elif action == "remove":
                result = revoke(body.get("ident"))
            else:
                result = {"ok": True}
            result["grants"] = grants()
            return self.send_json(200 if result.get("ok") else 400, result)

        if u.path == "/api/comments/moderate":
            if not self._admin_ok():
                return self.send_json(404, {"ok": False, "error": "not_found"})
            from streams.comments import moderate

            return self.send_json(200, moderate(body.get("id"), body.get("action")))

        if u.path == "/api/notifications/read":
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            from streams.comments import mark_notifications_read

            return self.send_json(200, mark_notifications_read(user["id"], body.get("ids")))

        if u.path == "/api/tv/favorites":
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:tv-favorites:{user['id']}", 60):
                return self.send_rate_limited()
            wanted, on = body.get("channel"), body.get("on")
            if not isinstance(wanted, str) or not 0 < len(wanted) <= 200 or not isinstance(on, bool):
                return self.send_json(400, {"ok": False, "error": "bad_channel"})
            if on and not _tv_listed(wanted):
                # Recién ocultado: ya no se lista, pero sigue siendo un canal real.
                channel = _tv_find(wanted)
                if not channel or channel["id"] != wanted:
                    return self.send_json(404, {"ok": False, "error": "not_found"})
            from streams.tv_favorites import set_favorite

            set_favorite(user["id"], wanted, on)
            return self.send_json(200, {"ok": True})

        if u.path == "/api/achievements/tv":
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{user['id']}:/api/achievements/tv", 4):
                return self.send_rate_limited()
            from streams.comments import live_tv_pulse

            return self.send_json(200, live_tv_pulse(user["id"]))

        if u.path == "/api/achievements/seen":
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            from streams.comments import celebrate_achievements

            return self.send_json(200, celebrate_achievements(user["id"], body.get("ids")))

        comment_action = re.fullmatch(r"/api/comments/(\d+)/(vote|report|react)", u.path)
        if comment_action:
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            if not _RL.allow(f"{self._client_ip()}:{u.path}:{user['id']}", 30):
                return self.send_rate_limited()
            from streams.comments import react_comment, report_comment, vote

            cid = comment_action.group(1)
            if comment_action.group(2) == "vote":
                result = vote(user["id"], cid, body.get("value"))
            elif comment_action.group(2) == "react":
                result = react_comment(user["id"], cid, body.get("emoji"))
            else:
                result = report_comment(user["id"], cid, body.get("reason"))
            code = 200 if result.get("ok") else 404 if result.get("error") == "not_found" else 400
            return self.send_json(code, result)

        if u.path == "/api/chat/session":
            if not _RL.allow(f"{self._client_ip()}:/api/chat/session", 30):
                return self.send_rate_limited()
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            from streams.livechat.session import issue_session

            # La identidad sale de la cookie firmada, nunca del cuerpo: antes
            # cualquiera podía pedir un token con el id y el nombre de otro.
            user = self._session_user()
            if not user:
                return self.send_json(401, {"ok": False, "error": "login_required"})
            from streams.comments import badge_of, fresh_session_user, user_font

            user = fresh_session_user(user) or user
            result = issue_session({**user, "badge": badge_of(user["id"]).get("id", ""), "font": user_font(user["id"])})
            result["ok"] = True
            # El hub identifica a la persona con un id hasheado; el panel de
            # eventos necesita saber si esa persona es el creador del evento.
            try:
                from streams.events import install_hooks, link_chat

                install_hooks()
                link_chat((result.get("user") or {}).get("id", ""), user["id"])
            except Exception as exc:  # noqa: BLE001
                print(f"[events] link_chat falló: {type(exc).__name__}", flush=True)
            return self.send_json(200, result)

        if u.path == "/api/chat/share":
            clean = {k: v for k, v in p.items() if v != ""}
            self.path = "/api/chat/share?" + urlencode(clean)
            return self.do_GET()

        # ── Transporte alternativo (long-polling) ────────────────────
        # Long-polling: la pestaña avisa al cerrarse para no contar como
        # presente (y pasar el mando) hasta que la barra la expulse.
        if u.path == "/api/chat/leave":
            from streams.livechat.session import verify_session
            from streams.livechat.state import get_hub

            if not _RL.allow(f"{self._client_ip()}:{u.path}", 60):
                return self.send_rate_limited()
            session = verify_session(p.get("s") or "")
            if session:
                get_hub().drop_virtual(session, p.get("sid") or "tab")
            return self.send_json(200, {"ok": True})

        # Se usa cuando el proxy no deja pasar el Upgrade a WebSocket.
        if u.path in ("/api/chat/send", "/api/chat/voice", "/api/chat/signal", "/api/chat/playback"):
            from streams.livechat.session import verify_session
            from streams.livechat.state import get_hub

            if not _RL.allow(f"{self._client_ip()}:{u.path}", 120):
                return self.send_rate_limited()
            if self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            session = verify_session(p.get("s") or "")
            if not session:
                return self.send_json(401, {"ok": False, "error": "auth_required"})
            hub = get_hub()
            client = hub.register_virtual(session, p.get("sid") or "tab")
            if client is None:
                return self.send_json(503, {"ok": False, "error": "chat_full"})
            room = (p.get("room") or "")[:80]
            if room and room != client.room:
                hub.join(client, room, (p.get("code") or "")[:12], body.get("watch") is not False, str(body.get("own") or ""))

            if u.path == "/api/chat/send":
                reply = hub.say(client, body.get("text") or "")
                if reply.get("t") == "error":
                    return self.send_json(200, {"ok": False, "error": reply.get("error")})
                return self.send_json(200, {"ok": True, "m": reply.get("m")})

            if u.path == "/api/chat/playback":
                reply = hub.playback_control(
                    client, p.get("action") or "", body.get("position"), body.get("rate"), body.get("item"),
                )
                if reply.get("t") == "error":
                    return self.send_json(200, {"ok": False, "error": reply.get("error")})
                return self.send_json(200, {"ok": True, "state": reply.get("state")})

            if u.path == "/api/chat/voice":
                action = (p.get("action") or "").lower()
                if action == "create":
                    reply = hub.create_voice(client, body.get("name") or "")
                elif action == "join":
                    reply = hub.join_voice(client, p.get("id") or "")
                elif action == "leave":
                    hub.leave_voice(client)
                    reply = {"t": "voice.left"}
                elif action == "state":
                    hub.set_media_state(client, bool(body.get("muted")), bool(body.get("deafened")))
                    reply = {"t": "ok"}
                else:
                    return self.send_json(400, {"ok": False, "error": "bad_action"})
                if reply.get("t") == "error":
                    return self.send_json(200, {"ok": False, "error": reply.get("error")})
                return self.send_json(200, {"ok": True, "event": reply})

            hub.signal(client, p.get("to") or "", body.get("data"))
            return self.send_json(200, {"ok": True})

        if u.path == "/api/room/presence":
            from streams.rooms import heartbeat
            result = heartbeat(
                room_id=p.get("id") or p.get("room_id") or "",
                token=p.get("s") or p.get("token") or "",
                session_id=p.get("session_id") or p.get("sid") or "",
                action=p.get("action") or "ping",
                user_id=(self._session_user() or {}).get("id") or "",
            )
            self._celebrate_full_room(result)
            code = 200 if result.get("ok") else (410 if result.get("burned") else 400)
            return self.send_json(code, result)
        # create
        self.path = "/api/room/create?" + "&".join(
            f"{k}={v}" for k, v in p.items() if v != ""
        )
        return self.do_GET()

    def _tv_remote(self, path):
        if self._scrape_reject():
            return self.send_json(403, {"ok": False, "error": "forbidden"})
        if not _RL.allow(f"{self._client_ip()}:{path}", _REMOTE_LIMITS[path]):
            return self.send_rate_limited()
        try:
            body = json.loads(self._read_body()) if self.headers.get_content_type() == "application/json" else None
        except (ValueError, UnicodeError):
            body = None
        if not isinstance(body, dict):
            return self.send_json(400, {"ok": False, "error": "invalid_request"})
        from streams import media_turnstile, tv_remote

        if path == "/api/remote/send":
            return self.send_json(*tv_remote.send(body))
        # Solo un televisor puede ofrecerse para que lo controlen.
        if not media_turnstile.is_tv_browser(media_turnstile.visitor_agent(self.headers)):
            return self.send_json(403, {"ok": False, "error": "tv_only"})
        return self.send_json(*tv_remote.poll(body))

    def _desktop_auth(self, path):
        if self._scrape_reject():
            return self.send_json(403, {"ok": False, "error": "forbidden"})
        if not _RL.allow(f"{self._client_ip()}:{path}", _DESKTOP_AUTH_LIMITS[path]):
            return self.send_rate_limited()
        if self.headers.get_content_type() != "application/json":
            return self.send_json(415, {"ok": False, "error": "invalid_request"})
        try:
            body = json.loads(self._read_body())
        except (ValueError, UnicodeError):
            body = None
        if not isinstance(body, dict):
            return self.send_json(400, {"ok": False, "error": "invalid_request"})

        from streams import desktop_auth
        from streams.auth_session import cookie_header, read_cookie

        try:
            if path.endswith("/start"):
                code, result = desktop_auth.start(body)
            elif path.endswith("/approve"):
                user = read_cookie(self, include_epoch=True)
                if not user:
                    return self.send_json(401, {"ok": False, "error": "login_required"})
                code, result = desktop_auth.approve(body, user)
            else:
                code, result, token = desktop_auth.redeem(body)
                if token:
                    return self.send_json(
                        code, result, headers={"Set-Cookie": cookie_header(token, self._cookie_secure())}
                    )
        except sqlite3.Error:
            return self.send_json(503, {"ok": False, "error": "unavailable"})
        return self.send_json(code, result)

    def do_DELETE(self):
        u = urlparse(self.path)
        if u.path == "/api/session":
            from streams.auth_session import clear_cookie_header

            if (parse_qs(u.query).get("all") or [""])[0] == "1":
                user = self._session_user()
                if user and not self._scrape_reject():
                    from streams.comments import bump_session_epoch
                    from streams.playback_access import revoke

                    bump_session_epoch(user["id"])
                    revoke(user_id=user["id"])

            return self.send_json(
                200,
                {"ok": True},
                headers={"Set-Cookie": clear_cookie_header(self._cookie_secure())},
            )
        m = re.fullmatch(r"/api/comments/(\d+)", u.path)
        if not m:
            return self.send_error(404)
        if self._scrape_reject():
            return self.send_json(403, {"ok": False, "error": "forbidden"})
        user = self._session_user()
        if not user:
            return self.send_json(401, {"ok": False, "error": "auth_required"})
        if not _RL.allow(f"{self._client_ip()}:delete:{user['id']}", 20):
            return self.send_rate_limited()
        from streams.comments import delete_comment

        result = delete_comment(user["id"], m.group(1), admin=self._admin_ok())
        code = 200 if result.get("ok") else 403 if result.get("error") in ("forbidden", "too_late") else 404
        return self.send_json(code, result)

    def do_GET(self):
        u = _request_url(self.path)
        if u.path in _WEB_ONLY_API:
            rejected = self._web_only_reject(u.path)
            notice = _plugin_notice_payload(u.path) if rejected == "forbidden" else None
            if notice is not None:
                return self.send_json(200, notice)
            if rejected:
                return self.send_json(403, {"ok": False, "error": rejected})
        if u.path == "/_kinora/local-preview":
            local_preview = self._local_preview()
            return self.send_json(200 if local_preview else 404, {"local_preview": local_preview})

        if u.path == _CAST_MEDIA:
            return self._cast_media({k: v[0] for k, v in parse_qs(u.query).items() if v})
        sgif = re.fullmatch(r"/api/sgif/([A-Za-z0-9]{5,40})(_d)?\.webp", u.path)
        if sgif:
            return self._social_gif(sgif.group(1), "200w_d" if sgif.group(2) else "200w")
        if u.path.startswith("/api/social/"):
            return self._social_get(u.path, {k: v[0] for k, v in parse_qs(u.query).items() if v})

        pimg = re.fullmatch(r"/api/pimg/([0-9a-f]{32})(?:\.webp)?", u.path)
        if pimg:
            from streams.profiles import get_image

            data = get_image(pimg.group(1))
            if not data:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "image/webp")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
            self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
            self.end_headers()
            self.wfile.write(data)
            return None

        # Chat en el mismo puerto: upgrade a WebSocket y bucle propio.
        if u.path == "/ws/chat":
            from streams.livechat.ws import serve as chat_socket

            if not self.headers.get("Origin") or not self._media_origin() or self._scrape_reject():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            return chat_socket(self)

        if u.path.startswith("/og/"):
            if not _RL.allow(f"{self._client_ip()}:/og", 120):
                return self.send_rate_limited()
            return self._serve_og(u.path)

        api_paths = (
            "/api/auth/config",
            "/api/search",
            "/api/smart-search",
            "/api/detail",
            "/api/season",
            "/api/episode_video",
            "/api/home",
            "/api/home/recommendations",
            "/api/browse",
            "/api/genres",
            "/api/related",
            "/api/title_shelves",
            "/api/stream",
            "/api/prefetch",
            "/api/providers",
            "/api/hls",
            "/api/download",
            "/api/subs",
            "/api/subs/download",
            "/api/room",
            "/api/room/create",
            "/api/room/presence",
            "/api/users/search",
            "/api/chat/info",
            "/api/chat/ice",
            "/api/gifs",
            "/api/chat/share",
            "/api/chat/poll",
            "/api/session",
            "/api/settings",
            "/api/comments",
            "/api/notifications",
            "/api/profile",
            "/api/mod/comments",
            "/api/mod/catalog-misses",
            "/api/mod/feedback",
            "/api/feedback/search",
            "/api/tv/guide",
            "/api/tv/catalog",
            "/api/tv/favorites",
            "/api/progress",
            "/api/saved",
            "/api/tv/play",
            "/api/app-downloads",
            "/api/admin/app-downloads",
            "/api/admin/announcements",
            "/api/events",
            "/api/events/view",
            "/api/admin/users",
            "/api/admin/provider-metrics",
            "/api/admin/play-stats",
            "/api/site/gate",
            "/api/engine/title",
            "/api/where",
        )
        if u.path not in api_paths:
            return super().do_GET()
        if self._scrape_reject():
            return self.send_json(403, {"ok": False, "error": "forbidden"})
        if u.path == "/api/admin/announcements":
            if not self._admin_user():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            from streams.announcements import list_recent

            try:
                return self.send_json(200, list_recent())
            except sqlite3.Error:
                return self.send_json(503, {"ok": False, "error": "unavailable"})
        if u.path == "/api/admin/users":
            if not self._admin_user():
                return self.send_json(403, {"ok": False, "error": "forbidden"})
            from streams.admin import list_users, online_now

            q = parse_qs(u.query)
            try:
                offset = int((q.get("offset") or ["0"])[0] or 0)
            except ValueError:
                offset = 0
            result = list_users((q.get("q") or [""])[0], offset)
            result["online"] = online_now()
            return self.send_json(200, result, headers={"Cache-Control": "no-store"})

        if u.path == "/api/auth/config":
            # Config pública de login (ids de app, nunca secretos) para que el
            # frontend no dependa de variables VITE_* al compilar.
            return self.send_json(
                200,
                {
                    "ok": True,
                    "google_client_id": (os.environ.get("KINORA_GOOGLE_CLIENT_ID") or os.environ.get("VITE_GOOGLE_CLIENT_ID") or "").strip(),
                    "discord_client_id": (os.environ.get("KINORA_DISCORD_CLIENT_ID") or os.environ.get("VITE_DISCORD_CLIENT_ID") or "").strip(),
                },
            )
        limit = _RATE_LIMITS.get(u.path)
        # El puente de la Activity comparte IP entre todos sus usuarios: cuenta por usuario.
        if limit and not _RL.allow(f"{self._activity_bridge() or self._client_ip()}:{u.path}", limit):
            return self.send_rate_limited()
        media_origin = ""
        media_user = None
        if u.path in _MEDIA_START_PATHS:
            from streams.playback_access import browser_id, browser_request, consume_challenge

            media_origin = self._media_origin()
            if not media_origin:
                return self.send_json(403, {"ok": False, "error": "media_origin"})
            media_ip = self._client_ip()
            media_browser = browser_id(self.headers, ip=media_ip)
            if not media_browser:
                return self.send_json(401, {"ok": False, "error": "media_session"})
            if not browser_request(self.headers, media_origin, local=self._local_preview()):
                return self.send_json(403, {"ok": False, "error": "media_browser"})
            if u.path != "/api/prefetch" and not consume_challenge(
                self.headers, browser=media_browser, ip=media_ip, origin=media_origin,
            ):
                return self.send_json(403, {"ok": False, "error": "media_challenge"})
            media_user = self._session_user()
            if not media_user and not self._guest_media_visit(media_origin):
                return self.send_json(403, {"ok": False, "error": "media_visit"})
            if u.path == "/api/prefetch":
                from streams.playback_access import client_network

                prefetch_user = media_user["id"] if media_user else media_browser
                if (not _RL.allow(f"prefetch-network:{client_network(media_ip)}", 8)
                        or not _RL.allow(f"prefetch-user:{prefetch_user}", 4)):
                    return self.send_rate_limited()
            if not self._playback_budget():
                return self.send_rate_limited()
            if media_user:
                user_key = f"media-user:{media_user['id']}"
                if not _RL.allow(user_key, 18) or not _MEDIA_HOURLY.allow(user_key, 90, 3600):
                    return self.send_rate_limited()
            if u.path != "/api/prefetch":
                error = self._turnstile_error(media_browser, media_ip, media_origin, media_user)
                if error:
                    return self.send_json(503 if error.endswith("_unavailable") else 403, {"ok": False, "error": error})
                from streams.playback_access import allow_subtitles

                allow_subtitles(self.headers, ip=media_ip)
        if u.path in ("/api/subs", "/api/subs/download"):
            from streams.playback_access import subtitles_allowed

            if not subtitles_allowed(self.headers, ip=self._client_ip()):
                return self.send_json(403, {"ok": False, "error": "subs_need_playback", "subs": []})
        p = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/admin/provider-metrics":
                if not self._admin_user():
                    return self.send_json(403, {"ok": False, "error": "forbidden"})
                from streams import epic_tv, tv_health
                from streams.registry import metrics_snapshot

                return self.send_json(200, {"ok": True, **metrics_snapshot(), "epic_tv": epic_tv.status(),
                                            "tv_hidden": tv_health.snapshot()})

            if u.path == "/api/site/gate":
                from streams import media_turnstile

                config = media_turnstile.site_configuration(media_turnstile.visitor_agent(self.headers))
                origin = self._media_origin()
                if not config or not all(config) or not origin or media_turnstile.site_passed(self.headers, origin, self._client_ip()):
                    return self.send_json(200, {"ok": True, "required": False})
                return self.send_json(200, {"ok": True, "required": True, "sitekey": config[0],
                                            "action": media_turnstile.SITE_ACTION})

            if u.path == "/api/admin/play-stats":
                if not self._admin_user():
                    return self.send_json(403, {"ok": False, "error": "forbidden"})
                from streams import play_stats

                try:
                    days = int(p.get("days", "30"))
                except ValueError:
                    days = 30
                return self.send_json(200, {"ok": True, **play_stats.snapshot(days=days)})

            if u.path == "/api/tv/catalog":
                language = p.get("language", "es")
                if language != "all" and language not in _TV_FILES:
                    return self.send_json(400, {"error": "invalid_language"})
                return self.send_shared_json(*_TV_PAGE.get(language))

            if u.path == "/api/tv/favorites":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                return self.send_json(200, {"ok": True, "channels": _tv_favorites(user["id"])})

            if u.path == "/api/progress":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                from streams.watch_progress import listing

                return self.send_json(200, listing(user["id"]))

            if u.path == "/api/saved":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                from streams import saved_titles

                return self.send_json(200, {"ok": True, "items": saved_titles.listing(user["id"])})

            if u.path == "/api/tv/play":
                from streams import tv_health
                from streams.playback_access import MAX_SOURCES, allow_title, client_network, issue, root_url

                tv_health.begin()
                value = p.get("channel", "")
                if not _tv_channel_id_ok(value):
                    return self.send_json(400, {"error": "invalid_channel"})
                bridge = self._activity_bridge()
                if not (_RL.allow(f"activity-title:{bridge}", 16) if bridge
                        else allow_title(self._client_ip(), "tv:" + value)):
                    return self.send_rate_limited()
                channel = _tv_find(value)
                if not channel or not (
                    channel["url"]
                    or channel.get("tvplus_slug")
                    or channel.get("futbol_slug")
                    or channel.get("zico_slug")
                    or channel.get("xuper_slug")
                    or channel.get("epic_slug")
                    or channel.get("tvenvivo_slug")
                    or channel.get("cablevision_slug")
                    or channel.get("nuvio_slug")
                ):
                    return self.send_json(404, {"error": "no_signal"})
                futbol_slug = channel.get("futbol_slug")
                zico_slug = channel.get("zico_slug")
                xuper_slug = channel.get("xuper_slug")
                epic_slug = channel.get("epic_slug")
                tvenvivo_slug = channel.get("tvenvivo_slug")
                cablevision_slug = channel.get("cablevision_slug")
                nuvio_slug = channel.get("nuvio_slug")
                tvplus_slug = channel.get("tvplus_slug")
                feed = channel
                external = {}
                if tvplus_slug:
                    from streams.tvplus_provider import resolve, watch_page

                    equivalent = _TVPLUS_EXISTING_CHANNELS.get(tvplus_slug)
                    if equivalent:
                        feed = _tv_find(equivalent) or channel
                    if page := watch_page(tvplus_slug):
                        external["watch_url"] = page
                static = [
                    url for url in dict.fromkeys([feed["url"], *feed["alternates"]])
                    if url and url.startswith("https://")
                ][:MAX_SOURCES]
                # El CDN de los canales exige el Referer de su propia página de
                # player: el navegador nunca lo manda, así que esa señal solo se
                # reproduce por /api/hls, que lo reenvía firmado.
                resolved = resolve(tvplus_slug) if tvplus_slug and not static else None
                if not resolved and futbol_slug:
                    from streams import futbol_libre

                    resolved = futbol_libre.resolve(futbol_slug)
                if not resolved and zico_slug:
                    from streams import zicotv

                    resolved = zicotv.resolve(zico_slug)
                if not resolved and xuper_slug:
                    from streams import xuper_live

                    resolved = xuper_live.resolve(xuper_slug)
                if not resolved and epic_slug:
                    from streams import epic_tv

                    resolved = epic_tv.resolve(epic_slug)
                if not resolved and tvenvivo_slug:
                    from streams import tvenvivo

                    resolved = tvenvivo.resolve(tvenvivo_slug)
                if not resolved and cablevision_slug:
                    from streams import cablevisionhd

                    resolved = cablevisionhd.resolve(cablevision_slug)
                if not resolved and nuvio_slug:
                    from streams import nuvio_sports

                    resolved = nuvio_sports.resolve(nuvio_slug)
                if resolved:
                    urls, refs = [resolved["url"]], [resolved.get("ref") or ""]
                else:
                    urls = static
                    refs = ["" for _ in urls]
                # XuperTV firma cada petición y usa http: el permiso lleva el
                # getter de cabeceras y la marca para permitir http en el proxy.
                sources = list(zip(urls, refs))
                if resolved and resolved.get("headers"):
                    sources = [(urls[0], refs[0], resolved["headers"], bool(resolved.get("allow_http")))]
                if not urls:
                    if external:
                        return self.send_json(200, {"ok": True, "streams": [], **external})
                    if tv_health.was_busy():
                        # Todos los turnos ocupados: el canal no tiene la culpa.
                        return self.send_json(503, {"error": "tv_busy"})
                    tv_health.failed(channel["id"], client_network(media_ip), (media_user or {}).get("id", ""),
                                     event=channel["categoryId"] == "partidos")
                    return self.send_json(404, {"error": "no_signal"})
                tv_health.opened(channel["id"], client_network(media_ip))
                if not resolved and (_env_flag("KINORA_MEDIA_DIRECT_ONLY") or bool(tvplus_slug)):
                    from streams import direct_routes

                    direct_urls = [url for url in urls if _direct_source_url(url)]
                    if direct_urls:
                        racing = _env_flag("KINORA_MEDIA_STREAM_RACE")
                        if racing:
                            direct_urls = direct_routes.rank_urls(direct_urls, media_ip)[:2]
                        streams = [{"url": url, "type": channel["type"], "direct": True} for url in direct_urls]
                        if racing:
                            for source in streams:
                                source["feedback"] = direct_routes.issue(
                                    source["url"], browser=media_browser, ip=media_ip, origin=media_origin,
                                )
                        return self.send_json(200, {"ok": True, "streams": streams, **external})
                grant = issue(
                    self.headers, "live", ip=media_ip,
                    origin=media_origin, sources=sources, user_id=(media_user or {}).get("id", ""),
                )
                streams = [
                    {"proxy_url": root_url(grant, index), "type": channel["type"], "direct": False}
                    for index in range(len(urls))
                ]
                return self.send_json(200, {"ok": bool(streams), "streams": streams, **external})

            if u.path == "/api/tv/guide":
                channel = _tv_find(p.get("channel", ""))
                if not channel or channel["id"] != p.get("channel"):
                    return self.send_json(404, {"ok": False, "error": "not_found"})
                from streams.tv_guide import programmes

                return self.send_json(200, {"ok": True, "programmes": programmes(channel)})

            if u.path in ("/api/app-downloads", "/api/admin/app-downloads"):
                admin = u.path.startswith("/api/admin/")
                if admin and not self._admin_user():
                    return self.send_json(403, {"ok": False, "error": "forbidden"})
                from streams.app_downloads import list_downloads

                try:
                    result = list_downloads(admin=admin)
                except sqlite3.Error:
                    return self.send_json(503, {"ok": False, "error": "unavailable"})
                return self.send_json(200, result)

            # ── Sesión ───────────────────────────────────────────────
            if u.path == "/api/session":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "anonymous"})
                from streams.comments import fresh_session_user

                return self.send_json(200, {"ok": True, "user": fresh_session_user(user)}, headers={"Cache-Control": "no-store"})

            if u.path == "/api/mod/comments":
                if not self._mod_ok():
                    return self.send_json(404, {"ok": False, "error": "not_found"})
                from streams.comments import mod_list

                return self.send_json(
                    200,
                    mod_list(p.get("view"), p.get("q"), p.get("offset")),
                    headers={"Cache-Control": "no-store"},
                )

            if u.path == "/api/feedback/search":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                from streams import feedback

                query = (p.get("q") or "").strip()
                if not 1 <= len(query) <= feedback.TITLE_LIMIT:
                    return self.send_json(400, {"ok": False, "error": "invalid_query"})
                if not _RL.allow(f"feedback-search:{user['id']}", 25):
                    return self.send_rate_limited()
                response = tmdb("search/multi", query=query, include_adult="false",
                                language=ui_tmdb_lang(p.get("ui_lang")))
                items = []
                for row in response.get("results", []):
                    item = feedback.catalog_item(row, row.get("media_type"))
                    if item:
                        items.append({**item, "poster": poster_url(row.get("poster_path"))})
                return self.send_json(200, {"ok": True, "items": items[:8]})

            if u.path == "/api/mod/feedback":
                if not self._mod_ok():
                    return self.send_json(404, {"ok": False, "error": "not_found"})
                from streams import social

                try:
                    result = social.inbox(
                        (self._session_user() or {}).get("id") or "", p.get("category"), p.get("status"), p.get("limit"),
                    )
                except (OSError, sqlite3.Error):
                    return self.send_json(503, {"ok": False, "error": "unavailable"})
                return self.send_json(200, result)

            if u.path == "/api/mod/catalog-misses":
                if not self._mod_ok():
                    return self.send_json(404, {"ok": False, "error": "not_found"})
                from streams.catalog_misses import list_playback, list_recent

                try:
                    data = (list_playback if p.get("kind") == "playback" else list_recent)(p.get("before"))
                except (OSError, sqlite3.Error):
                    return self.send_json(503, {"ok": False, "error": "unavailable"})
                return self.send_json(200, data, headers={"Cache-Control": "no-store"})

            # ── Preferencias ─────────────────────────────────────────
            if u.path == "/api/settings":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                from streams.comments import get_settings

                return self.send_json(200, {"ok": True, "settings": get_settings(user["id"])})

            if u.path == "/api/profile":
                if not _RL.allow(f"{self._client_ip()}:/api/profile", 60):
                    return self.send_rate_limited()
                from streams.profiles import get_profile

                viewer = self._session_user()
                vid = viewer["id"] if viewer else ""
                if p.get("me") == "1":
                    if not viewer:
                        return self.send_json(401, {"ok": False, "error": "auth_required"})
                    result = get_profile(uid=vid, viewer_id=vid)
                elif p.get("id"):
                    # Por id solo el admin: los ids de cuenta no se enumeran.
                    if not self._admin_user():
                        return self.send_json(403, {"ok": False, "error": "forbidden"})
                    result = get_profile(uid=p.get("id") or "", viewer_id=vid)
                else:
                    result = get_profile(username=p.get("u") or "", viewer_id=vid)
                return self.send_json(
                    200 if result.get("ok") else 404, result, headers={"Cache-Control": "no-store"}
                )

            if u.path == "/api/users/search":
                if not self._session_user():
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                from streams.comments import search_users

                return self.send_json(200, {"ok": True, "items": search_users(p.get("q") or "")})

            # ── Comentarios ──────────────────────────────────────────
            if u.path == "/api/comments":
                if not _RL.allow(f"{self._client_ip()}:/api/comments", 120):
                    return self.send_rate_limited()
                from streams.comments import list_comments

                viewer = self._session_user()
                try:
                    before = int(p.get("before")) if p.get("before") else None
                except ValueError:
                    before = None
                return self.send_json(
                    200,
                    list_comments(
                        p.get("title"),
                        viewer_id=viewer["id"] if viewer else None,
                        sort=p.get("sort") or "new",
                        limit=p.get("limit") or 20,
                        before=before,
                    ),
                )

            if u.path == "/api/notifications":
                user = self._session_user()
                if not user:
                    # Sin sesión: solo los anuncios públicos (versiones, novedades).
                    if not _RL.allow(f"{self._client_ip()}:/api/notifications", 60):
                        return self.send_rate_limited()
                    from streams.comments import public_notices

                    return self.send_json(200, public_notices())
                from streams.comments import notifications

                unread = (p.get("unread") or "").lower() in ("1", "true", "yes")
                return self.send_json(200, notifications(user["id"], unread_only=unread))

            # ── Streams ──────────────────────────────────────────────
            if u.path == "/api/hls":
                from streams.hls_local import handle_hls
                return handle_hls(self, p)

            if u.path == "/api/download":
                from streams.download import handle_download

                # Ver es libre; descargar es una función de las cuentas.
                if not self._session_user() and not self._activity_bridge():
                    return self.send_json(401, {"ok": False, "error": "login_required"})
                # Reutiliza la query firmada de /api/hls: solo se descarga lo
                # que el player ya podía reproducir.
                return handle_download(self, p)

            if u.path == "/api/subs":
                from streams.subtitles import search_subs

                mid = (p.get("id") or p.get("tmdb") or "").strip()
                imdb = (p.get("imdb") or "").strip() or None
                media = p.get("media") or p.get("kind") or "movie"
                lang = (p.get("lang") or p.get("languages") or "es,en,pt-BR").strip()
                # No usar el nombre "season": sombrea la función global season() y rompe /api/season
                season_raw = p.get("season")
                episode_raw = p.get("episode")
                try:
                    season_i = int(season_raw) if season_raw not in (None, "") else None
                except ValueError:
                    season_i = None
                try:
                    episode_i = int(episode_raw) if episode_raw not in (None, "") else None
                except ValueError:
                    episode_i = None
                if not mid and not imdb:
                    return self.send_json(400, {"ok": False, "error": "Falta id TMDB o IMDB", "subs": []})
                result = search_subs(
                    tmdb_id=mid or None,
                    imdb_id=imdb,
                    media=media,
                    season=season_i,
                    episode=episode_i,
                    languages=lang,
                )
                return self.send_json(200 if result.get("ok") else 502, result)

            if u.path == "/api/subs/download":
                from streams.subtitles import download_sub

                fid = p.get("file_id") or p.get("id")
                try:
                    file_id = int(fid)
                except (TypeError, ValueError):
                    return self.send_json(400, {"ok": False, "error": "file_id inválido"})
                result = download_sub(file_id)
                if not result.get("ok"):
                    code = 429 if result.get("error") in ("rate_limit_exceeded", "subs_quota") else 502
                    return self.send_json(code, result)
                # devolver VTT como texto para <track>
                vtt = (result.get("vtt") or "").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/vtt; charset=utf-8")
                self.send_header("Content-Length", str(len(vtt)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self._write_raw(vtt)
                return

            if u.path == "/api/providers":
                # Antes era público: entregaba la lista y el orden de la cadena.
                # Ahora exige KINORA_ADMIN_TOKEN; si no hay token, 404.
                if not self._admin_ok():
                    return self.send_json(404, {"ok": False, "error": "not_found"})
                from streams.registry import list_providers, CHAINS
                return self.send_json(
                    200,
                    {"providers": list_providers(), "chains": CHAINS},
                )

            if u.path == "/api/stream":
                from streams.playback_access import allow_title, issue, renewal_binding

                # id = TMDB. media=movie|tv. lang=es-MX|es-ES|en|fr|pt-BR.
                # season/episode solo para tv. imdb opcional.
                mid = (p.get("id") or "").strip()
                if not re.fullmatch(r"[0-9]{1,12}", mid):
                    return self.send_json(400, {"error": "Falta el id TMDB", "ok": False})
                media = p.get("media") or p.get("kind") or "movie"
                title_kind = "series" if media.strip().lower() in ("tv", "serie", "series", "anime") else "movie"
                bridge = self._activity_bridge()
                if not (_RL.allow(f"activity-title:{bridge}", 16) if bridge
                        else allow_title(self._client_ip(), f"{title_kind}:{int(mid)}")):
                    return self.send_rate_limited()
                # No aplastar es-MX / es-ES / fr / pt: normalize_audio_lang lo resuelve
                lang = (p.get("lang") or "es-MX").strip()
                if self._parental_enabled():
                    try:
                        if title_restricted(mid, "tv" if media in ("tv", "anime") else "movie"):
                            return self.send_json(403, {"ok": False, "error": "parental", "streams": []})
                    except Exception as exc:  # noqa: BLE001
                        print(f"[stream] parental check falló: {type(exc).__name__}: {exc}", flush=True)
                try:
                    season_num = max(1, int(p.get("season", "1")))
                    episode_num = max(1, int(p.get("episode", "1")))
                except ValueError:
                    season_num, episode_num = 1, 1
                content = (f"movie:{int(mid)}" if title_kind == "movie"
                           else f"tv:{int(mid)}:{season_num}:{episode_num}")
                if not self._guest_title_allowed(media_user, media_browser, media_ip, media_origin, content):
                    return self.send_rate_limited(600)
                # El reproductor busca antes de «Reproducir» (auto=1): esa búsqueda no es
                # una reproducción; se anota en /api/stream/started al pulsar el botón.
                if p.get("auto") != "1":
                    from streams import play_stats

                    play_stats.record(media_user["id"] if media_user else "", media_browser)
                force_proxy =(p.get("force_proxy") or "").lower() in ("1", "true", "yes")
                # Por defecto cada fuente decide: directo con respaldo proxy. =1 deja
                # el modo estricto (nunca proxy) para CDNs todos afines al navegador.
                direct_only = _env_flag("KINORA_MEDIA_DIRECT_ONLY", "0") and not force_proxy
                skip_cache = (p.get("nocache") or "").lower() in ("1", "true", "yes")
                # "Cambiar de proveedor": el reproductor devuelve el token firmado
                # con los proveedores ya usados; así pedimos otro sin exponer
                # nombres en claro ni romper la caché del episodio.
                user_id = (media_user or {}).get("id", "")
                binding = renewal_binding(
                    self.headers, browser=media_browser, ip=media_ip, origin=media_origin, user_id=user_id,
                )
                alt_excluded = []
                renewal = None
                alt_raw = (p.get("alt") or "").strip()
                if alt_raw:
                    from streams.signing import open_blob

                    blob = open_blob(alt_raw)
                    if isinstance(blob, dict):
                        alt_excluded = [str(x) for x in (blob.get("x") or []) if x][:12]
                if renew_raw := (p.get("renew") or "").strip():
                    from streams.signing import open_blob

                    token = open_blob(renew_raw) if len(renew_raw) <= 4096 else None
                    renewal = token.get("selected") if isinstance(token, dict) else None
                    if (not renewal or renewal["content"] != content or tuple(renewal["binding"]) != binding
                            or renewal["expires"] <= time.time()):
                        return self.send_json(403, {"ok": False, "error": "media_challenge", "streams": []})
                    alt_excluded = list(token["x"])
                try:
                    from streams import resolve_stream

                    params = dict(
                        media=media,
                        tmdb_id=mid,
                        lang=lang,
                        season=season_num,
                        episode=episode_num,
                        imdb_id=p.get("imdb") or None,
                        prefer=p.get("provider") or None,
                        force_proxy=force_proxy,
                        skip_cache=skip_cache,
                        exclude=alt_excluded or None,
                        trace_id=p.get("trace"),
                        origin="retry" if skip_cache else "switch" if alt_excluded else "play",
                        accept_url=_direct_source_url if direct_only else None,
                    )
                    if renewal:
                        from streams.service import refresh_direct_backup

                        candidates = refresh_direct_backup(renewal["provider"], {
                            "media": media, "tmdb_id": mid, "imdb_id": p.get("imdb") or None,
                            "season": season_num, "episode": episode_num, "lang": renewal["lang"],
                        })
                        result = {
                            "ok": bool(candidates), "streams": candidates,
                            "provider": renewal["provider"], "lang": renewal["lang"],
                            "requested_lang": lang,
                        }
                        if not candidates:
                            result["error"] = "sources_unplayable"
                    elif (_env_flag("KINORA_MEDIA_STREAM_RACE")
                            and "application/x-ndjson" in self.headers.get("Accept", "")):
                        result = self._direct_playback_race(
                            params, browser=media_browser, ip=media_ip, origin=media_origin,
                            user_id=user_id, direct_only=direct_only, content=content,
                        )
                        if result and p.get("report_missing") == "1" and not alt_raw and not p.get("provider"):
                            _record_playback_miss(media, mid, lang, result, p.get("season"), p.get("episode"),
                                                  user=media_user, browser=media_browser)
                        return
                    else:
                        result = resolve_stream(**params)
                except Exception as exc:
                    print(f"[stream] fallo: {type(exc).__name__}", flush=True)
                    result = {
                        "ok": False,
                        "error": "resolve_exception",
                        "error_class": "resolve_exception",
                        "streams": [],
                        "lang": lang,
                    }
                # Siempre 200 con ok true/false para que el front muestre el aviso de idioma.
                # Cada fuente publica su URL solo si el navegador puede intentarla directo.
                sources = _playable_streams(result) if result.get("ok") else []
                grant = (issue(
                    self.headers, "vod", ip=media_ip,
                    origin=media_origin, sources=_grant_sources(sources),
                    user_id=(media_user or {}).get("id", ""),
                ) if sources and not direct_only else "")
                payload = _public_stream_payload(
                    result, grant, allow_direct=not force_proxy, direct_only=direct_only, ip=media_ip,
                )
                if grant and isinstance(payload, dict):
                    # El player informa si la ruta directa arrancó: los hosts que
                    # fallan en esta red pasan a servirse por proxy desde el inicio.
                    from streams import direct_routes

                    for source in payload.get("streams") or ():
                        if source.get("direct") and source.get("url"):
                            source["feedback"] = direct_routes.issue(
                                source["url"], browser=media_browser, ip=media_ip,
                                origin=media_origin, provider=result.get("provider"),
                            )
                if isinstance(payload, dict):
                    used = list(alt_excluded)
                    winner = result.get("provider") if isinstance(result, dict) else None
                    if winner and str(winner) not in used:
                        used.append(str(winner))
                    try:
                        payload["alt_token"] = _provider_choice_token(used, result, content, binding)
                    except Exception:
                        payload["alt_token"] = None
                self.send_json(200, payload)
                if p.get("report_missing") == "1" and not renewal and not alt_raw and not p.get("provider"):
                    _record_playback_miss(media, mid, lang, result, p.get("season"), p.get("episode"),
                                          user=media_user, browser=media_browser)
                return

            if u.path == "/api/prefetch":
                from streams.playback_access import allow_title

                # El control anterior ya comprobó la cookie y el origen.
                mid = (p.get("id") or "").strip()
                if not re.fullmatch(r"[0-9]{1,12}", mid):
                    return self.send_json(400, {"ok": False, "error": "Falta el id TMDB", "started": False})
                media = p.get("media") or p.get("kind") or "movie"
                title_kind = "movie" if media == "movie" else "series"
                if not allow_title(self._client_ip(), f"{title_kind}:{int(mid)}"):
                    return self.send_rate_limited()
                lang = (p.get("lang") or "es-MX").strip()
                try:
                    season_num = max(1, int(p.get("season", "1")))
                    episode_num = max(1, int(p.get("episode", "1")))
                except ValueError:
                    season_num, episode_num = 1, 1
                content = (f"movie:{int(mid)}" if title_kind == "movie"
                           else f"tv:{int(mid)}:{season_num}:{episode_num}")
                if not self._prefetch_verified(media_user, media_browser, media_ip, media_origin):
                    return self.send_json(200, {"ok": True, "started": False})
                if not self._guest_title_allowed(
                    media_user, media_browser, media_ip, media_origin, content, "prefetch",
                ):
                    return self.send_rate_limited(600)
                try:
                    from streams import prefetch_stream

                    result = prefetch_stream(
                        media=media,
                        tmdb_id=mid,
                        lang=lang,
                        season=season_num,
                        episode=episode_num,
                        imdb_id=p.get("imdb") or None,
                        trace_id=p.get("trace"),
                        accept_url=_direct_source_url if _env_flag("KINORA_MEDIA_DIRECT_ONLY", "0") else None,
                    )
                except Exception as exc:
                    print(f"[prefetch] fallo: {type(exc).__name__}", flush=True)
                    result = {"ok": False, "error": "unavailable", "started": False}
                if isinstance(result, dict):
                    result.pop("key", None)
                return self.send_json(200, result)


            # ── TMDB ─────────────────────────────────────────────────
            if u.path == "/api/room/presence":
                from streams.rooms import heartbeat
                result = heartbeat(
                    room_id=(p.get("id") or p.get("room_id") or "").strip(),
                    token=(p.get("s") or p.get("token") or "").strip(),
                    session_id=(p.get("session_id") or p.get("sid") or "").strip(),
                    action=(p.get("action") or "ping").strip(),
                    user_id=(self._session_user() or {}).get("id") or "",
                )
                self._celebrate_full_room(result)
                code = 200 if result.get("ok") else (410 if result.get("burned") else 400)
                return self.send_json(code, result)

            if u.path == "/api/room/create":
                from streams.rooms import create_room
                mid = (p.get("id") or p.get("tmdb") or "").strip()
                if not mid:
                    return self.send_json(400, {"ok": False, "error": "missing_id"})
                media = (p.get("media") or "movie").strip()
                try:
                    room_season = int(p.get("season") or 0)
                except ValueError:
                    room_season = 0
                try:
                    room_episode = int(p.get("episode") or 0)
                except ValueError:
                    room_episode = 0
                title = (p.get("title") or "")[:120]
                host = (p.get("host") or p.get("name") or "")[:40]
                result = create_room(
                    tmdb_id=mid,
                    media=media,
                    season=room_season,
                    episode=room_episode,
                    title=title,
                    host_name=host,
                )
                # join path relativo; el front arma la URL absoluta
                if not result.get("path"):
                    result["path"] = f"/sala/{result['room_id']}?e={result.get('exp')}&s={result['token']}"
                return self.send_json(200, result)

            if u.path == "/api/room":
                from streams.rooms import verify_token, public_view
                token = (p.get("s") or p.get("token") or "").strip()
                rid = (p.get("id") or p.get("room") or "").strip()
                try:
                    exp_hint = int(p.get("e") or 0)
                except ValueError:
                    exp_hint = 0
                if not token:
                    return self.send_json(400, {"ok": False, "error": "missing_token"})
                ok, body, err = verify_token(token, room_id=rid, exp_hint=exp_hint)
                if not ok:
                    code = 410 if err == "expired" else 403
                    return self.send_json(code, {"ok": False, "error": err or "invalid"})
                if rid and body.get("rid") and rid != body.get("rid"):
                    return self.send_json(403, {"ok": False, "error": "room_mismatch"})
                view = public_view(body)
                view["token"] = token
                view["path"] = f"/sala/{view.get('room_id')}?s={token}"
                return self.send_json(200, view)

            if u.path == "/api/events":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "login_required"})
                from streams.events import can_create, grants, install_hooks, is_owner, list_events, stats

                install_hooks()
                can = can_create(user["id"])
                data = list_events(user["id"]) if can else {"ok": True, "events": []}
                data.update(
                    {
                        "can_create": can,
                        "is_owner": is_owner(user["id"]),
                        "grants": grants() if is_owner(user["id"]) else [],
                        **stats(),
                    }
                )
                return self.send_json(200, data)

            if u.path == "/api/events/view":
                user = self._session_user()
                # La invitación se puede abrir, pero para entrar hay que tener
                # sesión: el chat, la voz y el propio evento son solo de cuentas.
                if not user:
                    return self.send_json(401, {"ok": False, "error": "login_required"})
                from streams.events import can_create, get_event, install_hooks
                from streams.livechat.state import get_hub

                install_hooks()
                result = get_event((p.get("id") or "").strip(), user["id"])
                if result.get("ok"):
                    event = result["event"]
                    if event.get("is_owner"):
                        event["members"] = get_hub().members(event["room"])
                    event["can_create"] = can_create(user["id"])
                return self.send_json(200 if result.get("ok") else 404, result)

            if u.path == "/api/gifs":
                if not self._session_user():
                    return self.send_json(401, {"ok": False, "error": "login_required"})
                if not _RL.allow(f"{self._client_ip()}:/api/gifs", 40):
                    return self.send_rate_limited()
                from streams.gifs import search as search_gifs

                q = parse_qs(u.query)
                result = search_gifs((q.get("q") or [""])[0], (q.get("lang") or ["es"])[0])
                return self.send_json(
                    200 if result.get("ok") else 503,
                    result,
                    headers={"Cache-Control": "private, max-age=300"},
                )

            if u.path == "/api/chat/ice":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "login_required"})
                if not _RL.allow(f"{self._client_ip()}:/api/chat/ice", 30):
                    return self.send_rate_limited()
                from streams.livechat.turn import ice_servers

                return self.send_json(200, {"ok": True, **ice_servers(user["id"])}, headers={"Cache-Control": "no-store"})

            if u.path == "/api/chat/poll":
                from streams.livechat.session import verify_session
                from streams.livechat.state import get_hub

                # Token en cabecera: fuera de la URL no queda en logs de proxies.
                session = verify_session(self.headers.get("X-Chat-Session") or p.get("s") or "")
                if not session:
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                hub = get_hub()
                client = hub.register_virtual(session, p.get("sid") or "tab")
                if client is None:
                    return self.send_json(503, {"ok": False, "error": "chat_full"})
                # Sin sala: el servidor se reinició o la dio por ida. Se vuelve a entrar en vez de esperar en silencio.
                if (p.get("first") or "") == "1" or not client.room:
                    # La entrada se devuelve al instante: si se esperara al
                    # long-poll, el panel pasaria 20 s en "Conectando".
                    events = [
                        {"t": "ready", "you": client.public(), "limits": hub.limits()},
                        hub.join(client, p.get("room") or "", p.get("code") or "", p.get("watch") != "0", p.get("own") or ""),
                    ]
                    return self.send_json(200, {"ok": True, "events": events})
                try:
                    wait = float(p.get("wait") or 20)
                except ValueError:
                    wait = 20.0
                events = hub.wait_events(client, max(0.0, min(25.0, wait)))
                return self.send_json(200, {"ok": True, "events": events})

            if u.path == "/api/chat/info":
                from streams.livechat.state import get_hub

                return self.send_json(200, {"ok": True, "limits": get_hub().limits()})

            if u.path == "/api/chat/share":
                from streams.livechat.session import verify_session
                from streams.livechat.state import get_hub

                base = (p.get("base") or "/tv")[:300]
                if not base.startswith("/") or base.startswith("//"):
                    base = "/tv"
                # Quien crea el enlace es el host: manda él y nadie más.
                owner = (verify_session(p.get("s") or "") or {}).get("id") or ""
                share = get_hub().create_share(
                    p.get("room") or "",
                    p.get("kind") or "tv",
                    p.get("ref") or "",
                    base,
                    owner=owner,
                )
                if not share:
                    return self.send_json(400, {"ok": False, "error": "bad_room"})
                share["ok"] = True
                share["base"] = base
                share["path"] = f"{base}{'&' if '?' in base else '?'}chat={share['code']}"
                return self.send_json(200, share)

            if u.path == "/api/home/recommendations":
                user = self._session_user()
                if not user:
                    return self.send_json(401, {"ok": False, "error": "auth_required"})
                items = home_recommendations(
                    user["id"], wanted_audio(p.get("audio")), ui_lang=p.get("ui_lang"),
                    safe=self._parental_enabled(),
                )
                return self.send_json(200, {"items": items})

            if u.path == "/api/home":
                safe = self._parental_enabled()
                payload = home(wanted_audio(p.get("audio")), ui_lang=p.get('ui_lang'), safe=safe)
                return self.send_json(200, _parental_payload(payload, safe), headers=_safe_mark(safe))

            if u.path == "/api/genres":
                # Nombres de género ya traducidos por TMDB al idioma de la UI.
                media = "tv" if (p.get("media") or "") == "tv" else "movie"
                lang = (p.get("lang") or "es-MX").strip() or "es-MX"
                key = (media, lang.lower())
                now = time.time()
                with _GENRE_CACHE_LOCK:
                    cached = _GENRE_CACHE.get(key)
                if cached and now - cached[0] < 86400:
                    return self.send_json(200, cached[1])
                try:
                    data = tmdb(f"genre/{media}/list", language=lang)
                    payload = {
                        "genres": [
                            # TMDB deja varios géneros de series en inglés.
                            {"id": g.get("id"), "name": (GENRES_ES.get(g.get("id")) if lang.lower().startswith("es") else None)
                             or g.get("name")}
                            for g in data.get("genres", [])
                            if g.get("id") and g.get("name")
                        ]
                    }
                except Exception as exc:  # noqa: BLE001
                    print(f"[genres] fallo: {exc}", flush=True)
                    return self.send_json(200, {"genres": []})
                with _GENRE_CACHE_LOCK:
                    if len(_GENRE_CACHE) > 80:
                        _GENRE_CACHE.clear()
                    _GENRE_CACHE[key] = (now, payload)
                return self.send_json(200, payload)

            if u.path == "/api/browse":
                try:
                    page = max(1, int(p.get("page", "1")))
                except ValueError:
                    page = 1
                safe = self._parental_enabled()
                audio = wanted_audio(p.get("audio"))

                def browse_page(source_page):
                    return browse(p.get("media"), p.get("category"), source_page, audio,
                                  p, ui_lang=p.get("ui_lang"), safe=safe)

                if p.get("batch") == "1":
                    def fetch_page(source_page):
                        data = browse_page(source_page)
                        return data["items"], data

                    def prepare(rows):
                        return _parental_payload({"items": rows}, safe)["items"]

                    items, cursor, _ = _catalog_batch(fetch_page, p.get("cursor"), prepare)
                    return self.send_json(200, {"items": items, "next_cursor": cursor}, headers=_safe_mark(safe))

                return self.send_json(200, _parental_payload(browse_page(page), safe), headers=_safe_mark(safe))

            if u.path == "/api/related":
                try:
                    mid = int(p.get("id", ""))
                except ValueError:
                    return self.send_json(400, {"error": "Falta el id del titulo"})
                media = p.get("media") or "movie"
                safe = self._parental_enabled()
                items = _parental_prune(
                    related(mid, media, wanted_audio(p.get("audio")), ui_lang=p.get('ui_lang'), safe=safe), safe
                )
                return self.send_json(200, {"items": items}, headers=_safe_mark(safe))

            if u.path == "/api/title_shelves":
                try:
                    mid = int(p.get("id", "0") or "0")
                except ValueError:
                    mid = 0
                media = p.get("media") or "movie"
                safe = self._parental_enabled()
                shelves = title_shelves(
                    media,
                    wanted_audio(p.get("audio")),
                    exclude_id=mid or None,
                    ui_lang=p.get('ui_lang'),
                    safe=safe,
                )
                return self.send_json(200, _parental_payload({"shelves": shelves}, safe), headers=_safe_mark(safe))


            if u.path == "/api/detail":
                try:
                    mid = int(p.get("id", ""))
                except ValueError:
                    return self.send_json(400, {"error": "Falta el id del titulo"})
                media = p.get("media") or p.get("kind") or "movie"
                return self.send_json(200, detail(mid, "tv" if media == "tv" else "movie", wanted_audio(p.get("audio")), ui_lang=p.get('ui_lang')))

            if u.path == "/api/where":
                # «Dónde verla» de la app de celular: solo servicios con licencia.
                from web.where_to_watch import where_to_watch

                mid, country = p.get("id") or "", (p.get("country") or "CO").upper()
                if not re.fullmatch(r"[0-9]{1,12}", mid) or not re.fullmatch(r"[A-Z]{2}", country):
                    return self.send_json(400, {"error": "Falta el id del titulo"})
                return self.send_json(200, where_to_watch(tmdb, p.get("media"), int(mid), country, (p.get("title") or "")[:120]))

            if u.path == "/api/engine/title":
                # Ficha para el motor local (engine/kinora_engine.py), que no lleva
                # la clave de TMDB. Aplica el mismo control parental que /api/stream.
                mid = (p.get("id") or "").strip()
                if not re.fullmatch(r"[0-9]{1,12}", mid):
                    return self.send_json(400, {"ok": False, "error": "Falta el id TMDB"})
                kind = "movie" if p.get("media") == "movie" else "tv"
                if self._parental_enabled():
                    try:
                        if title_restricted(mid, kind):
                            return self.send_json(403, {"ok": False, "error": "parental"})
                    except Exception as exc:  # noqa: BLE001
                        print(f"[engine] parental check falló: {type(exc).__name__}", flush=True)
                        return self.send_json(503, {"ok": False, "error": "unavailable"})
                from streams import tmdb_metadata

                title = tmdb_metadata.details(mid, kind)
                return self.send_json(200 if title else 503, {"ok": bool(title), "title": title})

            if u.path == "/api/season":
                try:
                    mid = int(p.get("id", ""))
                    num = int(p.get("season", "1"))
                except ValueError:
                    return self.send_json(400, {"error": "Falta el id o la temporada"})
                # Importante: no asignar a nombre "season" en do_GET (sombrea la fn global).
                return self.send_json(200, season(mid, num, wanted_audio(p.get("audio")), ui_lang=p.get('ui_lang')))

            if u.path == "/api/episode_video":
                try:
                    mid = int(p.get("id", ""))
                    num = int(p.get("season", "1"))
                    ep = int(p.get("episode", "1"))
                except ValueError:
                    return self.send_json(400, {"error": "Faltan el id, la temporada o el episodio"})
                lang = ui_tmdb_lang(p.get("ui_lang"), wanted_audio(p.get("audio")))
                video = episode_video(mid, num, ep, lang)
                if not video:
                    return self.send_json(404, {"error": "Ese episodio no tiene video"})
                return self.send_json(200, video)

            q = p.get("q", "").strip()
            if not q:
                return self.send_json(400, {"error": "Escribe algo para buscar"})
            try:
                page = max(1, int(p.get("page", "1")))
            except ValueError:
                page = 1
            safe = self._parental_enabled()
            audio = wanted_audio(p.get("audio"))
            ui_lang = p.get("ui_lang")
            if u.path == "/api/smart-search":
                from streams.playback_access import client_network

                # Pasado el tope por hora se responde con la búsqueda normal.
                use_ai = _MEDIA_HOURLY.allow(f"smart-search:{client_network(self._client_ip())}", 60, 3600)
                return self.send_json(200, smart_search(
                    q[:300], p.get("type", "all"), audio, ui_lang=ui_lang, safe=safe, use_ai=use_ai))

            def search_page(source_page):
                return search(q, p.get("type", "all"), audio, source_page, ui_lang=ui_lang,
                              safe=safe, title_only=p.get("mode") == "title")

            if p.get("batch") == "1":
                matches = _search_result_filters(p)
                parental_filtered = False

                def prepare(rows):
                    nonlocal parental_filtered
                    matching = [row for row in rows if matches(row)]
                    filtered = _parental_prune(matching, safe)
                    allowed = _parental_rating_prune(filtered, safe, limit=len(filtered))
                    parental_filtered = parental_filtered or len(allowed) < len(matching)
                    return allowed

                results, cursor, miss = _catalog_batch(search_page, p.get("cursor"), prepare)
                payload = {"results": _sort_search_batch(results, p.get("sort")), "next_cursor": cursor,
                           "parental_filtered": parental_filtered}
            else:
                results, data = search_page(page)
                miss = data.get("catalog_miss")
                results = _parental_rating_prune(_parental_prune(results, safe), safe)
                payload = {"results": results, "page": data.get("page", page),
                           "total_pages": data.get("total_pages", 1)}
            if miss and not p.get("cursor") and not any(p.get(key) for key in ("genre", "year", "rating", "lang")):
                from streams.catalog_misses import record

                try:
                    record(q, ui_tmdb_lang(ui_lang, audio))
                except (OSError, sqlite3.Error) as exc:
                    print(f"[catalog-misses] Error al guardar: {type(exc).__name__}", flush=True)
            return self.send_json(200, payload)
        except HTTPError as e:
            self.send_error_json(e)
        except (URLError, RuntimeError) as e:
            self.send_error_json(e)


class KinoraServer(ThreadingHTTPServer):
    """Servidor con hilos de fondo y errores de cliente ya ido silenciados.

    Cuando alguien cierra la pestaña o sale de la sala, el socket se rompe a
    mitad de respuesta. socketserver lo reportaba como excepción del hilo, que
    llenaba el log de trazas de conexiones perfectamente normales.
    """

    daemon_threads = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(
            exc,
            (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError),
        ):
            return
        super().handle_error(request, client_address)


if __name__ == "__main__":
    load_env()
    if _env_flag("KINORA_LOG_ERRORS_ONLY", "0"):
        from web.error_log import install

        install()
    from streams import epic_tv

    epic_tv.start_monitor()
    # Tras un reinicio, la primera visita a la TV tampoco espera a las demás webs.
    threading.Thread(target=_TV_PAGE.get, args=("es",), daemon=True).start()
    print(f"Kinora en http://localhost:{PORT}")
    bind_host = os.environ.get("KINORA_BIND_HOST", "").strip()
    if not bind_host and _env_flag("KINORA_REQUIRE_TRUSTED_PROXY", "0"):
        bind_host = "127.0.0.1"
    KinoraServer((bind_host, PORT), Handler).serve_forever()
