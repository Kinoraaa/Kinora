"""Herramientas de administración de Kinora.

Dos cosas que no existían y hacen falta para moderar de verdad:

· `user_ips` guarda la última IP con la que se vio a cada cuenta. Se escribe
  como mucho cada cinco minutos por pareja (cuenta, IP): una petición normal no
  toca la base de datos.
· `ip_bans` bloquea una IP entera (con caducidad) antes de atender nada.

Todo lo de aquí es solo para administradores: el servidor comprueba el permiso
antes de llamar.
"""

from contextlib import closing
from ipaddress import ip_address
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from . import comments

DB_PATH = (
    os.environ.get("KINORA_DB")
    or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "kinora.db")
).strip()

TOUCH_EVERY = 300  # segundos entre escrituras de la misma pareja cuenta/IP
MAX_LIST = 60

_LOCK = threading.Lock()
_READY = False
_TOUCHED: Dict[tuple, float] = {}
# Se consulta la lista activa, incluso para visitantes que cambian de IP.
_BAN_LOCK = threading.Lock()
_BAN_CACHE: Dict[str, Dict[str, Any]] = {}
_BAN_REFRESH_AT = 0.0
_BAN_TTL = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_ips (
    user_id TEXT NOT NULL,
    ip TEXT NOT NULL,
    last_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, ip)
);
CREATE INDEX IF NOT EXISTS idx_user_ips_ip ON user_ips(ip, last_at);
CREATE TABLE IF NOT EXISTS ip_bans (
    ip TEXT PRIMARY KEY,
    until INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    by TEXT NOT NULL DEFAULT '',
    at INTEGER NOT NULL
);
"""

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init() -> None:
    global _READY
    if _READY:
        return
    with _LOCK:
        if _READY:
            return
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        conn = _connect()
        try:
            conn.executescript(SCHEMA)
            for row in conn.execute("SELECT ip, until, reason, by, at FROM ip_bans").fetchall():
                old_ip = row["ip"]
                ip = clean_ip(old_ip)
                if ip and ip != old_ip:
                    conn.execute(
                        """INSERT INTO ip_bans (ip, until, reason, by, at) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(ip) DO UPDATE SET until=excluded.until, reason=excluded.reason,
                            by=excluded.by, at=excluded.at
                        WHERE ip_bans.until != 0 AND (excluded.until = 0 OR excluded.until > ip_bans.until)""",
                        (ip, row["until"], row["reason"], row["by"], row["at"]),
                    )
                    conn.execute("DELETE FROM ip_bans WHERE ip = ?", (old_ip,))
            conn.commit()
        finally:
            conn.close()
        _READY = True


def clean_ip(value: Any) -> str:
    raw = str(value or "").strip()
    if "%" in raw:
        return ""
    try:
        address = ip_address(raw)
    except ValueError:
        return ""
    return str(getattr(address, "ipv4_mapped", None) or address)


def touch_ip(user_id: str, ip: str) -> None:
    """Anota la IP de una cuenta, sin escribir en cada petición."""
    uid = str(user_id or "").strip()
    ip = clean_ip(ip)
    if not uid or not ip or ip.startswith("127.") or ip in ("::1", "localhost"):
        return
    now = time.time()
    key = (uid, ip)
    with _LOCK:
        last = _TOUCHED.get(key, 0)
        if now - last < TOUCH_EVERY:
            return
        _TOUCHED[key] = now
    init()
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO user_ips (user_id, ip, last_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id, ip) DO UPDATE SET last_at = excluded.last_at",
            (uid, ip, int(now)),
        )
        conn.commit()
    finally:
        conn.close()


def ip_banned(ip: str) -> Optional[Dict[str, Any]]:
    """Devuelve el baneo activo de esa IP, o None."""
    global _BAN_CACHE, _BAN_REFRESH_AT
    ip = clean_ip(ip)
    if not ip:
        return None
    init()
    with _BAN_LOCK:
        now = int(time.time())
        if time.monotonic() >= _BAN_REFRESH_AT:
            with closing(_connect()) as conn:
                rows = conn.execute("SELECT * FROM ip_bans WHERE until = 0 OR until > ?", (now,))
                _BAN_CACHE = {row["ip"]: dict(row) for row in rows}
                _BAN_REFRESH_AT = time.monotonic() + _BAN_TTL
        row = _BAN_CACHE.get(ip)
        return row if row and (not row["until"] or row["until"] > now) else None


def ban_ip(ip: str, hours: int = 0, by: str = "", reason: str = "") -> Dict[str, Any]:
    global _BAN_REFRESH_AT
    ip = clean_ip(ip)
    if not ip:
        return {"ok": False, "error": "bad_ip"}
    init()
    now = int(time.time())
    until = now + int(hours) * 3600 if int(hours or 0) > 0 else 0
    with _BAN_LOCK, closing(_connect()) as conn:
        conn.execute(
            "INSERT INTO ip_bans (ip, until, reason, by, at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(ip) DO UPDATE SET until = excluded.until, reason = excluded.reason, "
            "by = excluded.by, at = excluded.at",
            (ip, until, str(reason or "").strip()[:160], str(by or ""), now),
        )
        conn.commit()
        _BAN_REFRESH_AT = 0
    return {"ok": True, "ip": ip, "until": until}


def unban_ip(ip: str) -> Dict[str, Any]:
    global _BAN_REFRESH_AT
    ip = clean_ip(ip)
    if not ip:
        return {"ok": False, "error": "bad_ip"}
    init()
    with _BAN_LOCK, closing(_connect()) as conn:
        conn.execute("DELETE FROM ip_bans WHERE ip = ?", (ip,))
        conn.commit()
        _BAN_REFRESH_AT = 0
    return {"ok": True, "ip": ip}


def list_bans() -> List[Dict[str, Any]]:
    init()
    now = int(time.time())
    conn = _connect()
    try:
        rows = conn.execute("SELECT ip, until, reason, by, at FROM ip_bans ORDER BY at DESC LIMIT 100").fetchall()
        live = []
        expired = []
        for row in rows:
            (expired if int(row["until"]) and int(row["until"]) <= now else live).append(dict(row))
        if expired:
            conn.execute("DELETE FROM ip_bans WHERE until != 0 AND until <= ?", (now,))
            conn.commit()
        return live
    finally:
        conn.close()


def _where(q: str) -> tuple:
    if not q:
        return "", ()
    like = f"%{q}%"
    return " WHERE (u.id LIKE ? OR u.name LIKE ? OR u.email LIKE ? OR u.alias LIKE ?)", (like, like, like, like)


def list_users(q: str = "", offset: int = 0, limit: int = 30) -> Dict[str, Any]:
    """Cuentas registradas con su última IP, actividad y número de comentarios."""
    init()
    comments.init_db()
    q = re.sub(r"\s+", " ", str(q or "")).strip()[:60]
    offset = max(0, int(offset or 0))
    limit = max(1, min(MAX_LIST, int(limit or 30)))
    where, params = _where(q)
    conn = _connect()
    try:
        total = conn.execute(f"SELECT COUNT(*) FROM users u{where}", params).fetchone()[0]
        rows = conn.execute(
            "SELECT u.id, u.name, u.avatar, u.provider, u.created_at, u.account_created_at, u.alias, u.email, "
            "  u.profile_effects_access, "
            "  (SELECT COUNT(*) FROM comments c WHERE c.user_id = u.id) AS comments, "
            "  (SELECT MAX(last_at) FROM user_ips i WHERE i.user_id = u.id) AS last_seen, "
            "  (SELECT ip FROM user_ips i WHERE i.user_id = u.id ORDER BY last_at DESC LIMIT 1) AS ip "
            f"FROM users u{where} "
            "ORDER BY COALESCE(last_seen, u.created_at) DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    finally:
        conn.close()
    bans = list_bans()
    banned = {b["ip"] for b in bans}
    users = []
    for row in rows:
        user = dict(row)
        user["admin"] = comments.is_admin(user["id"])
        user["profile_effects_access"] = user["admin"] or bool(user["profile_effects_access"])
        user["banned_ip"] = bool(user.get("ip") and user["ip"] in banned)
        users.append(user)
    return {"ok": True, "total": int(total), "users": users, "bans": bans, "offset": offset, "limit": limit}


def set_profile_effects_access(uid: Any, enabled: Any) -> tuple[int, Dict[str, Any]]:
    if not isinstance(uid, str) or not uid or not isinstance(enabled, bool):
        return 400, {"ok": False, "error": "bad_effects_access"}
    if comments.is_admin(uid):
        return 409, {"ok": False, "error": "admin_access"}
    conn = comments._connect()
    try:
        with conn:
            updated = conn.execute("UPDATE users SET profile_effects_access = ? WHERE id = ?", (int(enabled), uid))
            if not updated.rowcount:
                return 404, {"ok": False, "error": "user_not_found"}
    finally:
        conn.close()
    return 200, {"ok": True, "uid": uid, "profile_effects_access": enabled}


def online_now() -> List[Dict[str, Any]]:
    """Quién está conectado al chat ahora mismo (para ver actividad real)."""
    try:
        from streams.livechat.state import get_hub

        return get_hub().online()
    except Exception:
        return []
