"""Amigos, mensajes privados y chat global (SQLite de `streams.comments`).

· Solicitudes de amistad por @usuario; al aceptarse nace la amistad (a, b) con
  a < b. Solo los amigos se escriben por privado.
· El chat global es para cuentas con sesión y se automodera: enlaces, insultos,
  spam y ráfagas se rechazan; quien insiste queda silenciado unos minutos.
  Tres reportes ocultan un mensaje hasta que lo revise un moderador.
· Cada mensaje se guarda cifrado (AES-GCM) con una clave que solo vive en la
  VM (`SOCIAL_CHAT_KEY` o `data/social.key`); la conversación va como dato
  asociado, así un mensaje no se puede mover de un chat a otro.
· Nunca se guarda ni se devuelve una IP, un correo o el id interno de una
  cuenta: los amigos se identifican con una clave opaca (HMAC del id).
· Cada feedback es otra conversación (`fb:<id>`) entre quien lo envió y los
  moderadores; las reglas (estado, avisos) están en `streams/feedback.py`.
· Tiempo real con long-polling: `wait()` duerme hasta que algo cambia para esa
  persona (o en el chat global) y el navegador vuelve a pedir el estado.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streams import comments as db
from streams import feedback
from streams.gifs import clean_gif_id

GLOBAL = "global"
MAX_TEXT = 1000
PAGE = 60
MAX_FRIENDS = 500
MAX_PENDING = 50
MAX_REACTIONS = 20
GLOBAL_KEEP = 800
GLOBAL_DAYS = 14
AUTO_HIDE_REPORTS = 3
STRIKES_TO_MUTE = 3
STRIKE_WINDOW = 600
AUTO_MUTE_SECONDS = 600
ONLINE_SECONDS = 70
WAIT_SECONDS = 25.0
QUICK_REACTIONS = ("❤️", "😂", "😮", "😢", "😡", "👍", "🔥", "🍿")

# Quien envió un feedback ve a moderación con una sola cara.
STAFF = {"name": "Kinora", "username": "", "avatar": "", "badge": "", "font": "", "staff": True}

SCHEMA = """
CREATE TABLE IF NOT EXISTS friend_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_id TEXT NOT NULL,
    to_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE (from_id, to_id)
);
CREATE INDEX IF NOT EXISTS idx_friend_requests_to ON friend_requests(to_id, created_at);
CREATE TABLE IF NOT EXISTS friendships (
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (a, b)
);
CREATE INDEX IF NOT EXISTS idx_friendships_b ON friendships(b);
CREATE TABLE IF NOT EXISTS social_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conv TEXT NOT NULL,
    sender_id TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    gif TEXT NOT NULL DEFAULT '',
    reply_to INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_messages_conv ON social_messages(conv, id);
