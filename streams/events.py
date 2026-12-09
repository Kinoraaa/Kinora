"""Eventos con varias señales, chat de texto/voz y moderación.

Requisitos que este módulo resuelve:

  · Solo crean eventos las cuentas a las que el dueño del sitio les dio
    permiso, identificadas por su correo de Google o por su id de Discord.
  · Cada evento tiene un enlace de invitación (`/evento/<id>`) y solo entra
    quien tenga sesión iniciada.
  · El creador modera: silenciar, banear, modo lento y buscar mensajes.
  · Hasta 4 pantallas, cada una con un stream de YouTube, Twitch o Kick, y
    solo el creador elige qué va en cada una.

El chat y la voz son los mismos del resto del sitio (`streams/livechat`): aquí
solo se guarda el evento y se engancha un `guard` al hub para que el silencio,
el baneo y el modo lento se apliquen también al WebSocket, no solo al polling.
"""
from __future__ import annotations

import functools
import os
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from streams.comments import _connect, init_db

# Identificadores con permiso total: pueden crear eventos y repartir permisos.
# Se escribe como lista separada por comas de correos o ids de Discord.
OWNERS_ENV = "KINORA_EVENT_OWNERS"

MAX_SLOTS = 4
ROOM_PREFIX = "evento:"
MAX_TITLE = 90
MAX_DESCRIPTION = 600

