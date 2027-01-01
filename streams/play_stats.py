"""Personas únicas que reproducen contenido, por día y por mes.

· Se cuenta una vez por persona y día al pedir un stream (`/api/stream`):
  con sesión por cuenta, sin sesión por navegador (cookie de reproducción).
· No se guarda ni el id de la cuenta ni la IP: solo un HMAC que cambia cada
  mes, así que dos meses distintos no se pueden cruzar entre sí.
· Se conservan 400 días.

Consulta en la VM:  python3 -m streams.play_stats [días]
"""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

from streams import comments as db

KEEP_DAYS = 400
# Colombia (UTC-5, sin horario de verano): el «día» corta a medianoche local.
TZ = timezone(timedelta(hours=-5))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS play_daily (
    day TEXT NOT NULL,
    who TEXT NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (day, who)
);
CREATE INDEX IF NOT EXISTS play_daily_kind ON play_daily (day, kind);
"""

_LOCK = threading.Lock()
_READY = False
_SEEN: set = set()
_SEEN_DAY = ""
_PRUNED_DAY = ""


def _today(now: float | None = None) -> str:
    return datetime.fromtimestamp(now if now is not None else time.time(), TZ).strftime("%Y-%m-%d")


def _secret() -> bytes:
    raw = os.environ.get("STREAM_SIGN_KEY") or os.environ.get("SOCIAL_CHAT_KEY") or "kinora-play-stats"
    return hashlib.sha256(b"play-stats:" + raw.encode("utf-8")).digest()


def _who(identity: str, month: str) -> str:
    return hmac.new(_secret(), f"{month}|{identity}".encode("utf-8"), "sha256").hexdigest()[:32]


def person(user_id: str = "", browser: str = "", scope: str = "") -> str:
    """Huella de quien pide algo, distinta en cada `scope`. Vacía si no se sabe quién es."""
    identity = f"u:{user_id}" if user_id else f"g:{browser}" if browser else ""
    return _who(identity, scope) if identity else ""


def _connect() -> sqlite3.Connection:
    global _READY
    conn = db._connect()
    if not _READY:
        conn.executescript(_SCHEMA)
        _READY = True
    return conn


def record(user_id: str = "", browser: str = "", now: float | None = None) -> None:
    """Anota que esta persona reprodujo algo hoy. Nunca lanza excepciones."""
    global _SEEN_DAY, _PRUNED_DAY
    if user_id:
        identity, kind = f"u:{user_id}", "user"
    elif browser:
        identity, kind = f"g:{browser}", "guest"
    else:
        return
    day = _today(now)
    who = _who(identity, day[:7])
    with _LOCK:
        if day != _SEEN_DAY:
            _SEEN.clear()
            _SEEN_DAY = day
        if who in _SEEN:
            return
        _SEEN.add(who)
        prune = _PRUNED_DAY != day
        _PRUNED_DAY = day
    try:
        conn = _connect()
        try:
            conn.execute("INSERT OR IGNORE INTO play_daily (day, who, kind) VALUES (?, ?, ?)", (day, who, kind))
            if prune:
                cutoff = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
                conn.execute("DELETE FROM play_daily WHERE day < ?", (cutoff,))
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        with _LOCK:
            _SEEN.discard(who)
        print(f"[play_stats] no se pudo guardar: {type(exc).__name__}", flush=True)


def _counts(conn, where: str, args) -> dict:
    rows = conn.execute(
        f"SELECT kind, COUNT(DISTINCT who) FROM play_daily WHERE {where} GROUP BY kind", args
    ).fetchall()
    out = {"user": 0, "guest": 0}
    for kind, count in rows:
        out[kind] = int(count)
    out["total"] = out["user"] + out["guest"]
    return out


def snapshot(days: int = 30, months: int = 6, now: float | None = None) -> dict:
    days = max(1, min(int(days), 120))
    months = max(1, min(int(months), 13))
    today = datetime.strptime(_today(now), "%Y-%m-%d")
    conn = _connect()
    try:
        daily = []
        for back in range(days):
            day = (today - timedelta(days=back)).strftime("%Y-%m-%d")
            daily.append({"day": day, **_counts(conn, "day = ?", (day,))})
        monthly = []
        year, month = today.year, today.month
        for _ in range(months):
            key = f"{year:04d}-{month:02d}"
            monthly.append({"month": key, **_counts(conn, "day LIKE ?", (key + "-%",))})
            year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        since = (today - timedelta(days=29)).strftime("%Y-%m-%d")
        # Últimos 30 días: el hash cambia con el mes, así que si la ventana
        # cruza dos meses una misma persona puede contar dos veces.
        last30 = _counts(conn, "day >= ?", (since,))
    finally:
        conn.close()
    return {"today": daily[0], "daily": daily, "monthly": monthly, "last30": last30}


def _print(days: int) -> None:
    data = snapshot(days=days)
    line = "{:<10} {:>8} {:>8} {:>8}"
    print("Personas que reprodujeron contenido (únicas)\n")
    print(line.format("Mes", "Login", "Invitado", "Total"))
    for row in data["monthly"]:
        print(line.format(row["month"], row["user"], row["guest"], row["total"]))
    print()
    print(line.format("Día", "Login", "Invitado", "Total"))
    for row in data["daily"]:
        print(line.format(row["day"], row["user"], row["guest"], row["total"]))


if __name__ == "__main__":
    _print(int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 14)
