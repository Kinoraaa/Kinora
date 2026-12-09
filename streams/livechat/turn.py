"""Servidores ICE (STUN + TURN) para la voz de las salas.

Con TURN la llamada funciona en redes que bloquean conexiones directas y, en
modo «ocultar mi IP», los demás solo ven la IP del relay. Se configura por
entorno; sin nada configurado queda solo STUN (como antes):

- coturn propio con `use-auth-secret`:
    KINORA_TURN_URLS="turn:turn.midominio.com:3478?transport=udp,turns:turn.midominio.com:5349"
    KINORA_TURN_SECRET=<static-auth-secret de turnserver.conf>
- TURN con usuario fijo: KINORA_TURN_URLS + KINORA_TURN_USERNAME + KINORA_TURN_CREDENTIAL
- Cloudflare Realtime TURN: KINORA_CF_TURN_KEY_ID + KINORA_CF_TURN_TOKEN
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import threading
import time
from typing import Any, Dict, List

STUN = {"urls": ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"]}
TTL = 6 * 3600

_LOCK = threading.Lock()
_CF_CACHE: Dict[str, Any] = {"exp": 0.0, "servers": []}


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _urls() -> List[str]:
    raw = _env("KINORA_TURN_URLS").replace(";", ",")
    return [u.strip() for u in raw.split(",") if u.strip().startswith(("turn:", "turns:"))]


def _coturn(uid: str) -> List[Dict[str, Any]]:
    urls = _urls()
    if not urls:
        return []
    secret = _env("KINORA_TURN_SECRET")
    if secret:
        # REST API de coturn: usuario «expira:id», clave HMAC-SHA1 en base64.
        username = f"{int(time.time()) + TTL}:{uid.replace(':', '-')[:32] or 'kinora'}"
        digest = hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()
        return [{"urls": urls, "username": username, "credential": base64.b64encode(digest).decode()}]
    user, cred = _env("KINORA_TURN_USERNAME"), _env("KINORA_TURN_CREDENTIAL")
    if user and cred:
        return [{"urls": urls, "username": user, "credential": cred}]
    return []


def _cloudflare() -> List[Dict[str, Any]]:
    key_id, token = _env("KINORA_CF_TURN_KEY_ID"), _env("KINORA_CF_TURN_TOKEN")
    if not key_id or not token:
        return []
    with _LOCK:
        if time.time() < _CF_CACHE["exp"]:
            return _CF_CACHE["servers"]
        servers: List[Dict[str, Any]] = []
        try:
            import requests

            r = requests.post(
                f"https://rtc.live.cloudflare.com/v1/turn/keys/{key_id}/credentials/generate-ice-servers",
                json={"ttl": TTL},
                headers={"Authorization": f"Bearer {token}"},
                timeout=6,
            )
            if r.status_code in (200, 201):
                raw = (r.json() or {}).get("iceServers") or []
                for item in raw if isinstance(raw, list) else [raw]:
                    if isinstance(item, dict) and item.get("urls"):
                        servers.append(
                            {k: item[k] for k in ("urls", "username", "credential") if k in item}
                        )
            else:
                print(f"[turn] cloudflare {r.status_code}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[turn] cloudflare falló: {type(exc).__name__}", flush=True)
        # Las credenciales valen TTL; se renuevan bastante antes. Si falló, se
        # reintenta en un minuto en vez de martillar la API.
        _CF_CACHE["servers"] = servers
        _CF_CACHE["exp"] = time.time() + (TTL / 2 if servers else 60)
        return servers


def ice_servers(uid: str) -> Dict[str, Any]:
    turn = _coturn(uid) or _cloudflare()
    return {"iceServers": [STUN, *turn], "relay": bool(turn), "ttl": TTL}