_LOCK = threading.Lock()
_SLOW_STATE: Dict[tuple, float] = {}
_EVENT_CACHE: Dict[str, tuple] = {}
_EVENT_CACHE_TTL = 5.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS event_people (
    ident TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'google',
    added_by TEXT NOT NULL DEFAULT '',
    added_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    starts_at INTEGER NOT NULL DEFAULT 0,
    screens INTEGER NOT NULL DEFAULT 1,
    slots TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS event_mods (
    event_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'mute',
    until INTEGER NOT NULL DEFAULT 0,
    by_user TEXT NOT NULL DEFAULT '',
    at INTEGER NOT NULL,
    PRIMARY KEY (event_id, uid, kind)
);
CREATE TABLE IF NOT EXISTS event_state (
    event_id TEXT PRIMARY KEY,
    slow INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS event_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_event_messages ON event_messages(event_id, ts);
CREATE TABLE IF NOT EXISTS chat_links (
    hub_uid TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    at INTEGER NOT NULL
);
"""


_READY = False
_INIT_LOCK = threading.Lock()


def init() -> None:
    """Crea el esquema una sola vez por proceso.

    Antes `executescript(SCHEMA)` corría en CADA petición de Eventos (crear,
    abrir, moderar). Con el chat escribiendo en la misma base, SQLite devolvía
    «database is locked»; la excepción subía sin capturar y el hilo del servidor
    cerraba la conexión sin respuesta. El navegador solo veía un fetch fallido:
    «No se puede abrir · Sin conexión con Kinora».
    """
    global _READY
    if _READY:
        return
    with _INIT_LOCK:
        if _READY:
            return
        init_db()
        conn = _connect()
        try:
            conn.executescript(SCHEMA)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
            if "email" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
            conn.commit()
        finally:
            conn.close()
        _READY = True


def _safe(fn):
    """Devuelve `{"error": "db_busy"}` en vez de tumbar la conexión.

    Sin esto, un fallo de SQLite cerraba el socket: el cliente no recibía
    respuesta y culpaba a la red. Ahora el panel muestra el error real y el
    usuario puede reintentar sin perder el evento creado.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            print(f"[events] {fn.__name__} falló: {type(exc).__name__}: {exc}", flush=True)
            return {"ok": False, "error": "db_busy"}

    return wrapper


# ── permisos ────────────────────────────────────────────────────────────

_IDENT_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.IGNORECASE)
_IDENT_DISCORD = re.compile(r"^\d{15,25}$")


def normalize_ident(raw: Any) -> tuple[str, str]:
    """«Correo@Gmail.com» o «123456789012345678» → (ident, kind)."""
    text = str(raw or "").strip().lstrip("@")
    if not text:
        return "", ""
    if _IDENT_EMAIL.match(text):
        return text.lower(), "google"
    bare = text.split(":", 1)[1] if text.lower().startswith(("discord:", "google:")) else text
    if _IDENT_DISCORD.match(bare.strip()):
        return bare.strip(), "discord"
    return "", ""


def _owner_idents() -> set[str]:
    raw = (os.environ.get(OWNERS_ENV) or "").replace(";", ",")
    out = set()
    for part in raw.split(","):
        ident, _kind = normalize_ident(part)
        if ident:
            out.add(ident)
    return out


def user_idents(user_id: str) -> List[str]:
    """Identificadores con los que se puede nombrar a esta cuenta en la lista."""
    uid = str(user_id or "")
    init()
    conn = _connect()
    try:
        row = conn.execute("SELECT email, provider FROM users WHERE id = ?", (uid,)).fetchone()
    finally:
        conn.close()
    idents: List[str] = []
    if row:
        email = str(row["email"] or "").strip().lower()
        if email:
            idents.append(email)
    if uid.lower().startswith("discord:"):
        idents.append(uid.split(":", 1)[1])
    return idents


def is_owner(user_id: str) -> bool:
    owners = _owner_idents()
    if not owners:
        return False
    return any(ident in owners for ident in user_idents(user_id))


@_safe
def grant(ident_raw: str, by_user: str = "") -> Dict[str, Any]:
    ident, kind = normalize_ident(ident_raw)
    if not ident:
        return {"ok": False, "error": "bad_ident"}
    init()
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO event_people (ident, kind, added_by, added_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(ident) DO UPDATE SET kind = excluded.kind",
            (ident, kind, str(by_user or ""), int(time.time())),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "ident": ident, "kind": kind}


@_safe
def revoke(ident_raw: str) -> Dict[str, Any]:
    ident, _kind = normalize_ident(ident_raw)
    if not ident:
        return {"ok": False, "error": "bad_ident"}
    conn = _connect()
    try:
        conn.execute("DELETE FROM event_people WHERE ident = ?", (ident,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "ident": ident}


def grants() -> List[Dict[str, Any]]:
    init()
    conn = _connect()
    try:
        rows = conn.execute("SELECT ident, kind, added_at FROM event_people ORDER BY added_at DESC").fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        ident = str(row["ident"])
        users = _users_for_ident(ident, row["kind"])
        out.append(
            {
                "ident": ident,
                "kind": row["kind"],
                "added_at": int(row["added_at"]),
                "resolved": users,
            }
        )
    return out


def _users_for_ident(ident: str, kind: str) -> List[Dict[str, str]]:
    """Cuentas que ya entraron y coinciden con ese correo o id de Discord."""
    conn = _connect()
    try:
        if kind == "discord":
            rows = conn.execute(
                "SELECT id, name, avatar FROM users WHERE id = ?", (f"discord:{ident}",)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, name, avatar FROM users WHERE lower(email) = ?", (ident,)
            ).fetchall()
    finally:
        conn.close()
    return [{"id": r["id"], "name": r["name"], "avatar": r["avatar"]} for r in rows]


def can_create(user_id: str) -> bool:
    if not user_id:
        return False
    if is_owner(user_id):
        return True
    idents = set(user_idents(user_id))
    if not idents:
        return False
    init()
    conn = _connect()
    try:
        rows = conn.execute("SELECT ident FROM event_people").fetchall()
    finally:
        conn.close()
    return any(str(r["ident"]) in idents for r in rows)


# ── enlaces de reproducción ─────────────────────────────────────────────

_YOUTUBE = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|live/|embed/|shorts/)|youtu\.be/)([A-Za-z0-9_-]{6,20})"
)
_TWITCH_CHANNEL = re.compile(r"twitch\.tv/([A-Za-z0-9_]{2,25})")
_KICK_CHANNEL = re.compile(r"(?:kick\.com/|player\.kick\.com/)([A-Za-z0-9_-]{2,40})")
_YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_CHANNEL = re.compile(r"^[A-Za-z0-9_-]{2,40}$")


