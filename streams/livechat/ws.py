"""Punto de entrada del WebSocket del chat (`/ws/chat`, token en el primer mensaje).

Un hilo por conexión (el que ya abre `ThreadingHTTPServer`), sin librerías
extra y sin procesos nuevos. El bucle es deliberadamente pequeño: leer un
frame JSON, despacharlo y volver a leer.
"""
from __future__ import annotations

import json
import socket
from urllib.parse import parse_qs, urlparse

from . import protocol
from .session import verify_session
from .state import Client, get_hub

# Sin `ping` del cliente durante este tiempo, la conexión se cierra sola: así
# una pestaña abandonada no deja un hilo colgado para siempre.
IDLE_TIMEOUT = 75.0
AUTH_TIMEOUT = 10.0


def _reject(handler, code: int, error: str) -> None:
    try:
        body = json.dumps({"ok": False, "error": error}).encode("utf-8")
        handler.send_response(code)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(body)
        handler.wfile.flush()
    except OSError:
        pass


def _dispatch(hub, client: Client, msg: dict) -> None:
    kind = str(msg.get("t") or "").strip().lower()

    if kind == "join":
        hub._send(client, hub.join(client, msg.get("room"), str(msg.get("code") or ""), msg.get("watch") is not False, str(msg.get("own") or "")))
        return

    if kind == "say":
        reply = hub.say(client, msg.get("text"))
        if reply.get("t") == "error":
            hub._send(client, reply)
        return

    if kind == "voice.create":
        hub._send(client, hub.create_voice(client, msg.get("name")))
        return

    if kind == "voice.join":
        hub._send(client, hub.join_voice(client, msg.get("id")))
        return

    if kind == "voice.leave":
        hub.leave_voice(client)
        hub._send(client, {"t": "voice.left"})
        return

    if kind == "voice.state":
        hub.set_media_state(client, bool(msg.get("muted")), bool(msg.get("deafened")))
        return

    if kind == "playback":
        reply = hub.playback_control(client, msg.get("action"), msg.get("position"), msg.get("rate"), msg.get("item"))
        if reply.get("t") == "error":
            hub._send(client, reply)
        return

    if kind == "signal":
        hub.signal(client, msg.get("to"), msg.get("data"))
        return

    if kind == "ping":
        hub._send(client, {"t": "pong", "ts": msg.get("ts") or 0})
        return


def _close(handler, code: int, error: str) -> None:
    try:
        protocol.send_text(handler.wfile, json.dumps({"t": "error", "error": error}))
        protocol.send_close(handler.wfile, code)
    except OSError:
        pass


def _read_auth(handler):
    """Espera `{"t": "auth", "s": <token>}` como primer mensaje."""
    try:
        handler.connection.settimeout(AUTH_TIMEOUT)
        frame = protocol.read_frame(handler.rfile)
    except (OSError, ValueError):
        return None
    if not frame or frame[0] != protocol.OP_TEXT:
        return None
    try:
        msg = json.loads(frame[1].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(msg, dict) or msg.get("t") != "auth":
        return None
    return verify_session(str(msg.get("s") or "")[:2048])


def serve(handler) -> None:
    """Atiende una conexión `/ws/chat`. Se llama desde `do_GET`."""
    # El token llega en el primer mensaje, no en la URL, para que no quede en
    # logs de proxies ni en el historial. `?s=` se acepta por clientes viejos.
    params = parse_qs(urlparse(handler.path).query)
    legacy = (params.get("s") or [""])[0]
    session = verify_session(legacy) if legacy else None
    if legacy and not session:
        return _reject(handler, 401, "auth_required")

    if not protocol.handshake(handler):
        return _reject(handler, 400, "not_websocket")

    if session is None:
        session = _read_auth(handler)
        if not session:
            _close(handler, 4401, "auth_required")
            return

    hub = get_hub()
    client = hub.register(handler.wfile, session)
    if client is None:
        _close(handler, 4503, "chat_full")
        return

    hub._send(client, {"t": "ready", "you": client.public(), "limits": hub.limits()})

    try:
        handler.connection.settimeout(IDLE_TIMEOUT)
    except OSError:
        pass

    try:
        while client.alive:
            frame = protocol.read_frame(handler.rfile)
            if frame is None:
                break
            if handler._ip_ban_reject():
                _close(handler, 4403, "forbidden")
                break
            opcode, data = frame
            if opcode == protocol.OP_CLOSE:
                break
            if opcode == protocol.OP_PING:
                try:
                    protocol.send_pong(handler.wfile, data)
                except OSError:
                    break
                continue
            if opcode != protocol.OP_TEXT:
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(msg, dict):
                continue
            try:
                _dispatch(hub, client, msg)
            except Exception as exc:  # noqa: BLE001
                print(f"[chat] dispatch {type(exc).__name__}: {exc}", flush=True)
                hub._send(client, {"t": "error", "error": "server"})
    except (socket.timeout, TimeoutError):
        pass
    except (OSError, ValueError):
        pass
    finally:
        hub.unregister(client)
        try:
            protocol.send_close(handler.wfile, 1001)
        except OSError:
            pass
