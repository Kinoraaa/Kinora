"""Logros: catálogo, contadores y entrega de avisos en la misma transacción.

Los fundadores (pionero, veterano, mítico) salen del orden de llegada; el resto
se gana con actividad real y se comprueba en el servidor.
"""

from __future__ import annotations

import time

FOUNDERS = ("pioneer", "veteran", "mythic")

# Orden en que se muestran y se celebran.
CATALOG = (
    "marathon100",   # 100 títulos distintos en el historial
    "tv77",          # 77 horas de TV en vivo
    "streak7",       # algo visto 7 días seguidos
    "comments100",   # 100 comentarios publicados
    "cult_comment",  # un comentario propio con 25 me gusta
    "likes100",      # 100 me gusta recibidos en total
    "full_room",     # sala de «Ver con amigos» llena (todos los presentes)
    "admin_like",    # me gusta a un comentario del admin
    "feedback",      # primer feedback enviado
    "favorites100",  # 100 favoritas
    "anniversary",   # un año en Kinora
)
ALL = (*FOUNDERS, *CATALOG)

# Contadores con meta: categoría -> ((logro, meta), …)
GOALS = {
    "history": (("marathon100", 100),),
    "comments": (("comments100", 100),),
    "favorites": (("favorites100", 100),),
    "likes": (("likes100", 100),),
    "tv": (("tv77", 77 * 3600),),
    "streak": (("streak7", 7),),
}
CULT_LIKES = 25
YEAR = 365 * 86400
# Los días de racha se cuentan en hora de Colombia (UTC-5).
DAY_OFFSET = -5 * 3600
# Entre dos pulsos de TV no se acredita más de esto (el cliente avisa cada minuto).
TV_PULSE_MAX = 90

# Privacidad: qué logros desaparecen si se oculta esa parte del perfil.
PRIVATE_GROUPS = {
    "history": ("marathon100", "streak7", "tv77"),
    "favorites": ("favorites100",),
    "comments": ("comments100", "cult_comment", "likes100", "admin_like"),
}

# Logros antiguos con el mismo criterio que uno nuevo: se conservan.
MIGRATED = {"titles100": "marathon100"}


def earned(conn, uid: str) -> set[str]:
    return {
        row[0]
        for row in conn.execute("SELECT achievement FROM profile_achievements WHERE user_id = ?", (uid,))
    }


