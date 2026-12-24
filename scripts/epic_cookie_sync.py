"""Sincroniza la cookie de Cinebetix/Epic TV con Chrome fuera de pantalla.

Uso:
  py -3 scripts/epic_cookie_sync.py
  py -3 scripts/epic_cookie_sync.py --timeout 90 --output data/epic_cookie.txt

Abre Chrome con ventana real pero fuera de pantalla (no headless: Turnstile no
se resuelve en headless), con un perfil dedicado y CDP por localhost. Espera a
que la verificación Turnstile de la portada se resuelva sola, extrae `bx_web`
(24 h) y `bx_humano` (4 h), valida la cookie con `curl_cffi` + UA Chrome de
escritorio y la guarda en `data/epic_cookie.txt` sin imprimir sus valores.

En una VM sin escritorio (headless) Turnstile no se resuelve: ejecutar este
script en el PC con Chrome y compartir el archivo de cookie con el servidor.
Programar una tarea cada 2 horas para renovar `bx_humano` antes de que venza.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from streams.http_client import UA, browser_headers  # noqa: E402

BASE = "https://cinebetix.com"
BASE_URL = BASE + "/"
CHECK_URL = BASE + "/api/vod/home"
DEFAULT_OUTPUT = ROOT / "data" / "epic_cookie.txt"
COOKIE_NAMES = ("bx_web", "bx_humano")


class CDPError(RuntimeError):
    pass


class CDP:
    """Cliente WebSocket mínimo (solo stdlib) para el CDP de Chrome en localhost."""

    def __init__(self, ws_url: str, timeout: float = 5.0):
        parts = urlsplit(ws_url)
        if parts.scheme != "ws" or not parts.hostname:
            raise CDPError("URL de CDP inválida")
        self.sock = socket.create_connection((parts.hostname, parts.port or 80), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parts.hostname}:{parts.port or 80}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode("ascii"))
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CDPError("Chrome cerró la conexión CDP")
            raw += chunk
        head, self._buf = raw.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CDPError("Chrome rechazó el WebSocket CDP")
        self._next_id = 0

    def close(self) -> None:
        try:
            self._send(0x8, b"")
        except Exception:  # noqa: BLE001 - cerrar un socket ya cerrado no es error
            pass
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass

    def _read_exact(self, size: int) -> bytes:
        while len(self._buf) < size:
            chunk = self.sock.recv(max(4096, size - len(self._buf)))
            if not chunk:
                raise CDPError("Chrome cerró la conexión CDP")
            self._buf += chunk
        out, self._buf = self._buf[:size], self._buf[size:]
        return out

    def _send(self, opcode: int, payload: bytes = b"") -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", length))
        header.extend(mask)
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _recv_message(self) -> str:
        parts: list[bytes] = []
        while True:
            first, second = self._read_exact(2)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else b""
            payload = self._read_exact(length)
            if masked:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping
                self._send(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:  # close
                raise CDPError("Chrome cerró el CDP")
            if opcode in (0x0, 0x1, 0x2):
                parts.append(payload)
                if fin:
                    return b"".join(parts).decode("utf-8", "replace")

    def call(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        request_id = self._next_id
        message = {"id": request_id, "method": method}
        if params:
            message["params"] = params
        self._send(0x1, json.dumps(message).encode("utf-8"))
        while True:
            data = json.loads(self._recv_message())
            if data.get("id") != request_id:
                continue
            if "error" in data:
                raise CDPError(str((data["error"] or {}).get("message") or data["error"]))
            return data.get("result") or {}


def find_browser(explicit: str = "") -> str:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("KINORA_EPIC_BROWSER") or os.environ.get("CHROME_PATH") or ""
    if env:
        candidates.append(env)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    if os.name == "nt":
        for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_name)
            if not base:
                continue
            candidates.extend([
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
            ])
    elif sys.platform == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ])
    else:
        candidates.extend(["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"])
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    found = shutil.which("msedge")
    return found or ""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _json_url(port: int, path: str) -> object:
    with urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
        return json.loads(response.read().decode("utf-8"))


def _page_target(port: int, timeout: float) -> dict | None:
    deadline = time.monotonic() + timeout
    fallback = None
    while time.monotonic() < deadline:
        try:
            targets = _json_url(port, "/json/list")
        except Exception:  # noqa: BLE001 - Chrome aún arranca
            targets = []
        if isinstance(targets, list):
            for target in targets:
                if not isinstance(target, dict) or not target.get("webSocketDebuggerUrl"):
                    continue
                if target.get("type") != "page":
                    continue
                url = str(target.get("url") or "")
                if "cinebetix.com" in url:
                    return target
                if not url.startswith(("devtools://", "chrome://")) and fallback is None:
                    fallback = target
            if fallback is not None and time.monotonic() + 1.0 >= deadline:
                return fallback
        time.sleep(0.3)
    return fallback


def launch_browser(browser: str, profile: Path, port: int) -> subprocess.Popen:
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        browser,
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-session-crashed-bubble",
        "--hide-crash-restore-bubble",
        "--window-size=430,800",
        "--window-position=-32000,-32000",
        "--lang=es-MX",
        BASE_URL,
    ]
    return subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=(os.name != "nt"),
    )


def close_browser(proc: subprocess.Popen | None, cdp: CDP | None = None) -> None:
    if proc is None or proc.poll() is not None:
        return
    if cdp is not None:
        # Cierre ordenado: Chrome vuelca las cookies al perfil persistente.
        try:
            cdp.call("Browser.close")
        except Exception:  # noqa: BLE001 - la conexión se cierra antes de responder
            pass
    try:
        proc.wait(timeout=4)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            proc.wait(timeout=5)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            proc.wait(timeout=5)
    except Exception:  # noqa: BLE001 - el navegador ya cerró
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _api_headers(cookie_header: str) -> dict[str, str]:
    headers = browser_headers()
    headers.update({
        "Accept": "application/json",
        "Referer": BASE + "/",
        "Origin": BASE,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "Cookie": cookie_header,
    })
    return headers


def validate(cookie_header: str) -> tuple[int, str]:
    try:
        from curl_cffi import requests as creq
    except Exception as exc:  # noqa: BLE001
        return 0, f"falta curl_cffi ({type(exc).__name__})"
    try:
        with creq.Session(impersonate="chrome131") as session:
            response = session.get(CHECK_URL, headers=_api_headers(cookie_header), timeout=20)
            status = int(response.status_code)
            response.close()
            return status, ""
    except Exception as exc:  # noqa: BLE001 - red caída, TLS o timeout
        return 0, type(exc).__name__


def _found_cookies(cookies: list[dict]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        name = str(cookie.get("name") or "")
        if name not in COOKIE_NAMES:
            continue
        domain = str(cookie.get("domain") or "").lower().lstrip(".")
        if domain != "cinebetix.com" and not domain.endswith(".cinebetix.com"):
            continue
        value = str(cookie.get("value") or "")
        if not value:
            continue
        found[name] = cookie
    return found


def _cookie_header(found: dict[str, dict]) -> str:
    parts = []
    for name in COOKIE_NAMES:
        cookie = found.get(name)
        if cookie and cookie.get("value"):
            parts.append(f"{name}={cookie['value']}")
    return "; ".join(parts)


def _seconds_left(cookie: dict) -> int:
    try:
        expires = float(cookie.get("expires") or 0)
    except (TypeError, ValueError):
        expires = 0
    if expires <= 0:
        return -1  # cookie de sesión: no se puede calcular vencimiento
    return max(0, int(expires - time.time()))


def _expires_soon(cookie: dict, margin: int = 600) -> bool:
    seconds = _seconds_left(cookie)
    return 0 <= seconds < margin


def _remaining(cookie: dict) -> str:
    seconds = _seconds_left(cookie)
    if seconds < 0:
        return "sesión"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def _delete_cookie(cdp: CDP, cookie: dict) -> None:
    try:
        cdp.call("Network.deleteCookies", {
            "name": cookie.get("name"),
            "domain": cookie.get("domain"),
            "path": cookie.get("path") or "/",
        })
    except CDPError:
        pass


def _all_cookies(cdp: CDP) -> list[dict]:
    result = cdp.call("Network.getAllCookies")
    cookies = result.get("cookies")
    return cookies if isinstance(cookies, list) else []


def sync(args: argparse.Namespace) -> int:
    output = Path(args.output or os.environ.get("KINORA_EPIC_COOKIE_FILE") or DEFAULT_OUTPUT).expanduser()
    if not output.is_absolute():
        output = (ROOT / output) if not args.output else (Path.cwd() / output)
    browser = find_browser(args.browser)
    if not browser:
        print("ERROR: no se encontró Chrome/Chromium. Instala Google Chrome o pasa --browser.", file=sys.stderr)
        return 2
    cleanup_profile = False
    if args.fresh_profile:
        profile = Path(tempfile.mkdtemp(prefix="kinora-epic-browser-"))
        cleanup_profile = True
    else:
        profile = Path(
            args.profile
            or os.environ.get("KINORA_EPIC_BROWSER_PROFILE")
            or Path(tempfile.gettempdir()) / "kinora-epic-browser-profile"
        ).expanduser()
    port = _free_port()
    print(f"Navegador: {Path(browser).name}; perfil: {profile}", flush=True)
    proc = launch_browser(browser, profile, port)
    cdp: CDP | None = None
    try:
        target = _page_target(port, min(args.timeout, 20.0))
        if not target:
            print("ERROR: Chrome no abrió el puerto CDP a tiempo.", file=sys.stderr)
            return 1
        deadline = time.monotonic() + args.timeout
        last_status = "sin cookie"
        forced_header = ""
        human_refresh = False
        human_wait_started = 0.0
        saved_header = ""
        saved_found: dict[str, dict] = {}
        print("Esperando verificación Turnstile y cookies del sitio...", flush=True)
        while time.monotonic() < deadline:
            try:
                if cdp is None:
                    cdp = CDP(str(target["webSocketDebuggerUrl"]))
                cookies = _all_cookies(cdp)
            except Exception:  # noqa: BLE001 - target navegó o CDP cerró: reconectar
                if cdp is not None:
                    cdp.close()
                    cdp = None
                time.sleep(0.5)
                target = _page_target(port, 2.0)
                if target:
                    try:
                        cdp = CDP(str(target["webSocketDebuggerUrl"]))
                    except Exception:  # noqa: BLE001
                        cdp = None
                continue
            found = _found_cookies(cookies)
            header = _cookie_header(found)
            if "bx_web" in found:
                status, detail = validate(header)
                if status == 200:
                    saved_header, saved_found = header, found
                    last_status = "HTTP 200"
                    human = found.get("bx_humano")
                    if human and not _expires_soon(human):
                        break
                    if not human_refresh:
                        # bx_web sigue viva pero falta bx_humano o esta por vencer:
                        # se limpian los pases y se recarga la portada para que
                        # el reto Turnstile entregue ambos de nuevo.
                        for cookie in found.values():
                            _delete_cookie(cdp, cookie)
                        human_refresh = True
                        forced_header = header
                        human_wait_started = 0.0
                        try:
                            cdp.call("Page.navigate", {"url": BASE_URL})
                        except CDPError:
                            pass
                        time.sleep(2.0)
                        continue
                    if not human_wait_started:
                        human_wait_started = time.monotonic()
                    elif time.monotonic() - human_wait_started >= 8.0:
                        break
                else:
                    last_status = f"validación HTTP {status}" + (f" ({detail})" if detail else "")
                    # Cookie vieja o inválida en el perfil: limpiarla y recargar la portada
                    # para que aparezca el reto Turnstile y entregue pases nuevos.
                    if status in (401, 403) and header and forced_header != header:
                        for cookie in found.values():
                            _delete_cookie(cdp, cookie)
                        forced_header = header
                        try:
                            cdp.call("Page.navigate", {"url": BASE_URL})
                        except CDPError:
                            pass
                        time.sleep(2.0)
                        continue
            else:
                last_status = "sin bx_web"
            time.sleep(1.0)
        if not saved_header:
            print(f"ERROR: no se obtuvo una cookie válida antes del límite ({last_status}).", file=sys.stderr)
            return 1
        output.parent.mkdir(parents=True, exist_ok=True)
        temp = output.with_name(output.name + ".tmp")
        temp.write_text(saved_header + "\n", encoding="utf-8")
        os.replace(temp, output)
        names = []
        for name in COOKIE_NAMES:
            cookie = saved_found.get(name)
            if cookie:
                names.append(f"{name} ({_remaining(cookie)})")
        print(
            f"OK: cookie guardada en {output} ({', '.join(names) or 'sin valores'}); "
            f"{CHECK_URL} -> HTTP 200",
            flush=True,
        )
        human = saved_found.get("bx_humano")
        if not human or _expires_soon(human):
            print(
                "AVISO: bx_humano no apareció o vence pronto; el catálogo funciona, pero "
                "Bettix Full FHD puede responder HUMANO_REQUERIDO al reproducir.",
                flush=True,
            )
        return 0
    finally:
        close_browser(proc, cdp)
        if cdp is not None:
            cdp.close()
        if cleanup_profile:
            shutil.rmtree(profile, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Sincroniza la cookie de Cinebetix/Epic TV con Chrome fuera de pantalla.")
    parser.add_argument("--output", help="ruta de salida (por defecto data/epic_cookie.txt o KINORA_EPIC_COOKIE_FILE)")
    parser.add_argument("--timeout", type=float, default=60.0, help="segundos máximos de espera (por defecto 60)")
    parser.add_argument("--browser", default="", help="ruta a chrome.exe/chrome (por defecto se busca Chrome)")
    parser.add_argument("--profile", default="", help="perfil persistente de Chrome (por defecto carpeta temporal kinora-epic-browser-profile)")
    parser.add_argument("--fresh-profile", action="store_true", help="usar un perfil temporal nuevo y borrarlo al terminar")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout debe ser mayor que 0")
    try:
        return sync(args)
    except KeyboardInterrupt:
        print("Cancelado.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
