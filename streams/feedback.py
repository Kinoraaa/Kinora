"""Feedback de cuentas registradas: cada envío es una conversación privada con moderación.

El primer mensaje vive en la tabla `feedback`; las respuestas van por el chat de
Amigos (`streams/social.py`) en la conversación `fb:<id>`, con su cifrado, no
leídos y tiempo real. Quien envía ve a los moderadores siempre como «Kinora».
"""

from contextlib import closing
import time

from streams.comments import AUDIO_LANGS_ALLOWED, _connect, admin_ids, is_admin

CATEGORIES = ("feedback", "suggestion", "bug", "content")
STATUSES = ("new", "review", "resolved", "declined")
CLOSED = ("resolved", "declined")
# Lo que espera a moderación: sin atender todavía, o la persona volvió a escribir.
_WAITING = "(f.status = 'new' OR f.follow_up = 1)"
MESSAGE_LIMIT = 1200
TITLE_LIMIT = 160
PAGE_SIZE = 25


def _text(value, limit):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) > limit or "\x00" in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        return None
    return value


def _positive_id(value):
    if type(value) is int:
        return value if 0 < value < 2**63 else None
    if isinstance(value, str) and 0 < len(value) <= 19 and value.isascii() and value.isdecimal():
        return _positive_id(int(value))
    return None


def catalog_item(row, media):
    if media not in ("movie", "tv") or row.get("adult"):
        return None
    title = _text(row.get("title" if media == "movie" else "name"), TITLE_LIMIT)
    item_id = _positive_id(row.get("id"))
    date = row.get("release_date" if media == "movie" else "first_air_date") or ""
    if not title or not item_id:
        return None
    return {"title": title, "media": media, "id": item_id, "year": date[:4] if date[:4].isdigit() else ""}


def _notify(conn, uid, item_id, kind, actor="", status=""):
    """Un solo aviso sin leer por conversación y tipo: varias respuestas seguidas no llenan la campana."""
    conn.execute(
        "DELETE FROM notifications WHERE user_id = ? AND comment_id = ? AND kind = ? AND read_at = 0",
        (uid, item_id, kind),
    )
    conn.execute(
        "INSERT INTO notifications (user_id, comment_id, actor_id, kind, achievement, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (uid, item_id, actor, kind, status, int(time.time())),
    )


def _notify_mods(conn, item_id, owner, kind):
    for admin in admin_ids() - {owner}:
        _notify(conn, admin, item_id, kind, actor=owner)


def _attended(conn, item_id):
    """Alguien de moderación ya se ocupó: el aviso se apaga para todo el equipo."""
    conn.execute(
        "UPDATE notifications SET read_at = ? WHERE comment_id = ? AND kind IN ('feedback_new', 'feedback_message') AND read_at = 0",
        (int(time.time()), item_id),
    )


def audience(owner):
    """Quienes ven la conversación: su autor y los moderadores."""
    return {owner} | admin_ids()


def _wake(owner):
    from streams import social

    social._bump(audience(owner))