def count_history(conn, uid: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM watched WHERE user_id = ?", (uid,)).fetchone()[0]


def count_comments(conn, uid: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM comments WHERE user_id = ? AND status = 'visible'", (uid,)
    ).fetchone()[0]


def count_likes(conn, uid: str) -> int:
    """Me gusta recibidos de otras personas en comentarios visibles."""
    return conn.execute(
        "SELECT COUNT(*) FROM votes v JOIN comments c ON c.id = v.comment_id "
        "WHERE c.user_id = ? AND c.status = 'visible' AND v.value = 1 AND v.user_id <> c.user_id",
        (uid,),
    ).fetchone()[0]


def unlock(conn, uid: str, achievement: str) -> bool:
    """Concede un logro (una vez) y deja el aviso en la campana."""
    if not uid or achievement not in CATALOG:
        return False
    inserted = conn.execute(
        "INSERT OR IGNORE INTO profile_achievements (user_id, achievement) VALUES (?, ?)", (uid, achievement)
    ).rowcount
    if inserted:
        conn.execute(
            "INSERT INTO notifications (user_id, comment_id, actor_id, kind, achievement, created_at) "
            "VALUES (?, 0, '', 'achievement', ?, ?)",
            (uid, achievement, int(time.time())),
        )
    return bool(inserted)


def grant(conn, uid: str, category: str, count: int, unlocked: set[str] | None = None) -> None:
    for achievement, goal in GOALS[category]:
        if count < goal or (unlocked is not None and achievement in unlocked):
            continue
        unlock(conn, uid, achievement)
        if unlocked is not None:
            unlocked.add(achievement)


def _stat(conn, uid: str, key: str) -> int:
    row = conn.execute("SELECT value FROM user_stats WHERE user_id = ? AND key = ?", (uid, key)).fetchone()
    return int(row[0]) if row else 0


def _set_stat(conn, uid: str, key: str, value: int) -> None:
    conn.execute(
        "INSERT INTO user_stats (user_id, key, value) VALUES (?, ?, ?) "
        "ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
        (uid, key, int(value)),
    )


def touch_streak(conn, uid: str, now: int | None = None) -> int:
    """Marca «hoy vio algo» y devuelve la racha de días seguidos."""
    now = int(now or time.time())
    day = (now + DAY_OFFSET) // 86400
    last = _stat(conn, uid, "streak_day")
    streak = _stat(conn, uid, "streak")
    if last == day:
        return streak
    streak = streak + 1 if last == day - 1 else 1
    _set_stat(conn, uid, "streak_day", day)
    _set_stat(conn, uid, "streak", streak)
    grant(conn, uid, "streak", streak)
    return streak


def tv_pulse(conn, uid: str, now: int | None = None) -> int:
    """Pulso de TV en vivo: acredita solo el tiempo real transcurrido desde el anterior."""
    now = int(now or time.time())
    last = _stat(conn, uid, "tv_last")
    total = _stat(conn, uid, "tv_seconds")
    gap = now - last
    if 0 < gap <= TV_PULSE_MAX:
        total += gap
        _set_stat(conn, uid, "tv_seconds", total)
        grant(conn, uid, "tv", total)
    _set_stat(conn, uid, "tv_last", now)
    touch_streak(conn, uid, now)
    return total


def on_like(conn, voter: str, comment_id: int, author: str, author_is_admin: bool) -> None:
    """Me gusta nuevo: guiño al admin, comentario de culto y ovación acumulada."""
    if not author or voter == author:
        return
    if author_is_admin:
        unlock(conn, voter, "admin_like")
    likes = conn.execute(
        "SELECT COUNT(*) FROM votes WHERE comment_id = ? AND value = 1 AND user_id <> ?", (comment_id, author)
    ).fetchone()[0]
    if likes >= CULT_LIKES:
        unlock(conn, author, "cult_comment")
    grant(conn, author, "likes", count_likes(conn, author))


def check_profile(conn, uid: str, *, joined: int, comments: int, favorites: int, unlocked: set[str]) -> None:
    """Revisión al abrir el perfil propio (por si algún contador se ganó en otra parte)."""
    grant(conn, uid, "comments", comments, unlocked)
    grant(conn, uid, "favorites", favorites, unlocked)
    if "marathon100" not in unlocked:
        grant(conn, uid, "history", count_history(conn, uid), unlocked)
    if "likes100" not in unlocked:
        grant(conn, uid, "likes", count_likes(conn, uid), unlocked)
    if joined and time.time() - joined >= YEAR and "anniversary" not in unlocked:
        unlock(conn, uid, "anniversary")
        unlocked.add("anniversary")


def visible(unlocked: set[str], badge: dict | None, hidden: dict[str, bool]) -> list[dict]:
    """Lista pública en orden: fundador primero y sin los grupos que la persona ocultó."""
    out = [badge] if badge and badge.get("id") else []
    blocked = {key for group, keys in PRIVATE_GROUPS.items() if hidden.get(group) for key in keys}
    out.extend({"id": key} for key in CATALOG if key in unlocked and key not in blocked)
    return out


def pending_celebrations(conn, uid: str, badge: dict | None = None) -> list[dict]:
    """Logros conseguidos cuya alerta animada todavía no vio la persona."""
    owned = earned(conn, uid)
    if badge and badge.get("id"):
        owned.add(badge["id"])
    if not owned:
        return []
    seen = {
        row[0]
        for row in conn.execute("SELECT achievement FROM achievement_celebrations WHERE user_id = ?", (uid,))
    }
    out = []
    for key in ALL:
        if key in owned and key not in seen:
            item = {"id": key}
            if badge and badge.get("id") == key and badge.get("rank"):
                item["rank"] = int(badge["rank"])
            out.append(item)
    return out


def celebrate(conn, uid: str, ids) -> int:
    """Marca como vistas las alertas de esos logros (solo ids conocidos)."""
    if not isinstance(ids, (list, tuple)):
        return 0
    clean = [key for key in dict.fromkeys(str(item) for item in ids[:40]) if key in ALL]
    for key in clean:
        conn.execute(
            "INSERT OR IGNORE INTO achievement_celebrations (user_id, achievement) VALUES (?, ?)", (uid, key)
        )
    return len(clean)