def parse_source(raw: Any) -> Optional[Dict[str, str]]:
    """URL pegada por el moderador → {kind, ref} listo para el reproductor."""
    text = str(raw or "").strip()
    if not text:
        return None
    if not text.lower().startswith(("http://", "https://")):
        # Se acepta también solo el id/canal: «dQw4w9WgXcQ» o «ibai».
        if _YOUTUBE_ID.match(text):
            return {"kind": "youtube", "ref": text}
        if _CHANNEL.match(text):
            return {"kind": "kick", "ref": text.lower(), "guessed": "1"}
        return None
    try:
        host = (urlparse(text).hostname or "").lower()
    except ValueError:
        return None
    if "youtube.com" in host or host in ("youtu.be", "www.youtu.be"):
        hit = _YOUTUBE.search(text)
        return {"kind": "youtube", "ref": hit.group(1)} if hit else None
    if "twitch.tv" in host:
        if "player.twitch.tv" in host:
            try:
                from urllib.parse import parse_qs

                channel = (parse_qs(urlparse(text).query).get("channel") or [""])[0]
            except ValueError:
                channel = ""
            return {"kind": "twitch", "ref": channel} if _CHANNEL.match(channel or "") else None
        hit = _TWITCH_CHANNEL.search(text)
        return {"kind": "twitch", "ref": hit.group(1)} if hit else None
    if "kick.com" in host:
        hit = _KICK_CHANNEL.search(text)
        return {"kind": "kick", "ref": hit.group(1).lower()} if hit else None
    return None


def clean_slots(raw: Any, limit: int = MAX_SLOTS) -> List[Optional[Dict[str, str]]]:
    """Normaliza las pantallas conservando su posición.

    Una pantalla vacía viaja como `None` en lugar de desaparecer: si se quita
    la primera, la segunda no debe saltar al hueco de la primera.
    """
    if not isinstance(raw, list):
        return []
    out: List[Optional[Dict[str, str]]] = []
    for item in raw[: max(0, min(limit, MAX_SLOTS))]:
        parsed = None
        if isinstance(item, str):
            parsed = parse_source(item)
        elif isinstance(item, dict):
            kind = str(item.get("kind") or "").strip().lower()
            ref = str(item.get("ref") or "").strip()
            # Lo ya normalizado manda: un canal de Twitch llamado «ibai» no se
            # puede confundir con uno de Kick al releer la ficha guardada.
            if kind in ("youtube", "twitch", "kick") and ref:
                pattern = _YOUTUBE_ID if kind == "youtube" else _CHANNEL
                if pattern.match(ref):
                    parsed = {"kind": kind, "ref": ref}
            if not parsed:
                parsed = parse_source(item.get("url") or item.get("ref") or "")
        out.append(parsed)
    while out and out[-1] is None:
        out.pop()
    return out


# ── eventos ─────────────────────────────────────────────────────────────

def _new_id() -> str:
    return "ev" + secrets.token_urlsafe(8).replace("-", "x").replace("_", "y")[:12].lower()


def _row(eid: str) -> Optional[Dict[str, Any]]:
    init()
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (str(eid or ""),)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def _event_for_room(room: str) -> Optional[Dict[str, Any]]:
    room = str(room or "")
    if not room.startswith(ROOM_PREFIX):
        return None
    eid = room[len(ROOM_PREFIX):]
    now = time.time()
    hit = _EVENT_CACHE.get(eid)
    if hit and now - hit[0] < _EVENT_CACHE_TTL:
        return hit[1]
    row = _row(eid)
    _EVENT_CACHE[eid] = (now, row)
    return row


def _forget(eid: str) -> None:
    _EVENT_CACHE.pop(str(eid or ""), None)


@_safe
def create_event(
    owner: str,
    *,
    title: Any,
    description: Any = "",
    starts_at: Any = 0,
    screens: Any = 1,
) -> Dict[str, Any]:
    if not can_create(owner):
        return {"ok": False, "error": "forbidden"}
    name = re.sub(r"\s+", " ", str(title or "")).strip()[:MAX_TITLE]
    if len(name) < 3:
        return {"ok": False, "error": "bad_title"}
    try:
        start = int(starts_at or 0)
    except (TypeError, ValueError):
        start = 0
    if start and start < 1_000_000_000:
        start //= 1000  # llegó en milisegundos (input date del navegador)
    layouts = max(1, min(MAX_SLOTS, int(screens or 1)))
    eid = _new_id()
    now = int(time.time())
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO events (id, owner, title, description, starts_at, screens, slots, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, '[]', ?)",
            (eid, str(owner), name, str(description or "").strip()[:MAX_DESCRIPTION], start, layouts, now),
        )
        conn.execute("INSERT OR IGNORE INTO event_state (event_id, slow) VALUES (?, 0)", (eid,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "event": public_event(_row(eid), owner)}


def can_moderate(event: Dict[str, Any], user_id: str) -> bool:
    if not event or not user_id:
        return False
    return str(event.get("owner") or "") == str(user_id) or is_owner(user_id)


def _mods(eid: str) -> List[Dict[str, Any]]:
    init()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT uid, kind, until, at FROM event_mods WHERE event_id = ? ORDER BY at DESC",
            (eid,),
        ).fetchall()
    finally:
        conn.close()
    now = int(time.time())
    return [
        {"uid": r["uid"], "kind": r["kind"], "until": int(r["until"]), "at": int(r["at"])}
        for r in rows
        if r["kind"] == "ban" or int(r["until"]) == 0 or int(r["until"]) > now
    ]