def submit(user, body, *, lookup):
    category = body.get("category")
    message = _text(body.get("message", ""), MESSAGE_LIMIT)
    if category not in CATEGORIES or message is None or (category != "content" and not message):
        return 400, {"ok": False, "error": "invalid_message"}

    title = media = year = audio = ""
    tmdb_id = None
    if category == "content":
        audio = body.get("audio")
        if not isinstance(audio, str) or audio not in AUDIO_LANGS_ALLOWED:
            return 400, {"ok": False, "error": "invalid_audio"}
        selection = body.get("selection")
        if selection is None:
            title = _text(body.get("title"), TITLE_LIMIT)
            if not title:
                return 400, {"ok": False, "error": "invalid_title"}
        else:
            if not isinstance(selection, dict):
                return 400, {"ok": False, "error": "invalid_title"}
            tmdb_id, media = _positive_id(selection.get("id")), selection.get("media")
            if not tmdb_id or media not in ("movie", "tv"):
                return 400, {"ok": False, "error": "invalid_title"}
            item = lookup(media, tmdb_id)
            if not item:
                return 400, {"ok": False, "error": "invalid_title"}
            title, year = item["title"], item["year"]

    with closing(_connect()) as conn, conn:
        item_id = conn.execute(
            """INSERT INTO feedback (user_id, author_name, category, message, title, media, tmdb_id, year, audio, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user["id"], user.get("name") or "", category, message, title, media, tmdb_id, year, audio, int(time.time())),
        ).lastrowid
        _notify_mods(conn, item_id, user["id"], "feedback_new")
    _wake(user["id"])
    return 201, {"ok": True, "id": item_id}


def list_recent(category, status, before):
    clauses = []
    params = []
    if category in CATEGORIES:
        clauses.append("f.category = ?")
        params.append(category)
    if status == "waiting":
        clauses.append(_WAITING)
    elif status in STATUSES:
        clauses.append("f.status = ?")
        params.append(status)
    cursor = _positive_id(before)
    if cursor:
        clauses.append("f.id < ?")
        params.append(cursor)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"""SELECT f.id, f.category, f.message, f.title, f.media, f.tmdb_id, f.year, f.audio,
                       f.created_at, f.status, f.follow_up, f.user_id, COALESCE(u.username, '') AS username,
                       COALESCE(NULLIF(u.alias, ''), NULLIF(u.name, ''), NULLIF(f.author_name, ''), f.user_id) AS author
                FROM feedback f LEFT JOIN users u ON u.id = f.user_id
                {where} ORDER BY f.id DESC LIMIT ?""",
            (*params, PAGE_SIZE + 1),
        ).fetchall()
        waiting = waiting_count(conn)
    items = [dict(row) for row in rows[:PAGE_SIZE]]
    return {"ok": True, "items": items, "waiting": waiting,
            "next": items[-1]["id"] if len(rows) > PAGE_SIZE else None}


def waiting_count(conn):
    return conn.execute(f"SELECT COUNT(*) FROM feedback f WHERE {_WAITING}").fetchone()[0]


def set_status(item_id, status):
    """Cambia el estado. Repetir el mismo da por atendido lo último que escribió la persona."""
    item_id = _positive_id(item_id)
    if not item_id or status not in STATUSES:
        return 400, {"ok": False, "error": "invalid_request"}
    with closing(_connect()) as conn, conn:
        row = conn.execute("SELECT user_id, status FROM feedback WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            return 404, {"ok": False, "error": "not_found"}
        conn.execute(
            "UPDATE feedback SET status = ?, follow_up = 0, reviewed_at = ? WHERE id = ?",
            (status, int(time.time()) if status in CLOSED else 0, item_id),
        )
        _attended(conn, item_id)
        if status != row["status"]:
            # Un aviso de cierre viejo sin leer ya no dice la verdad.
            conn.execute(
                "DELETE FROM notifications WHERE user_id = ? AND comment_id = ? AND kind = 'feedback_status' AND read_at = 0",
                (row["user_id"], item_id),
            )
            if status in CLOSED:
                _notify(conn, row["user_id"], item_id, "feedback_status", status=status)
    _wake(row["user_id"])
    return 200, {"ok": True, "status": status}


# ── conversación (la usa streams/social.py) ─────────────────────────────

def ticket_for(conn, uid, item_id):
    """Fila del feedback si `uid` lo envió o modera; None si no puede verlo."""
    item_id = _positive_id(item_id)
    row = conn.execute("SELECT * FROM feedback WHERE id = ?", (item_id,)).fetchone() if item_id else None
    return row if row is not None and (row["user_id"] == uid or is_admin(uid)) else None


def ticket_view(row):
    return {key: row[key] for key in (
        "id", "category", "message", "title", "media", "tmdb_id", "year", "audio", "created_at", "status")}


def own_tickets(conn, uid, limit=20):
    return conn.execute("SELECT * FROM feedback WHERE user_id = ? ORDER BY id DESC LIMIT ?", (uid, limit)).fetchall()


def on_message(conn, row, sender):
    """Un mensaje nuevo en el chat mueve el estado y avisa a la otra parte."""
    if sender == row["user_id"]:
        if row["status"] != "new":
            conn.execute("UPDATE feedback SET follow_up = 1 WHERE id = ?", (row["id"],))
        _notify_mods(conn, row["id"], sender, "feedback_message")
        return
    conn.execute(
        "UPDATE feedback SET follow_up = 0, status = CASE status WHEN 'new' THEN 'review' ELSE status END WHERE id = ?",
        (row["id"],),
    )
    _attended(conn, row["id"])
    _notify(conn, row["user_id"], row["id"], "feedback_reply")


def on_read(conn, row, uid):
    conn.execute(
        "UPDATE notifications SET read_at = ? WHERE user_id = ? AND comment_id = ? AND kind LIKE 'feedback%' AND read_at = 0",
        (int(time.time()), uid, row["id"]),
    )
