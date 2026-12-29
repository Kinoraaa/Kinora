"""Canales de TV favoritos de cada cuenta (tabla `tv_favorites` en streams/comments.py)."""
from __future__ import annotations

import time

from streams import comments as db

# Los partidos guardados desaparecen solos de la lista al terminar: al pasar el
# tope se olvidan los más antiguos en vez de rechazar uno nuevo.
MAX_FAVORITES = 200


def channel_ids(uid: str) -> list[str]:
    """Ids guardados, en el orden en que se añadieron."""
    conn = db._connect()
    try:
        return [row["channel_id"] for row in conn.execute(
            "SELECT channel_id FROM tv_favorites WHERE user_id = ? ORDER BY created_at, rowid", (uid,))]
    finally:
        conn.close()


def set_favorite(uid: str, channel_id: str, on: bool) -> None:
    conn = db._connect()
    try:
        if on:
            conn.execute("INSERT OR IGNORE INTO tv_favorites (user_id, channel_id, created_at) VALUES (?, ?, ?)",
                         (uid, channel_id, int(time.time())))
            conn.execute(
                "DELETE FROM tv_favorites WHERE user_id = ? AND rowid NOT IN "
                "(SELECT rowid FROM tv_favorites WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                (uid, uid, MAX_FAVORITES))
        else:
            conn.execute("DELETE FROM tv_favorites WHERE user_id = ? AND channel_id = ?", (uid, channel_id))
        conn.commit()
    finally:
        conn.close()