def _slow(eid: str) -> int:
    conn = _connect()
    try:
        row = conn.execute("SELECT slow FROM event_state WHERE event_id = ?", (eid,)).fetchone()
    finally:
        conn.close()
    return int(row["slow"]) if row else 0


def public_event(event: Optional[Dict[str, Any]], viewer: str = "") -> Optional[Dict[str, Any]]:
    if not event:
        return None
    import json

    try:
        slots = json.loads(event.get("slots") or "[]")
    except (TypeError, ValueError):
        slots = []
    return {
        "id": event["id"],
        "title": event.get("title") or "",
        "description": event.get("description") or "",
        "starts_at": int(event.get("starts_at") or 0),
        "screens": max(1, min(MAX_SLOTS, int(event.get("screens") or 1))),
        "slots": clean_slots(slots),
        "created_at": int(event.get("created_at") or 0),
        "closed": bool(event.get("closed")),
        "owner": event.get("owner") or "",
        "is_owner": can_moderate(event, viewer),
        "path": f"/evento/{event['id']}",
        "room": f"{ROOM_PREFIX}{event['id']}",
        "slow": _slow(event["id"]),
    }


@_safe
def get_event(eid: str, viewer: str) -> Dict[str, Any]:
    event = _row(eid)
    if not event:
        return {"ok": False, "error": "not_found"}
    if event.get("closed") and not can_moderate(event, viewer):
        return {"ok": False, "error": "closed"}
    payload = public_event(event, viewer)
    payload["mods"] = _mods(eid) if can_moderate(event, viewer) else []
    return {"ok": True, "event": payload}


@_safe
def list_events(user_id: str) -> Dict[str, Any]:
    init()
    conn = _connect()
    try:
        if is_owner(user_id):
            rows = conn.execute("SELECT * FROM events ORDER BY created_at DESC LIMIT 60").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM events WHERE owner = ? ORDER BY created_at DESC LIMIT 60",
                (str(user_id),),
            ).fetchall()
    finally:
        conn.close()
    return {"ok": True, "events": [public_event(dict(r), user_id) for r in rows]}