CREATE TABLE IF NOT EXISTS social_reactions (
    message_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    emoji TEXT NOT NULL,
    PRIMARY KEY (message_id, user_id, emoji)
);
CREATE TABLE IF NOT EXISTS social_reads (
    user_id TEXT NOT NULL,
    conv TEXT NOT NULL,
    last_id INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, conv)
);
CREATE TABLE IF NOT EXISTS social_reports (
    message_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (message_id, user_id)
);
CREATE TABLE IF NOT EXISTS social_mutes (
    user_id TEXT PRIMARY KEY,
    until INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS social_strikes (
    user_id TEXT NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_social_strikes_user ON social_strikes(user_id, at);
"""

_READY_FOR = ""
_READY_LOCK = threading.Lock()


def _connect() -> sqlite3.Connection:
    global _READY_FOR
    conn = db._connect()
    if _READY_FOR != db.DB_PATH:
        with _READY_LOCK:
            if _READY_FOR != db.DB_PATH:
                conn.executescript(SCHEMA)
                conn.commit()
                _READY_FOR = db.DB_PATH
    return conn


# ── cifrado ─────────────────────────────────────────────────────────────

_KEY: Optional[bytes] = None
_KEY_LOCK = threading.Lock()


def _key_path() -> str:
    return os.path.join(os.path.dirname(db.DB_PATH) or ".", "social.key")


def _load_key() -> bytes:
    """Clave AES de 256 bits: `SOCIAL_CHAT_KEY` (hex) o un archivo propio.

    No se deriva de STREAM_SIGN_KEY a propósito: rotar esa clave dejaría
    ilegible todo el historial de chats.
    """
    global _KEY
    if _KEY is not None:
        return _KEY
    with _KEY_LOCK:
        if _KEY is not None:
            return _KEY
        raw = (os.environ.get("SOCIAL_CHAT_KEY") or "").strip()
        if re.fullmatch(r"[0-9a-fA-F]{64}", raw):
            _KEY = bytes.fromhex(raw)
            return _KEY
        path = _key_path()
        try:
            with open(path, "r", encoding="ascii") as fh:
                stored = fh.read().strip()
            if re.fullmatch(r"[0-9a-f]{64}", stored):
                _KEY = bytes.fromhex(stored)
                return _KEY
        except OSError:
            pass
        fresh = secrets.token_hex(32)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(fresh)
        _KEY = bytes.fromhex(fresh)
        return _KEY


def _seal(conv: str, text: str) -> str:
    if not text:
        return ""
    nonce = os.urandom(12)
    ct = AESGCM(_load_key()).encrypt(nonce, text.encode("utf-8"), conv.encode("utf-8"))
    return "v1:" + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def _open(conv: str, sealed: str) -> str:
    if not sealed:
        return ""
    if not sealed.startswith("v1:"):
        return ""
    try:
        raw = base64.urlsafe_b64decode(sealed[3:].encode("ascii"))
        return AESGCM(_load_key()).decrypt(raw[:12], raw[12:], conv.encode("utf-8")).decode("utf-8")
    except Exception:
        return ""


def friend_key(uid: str) -> str:
    """Identificador público de una cuenta para el chat (no revela el id)."""
    return hmac.new(_load_key(), f"friend:{uid}".encode("utf-8"), hashlib.sha256).hexdigest()[:20]


def _pair(a: str, b: str) -> Tuple[str, str]:
    return (a, b) if a < b else (b, a)


def _dm_conv(a: str, b: str) -> str:
    x, y = _pair(a, b)
    return f"dm:{x}|{y}"


# ── tiempo real (long-polling) ──────────────────────────────────────────

_COND = threading.Condition()
_SEQ = 0
_USER_SEQ: Dict[str, int] = {}
_GLOBAL_SEQ = 0
_SEEN: Dict[str, float] = {}
_WAITERS: Dict[str, int] = {}
MAX_WAITERS = 4


def _bump(uids: Iterable[str] = (), global_chat: bool = False) -> None:
    global _SEQ, _GLOBAL_SEQ
    with _COND:
        _SEQ += 1
        for uid in uids:
            if uid:
                _USER_SEQ[uid] = _SEQ
        if global_chat:
            _GLOBAL_SEQ = _SEQ
        if len(_USER_SEQ) > 20000:
            for uid in list(_USER_SEQ)[:5000]:
                _USER_SEQ.pop(uid, None)
        _COND.notify_all()


def current_seq() -> int:
    with _COND:
        return _SEQ


def touch(uid: str) -> None:
    _SEEN[uid] = time.time()
    if len(_SEEN) > 50000:
        cutoff = time.time() - ONLINE_SECONDS
        for key in [k for k, v in _SEEN.items() if v < cutoff]:
            _SEEN.pop(key, None)


def is_online(uid: str) -> bool:
    return time.time() - _SEEN.get(uid, 0) < ONLINE_SECONDS


def wait(uid: str, since: Any, want_global: bool = False, timeout: float = WAIT_SECONDS) -> Dict[str, Any]:
    """Bloquea hasta que haya novedades para `uid` (o el global) o venza el plazo."""
    try:
        since = int(since)
    except (TypeError, ValueError):
        since = -1
    touch(uid)
    with _COND:
        if _WAITERS.get(uid, 0) >= MAX_WAITERS:
            return {"ok": False, "error": "busy", "v": _SEQ}
        _WAITERS[uid] = _WAITERS.get(uid, 0) + 1
        try:
            if since < 0 or since > _SEQ:
                return {"ok": True, "v": _SEQ, "changed": True}
            deadline = time.monotonic() + max(1.0, min(float(timeout), 30.0))

            def changed() -> bool:
                return _USER_SEQ.get(uid, 0) > since or (want_global and _GLOBAL_SEQ > since)

            while not changed():
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                _COND.wait(left)
            return {"ok": True, "v": _SEQ, "changed": changed()}
        finally:
            _WAITERS[uid] -= 1
            if not _WAITERS[uid]:
                _WAITERS.pop(uid, None)
            touch(uid)


# ── utilidades ──────────────────────────────────────────────────────────

def _user(conn: sqlite3.Connection, uid: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def _public_user(conn: sqlite3.Connection, row: Optional[sqlite3.Row]) -> Dict[str, Any]:
    if row is None:
        return {"name": "Kinora", "username": "", "avatar": "", "badge": "", "font": ""}
    return {
        "name": db._display_name(row),
        "username": row["username"] or "",
        "avatar": db._avatar_of(row),
        "badge": db.badge_of(row["id"], conn).get("id", ""),
        "font": row["name_font"] or "",
    }


def _friends_of(conn: sqlite3.Connection, uid: str) -> List[str]:
    rows = conn.execute(
        "SELECT b AS other FROM friendships WHERE a = ? UNION SELECT a AS other FROM friendships WHERE b = ?",
        (uid, uid),
    ).fetchall()
    return [row["other"] for row in rows]


def _are_friends(conn: sqlite3.Connection, a: str, b: str) -> bool:
    x, y = _pair(a, b)
    return conn.execute("SELECT 1 FROM friendships WHERE a = ? AND b = ?", (x, y)).fetchone() is not None


def _resolve_friend(conn: sqlite3.Connection, uid: str, key: Any) -> str:
    key = str(key or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{20}", key):
        return ""
    for other in _friends_of(conn, uid):
        if hmac.compare_digest(friend_key(other), key):
            return other
    return ""


def _ticket(conn: sqlite3.Connection, uid: str, conv: Any) -> Optional[sqlite3.Row]:
    """Feedback de una conversación `fb:<id>` que `uid` puede ver, o None."""
    text = str(conv or "").strip().lower()
    return feedback.ticket_for(conn, uid, text[3:]) if text.startswith("fb:") else None


def _conv_for(conn: sqlite3.Connection, uid: str, target: Any) -> Tuple[str, str]:
    """('global', ''), ('dm:a|b', id del amigo) o ('fb:id', autor); ('', '') si no se puede."""
    if str(target or "").strip().lower() == GLOBAL:
        return GLOBAL, ""
    ticket = _ticket(conn, uid, target)
    if ticket is not None:
        return f"fb:{ticket['id']}", ticket["user_id"]
    other = _resolve_friend(conn, uid, target)
    return (_dm_conv(uid, other), other) if other else ("", "")


def _clean_text(raw: Any) -> str:
    text = unicodedata.normalize("NFC", str(raw or ""))
    # Sin caracteres de control (salvo saltos de línea) ni direccionales que
    # disfrazan texto; como mucho tres saltos seguidos.
    text = "".join(
        ch for ch in text
        if ch in "\n" or (unicodedata.category(ch) not in ("Cc", "Cf") or ch in "‍️")
    )
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_EMOJI_BAD = re.compile(r"[\sA-Za-z0-9<>&\"'`]")


def _clean_emoji(raw: Any) -> str:
    value = unicodedata.normalize("NFC", str(raw or "").strip())
    if not value or len(value) > 12 or _EMOJI_BAD.search(value):
        return ""
    # Al menos un símbolo de verdad (So/Sk): nada de puntuación suelta.
    if not any(unicodedata.category(ch) in ("So", "Sk") for ch in value):
        return ""
    return value


def _banned(row: Optional[sqlite3.Row]) -> bool:
    return row is not None and int(row["banned_until"] or 0) > int(time.time())


def _muted_until(conn: sqlite3.Connection, uid: str) -> int:
    row = conn.execute("SELECT until FROM social_mutes WHERE user_id = ?", (uid,)).fetchone()
    until = int(row["until"]) if row else 0
    return until if until > int(time.time()) else 0


# ── amistades ───────────────────────────────────────────────────────────

def relation(viewer_id: str, other_id: str) -> Dict[str, Any]:
    """Estado de amistad para el botón del perfil."""
    if not viewer_id or not other_id or viewer_id == other_id:
        return {"status": "self" if viewer_id and viewer_id == other_id else "none"}
    conn = _connect()
    try:
        if _are_friends(conn, viewer_id, other_id):
            return {"status": "friends", "key": friend_key(other_id)}
        sent = conn.execute(
            "SELECT id FROM friend_requests WHERE from_id = ? AND to_id = ?", (viewer_id, other_id)
        ).fetchone()
        if sent:
            return {"status": "sent", "request": sent["id"]}
        got = conn.execute(
            "SELECT id FROM friend_requests WHERE from_id = ? AND to_id = ?", (other_id, viewer_id)
        ).fetchone()
        if got:
            return {"status": "received", "request": got["id"]}
        return {"status": "none"}
    finally:
        conn.close()


def _make_friends(conn: sqlite3.Connection, a: str, b: str, now: int) -> None:
    x, y = _pair(a, b)
    conn.execute("INSERT OR IGNORE INTO friendships (a, b, created_at) VALUES (?, ?, ?)", (x, y, now))
    conn.execute(
        "DELETE FROM friend_requests WHERE (from_id = ? AND to_id = ?) OR (from_id = ? AND to_id = ?)",
        (a, b, b, a),
    )
    conn.execute(
        "DELETE FROM notifications WHERE kind = 'friend_request' AND "
        "((user_id = ? AND actor_id = ?) OR (user_id = ? AND actor_id = ?))",
        (a, b, b, a),
    )


def send_request(uid: str, username: Any) -> Dict[str, Any]:
    handle = str(username or "").strip().lstrip("@").lower()[:20]
    if not re.fullmatch(r"[a-z0-9_.]{2,20}", handle):
        return {"ok": False, "error": "not_found"}
    now = int(time.time())
    conn = _connect()
    try:
        me = _user(conn, uid)
        if me is None:
            return {"ok": False, "error": "auth_required"}
        if _banned(me):
            return {"ok": False, "error": "banned"}
        target = conn.execute("SELECT * FROM users WHERE username = ?", (handle,)).fetchone()
        if target is None:
            return {"ok": False, "error": "not_found"}
        other = target["id"]
        if other == uid:
            return {"ok": False, "error": "self"}
        if _are_friends(conn, uid, other):
            return {"ok": True, "status": "friends", "key": friend_key(other)}
        if len(_friends_of(conn, uid)) >= MAX_FRIENDS:
            return {"ok": False, "error": "friend_limit"}
        # Si la otra persona ya me había invitado, enviar equivale a aceptar.
        if conn.execute(
            "SELECT 1 FROM friend_requests WHERE from_id = ? AND to_id = ?", (other, uid)
        ).fetchone():
            _make_friends(conn, uid, other, now)
            conn.execute(
                "INSERT INTO notifications (user_id, comment_id, actor_id, kind, created_at) VALUES (?, 0, ?, 'friend_accept', ?)",
                (other, uid, now),
            )
            conn.commit()
            _bump((uid, other))
            return {"ok": True, "status": "friends", "key": friend_key(other)}
        if conn.execute(
            "SELECT 1 FROM friend_requests WHERE from_id = ? AND to_id = ?", (uid, other)
        ).fetchone():
            return {"ok": True, "status": "sent"}
        pending = conn.execute(
            "SELECT COUNT(*) FROM friend_requests WHERE from_id = ?", (uid,)
        ).fetchone()[0]
        if int(pending) >= MAX_PENDING:
            return {"ok": False, "error": "pending_limit"}
        cur = conn.execute(
            "INSERT INTO friend_requests (from_id, to_id, created_at) VALUES (?, ?, ?)", (uid, other, now)
        )
        conn.execute(
            "INSERT INTO notifications (user_id, comment_id, actor_id, kind, created_at) VALUES (?, ?, ?, 'friend_request', ?)",
            (other, cur.lastrowid, uid, now),
        )
        conn.commit()
        _bump((uid, other))
        return {"ok": True, "status": "sent", "request": cur.lastrowid}
    finally:
        conn.close()


def respond(uid: str, request_id: Any, accept: Any) -> Dict[str, Any]:
    try:
        rid = int(request_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "not_found"}
    accept = accept in (True, 1, "1", "true", "yes")
    now = int(time.time())
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM friend_requests WHERE id = ? AND to_id = ?", (rid, uid)
        ).fetchone()
        if row is None:
            return {"ok": False, "error": "not_found"}
        other = row["from_id"]
        if accept:
            if len(_friends_of(conn, uid)) >= MAX_FRIENDS:
                return {"ok": False, "error": "friend_limit"}
            _make_friends(conn, uid, other, now)
            conn.execute(
                "INSERT INTO notifications (user_id, comment_id, actor_id, kind, created_at) VALUES (?, 0, ?, 'friend_accept', ?)",
                (other, uid, now),
            )
        else:
            conn.execute("DELETE FROM friend_requests WHERE id = ?", (rid,))
            conn.execute(
                "DELETE FROM notifications WHERE kind = 'friend_request' AND user_id = ? AND comment_id = ?",
                (uid, rid),
            )
        conn.commit()
        _bump((uid, other))
        result: Dict[str, Any] = {"ok": True, "status": "friends" if accept else "none"}
        if accept:
            result["key"] = friend_key(other)
        return result
    finally:
        conn.close()


def cancel_request(uid: str, request_id: Any) -> Dict[str, Any]:
    try:
        rid = int(request_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "not_found"}
    conn = _connect()
    try:
        row = conn.execute("SELECT to_id FROM friend_requests WHERE id = ? AND from_id = ?", (rid, uid)).fetchone()
        if row is None:
            return {"ok": False, "error": "not_found"}
        conn.execute("DELETE FROM friend_requests WHERE id = ?", (rid,))
        conn.execute(
            "DELETE FROM notifications WHERE kind = 'friend_request' AND user_id = ? AND comment_id = ?",
            (row["to_id"], rid),
        )
        conn.commit()
        _bump((uid, row["to_id"]))
        return {"ok": True, "status": "none"}
    finally:
        conn.close()


def remove_friend(uid: str, key: Any) -> Dict[str, Any]:
    conn = _connect()
    try:
        other = _resolve_friend(conn, uid, key)
        if not other:
            return {"ok": False, "error": "not_found"}
        x, y = _pair(uid, other)
        conn.execute("DELETE FROM friendships WHERE a = ? AND b = ?", (x, y))
        conn.commit()
        _bump((uid, other))
        return {"ok": True, "status": "none"}
    finally:
        conn.close()


# ── estado del panel ────────────────────────────────────────────────────

def _last_read(conn: sqlite3.Connection, uid: str, conv: str) -> int:
    row = conn.execute("SELECT last_id FROM social_reads WHERE user_id = ? AND conv = ?", (uid, conv)).fetchone()
    return int(row["last_id"]) if row else 0


def _summary(conn: sqlite3.Connection, uid: str, conv: str) -> Tuple[int, Optional[Dict[str, Any]]]:
    """No leídos y último mensaje de una conversación privada."""
    unread = conn.execute(
        "SELECT COUNT(*) FROM social_messages WHERE conv = ? AND id > ? AND sender_id <> ? AND hidden = 0",
        (conv, _last_read(conn, uid, conv), uid),
    ).fetchone()[0]
    last = conn.execute(
        "SELECT id, sender_id, body, gif, created_at FROM social_messages WHERE conv = ? AND hidden = 0 "
        "ORDER BY id DESC LIMIT 1",
        (conv,),
    ).fetchone()
    if last is None:
        return int(unread), None
    text = _open(conv, last["body"])
    return int(unread), {
        "text": (text[:80] + "…") if len(text) > 80 else text,
        "gif": bool(last["gif"]),
        "mine": last["sender_id"] == uid,
        "at": int(last["created_at"]),
    }


def state(uid: str) -> Dict[str, Any]:
    touch(uid)
    conn = _connect()
    try:
        me = _user(conn, uid)
        if me is None:
            return {"ok": False, "error": "auth_required"}
        friends = []
        for other in _friends_of(conn, uid):
            row = _user(conn, other)
            if row is None:
                continue
            unread, preview = _summary(conn, uid, _dm_conv(uid, other))
            friends.append(
                {
                    "key": friend_key(other),
                    **_public_user(conn, row),
                    "online": is_online(other),
                    "unread": unread,
                    "last": preview,
                }
            )
        friends.sort(key=lambda f: (-(f["last"] or {}).get("at", 0), f["name"].lower()))
        incoming = [
            {"id": r["id"], "at": int(r["created_at"]), **_public_user(conn, _user(conn, r["from_id"]))}
            for r in conn.execute(
                "SELECT id, from_id, created_at FROM friend_requests WHERE to_id = ? ORDER BY created_at DESC LIMIT 50",
                (uid,),
            )
        ]
        outgoing = [
            {"id": r["id"], "at": int(r["created_at"]), **_public_user(conn, _user(conn, r["to_id"]))}
            for r in conn.execute(
                "SELECT id, to_id, created_at FROM friend_requests WHERE from_id = ? ORDER BY created_at DESC LIMIT 50",
                (uid,),
            )
        ]
        tickets = []
        for row in feedback.own_tickets(conn, uid):
            unread, preview = _summary(conn, uid, f"fb:{row['id']}")
            tickets.append({**feedback.ticket_view(row), "key": f"fb:{row['id']}", "unread": unread, "last": preview})
        tickets.sort(key=lambda t: -(t["last"] or {"at": t["created_at"]})["at"])
        admin = db.is_admin(uid)
        g_seen = _last_read(conn, uid, GLOBAL)
        g_unread = conn.execute(
            "SELECT COUNT(*) FROM social_messages WHERE conv = ? AND id > ? AND sender_id <> ? AND hidden = 0",
            (GLOBAL, g_seen, uid),
        ).fetchone()[0]
        return {
            "ok": True,
            "v": current_seq(),
            "me": {**_public_user(conn, me), "admin": admin},
            "friends": friends,
            "tickets": tickets,
            "feedback_waiting": feedback.waiting_count(conn) if admin else 0,
            "incoming": incoming,
            "outgoing": outgoing,
            "global_unread": min(int(g_unread), 99),
            "muted_until": _muted_until(conn, uid),
            "quick": list(QUICK_REACTIONS),
        }
    finally:
        conn.close()


INBOX_PAGE = 30
INBOX_MAX = 600


def inbox(uid: str, category: Any = "", status: Any = "", limit: Any = None) -> Dict[str, Any]:
    """Bandeja de Feedback del equipo: cada envío es un chat más, también los ya cerrados."""
    conn = _connect()
    try:
        if not db.is_admin(uid):
            return {"ok": False, "error": "forbidden"}
        try:
            limit = max(INBOX_PAGE, min(INBOX_MAX, int(limit)))
        except (TypeError, ValueError):
            limit = INBOX_PAGE
        rows = feedback.inbox(conn, category, status, limit + 1)
        people: Dict[str, Dict[str, Any]] = {}
        items = []
        for row in rows[:limit]:
            owner = row["user_id"]
            if owner not in people:
                user = _user(conn, owner)
                people[owner] = _public_user(conn, user)
                if user is None:
                    people[owner]["name"] = row["author_name"] or "Kinora"
            items.append({
                **feedback.ticket_view(row), "key": f"fb:{row['id']}", "author": people[owner],
                "waiting": bool(row["waiting"]), "last": _summary(conn, uid, f"fb:{row['id']}")[1],
            })
        return {"ok": True, "items": items, "more": len(rows) > limit, "waiting": feedback.waiting_count(conn)}
    finally:
        conn.close()


# ── mensajes ────────────────────────────────────────────────────────────

def _message(conn, uid: str, row, authors: Dict[str, Dict[str, Any]], admin: bool, own_ticket: bool = False) -> Dict[str, Any]:
    def load(who: str) -> None:
        if who not in authors:
            authors[who] = STAFF if own_ticket and who != uid else _public_user(conn, _user(conn, who))

    sender = row["sender_id"]
    load(sender)
    conv = row["conv"]
    reply = None
    if row["reply_to"]:
        parent = conn.execute(
            "SELECT id, sender_id, body, gif, hidden FROM social_messages WHERE id = ? AND conv = ?",
            (row["reply_to"], conv),
        ).fetchone()
        if parent is not None:
            load(parent["sender_id"])
            text = "" if parent["hidden"] else _open(conv, parent["body"])
            reply = {
                "id": parent["id"],
                "name": authors[parent["sender_id"]]["name"],
                "text": (text[:120] + "…") if len(text) > 120 else text,
                "gif": bool(parent["gif"]) and not parent["hidden"],
                "hidden": bool(parent["hidden"]),
            }
    counts: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute(
        "SELECT emoji, user_id FROM social_reactions WHERE message_id = ? ORDER BY rowid", (row["id"],)
    ):
        entry = counts.setdefault(r["emoji"], {"e": r["emoji"], "n": 0, "me": False})
        entry["n"] += 1
        entry["me"] = entry["me"] or r["user_id"] == uid
    return {
        "id": row["id"],
        "mine": sender == uid,
        "author": authors[sender],
        "text": _open(conv, row["body"]),
        "gif": row["gif"] or "",
        "reply": reply,
        "reactions": list(counts.values()),
        "at": int(row["created_at"]),
        "can_delete": sender == uid or (admin and conv == GLOBAL),
        "can_mute": admin and conv == GLOBAL and sender != uid,
    }


def messages(uid: str, target: Any, before: Any = None) -> Dict[str, Any]:
    touch(uid)
    conn = _connect()
    try:
        conv, other = _conv_for(conn, uid, target)
        if not conv:
            return {"ok": False, "error": "not_friends"}
        ticket = _ticket(conn, uid, conv)
        own_ticket = ticket is not None and other == uid
        try:
            before_id = int(before) if before not in (None, "") else 0
        except (TypeError, ValueError):
            before_id = 0
        params: List[Any] = [conv]
        where = "conv = ? AND hidden = 0"
        if before_id > 0:
            where += " AND id < ?"
            params.append(before_id)
        rows = conn.execute(
            f"SELECT * FROM social_messages WHERE {where} ORDER BY id DESC LIMIT ?", (*params, PAGE + 1)
        ).fetchall()
        more = len(rows) > PAGE
        rows = list(reversed(rows[:PAGE]))
        admin = db.is_admin(uid)
        authors: Dict[str, Dict[str, Any]] = {}
        return {
            "ok": True,
            "items": [_message(conn, uid, row, authors, admin, own_ticket) for row in rows],
            "more": more,
            **({"ticket": {
                **feedback.ticket_view(ticket),
                "manage": admin,
                # Volvió a escribir después de atendida: se puede dar por vista sin contestar.
                "follow_up": admin and bool(ticket["follow_up"]),
                "author": None if own_ticket else _public_user(conn, _user(conn, other)),
            }} if ticket is not None else {}),
            "muted_until": _muted_until(conn, uid) if conv == GLOBAL else 0,
        }
    finally:
        conn.close()


def _strike(conn: sqlite3.Connection, uid: str, now: int) -> int:
    """Anota un mensaje rechazado; a la tercera en 10 min, silencio automático."""
    conn.execute("INSERT INTO social_strikes (user_id, at) VALUES (?, ?)", (uid, now))
    conn.execute("DELETE FROM social_strikes WHERE at < ?", (now - STRIKE_WINDOW,))
    count = conn.execute(
        "SELECT COUNT(*) FROM social_strikes WHERE user_id = ? AND at >= ?", (uid, now - STRIKE_WINDOW)
    ).fetchone()[0]
    if int(count) >= STRIKES_TO_MUTE:
        until = now + AUTO_MUTE_SECONDS
        conn.execute(
            "INSERT INTO social_mutes (user_id, until) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET until = MAX(until, excluded.until)",
            (uid, until),
        )
        conn.execute("DELETE FROM social_strikes WHERE user_id = ?", (uid,))
        return until
    return 0


_FLOOD: Dict[str, List[float]] = {}
_FLOOD_LOCK = threading.Lock()


def _flooding(uid: str, conv: str) -> bool:
    """Ráfagas: en el global como mucho 1 mensaje cada 1,5 s y 10 por minuto."""
    now = time.time()
    per_minute = 10 if conv == GLOBAL else 40
    gap = 1.5 if conv == GLOBAL else 0.4
    with _FLOOD_LOCK:
        key = f"{uid}:{'g' if conv == GLOBAL else 'd'}"
        stamps = [t for t in _FLOOD.get(key, []) if now - t < 60]
        if stamps and now - stamps[-1] < gap or len(stamps) >= per_minute:
            _FLOOD[key] = stamps
            return True
        stamps.append(now)
        _FLOOD[key] = stamps
        if len(_FLOOD) > 20000:
            _FLOOD.clear()
        return False


def _automod(text: str) -> str:
    """Motivo de rechazo en el chat global, o '' si el texto pasa."""
    if not text:
        return ""
    low = text.lower()
    if re.search(r"(https?://|www\.|discord\.gg/|t\.me/|\b[a-z0-9-]+\.(com|net|org|xyz|gg|io|co|me|tv|ly)\b)", low):
        return "links"
    if db._looks_spam(text):
        return "blocked_words"
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) >= 12 and sum(ch.isupper() for ch in letters) / len(letters) > 0.8:
        return "caps"
    return ""


def send(uid: str, target: Any, text: Any, gif: Any = "", reply_to: Any = None) -> Dict[str, Any]:
    body = _clean_text(text)
    gif_id = clean_gif_id(gif)
    if not body and not gif_id:
        return {"ok": False, "error": "empty"}
    if len(body) > MAX_TEXT:
        return {"ok": False, "error": "too_long"}
    now = int(time.time())
    conn = _connect()
    try:
        me = _user(conn, uid)
        if me is None:
            return {"ok": False, "error": "auth_required"}
        if _banned(me):
            return {"ok": False, "error": "banned"}
        conv, other = _conv_for(conn, uid, target)
        if not conv:
            return {"ok": False, "error": "not_friends"}
        if conv == GLOBAL:
            muted = _muted_until(conn, uid)
            if muted:
                return {"ok": False, "error": "muted", "until": muted}
        if _flooding(uid, conv):
            return {"ok": False, "error": "slow_down"}
        if conv == GLOBAL:
            reason = _automod(body)
            if not reason:
                dup = conn.execute(
                    "SELECT body FROM social_messages WHERE conv = ? AND sender_id = ? AND created_at >= ? "
                    "ORDER BY id DESC LIMIT 1",
                    (GLOBAL, uid, now - 60),
                ).fetchone()
                if dup is not None and body and _open(GLOBAL, dup["body"]).lower() == body.lower():
                    reason = "duplicate"
            if reason:
                until = _strike(conn, uid, now)
                conn.commit()
                return {"ok": False, "error": "automod", "reason": reason, **({"until": until} if until else {})}
        reply_id = 0
        if reply_to not in (None, "", 0, "0"):
            try:
                candidate = int(reply_to)
            except (TypeError, ValueError):
                candidate = 0
            if candidate and conn.execute(
                "SELECT 1 FROM social_messages WHERE id = ? AND conv = ?", (candidate, conv)
            ).fetchone():
                reply_id = candidate
        cur = conn.execute(
            "INSERT INTO social_messages (conv, sender_id, body, gif, reply_to, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (conv, uid, _seal(conv, body), gif_id, reply_id, now),
        )
        conn.execute(
            "INSERT INTO social_reads (user_id, conv, last_id) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id, conv) DO UPDATE SET last_id = MAX(last_id, excluded.last_id)",
            (uid, conv, cur.lastrowid),
        )
        if conv == GLOBAL and cur.lastrowid % 50 == 0:
            _prune_global(conn, now)
        ticket = _ticket(conn, uid, conv)
        if ticket is not None:
            feedback.on_message(conn, ticket, uid)
        conn.commit()
        _bump((uid, *_members(conn, conv)), global_chat=conv == GLOBAL)
        return {"ok": True, "id": cur.lastrowid}
    finally:
        conn.close()


def _prune_global(conn: sqlite3.Connection, now: int) -> None:
    edge = conn.execute(
        "SELECT id FROM social_messages WHERE conv = ? ORDER BY id DESC LIMIT 1 OFFSET ?", (GLOBAL, GLOBAL_KEEP)
    ).fetchone()
    cutoff = now - GLOBAL_DAYS * 86400
    stale = conn.execute(
        "SELECT id FROM social_messages WHERE conv = ? AND (created_at < ? OR id <= ?)",
        (GLOBAL, cutoff, edge["id"] if edge else 0),
    ).fetchall()
    ids = [row["id"] for row in stale]
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        conn.execute(f"DELETE FROM social_reactions WHERE message_id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM social_reports WHERE message_id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM social_messages WHERE id IN ({marks})", chunk)


def _message_for(conn: sqlite3.Connection, uid: str, message_id: Any):
    """Fila del mensaje si `uid` puede verlo (global o un chat suyo)."""
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute("SELECT * FROM social_messages WHERE id = ?", (mid,)).fetchone()
    if row is None:
        return None
    conv = row["conv"]
    if conv == GLOBAL:
        return row
    return row if uid in _members(conn, conv) else None


def _members(conn: sqlite3.Connection, conv: str) -> Tuple[str, ...]:
    if conv.startswith("dm:"):
        return tuple(conv[3:].split("|"))
    if conv.startswith("fb:"):
        row = conn.execute("SELECT user_id FROM feedback WHERE id = ?", (int(conv[3:]),)).fetchone()
        return tuple(feedback.audience(row["user_id"])) if row else ()
    return ()


def react(uid: str, message_id: Any, emoji: Any) -> Dict[str, Any]:
    value = _clean_emoji(emoji)
    if not value:
        return {"ok": False, "error": "bad_emoji"}
    conn = _connect()
    try:
        row = _message_for(conn, uid, message_id)
        if row is None or row["hidden"]:
            return {"ok": False, "error": "not_found"}
        if row["conv"].startswith("dm:") and not _are_friends(conn, *_members(conn, row["conv"])):
            return {"ok": False, "error": "not_friends"}
        if _banned(_user(conn, uid)):
            return {"ok": False, "error": "banned"}
        exists = conn.execute(
            "SELECT 1 FROM social_reactions WHERE message_id = ? AND user_id = ? AND emoji = ?",
            (row["id"], uid, value),
        ).fetchone()
        if exists:
            conn.execute(
                "DELETE FROM social_reactions WHERE message_id = ? AND user_id = ? AND emoji = ?",
                (row["id"], uid, value),
            )
        else:
            kinds = conn.execute(
                "SELECT COUNT(DISTINCT emoji) FROM social_reactions WHERE message_id = ?", (row["id"],)
            ).fetchone()[0]
            known = conn.execute(
                "SELECT 1 FROM social_reactions WHERE message_id = ? AND emoji = ?", (row["id"], value)
            ).fetchone()
            if int(kinds) >= MAX_REACTIONS and not known:
                return {"ok": False, "error": "reaction_limit"}
            mine = conn.execute(
                "SELECT COUNT(*) FROM social_reactions WHERE message_id = ? AND user_id = ?", (row["id"], uid)
            ).fetchone()[0]
            if int(mine) >= 6:
                return {"ok": False, "error": "reaction_limit"}
            conn.execute(
                "INSERT INTO social_reactions (message_id, user_id, emoji) VALUES (?, ?, ?)", (row["id"], uid, value)
            )
        conn.commit()
        _bump(_members(conn, row["conv"]) or (uid,), global_chat=row["conv"] == GLOBAL)
        return {"ok": True, "active": not exists}
    finally:
        conn.close()


def mark_read(uid: str, target: Any, last_id: Any) -> Dict[str, Any]:
    try:
        mid = int(last_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_id"}
    conn = _connect()
    try:
        conv, _other = _conv_for(conn, uid, target)
        if not conv:
            return {"ok": False, "error": "not_friends"}
        top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM social_messages WHERE conv = ?", (conv,)).fetchone()[0]
        mid = max(0, min(mid, int(top)))
        conn.execute(
            "INSERT INTO social_reads (user_id, conv, last_id) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id, conv) DO UPDATE SET last_id = MAX(last_id, excluded.last_id)",
            (uid, conv, mid),
        )
        ticket = _ticket(conn, uid, conv)
        if ticket is not None:
            feedback.on_read(conn, ticket, uid)
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def delete(uid: str, message_id: Any) -> Dict[str, Any]:
    conn = _connect()
    try:
        row = _message_for(conn, uid, message_id)
        if row is None:
            return {"ok": False, "error": "not_found"}
        admin = db.is_admin(uid)
        if row["sender_id"] != uid and not (admin and row["conv"] == GLOBAL):
            return {"ok": False, "error": "forbidden"}
        conn.execute("DELETE FROM social_reactions WHERE message_id = ?", (row["id"],))
        conn.execute("DELETE FROM social_reports WHERE message_id = ?", (row["id"],))
        # Se borra el texto, no la fila: las respuestas siguen apuntando a algo.
        conn.execute("UPDATE social_messages SET hidden = 1, body = '', gif = '' WHERE id = ?", (row["id"],))
        conn.commit()
        _bump(_members(conn, row["conv"]) or (uid,), global_chat=row["conv"] == GLOBAL)
        return {"ok": True}
    finally:
        conn.close()


def report(uid: str, message_id: Any) -> Dict[str, Any]:
    now = int(time.time())
    conn = _connect()
    try:
        row = _message_for(conn, uid, message_id)
        if row is None or row["conv"] != GLOBAL:
            return {"ok": False, "error": "not_found"}
        if row["sender_id"] == uid:
            return {"ok": False, "error": "own_message"}
        conn.execute(
            "INSERT OR IGNORE INTO social_reports (message_id, user_id, created_at) VALUES (?, ?, ?)",
            (row["id"], uid, now),
        )
        count = conn.execute("SELECT COUNT(*) FROM social_reports WHERE message_id = ?", (row["id"],)).fetchone()[0]
        hidden = int(count) >= AUTO_HIDE_REPORTS
        if hidden:
            conn.execute("UPDATE social_messages SET hidden = 1 WHERE id = ?", (row["id"],))
            _strike(conn, row["sender_id"], now)
        conn.commit()
        if hidden:
            _bump((), global_chat=True)
        return {"ok": True, "hidden": hidden}
    finally:
        conn.close()


def mute(admin_id: str, message_id: Any, minutes: Any = 60) -> Dict[str, Any]:
    """Moderador: silencia en el chat global al autor de un mensaje."""
    if not db.is_admin(admin_id):
        return {"ok": False, "error": "forbidden"}
    try:
        minutes = max(0, min(int(minutes), 60 * 24 * 30))
    except (TypeError, ValueError):
        minutes = 60
    now = int(time.time())
    conn = _connect()
    try:
        row = _message_for(conn, admin_id, message_id)
        if row is None or row["conv"] != GLOBAL:
            return {"ok": False, "error": "not_found"}
        until = now + minutes * 60 if minutes else 0
        conn.execute(
            "INSERT INTO social_mutes (user_id, until) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET until = excluded.until",
            (row["sender_id"], until),
        )
        conn.commit()
        _bump((row["sender_id"],), global_chat=True)
        return {"ok": True, "until": until}
    finally:
        conn.close()
