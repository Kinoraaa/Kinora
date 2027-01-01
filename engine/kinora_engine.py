"""Motor local de Kinora: busca y entrega los videos desde el equipo de la persona.

Usa el mismo paquete `streams/` que el servidor. Solo escucha en 127.0.0.1 y no
lleva ninguna clave: los títulos de TMDB los pide la página a Kinora y se los pasa.

    python engine/kinora_engine.py --dev

Rutas (todas exigen el Host local):
    GET  /status      ¿está vivo?                         (con X-Kinora-Engine)
    POST /resolve     busca un título y da enlaces        (con X-Kinora-Engine)
    GET  /api/cast    video; el permiso va en el enlace, igual que en Chromecast
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

VERSION = 1
DEFAULT_PORT = 47615
ORIGINS = ("https://kinora.com.co", "https://www.kinora.com.co")
DEV_ORIGIN = re.compile(r"http://(?:localhost|127\.0\.0\.1):\d{1,5}")
MAX_BODY = 512 * 1024
_NAME = re.compile(r"[a-z0-9_-]{1,40}")
_LANG = re.compile(r"[A-Za-z]{2}(?:-[A-Za-z]{2})?")


def parse_request(data) -> dict:
    """Valida lo que manda la página y lo deja como parámetros de `resolve_stream`."""
    if not isinstance(data, dict):
        raise ValueError("body")
    tmdb = str(data.get("id") or "")
    lang = str(data.get("lang") or "es-MX")
    imdb = str(data.get("imdb") or "")
    exclude = data.get("exclude") or []
    prefer = str(data.get("prefer") or "")
    if (not re.fullmatch(r"[0-9]{1,12}", tmdb) or not _LANG.fullmatch(lang)
            or imdb and not re.fullmatch(r"tt[0-9]{5,12}", imdb)
            or not isinstance(exclude, list) or len(exclude) > 12
            or not all(isinstance(name, str) and _NAME.fullmatch(name) for name in exclude)
            or prefer and not _NAME.fullmatch(prefer)):
        raise ValueError("params")
    return {
        "media": "tv" if data.get("media") == "tv" else "movie",
        "tmdb_id": tmdb,
        "lang": lang,
        "season": max(1, int(data.get("season") or 1)),
        "episode": max(1, int(data.get("episode") or 1)),
        "imdb_id": imdb or None,
        "prefer": prefer or None,
        "exclude": exclude or None,
        "skip_cache": bool(data.get("fresh")),
        "origin": "play",
    }


def grant_sources(streams) -> tuple:
    """Permiso local para esas fuentes: el mismo de Chromecast, que no usa cookies."""
    from streams import playback_access as access

    now = time.monotonic()
    sources = tuple(
        (s["url"], s.get("ref") or "", s["headers"]) if s.get("headers") else (s["url"], s.get("ref") or "")
        for s in streams
    )
    token = secrets.token_hex(16)
    with access._lock:
        for old in [key for key, entry in access._grants.items() if entry.until <= now]:
            del access._grants[old]
        access._grants[token] = access.Playback(
            "engine", "", "", "", "", "vod", sources, now + access.START_SECONDS,
            now + access.MAX_AGE_SECONDS, now + access.START_SECONDS, cast=True,
        )
    return token, access.START_SECONDS


def public_result(result: dict, base: str, exclude) -> dict:
    """Respuesta con la misma forma que `/api/stream`, con los enlaces de este equipo."""
    from streams.playback_access import CAST_PATH, MAX_SOURCES
    from streams.quality import with_options

    out = {key: result.get(key) for key in ("ok", "error", "error_class", "lang", "lang_fallback", "sibling_es", "subs_lang", "external_subs", "embeds")
           if result.get(key) is not None}
    streams = [s for s in result.get("streams") or [] if str(s.get("url") or "").startswith("https://")][:MAX_SOURCES]
    out.update(ok=bool(result.get("ok") and streams), streams=[], engine=VERSION)
    if not out["ok"]:
        out.setdefault("error", "not_found")
        return out
    sources = with_options(streams, MAX_SOURCES)
    grant, ttl = grant_sources(sources)
    position = {id(source): index for index, source in enumerate(sources)}

    def public(source):
        query = urlencode({"p": grant, "k": position[id(source)]})
        item = {"type": source.get("type"), "direct": False, "proxy_url": f"{base}{CAST_PATH}?{query}"}
        item.update({key: source[key] for key in ("audio", "height", "codec") if source.get(key)})
        options = [public(option) for option in source.get("qualities") or () if id(option) in position]
        return dict(item, qualities=options) if options else item

    out["streams"] = [public(source) for source in streams]
    provider = str(result.get("provider") or "")
    out["playback_ttl"] = ttl
    out["used"] = [name for name in dict.fromkeys([*(exclude or []), provider]) if _NAME.fullmatch(name)][-12:]
    return out


class Engine(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "KinoraEngine"
    sys_version = ""

    # ── Lo que `hls_local` y `playback_access` esperan de un handler ──
    def _client_ip(self):
        return "127.0.0.1"

    def _direct_local(self):
        return True

    _local_preview = _direct_local

    def _media_origin(self, **_):
        return ""

    def _ip_ban_reject(self):
        return False

    def send_rate_limited(self, retry=2):
        self._json(429, {"error": "rate_limited"})

    # ── Seguridad ──
    def _origin(self):
        origin = self.headers.get("Origin") or ""
        return origin if origin in ORIGINS or self.server.dev and DEV_ORIGIN.fullmatch(origin) else ""

    def _host_ok(self):
        # Sin esto otra web podría apuntar su dominio a 127.0.0.1 (DNS rebinding).
        port = self.server.server_address[1]
        return (self.headers.get("Host") or "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _allowed(self):
        given = (self.headers.get("X-Kinora-Engine") or "").encode("utf-8", "replace")
        return bool(self._origin()) and hmac.compare_digest(given, self.server.token.encode())

    def end_headers(self):
        origin = self._origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # ── Rutas ──
    def do_OPTIONS(self):
        ok = self._host_ok() and self._origin()
        self.send_response(204 if ok else 403)
        if ok:
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Kinora-Engine, Range")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        from streams.playback_access import CAST_PATH

        url = urlsplit(self.path)
        if not self._host_ok():
            return self._json(403, {"error": "forbidden"})
        if url.path == CAST_PATH:
            from streams.hls_local import handle_hls

            return handle_hls(self, {k: v[0] for k, v in parse_qs(url.query).items()}, cast=True)
        if url.path == "/status" and self._allowed():
            return self._json(200, {"ok": True, "version": VERSION})
        return self._json(403, {"error": "forbidden"})

    def do_POST(self):
        self.close_connection = True
        if not self._host_ok() or self.path != "/resolve" or not self._allowed():
            return self._json(403, {"ok": False, "error": "forbidden"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= MAX_BODY:
                raise ValueError("size")
            data = json.loads(self.rfile.read(size))
            params = parse_request(data)
        except (ValueError, TypeError):
            return self._json(400, {"ok": False, "error": "bad_request"})
        from streams import resolve_stream, tmdb_metadata

        tmdb_metadata.seed(params["media"], params["tmdb_id"], data.get("meta"))
        try:
            result = resolve_stream(**params)
        except Exception as exc:  # noqa: BLE001 - la página cae al servidor
            print(f"[engine] fallo: {type(exc).__name__}", flush=True)
            result = {"ok": False, "error": "resolve_exception"}
        base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._json(200, public_result(result, base, params["exclude"]))

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Al reiniciar vuelve al mismo puerto; en Windows esto dejaría entrar a otro programa.
    allow_reuse_address = os.name != "nt"

    def __init__(self, port, token, *, dev=False):
        self.token, self.dev = token, dev
        super().__init__(("127.0.0.1", port), Engine)


def exit_with_parent():
    """La app deja abierta nuestra entrada: si se cierra o se cae, el motor termina."""
    try:
        while os.read(0, 1024):
            pass
    except OSError:
        pass
    os._exit(0)


def probe() -> int:
    """¿Sirve esta copia? Carga todos los módulos y proveedores, sin conectarse a ningún sitio."""
    import importlib
    import pkgutil

    broken = []
    package = importlib.import_module("streams")
    for module in pkgutil.walk_packages(package.__path__, "streams.", onerror=broken.append):
        try:
            importlib.import_module(module.name)
        except Exception as exc:  # noqa: BLE001
            broken.append(f"{module.name} ({type(exc).__name__}: {exc})")
    from streams import registry

    names = list(registry._builtin())
    broken += registry.SKIPPED + [name for name in names if registry.get_provider(name) is None]
    print(f"[engine] proveedores: {len(names)} bien" if not broken else "[engine] fallan: " + ", ".join(broken), flush=True)
    return 1 if broken or not names else 0


def create(port, token, *, dev=False) -> Server:
    """El motor listo para `serve_forever()`. También lo usa la app de TV (tv/)."""
    data = Path(os.environ.get("KINORA_ENGINE_DATA") or Path.home() / ".kinora-engine")
    data.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("STREAM_STATS_PATH", str(data / "provider-stats.json"))
    return Server(port, token, dev=dev)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT") or DEFAULT_PORT))
    parser.add_argument("--dev", action="store_true", help="acepta también la web en localhost")
    parser.add_argument("--with-parent", action="store_true", help="termina cuando se cierra la entrada")
    parser.add_argument("--probar", action="store_true", help="comprueba que todo carga y termina")
    args = parser.parse_args()
    if args.probar:
        sys.exit(probe())
    if args.with_parent:
        threading.Thread(target=exit_with_parent, daemon=True).start()
    # El secreto llega por el entorno: en los argumentos lo vería cualquier programa.
    token = os.environ.pop("KINORA_ENGINE_TOKEN", "") or secrets.token_hex(24)
    server = create(args.port, token, dev=args.dev)
    port = server.server_address[1]  # con --port 0 lo elige el sistema
    print(f"[engine] listo en 127.0.0.1:{port}", flush=True)
    if args.dev:
        print(f"[engine] abre la web local con  #motor={port}.{token}", flush=True)
    # Carga los proveedores ya: si no, la primera búsqueda esperaría por ellos.
    threading.Thread(target=__import__, args=("streams",), daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
