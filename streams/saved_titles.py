"""«Mi lista» de cada cuenta (tabla `saved_titles` en streams/comments.py): la misma en la web y en las apps."""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from streams import comments as db
from streams.watch_progress import _image, _number, _text

# Al pasar el tope se olvidan los más antiguos en vez de rechazar uno nuevo.
MAX_SAVED = 500
MAX_BATCH = 100


def _key(entry: Any) -> Optional[tuple]:
    if not isinstance(entry, dict):
        return None
    try:
        tid = int(entry.get("id"))
    except (TypeError, ValueError, OverflowError):
        return None
    return ("tv" if entry.get("media") == "tv" else "movie", tid) if 0 < tid < 10 ** 12 else None


def _clean(entry: Dict[str, Any], media: str) -> str:
    genres = entry.get("genre_ids")
    info = {
        "title": _text(entry.get("title") or entry.get("name")),
        "poster": _image(entry.get("poster")),
        "backdrop": _image(entry.get("backdrop")),
        "year": _text(str(entry.get("year") or ""), 4),
        "rating": round(_number(entry.get("rating"), 10), 1),
        "kind": entry["kind"] if entry.get("kind") in ("movie", "tv", "anime") else media,
        # El modo seguro mira el género antes de mostrar una ficha.
        "genre_ids": [g for g in genres if type(g) is int and 0 < g < 10 ** 6][:12] if isinstance(genres, list) else [],
    }
    return json.dumps(info, ensure_ascii=False, separators=(",", ":"))


def listing(uid: str) -> List[Dict[str, Any]]:
    """Lo guardado, con lo último primero."""
    conn = db._connect()
    try:
        rows = conn.execute("SELECT media, tid, data FROM saved_titles WHERE user_id = ? "
                            "ORDER BY created_at DESC, rowid DESC", (uid,)).fetchall()
    finally:
        conn.close()
    return [{**json.loads(row["data"]), "media": row["media"], "id": row["tid"]} for row in rows]


def add(uid: str, entries: Any) -> bool:
    """Suma títulos (lo más nuevo primero, como los muestra la página). Los que ya estaban conservan su lugar."""
    if not isinstance(entries, list) or not 0 < len(entries) <= MAX_BATCH:
        return False
    now = int(time.time() * 1000)
    rows = [(uid, *key, _clean(entry, key[0]), now) for entry in reversed(entries) if (key := _key(entry))]
    if not rows:
        return False
    conn = db._connect()
    try:
        conn.executemany("INSERT OR IGNORE INTO saved_titles (user_id, media, tid, data, created_at) VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute("DELETE FROM saved_titles WHERE user_id = ? AND rowid NOT IN "
                     "(SELECT rowid FROM saved_titles WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                     (uid, uid, MAX_SAVED))
        conn.commit()
    finally:
        conn.close()
    return True


def remove(uid: str, entry: Any) -> bool:
    key = _key(entry)
    if not key:
        return False
    conn = db._connect()
    try:
        conn.execute("DELETE FROM saved_titles WHERE user_id = ? AND media = ? AND tid = ?", (uid, *key))
        conn.commit()
    finally:
        conn.close()
    return True
