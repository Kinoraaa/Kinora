"""Sonda de SuperTV (kino-plugin-supertv): el panel Xtream que NO está conectado a Kinora.

Por qué está solo aquí: el plugin saca cuentas de un servicio de arranque
(`vegetatvoficial.duckdns.org`) y con ellas habla la API Xtream (`player_api.php`).
Al probarlo (dic-2026) de 41 cuentas respondía una sola (`line.nero-ott.link`,
29 266 canales en 482 categorías, activa hasta 2028). Es una cuenta compartida que
puede morir sin aviso y casi todos los servidores son `http://`, así que se deja
fuera del catálogo de TV y se conserva esta sonda para volver a mirarlo.

Uso:
    python tools/supertv_probe.py              # estado del servicio y cuentas vivas
    python tools/supertv_probe.py --play ESPN  # + abre un canal y comprueba el .m3u8

Nunca imprime usuarios ni contraseñas: solo el host, el estado de la cuenta y los
números del catálogo.
"""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Tuple
from urllib.parse import parse_qs, urlparse

import requests

BOOTSTRAP = "http://vegetatvoficial.duckdns.org/bootstrap.php"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
VERSION_CODE = "31"  # sin este encabezado el servicio contesta 426 upgrade_required


def _headers(code: str) -> Dict[str, str]:
    return {
        "X-Vegeta-Version-Code": code,
        "X-Vegeta-Servers-Direct": "1",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Accept": "application/json",
        "User-Agent": UA,
    }


def servers() -> List[Tuple[str, str, str]]:
    """Lista de cuentas (host, usuario, clave) que publica el servicio de arranque."""
    response = requests.get(BOOTSTRAP, params={"v": str(int(__import__("time").time()))}, headers=_headers(VERSION_CODE), timeout=25)
    data = response.json()
    if not response.ok or not data.get("ok", True):
        latest = str(max(int(data.get("minimum_version_code") or 0), int(data.get("latest_version_code") or 0)))
        if latest and latest != VERSION_CODE:
            print(f"[supertv] el servicio pide la versión {latest}; reintentando")
            response = requests.get(BOOTSTRAP, headers=_headers(latest), timeout=25)
            data = response.json()
        else:
            raise SystemExit(f"[supertv] servicio no disponible: {response.status_code} {data.get('error')}")
    url = str(data.get("servers_url") or "")
    text = str(data.get("servers_text") or "")
    if not text.strip() and url:
        text = requests.get(url, headers={**_headers(VERSION_CODE), "Accept": "text/plain"}, timeout=25).text
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        raw = line.split()[0]
        if not raw.startswith(("http://", "https://")):
            continue
        query = parse_qs(urlparse(raw).query)
        user = (query.get("username") or query.get("user") or [""])[0]
        password = (query.get("password") or query.get("pass") or [""])[0]
        if user:
            parsed = urlparse(raw)
            out.append((f"{parsed.scheme}://{parsed.netloc}", user, password))
    return out


def _api(host: str, user: str, password: str, action: str = "", **extra):
    params = {"username": user, "password": password, **extra}
    if action:
        params["action"] = action
    return requests.get(f"{host}/player_api.php", params=params, headers={"User-Agent": UA}, timeout=12).json()


def main(argv: List[str]) -> int:
    needle = ""
    if "--play" in argv:
        position = argv.index("--play")
        needle = argv[position + 1].upper() if position + 1 < len(argv) else "ESPN"
    try:
        accounts = servers()
    except (OSError, ValueError, requests.RequestException) as exc:
        print(f"[supertv] fallo al leer la lista: {exc}")
        return 1
    print(f"[supertv] {len(accounts)} cuentas publicadas ({sum(1 for a in accounts if a[0].startswith('https'))} por https)")
    def check(account: Tuple[str, str, str]) -> List[str]:
        host, user, password = account
        lines = []
        try:
            info = _api(host, user, password).get("user_info") or {}
        except (OSError, ValueError, requests.RequestException):
            return lines
        if str(info.get("auth")) != "1":
            return lines
        try:
            categories = _api(host, user, password, "get_live_categories")
            channels = _api(host, user, password, "get_live_streams")
        except (OSError, ValueError, requests.RequestException) as exc:
            return [f"  {host}: activa, pero el catálogo falló ({type(exc).__name__})"]
        lines.append(f"  {host}: activa hasta {info.get('exp_date')} · {len(categories)} categorías · {len(channels)} canales")
        hits = [c for c in channels if needle and needle in str(c.get("name", "")).upper()]
        for item in hits[:3]:
            url = f"{host}/live/{user}/{password}/{item.get('stream_id')}.m3u8"
            try:
                probe = requests.get(url, headers={"User-Agent": UA}, timeout=15)
                state = f"{probe.status_code} {len(probe.content)}B" if probe.ok else str(probe.status_code)
            except (OSError, requests.RequestException) as exc:
                state = type(exc).__name__
            lines.append(f"     {item.get('name')}: {state}")
        return lines

    alive = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        for lines in pool.map(check, accounts):
            if lines:
                alive += 1
                print("\n".join(lines), flush=True)
    print(f"[supertv] cuentas que responden: {alive}/{len(accounts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
