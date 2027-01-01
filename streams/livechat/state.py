"""Estado en memoria del chat de TV, películas y series.

Reglas de oro (lo que pide el requisito y lo que evita que la VM sufra):

  · Nada se guarda en disco. Los mensajes vencen solos (`CHAT_MSG_TTL`) y las
    salas de voz desaparecen cuando se quedan vacías.
  · Cada sala lleva un búfer circular pequeño: aunque nadie la vacíe, la
    memoria por sala está acotada.
  · Máximo 2 salas de voz por usuario y 7 personas por sala.
  · Tope global de conexiones (`CHAT_MAX_CLIENTS`) para que un pico no tumbe
    el proceso que también sirve el catálogo.
  · El servidor no reenvía vídeo ni audio: solo texto y señalización WebRTC
    (unos pocos KB por conexión). El vídeo lo sigue sirviendo el CDN de origen
    y el audio va de navegador a navegador.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections import deque

from . import protocol

MSG_TTL = max(15.0, float(os.environ.get("CHAT_MSG_TTL", "3600")))
MAX_TEXT = max(40, min(1000, int(os.environ.get("CHAT_MAX_TEXT", "400"))))
MAX_CLIENTS = max(20, int(os.environ.get("CHAT_MAX_CLIENTS", "600")))
MAX_VOICE_ROOMS = max(1, min(4, int(os.environ.get("CHAT_MAX_VOICE_ROOMS", "2"))))
MAX_VOICE_MEMBERS = max(2, min(7, int(os.environ.get("CHAT_MAX_VOICE_MEMBERS", "7"))))
BUFFER = max(10, min(200, int(os.environ.get("CHAT_BUFFER", "200"))))
VOICE_IDLE = max(120.0, float(os.environ.get("CHAT_VOICE_IDLE", "900")))
SHARE_TTL = max(600.0, float(os.environ.get("CHAT_SHARE_TTL", str(12 * 3600))))

MSG_WINDOW = 10.0
MSG_BURST = 8

_ROOM_RE = re.compile(r"^[a-z0-9][a-z0-9:_-]{0,79}$")
_CTRL_RE = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f]+")
_CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def clean_room(value: str) -> str:
    room = str(value or "").strip().lower()
    room = re.sub(r"[^a-z0-9:_-]+", "-", room).strip("-")
    room = room[:80]
    return room if room and _ROOM_RE.match(room) else ""


# Salas privadas («sala:<id>»): el texto llega cifrado en el navegador con la
# clave que va en el #fragmento del enlace, que nunca llega al servidor. Aquí
# solo se valida la forma y se reenvía; el servidor no puede leerlo.
PRIVATE_PREFIX = "sala:"
_SEALED_RE = re.compile(r"^e2e1:[A-Za-z0-9_-]{24,4096}$")


def is_private(room: str) -> bool:
    return str(room or "").startswith(PRIVATE_PREFIX)


def clean_message(value: str) -> str:
    text = _CTRL_RE.sub(" ", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_TEXT]


def clean_label(value: str, limit: int = 40) -> str:
    text = _CTRL_RE.sub("", str(value or "")).replace("<", "").replace(">", "")
    return text.strip()[:limit]


def clean_position(value) -> float:
    """Segundo de reproduccion del host: numero, finito y no negativo."""
    try:
        pos = float(value)
    except (TypeError, ValueError):
        return 0.0
    if pos != pos or pos < 0:  # NaN / negativo
        return 0.0
    return min(pos, 12 * 3600.0)


_ITEM_RE = re.compile(r"^(?:movie:\d{1,12}|tv:\d{1,12}:\d{1,4}:\d{1,5})$")


def clean_rate(value) -> float:
    """Velocidad del video del host; cualquier cosa rara es la normal."""
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return 1.0
    return rate if 0.25 <= rate <= 4 else 1.0


def projected_position(state: dict, now: float) -> float:
    """Segundo por el que va el video ahora: lo último que dijo el host más lo que ha corrido desde entonces."""
    position = float(state.get("position") or 0.0)
    if not state.get("playing"):
        return position
    since = float(state.get("updatedAt") or now * 1000) / 1000.0
    return clean_position(position + max(0.0, now - since) * clean_rate(state.get("rate")))


class Client:
    __slots__ = ("id", "uid", "name", "avatar", "badge", "font", "provider", "wfile", "lock", "room", "voice", "alive", "seen", "stamps", "muted", "watches")

    def __init__(self, cid: str, session: dict, wfile):
        self.id = cid
        self.uid = session.get("id") or cid
        self.name = session.get("name") or "Invitado"
        self.avatar = session.get("avatar") or ""
        self.badge = session.get("badge") or ""
        self.font = session.get("font") or ""
        self.provider = session.get("provider") or ""
        self.wfile = wfile
        self.lock = threading.Lock()
        self.room = ""
        self.voice = ""
        self.alive = True
        self.seen = time.time()
        self.stamps: deque[float] = deque(maxlen=MSG_BURST * 2)
        self.muted = False
        # Quien solo conversa (app de celular) o quitó la sincronización no lleva el mando.
        self.watches = True

    def public(self, extra: dict | None = None) -> dict:
        data = {"id": self.id, "uid": self.uid, "name": self.name, "avatar": self.avatar, "badge": self.badge, "font": self.font}
        if extra:
            data.update(extra)
        return data


class VirtualClient(Client):
    """Cliente sin socket, para el transporte por long-polling.

    Algunos proxies (nginx sin `Upgrade`, túneles, paneles) rompen el handshake
    de WebSocket. Este cliente usa la misma lógica del Hub y recibe los eventos
    en una cola que el navegador recoge con una petición larga: mismo chat, sin
    depender del proxy.
    """

    __slots__ = ("queue", "q_lock", "event", "polled", "virtual")

    def __init__(self, cid: str, session: dict):
        super().__init__(cid, session, None)
        self.queue: list[dict] = []
        self.q_lock = threading.Lock()
        self.event = threading.Event()
        self.polled = time.time()
        self.virtual = True


class Hub:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._clients: dict[str, Client] = {}
        self._virtual: dict[str, VirtualClient] = {}
        self._text: dict[str, deque] = {}
        self._voices: dict[str, dict] = {}
        self._shares: dict[str, dict] = {}
        # Reloj de la sala: quién manda y en qué segundo va la película.
        self._playback: dict[str, dict] = {}
        # Sala privada → cuenta que la creó. El mando vuelve a esa persona cuando regresa.
        self._creators: dict[str, str] = {}
        self._seq = 0
        # Enganches opcionales (eventos): silencio/baneo antes de hablar y
        # copia de los mensajes para poder buscarlos después.
        self._guard = None
        self._sink = None

    def set_guard(self, fn) -> None:
        self._guard = fn

    def set_message_sink(self, fn) -> None:
        self._sink = fn

    def _blocked(self, room: str, uid: str, action: str, text: str = "") -> dict | None:
        guard = self._guard
        if not guard or not room:
            return None
        try:
            return guard(room, uid, action, text)
        except Exception as exc:  # noqa: BLE001
            # Un fallo del guard no debe tumbar el chat de todo el sitio.
            print(f"[chat] guard falló: {type(exc).__name__}: {exc}", flush=True)
            return None

    # ── envío ────────────────────────────────────────────────────────
    @staticmethod
    def _send(client: Client, payload: dict) -> bool:
        if not client.alive:
            return False
        if getattr(client, "virtual", False):
            with client.q_lock:
                if len(client.queue) >= 200:
                    client.queue.pop(0)
                client.queue.append(payload)
            client.event.set()
            return True
        try:
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            return False
        try:
            with client.lock:
                protocol.send_text(client.wfile, raw)
            return True
        except (OSError, ValueError):
            client.alive = False
            return False

    def _broadcast(self, room: str, payload: dict, skip: str = "") -> None:
        with self._lock:
            targets = [c for c in self._clients.values() if c.room == room and c.id != skip]
        for client in targets:
            self._send(client, payload)

    # ── ciclo de vida ────────────────────────────────────────────────
    def register(self, wfile, session: dict) -> Client | None:
        with self._lock:
            if len(self._clients) >= MAX_CLIENTS:
                return None
            self._seq += 1
            cid = f"c{uuid.uuid4().hex[:10]}"
            client = Client(cid, session, wfile)
            self._clients[cid] = client
        return client

    def register_virtual(self, session: dict, sid: str) -> VirtualClient | None:
        """Reutiliza el cliente de esa pestaña o crea uno nuevo."""
        sid = clean_label(sid, 40) or "tab"
        key = f"{session.get('id') or 'anon'}:{sid}"
        now = time.time()
        with self._lock:
            existing = self._virtual.get(key)
            if existing and existing.alive:
                existing.polled = now
                return existing
            if len(self._clients) >= MAX_CLIENTS:
                return None
            self._seq += 1
            client = VirtualClient(f"p{uuid.uuid4().hex[:10]}", session)
            client.polled = now
            self._clients[client.id] = client
            self._virtual[key] = client
            return client

    def wait_events(self, client: Client, timeout: float = 20.0) -> list[dict]:
        """Long-polling: espera a que haya algo en la cola o vence el plazo."""
        client.polled = time.time()
        deadline = time.time() + max(0.0, timeout)
        while client.alive:
            with client.q_lock:
                if client.queue:
                    events = client.queue
                    client.queue = []
                    client.event.clear()
                    return events
            remaining = deadline - time.time()
            if remaining <= 0:
                return []
            client.event.wait(min(remaining, 5.0))
        return []

    def drop_virtual(self, session: dict, sid: str) -> None:
        sid = clean_label(sid, 40) or "tab"
        key = f"{session.get('id') or 'anon'}:{sid}"
        with self._lock:
            client = self._virtual.pop(key, None)
        if client:
            self.unregister(client)

    def unregister(self, client: Client) -> None:
        with self._lock:
            client.alive = False
            self._clients.pop(client.id, None)
            room = client.room
            handover = self._hand_over_host_locked(room) if room else None
        self.leave_voice(client, quiet=True)
        if room:
            if handover:
                self._broadcast(room, {"t": "playback", "state": handover})
            self._broadcast(room, {"t": "presence", "n": self.presence(room)})

    def presence(self, room: str) -> int:
        with self._lock:
            return sum(1 for c in self._clients.values() if c.room == room and c.alive)

    def members(self, room: str) -> list[dict]:
        """Quién está ahora en la sala (para moderar desde el panel)."""
        seen: dict[str, dict] = {}
        with self._lock:
            for client in self._clients.values():
                if client.room != room or not client.alive or not client.uid:
                    continue
                if client.uid in seen:
                    continue
                seen[client.uid] = {
                    "uid": client.uid,
                    "name": client.name,
                    "avatar": client.avatar,
                    "muted": bool(client.muted),
                    "voice": bool(client.voice),
                }
        return list(seen.values())

    def online(self) -> list[dict]:
        """Cuentas conectadas ahora mismo, con las salas donde están."""
        seen: dict[str, dict] = {}
        with self._lock:
            for client in self._clients.values():
                if not client.alive or not client.uid:
                    continue
                item = seen.setdefault(
                    client.uid,
                    {"uid": client.uid, "name": client.name, "avatar": client.avatar, "rooms": set()},
                )
                if client.room:
                    item["rooms"].add(client.room)
        return [
            {"uid": v["uid"], "name": v["name"], "avatar": v["avatar"], "rooms": sorted(v["rooms"])}
            for v in seen.values()
        ]

    def kick(self, room: str, uid: str, reason: str = "kicked") -> int:
        """Saca a una persona de la sala: el chat la deja de escuchar."""
        kicked = []
        with self._lock:
            for client in self._clients.values():
                if client.room == room and client.alive and client.uid == uid:
                    kicked.append(client)
        for client in kicked:
            self._send(client, {"t": "error", "error": reason, "kicked": True})
            client.room = ""
        for client in kicked:
            self.leave_voice(client, quiet=True)
        return len(kicked)

    def close_room(self, room: str, reason: str = "closed") -> int:
        """Termina la sala: avisa, saca a todos y borra su estado en memoria.

        Se usa cuando el dueño finaliza el evento: el enlace deja de existir y
        nadie puede seguir leyendo ni escribiendo en el chat.
        """
        room = clean_room(room)
        if not room:
            return 0
        with self._lock:
            targets = [c for c in self._clients.values() if c.room == room and c.alive]
            voices = [vid for vid, v in self._voices.items() if v.get("room") == room]
            self._text.pop(room, None)
            self._playback.pop(room, None)
            for vid in voices:
                self._voices.pop(vid, None)
            for code, share in list(self._shares.items()):
                if share.get("room") == room:
                    self._shares.pop(code, None)
            for client in targets:
                client.room = ""
        for client in targets:
            self._send(client, {"t": "room_closed", "reason": reason})
            self.leave_voice(client, quiet=True)
        return len(targets)

    def system(self, room: str, text: str) -> None:
        """Aviso del sistema dentro del chat (nadie lo puede firmar como suyo)."""
        now = time.time()
        self._seq += 1
        msg = {
            "id": self._seq,
            "uid": "system",
            "name": "Evento",
            "avatar": "",
            "badge": "",
            "font": "",
            "text": str(text or "")[:200],
            "ts": now,
            "exp": now + MSG_TTL,
            "system": True,
        }
        self._broadcast(room, {"t": "msg", "m": msg})

    # ── texto ────────────────────────────────────────────────────────
    def _prune(self, room: str, now: float) -> deque:
        buf = self._text.get(room)
        if buf is None:
            buf = deque(maxlen=BUFFER)
            self._text[room] = buf
        while buf and now - buf[0]["ts"] > MSG_TTL:
            buf.popleft()
        return buf

    # ── reloj de la sala (solo lo mueve el host) ─────────────────────
    def _claim_room_locked(self, room: str, uid: str, creator: str) -> bool:
        """¿Esta cuenta creó la sala? La primera vez lo prueba con la sesión que recibió al crearla."""
        if not is_private(room):
            return False
        if creator and room not in self._creators:
            from streams.rooms import is_creator

            if is_creator(room[len(PRIVATE_PREFIX):], creator):
                if len(self._creators) >= 2000:
                    self._creators.pop(next(iter(self._creators)))
                self._creators[room] = uid
        return bool(uid) and self._creators.get(room) == uid

    def _host_online_locked(self, room: str, uid: str) -> bool:
        return any(c.room == room and c.alive and c.watches and c.uid == uid for c in self._clients.values())

    def _host_name_locked(self, room: str, uid: str) -> str:
        for c in self._clients.values():
            if c.room == room and c.alive and c.uid == uid:
                return c.name
        return ""

    def _pick_host_locked(self, room: str, share: dict | None) -> tuple[str, str]:
        """Quién controla: en una sala privada, quien la creó mientras esté viendo; en las demás, el
        creador del enlace o, si no hay, el primero que entró.

        Se conserva el host anterior mientras siga conectado para que nadie
        pierda el mando al recargar su propia pestaña.
        """
        creator = self._creators.get(room)
        if creator and self._host_online_locked(room, creator):
            return creator, self._host_name_locked(room, creator)
        state = self._playback.get(room) or {}
        current = str(state.get("host") or "")
        if current and self._host_online_locked(room, current):
            return current, self._host_name_locked(room, current) or str(state.get("hostName") or "")

        # En una sala privada cualquiera puede copiar el enlace: eso no lo hace dueño del mando.
        owner = "" if is_private(room) else str((share or {}).get("owner") or "")
        if owner and self._host_online_locked(room, owner):
            return owner, self._host_name_locked(room, owner)
        if owner:
            # El creador aún no entra: el mando le espera.
            return owner, ""

        # Sin enlace: manda el más antiguo de la sala (el que la abrió).
        for candidate in self._clients.values():
            if candidate.room == room and candidate.alive and candidate.watches:
                return candidate.uid, candidate.name
        return "", ""

    def _playback_view_locked(self, room: str) -> dict | None:
        state = self._playback.get(room)
        if not state or not state.get("host"):
            return None
        return dict(state)

    def playback_control(self, client: Client, action_raw: str, position_raw, rate_raw=None, item_raw="") -> dict:
        """Play, pausa o salto de minuto enviados por el host de la sala.

        `follow` y `unfollow` los manda cualquiera: seguir el video de la sala o verlo por su cuenta.
        """
        action = str(action_raw or "").strip().lower()
        if action in ("follow", "unfollow"):
            return self._set_following(client, action == "follow")
        if action not in ("play", "pause", "seek"):
            return {"t": "error", "error": "bad_action"}
        if not client.room:
            return {"t": "error", "error": "no_room"}

        now = time.time()
        with self._lock:
            share = None
            for item in self._shares.values():
                if item.get("room") == client.room:
                    share = item
                    break
            host, host_name = self._pick_host_locked(client.room, share)
            if host and host != client.uid:
                return {"t": "error", "error": "host_only"}
            state = self._playback.setdefault(client.room, {})
            # Un salto de minuto no cambia play/pausa: el navegador sigue
            # reproduciendo mientras busca el nuevo punto.
            playing = bool(state.get("playing")) if action == "seek" else action == "play"
            state.update(
                {
                    "host": client.uid,
                    "hostName": client.name,
                    "playing": playing,
                    "position": clean_position(position_raw),
                    "rate": clean_rate(rate_raw),
                    "updatedAt": int(now * 1000),
                    "serverTime": int(now * 1000),
                }
            )
            # Qué título y capítulo tiene puesto: los invitados lo siguen al cambiar de capítulo.
            item = str(item_raw or "")
            if _ITEM_RE.match(item):
                state["item"] = item
            view = dict(state)
        self._broadcast(client.room, {"t": "playback", "state": view})
        return {"t": "ok", "state": view}

    def _set_following(self, client: Client, on: bool) -> dict:
        """Con la sincronización quitada se ve por libre: no lleva el mando y, si lo llevaba, pasa a otro."""
        with self._lock:
            client.watches = on
            room = client.room
            state = self._playback.get(room) if room else None
            changed = None
            if state:
                if on:
                    host, name = self._pick_host_locked(room, None)
                    if host and host != state.get("host"):
                        self._give_controls_locked(state, host, name)
                        changed = dict(state)
                else:
                    changed = self._hand_over_host_locked(room)
            view = self._playback_view_locked(room) if room else None
        if changed:
            self._broadcast(room, {"t": "playback", "state": changed})
        return {"t": "ok", "state": view}

    @staticmethod
    def _give_controls_locked(state: dict, host: str, name: str) -> None:
        """Cambia quién manda sin mover el video: el minuto sigue donde iba."""
        now = time.time()
        state["position"] = projected_position(state, now)
        state["host"] = host
        state["hostName"] = name
        state["updatedAt"] = state["serverTime"] = int(now * 1000)

    def _hand_over_host_locked(self, room: str) -> dict | None:
        """Si el host se va, el mando pasa al siguiente; si no queda nadie, se borra."""
        state = self._playback.get(room)
        if not state:
            return None
        if state.get("host") and self._host_online_locked(room, state["host"]):
            return None
        here = [c for c in self._clients.values() if c.room == room and c.alive]
        if not here:
            self._playback.pop(room, None)
            return None
        # Si solo quedan personas conversando, el minuto espera a quien vuelva a poner el video.
        heir = next((c for c in here if c.watches), None)
        self._give_controls_locked(state, heir.uid if heir else "", heir.name if heir else "")
        if not heir:
            state["playing"] = False
        return dict(state)

    def join(self, client: Client, room_raw: str, code: str = "", watches: bool = True, creator: str = "") -> dict:
        now = time.time()
        code = clean_label(code, 12).lower()
        share = self.resolve_share(code) if code else None
        room = clean_room(room_raw) or (f"share:{code}" if share else "")
        if not room:
            return {"t": "error", "error": "bad_room"}
        closed = self._blocked(room, client.uid, "join")
        if closed:
            return closed

        with self._lock:
            previous = client.room
            if share and share.get("room"):
                room = share["room"]
            client.room = room
            client.watches = watches
            client.seen = now
            buf = self._prune(room, now)
            messages = [m for m in buf if now - m["ts"] <= MSG_TTL]
            voices = [self._voice_view(v) for v in self._voices.values() if v["room"] == room]
            online = sum(1 for c in self._clients.values() if c.room == room and c.alive)
            is_creator = self._claim_room_locked(room, client.uid, clean_label(creator, 40))
            host, host_name = self._pick_host_locked(room, share)
            returned = None
            if host:
                state = self._playback.setdefault(room, {})
                if state.get("host") and state["host"] != host:
                    # Volvió quien creó la sala: recupera el mando y los demás se enteran.
                    self._give_controls_locked(state, host, host_name)
                    returned = dict(state)
                state["host"] = host
                state.setdefault("hostName", host_name)
                if host_name:
                    state["hostName"] = host_name
                state.setdefault("playing", False)
                state.setdefault("position", 0.0)
                state.setdefault("updatedAt", int(now * 1000))
                state["serverTime"] = int(now * 1000)
            playback = self._playback_view_locked(room)
            is_host = bool(host) and host == client.uid

        if previous and previous != room:
            self.leave_voice(client, quiet=True)
            self._broadcast(previous, {"t": "presence", "n": self.presence(previous)})
        if returned:
            self._broadcast(room, {"t": "playback", "state": returned}, skip=client.id)

        payload = {
            "t": "joined",
            "room": room,
            "messages": messages,
            "voices": voices,
            "online": online,
            "ttl": int(MSG_TTL),
            "limits": self.limits(),
            "playback": playback,
            "isHost": is_host,
            "isCreator": is_creator,
            "you": client.public(),
        }
        if share:
            payload["sync"] = {
                "code": share["code"],
                "kind": share["kind"],
                "ref": share["ref"],
                "startedAt": share["started"],
                "serverTime": int(now * 1000),
                "path": share.get("base", ""),
            }
        self._broadcast(room, {"t": "presence", "n": self.presence(room)}, skip=client.id)
        return payload

    def say(self, client: Client, raw: str) -> dict:
        now = time.time()
        if not client.room:
            return {"t": "error", "error": "no_room"}
        if is_private(client.room):
            text = str(raw or "").strip()
            if not _SEALED_RE.match(text):
                return {"t": "error", "error": "e2e_required"}
        else:
            text = clean_message(raw)
        if not text:
            return {"t": "error", "error": "empty"}
        blocked = self._blocked(client.room, client.uid, "say", text)
        if blocked:
            return blocked

        with self._lock:
            stamps = client.stamps
            while stamps and now - stamps[0] > MSG_WINDOW:
                stamps.popleft()
            if len(stamps) >= MSG_BURST:
                return {"t": "error", "error": "slow_down"}
            stamps.append(now)

            buf = self._prune(client.room, now)
            self._seq += 1
            msg = {
                "id": self._seq,
                "uid": client.uid,
                "name": client.name,
                "avatar": client.avatar,
                "badge": client.badge,
                "font": client.font,
                "text": text,
                "ts": now,
                "exp": now + MSG_TTL,
            }
            buf.append(msg)

        self._broadcast(client.room, {"t": "msg", "m": msg})
        sink = self._sink
        if sink and not is_private(client.room):
            try:
                sink(client.room, msg)
            except Exception as exc:  # noqa: BLE001
                print(f"[chat] sink falló: {type(exc).__name__}: {exc}", flush=True)
        return {"t": "ok", "m": msg}

    # ── voz (WebRTC: aquí solo se reenvía señalización) ──────────────
    def limits(self) -> dict:
        return {
            "voiceRooms": MAX_VOICE_ROOMS,
            "voiceMembers": MAX_VOICE_MEMBERS,
            "textTtl": int(MSG_TTL),
            "maxText": MAX_TEXT,
        }

    def _voice_view(self, voice: dict) -> dict:
        members = [
            {
                "id": m["id"],
                "uid": m.get("uid", ""),
                "name": m["name"],
                "avatar": m.get("avatar", ""),
                "badge": m.get("badge", ""),
                "muted": bool(m.get("muted")),
            }
            for m in voice["members"].values()
        ]
        return {
            "id": voice["id"],
            "name": voice["name"],
            "owner": voice["owner"],
            "ownerName": voice.get("ownerName", ""),
            "room": voice["room"],
            "members": members,
            "count": len(members),
        }

    def create_voice(self, client: Client, name_raw: str) -> dict:
        if not client.room:
            return {"t": "error", "error": "no_room"}
        blocked = self._blocked(client.room, client.uid, "voice")
        if blocked:
            return blocked
        name = clean_label(name_raw, 32) or f"Sala de {client.name}"

        with self._lock:
            mine = [v for v in self._voices.values() if v["owner"] == client.uid and v["room"] == client.room]
            if len(mine) >= MAX_VOICE_ROOMS:
                return {"t": "error", "error": "voice_limit"}
            total = sum(1 for v in self._voices.values() if v["room"] == client.room)
            if total >= MAX_VOICE_ROOMS * 4:
                return {"t": "error", "error": "room_full"}
            voice = {
                "id": f"v{uuid.uuid4().hex[:8]}",
                "name": name,
                "owner": client.uid,
                "ownerName": client.name,
                "room": client.room,
                "created": time.time(),
                "members": {},
            }
            self._voices[voice["id"]] = voice

        joined = self.join_voice(client, voice["id"])
        if joined.get("t") == "error":
            with self._lock:
                self._voices.pop(voice["id"], None)
            return joined
        return {"t": "voice.created", "channel": joined.get("channel"), "peers": joined.get("peers", [])}

    def join_voice(self, client: Client, vid: str) -> dict:
        if not client.room:
            return {"t": "error", "error": "no_room"}
        blocked = self._blocked(client.room, client.uid, "voice")
        if blocked:
            return blocked

        with self._lock:
            voice = self._voices.get(str(vid or "").strip())
            if not voice or voice["room"] != client.room:
                return {"t": "error", "error": "no_voice"}
            if client.id in voice["members"]:
                peers = [m for mid, m in voice["members"].items() if mid != client.id]
            else:
                if len(voice["members"]) >= MAX_VOICE_MEMBERS:
                    return {"t": "error", "error": "voice_full"}
                peers = list(voice["members"].values())

            # Solo una sala de voz a la vez: al entrar en otra se sale de la
            # anterior y se avisa a quien estaba ahí, si no queda un fantasma.
            dropped = []
            for other in list(self._voices.values()):
                if other["id"] == voice["id"]:
                    continue
                if other["members"].pop(client.id, None) is None:
                    continue
                if other["members"]:
                    dropped.append(("voice", self._voice_view(other)))
                else:
                    self._voices.pop(other["id"], None)
                    dropped.append(("voice.gone", other["id"]))

            voice["members"][client.id] = {
                "id": client.id,
                "uid": client.uid,
                "name": client.name,
                "avatar": client.avatar,
                "badge": client.badge,
                "muted": client.muted,
            }
            client.voice = voice["id"]
            view = self._voice_view(voice)
            peers = [
                {"id": p["id"], "name": p["name"], "avatar": p.get("avatar", ""), "badge": p.get("badge", "")}
                for p in peers
                if p["id"] != client.id
            ]

        for kind, payload in dropped:
            if kind == "voice":
                self._broadcast(voice["room"], {"t": "voice", "channel": payload})
            else:
                self._broadcast(voice["room"], {"t": "voice.gone", "id": payload})
        self._broadcast(voice["room"], {"t": "voice", "channel": view})
        return {"t": "voice.peers", "channel": view, "peers": peers}

    def leave_voice(self, client: Client, quiet: bool = False) -> None:
        with self._lock:
            vid = client.voice
            client.voice = ""
            voice = self._voices.get(vid)
            if not voice:
                return
            voice["members"].pop(client.id, None)
            if not voice["members"] or time.time() - voice["created"] > VOICE_IDLE and not voice["members"]:
                self._voices.pop(vid, None)
                room = voice["room"]
                gone = True
            else:
                room = voice["room"]
                gone = False
            view = None if gone else self._voice_view(voice)

        if quiet:
            return
        if gone:
            self._broadcast(room, {"t": "voice.gone", "id": vid})
        else:
            self._broadcast(room, {"t": "voice", "channel": view})

    def signal(self, client: Client, to: str, data) -> None:
        with self._lock:
            peer = self._clients.get(str(to or ""))
            if not peer or not peer.alive:
                return
            if not client.voice or peer.voice != client.voice:
                return
        if not isinstance(data, dict):
            return
        try:
            if len(json.dumps(data)) > 15000:
                return
        except (TypeError, ValueError):
            return
        self._send(peer, {"t": "signal", "from": client.id, "data": data})

    def set_media_state(self, client: Client, muted: bool, deafened: bool = False) -> None:
        with self._lock:
            voice = self._voices.get(client.voice)
            client.muted = bool(muted)
            if not voice:
                return
            member = voice["members"].get(client.id)
            if member:
                member["muted"] = bool(muted)
                member["deafened"] = bool(deafened)
            view = self._voice_view(voice)
        self._broadcast(voice["room"], {"t": "voice", "channel": view})

    # ── enlaces de sala compartida ───────────────────────────────────
    def create_share(self, room_raw: str, kind: str, ref: str, base: str, owner: str = "") -> dict | None:
        room = clean_room(room_raw)
        if not room:
            return None
        with self._lock:
            if len(self._shares) > 500:
                self._sweep_locked(time.time())
            for _ in range(8):
                code = "".join(_CODE_ALPHABET[b % len(_CODE_ALPHABET)] for b in uuid.uuid4().bytes[:6])
                if code in self._shares:
                    continue
                share = {
                    "code": code,
                    "room": room,
                    "kind": "tv" if kind == "tv" else "title",
                    "owner": str(owner or ""),
                    "ref": clean_label(ref, 120),
                    "base": str(base or "")[:300],
                    "started": int(time.time() * 1000),
                    "exp": time.time() + SHARE_TTL,
                }
                self._shares[code] = share
                return {"code": code, "kind": share["kind"], "ref": share["ref"], "expires_in": int(SHARE_TTL)}
        return None

    def resolve_share(self, code: str) -> dict | None:
        code = str(code or "").strip().lower()
        if not code:
            return None
        with self._lock:
            share = self._shares.get(code)
            if not share:
                return None
            if share["exp"] < time.time():
                self._shares.pop(code, None)
                return None
            return dict(share)

    # ── limpieza perezosa ────────────────────────────────────────────
    def _sweep_locked(self, now: float) -> list[tuple[str, dict | None]]:
        left: set[str] = set()
        for room in list(self._text.keys()):
            self._prune(room, now)
            if not self._text[room]:
                self._text.pop(room, None)
        for vid, voice in list(self._voices.items()):
            if not voice["members"]:
                self._voices.pop(vid, None)
        for code, share in list(self._shares.items()):
            if share["exp"] < now:
                self._shares.pop(code, None)
        for room_name, state in list(self._playback.items()):
            alive = any(c.room == room_name and c.alive for c in self._clients.values())
            if not alive and now - (state.get("updatedAt", 0) / 1000.0) > SHARE_TTL:
                self._playback.pop(room_name, None)
        for key, client in list(self._virtual.items()):
            if not client.alive or now - client.polled > 60:
                if client.room:
                    left.add(client.room)
                client.alive = False
                self._clients.pop(client.id, None)
                self._virtual.pop(key, None)
                self.leave_voice(client, quiet=True)
        for cid, client in list(self._clients.items()):
            if not client.alive:
                if client.room:
                    left.add(client.room)
                self._clients.pop(cid, None)
        return [(room, self._hand_over_host_locked(room)) for room in left]

    def sweep(self) -> None:
        with self._lock:
            left = self._sweep_locked(time.time())
        # Quien se fue sin avisar (pestaña cerrada en long-polling, red caída)
        # deja de contar y, si llevaba el mando, pasa al siguiente.
        for room, handover in left:
            if handover:
                self._broadcast(room, {"t": "playback", "state": handover})
            self._broadcast(room, {"t": "presence", "n": self.presence(room)})


_HUB: Hub | None = None
_HUB_LOCK = threading.Lock()


def get_hub() -> Hub:
    global _HUB
    if _HUB is None:
        with _HUB_LOCK:
            if _HUB is None:
                _HUB = Hub()
    return _HUB
