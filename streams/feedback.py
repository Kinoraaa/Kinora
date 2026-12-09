"""Solicitudes privadas de cuentas registradas para la bandeja de moderación."""

from contextlib import closing
import time

from streams.comments import AUDIO_LANGS_ALLOWED, _connect

CATEGORIES = ("feedback", "suggestion", "bug", "content")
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
        conn.execute(
            """INSERT INTO feedback (user_id, author_name, category, message, title, media, tmdb_id, year, audio, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user["id"], user.get("name") or "", category, message, title, media, tmdb_id, year, audio, int(time.time())),
        )
    return 201, {"ok": True}


def list_recent(category, status, before):
    clauses = []
    params = []
    if category in CATEGORIES:
        clauses.append("f.category = ?")
        params.append(category)
    if status in ("pending", "reviewed"):
        clauses.append("f.reviewed_at = 0" if status == "pending" else "f.reviewed_at > 0")
    cursor = _positive_id(before)
    if cursor:
        clauses.append("f.id < ?")
        params.append(cursor)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"""SELECT f.id, f.category, f.message, f.title, f.media, f.tmdb_id, f.year, f.audio,
                       f.created_at, f.reviewed_at, f.user_id, COALESCE(u.username, '') AS username,
                       COALESCE(NULLIF(u.alias, ''), NULLIF(u.name, ''), NULLIF(f.author_name, ''), f.user_id) AS author
                FROM feedback f LEFT JOIN users u ON u.id = f.user_id
                {where} ORDER BY f.id DESC LIMIT ?""",
            (*params, PAGE_SIZE + 1),
        ).fetchall()
    items = [dict(row) for row in rows[:PAGE_SIZE]]
    return {"ok": True, "items": items, "next": items[-1]["id"] if len(rows) > PAGE_SIZE else None}


def review(item_id, reviewed):
    item_id = _positive_id(item_id)
    if not item_id or type(reviewed) is not bool:
        return 400, {"ok": False, "error": "invalid_request"}
    with closing(_connect()) as conn, conn:
        row = conn.execute(
            """UPDATE feedback SET reviewed_at = CASE
                   WHEN ? = 0 THEN 0 WHEN reviewed_at = 0 THEN ? ELSE reviewed_at END
               WHERE id = ? RETURNING reviewed_at""",
            (reviewed, int(time.time()), item_id),
        ).fetchone()
    return (200, {"ok": True, "reviewed_at": row["reviewed_at"]}) if row else (
        404, {"ok": False, "error": "not_found"}
    )