@_safe
def update_event(eid: str, user_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    event = _row(eid)
    if not event:
        return {"ok": False, "error": "not_found"}
    if not can_moderate(event, user_id):
        return {"ok": False, "error": "forbidden"}
    import json

    fields: List[str] = []
    values: List[Any] = []
    if "title" in patch:
        name = re.sub(r"\s+", " ", str(patch.get("title") or "")).strip()[:MAX_TITLE]
        if len(name) < 3:
            return {"ok": False, "error": "bad_title"}
        fields.append("title = ?")
        values.append(name)
    if "description" in patch:
        fields.append("description = ?")
        values.append(str(patch.get("description") or "").strip()[:MAX_DESCRIPTION])
    if "starts_at" in patch:
        try:
            start = int(patch.get("starts_at") or 0)
        except (TypeError, ValueError):
            start = 0
        if start and start < 1_000_000_000:
            start //= 1000
        fields.append("starts_at = ?")
        values.append(start)
    if "screens" in patch:
        try:
            layout = max(1, min(MAX_SLOTS, int(patch.get("screens") or 1)))
        except (TypeError, ValueError):
            layout = 1
        fields.append("screens = ?")
        values.append(layout)
    if "slots" in patch:
        slots = clean_slots(patch.get("slots"))
        fields.append("slots = ?")
        values.append(json.dumps(slots, ensure_ascii=False))
    if "closed" in patch:
        fields.append("closed = ?")
        values.append(1 if patch.get("closed") else 0)
    if not fields:
        return {"ok": False, "error": "nothing_to_update"}
    values.append(eid)
    conn = _connect()
    try:
        conn.execute(f"UPDATE events SET {', '.join(fields)} WHERE id = ?", values)
        conn.commit()
    finally:
        conn.close()
    _forget(eid)
    return {"ok": True, "event": public_event(_row(eid), user_id)}


@_safe
def end_event(eid: str, user_id: str) -> Dict[str, Any]:
    """Finaliza el evento quemando su enlace: la sala y el chat desaparecen.

    No hay vuelta atrás: se borran la fila, los mensajes, los mods y el estado,
    y quien estuviera dentro recibe el aviso y sale del chat y de la voz. La
    página /evento/<id> deja de existir incluso para el dueño.
    """
    event = _row(eid)
    if not event:
        return {"ok": False, "error": "not_found"}
    if not can_moderate(event, user_id):
        return {"ok": False, "error": "forbidden"}
    from streams.livechat.state import get_hub

    room = f"{ROOM_PREFIX}{eid}"
    left = get_hub().close_room(room, "event_ended")
    conn = _connect()
    try:
        conn.execute("DELETE FROM event_messages WHERE event_id = ?", (eid,))
        conn.execute("DELETE FROM event_mods WHERE event_id = ?", (eid,))
        conn.execute("DELETE FROM event_state WHERE event_id = ?", (eid,))
        conn.execute("DELETE FROM events WHERE id = ?", (eid,))
        conn.commit()
    finally:
        conn.close()
    _forget(eid)
    return {"ok": True, "ended": True, "id": eid, "left": left}


# ── moderación del chat del evento ──────────────────────────────────────

def _set_mod(eid: str, uid: str, kind: str, until: int, by_user: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO event_mods (event_id, uid, kind, until, by_user, at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(event_id, uid, kind) DO UPDATE SET until = excluded.until, "
            "by_user = excluded.by_user, at = excluded.at",
            (eid, str(uid), kind, int(until), str(by_user), int(time.time())),
        )
        conn.commit()
    finally:
        conn.close()


def _clear_mod(eid: str, uid: str, kind: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "DELETE FROM event_mods WHERE event_id = ? AND uid = ? AND kind = ?",
            (eid, str(uid), kind),
        )
        conn.commit()
    finally:
        conn.close()


@_safe
def moderate(eid: str, user_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    from streams.livechat.state import get_hub

    event = _row(eid)
    if not event:
        return {"ok": False, "error": "not_found"}
    if not can_moderate(event, user_id):
        return {"ok": False, "error": "forbidden"}
    action = str(body.get("action") or "").strip().lower()
    target = str(body.get("uid") or "").strip()[:40]
    hub = get_hub()
    room = f"{ROOM_PREFIX}{eid}"

    if action in ("mute", "ban", "kick"):
        if not target:
            return {"ok": False, "error": "missing_uid"}
        if action == "mute":
            try:
                minutes = int(body.get("minutes") or 10)
            except (TypeError, ValueError):
                minutes = 10
            minutes = max(1, min(24 * 60, minutes))
            _set_mod(eid, target, "mute", int(time.time()) + minutes * 60, user_id)
            hub.system(room, f"🔇 Silenciado por {minutes} min.")
            return {"ok": True, "action": "mute", "minutes": minutes, "mods": _mods(eid)}
        if action == "ban":
            _set_mod(eid, target, "ban", 0, user_id)
            hub.kick(room, target, "banned")
            hub.system(room, "⛔ Un usuario fue expulsado del evento.")
            return {"ok": True, "action": "ban", "mods": _mods(eid)}
        # kick: sale de la sala pero puede volver.
        hub.kick(room, target, "kicked")
        hub.system(room, "👋 Un usuario salió del evento.")
        return {"ok": True, "action": "kick"}

    if action in ("unmute", "unban"):
        if not target:
            return {"ok": False, "error": "missing_uid"}
        _clear_mod(eid, target, "mute" if action == "unmute" else "ban")
        return {"ok": True, "action": action, "mods": _mods(eid)}

    if action == "slow":
        try:
            seconds = int(body.get("seconds") or 0)
        except (TypeError, ValueError):
            seconds = 0
        seconds = max(0, min(300, seconds))
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO event_state (event_id, slow) VALUES (?, ?) "
                "ON CONFLICT(event_id) DO UPDATE SET slow = excluded.slow",
                (eid, seconds),
            )
            conn.commit()
        finally:
            conn.close()
        _forget(eid)
        hub.system(room, f"🐌 Modo lento: {seconds}s" if seconds else "🐌 Modo lento desactivado.")
        return {"ok": True, "action": "slow", "seconds": seconds}

    if action == "search":
        return {"ok": True, "action": "search", "messages": search_messages(eid, body)}

    if action == "members":
        return {"ok": True, "action": "members", "members": hub.members(room), "mods": _mods(eid)}

    return {"ok": False, "error": "bad_action"}


def search_messages(eid: str, body: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Busca en el historial del evento por texto y/o por autor."""
    text = str(body.get("q") or "").strip()[:80]
    author = str(body.get("author") or "").strip()[:60]
    conn = _connect()
    try:
        sql = "SELECT uid, name, text, ts FROM event_messages WHERE event_id = ?"
        args: List[Any] = [eid]
        if text:
            sql += " AND text LIKE ?"
            args.append(f"%{text}%")
        if author:
            sql += " AND name LIKE ?"
            args.append(f"%{author}%")
        sql += " ORDER BY ts DESC LIMIT 60"
        rows = conn.execute(sql, args).fetchall()
    finally:
        conn.close()
    return [
        {"uid": r["uid"], "name": r["name"], "text": r["text"], "ts": int(r["ts"])}
        for r in rows
    ]


def link_chat(hub_uid: str, user_id: str) -> None:
    """Relaciona el id del chat (hasheado) con la cuenta real."""
    hub_uid = str(hub_uid or "").strip()
    user_id = str(user_id or "").strip()
    if not hub_uid or not user_id:
        return
    init()
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO chat_links (hub_uid, user_id, at) VALUES (?, ?, ?) "
            "ON CONFLICT(hub_uid) DO UPDATE SET user_id = excluded.user_id, at = excluded.at",
            (hub_uid, user_id, int(time.time())),
        )
        conn.commit()
    finally:
        conn.close()


# ── enganches al hub del chat ───────────────────────────────────────────

def guard(room: str, hub_uid: str, action: str, text: str = "") -> Optional[Dict[str, Any]]:
    """Lo llama el hub antes de dejar hablar/entrar: silencio, baneo y lentitud."""
    event = _event_for_room(room)
    if not event:
        return None
    eid = event["id"]
    now = int(time.time())
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT kind, until FROM event_mods WHERE event_id = ? AND uid = ?", (eid, hub_uid)
        ).fetchall()
    finally:
        conn.close()
    for row in rows:
        kind = row["kind"]
        until = int(row["until"] or 0)
        if kind == "ban":
            return {"t": "error", "error": "banned"}
        if kind == "mute" and (until == 0 or until > now):
            if action in ("say", "voice"):
                return {"t": "error", "error": "muted"}

    if action != "say":
        return None
    slow = _slow(eid)
    if slow > 0:
        key = (eid, hub_uid)
        last = _SLOW_STATE.get(key, 0.0)
        if now - last < slow:
            return {"t": "error", "error": "slow_mode", "wait": int(slow - (now - last))}
        _SLOW_STATE[key] = float(now)
    return None


def on_message(room: str, message: Dict[str, Any]) -> None:
    """Guarda el mensaje para que el moderador pueda buscarlo luego."""
    event = _event_for_room(room)
    if not event:
        return
    eid = event["id"]
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO event_messages (event_id, uid, name, text, ts) VALUES (?, ?, ?, ?, ?)",
            (
                eid,
                str(message.get("uid") or ""),
                str(message.get("name") or "")[:60],
                str(message.get("text") or "")[:400],
                int(message.get("ts") or time.time()),
            ),
        )
        # Tope por evento: 4.000 mensajes bastan para buscar y no crecen sin fin.
        conn.execute(
            "DELETE FROM event_messages WHERE event_id = ? AND id <= ("
            "  SELECT id FROM event_messages WHERE event_id = ? ORDER BY id DESC LIMIT 1 OFFSET 4000"
            ")",
            (eid, eid),
        )
        conn.commit()
    except sqlite3.Error as exc:  # noqa: BLE001
        print(f"[events] no se pudo guardar el mensaje: {exc}", flush=True)
    finally:
        conn.close()


def install_hooks() -> None:
    """Conecta el hub con este módulo una sola vez."""
    from streams.livechat.state import get_hub

    init()
    hub = get_hub()
    if getattr(hub, "_events_hooked", False):
        return
    hub.set_guard(guard)
    hub.set_message_sink(on_message)
    hub._events_hooked = True  # type: ignore[attr-defined]


def stats() -> Dict[str, Any]:
    init()
    conn = _connect()
    try:
        total = conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
    finally:
        conn.close()
    # Ojo: no llamar a esta clave «events», que es la lista de la respuesta.
    return {"total_events": int(total), "owners_configured": bool(_owner_idents())}
