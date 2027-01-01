"""Minuto, temporada y episodio por los que va cada cuenta (tabla `watch_progress` en streams/comments.py).

Los tiempos `updated_at` y `cleared_at` van en milisegundos, como los manda el navegador.
"""
from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Dict, List, Optional

from streams import comments as db

MAX_ENTRIES = 200
MAX_BATCH = 40
_IMAGE = re.compile(r"^https://image\.tmdb\.org/t/p/(?:w\d{2,4}|original)/[A-Za-z0-9_-]+\.(?:jpg|png)$")
_LANG = re.compile(r"^[a-z]{2}(?:-[A-Z]{2})?$")


def _now() -> int:
    return int(time.time() * 1000)


def _number(value: Any, top: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0
    return min(top, max(0, value))


def _season(value: Any) -> int:
    # La 0 son los especiales.
    return int(_number(value, 9999)) if isinstance(value, int) else 1


def _text(value: Any, limit: int = 120) -> str:
    return re.sub(r"\s+", " ", value).strip()[:limit] if isinstance(value, str) else ""


def _image(value: Any) -> str:
    return value if isinstance(value, str) and len(value) < 200 and _IMAGE.match(value) else ""


def _clean(entry: Any, now: int) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict):
        return None
    try:
        tid = int(entry.get("id"))
    except (TypeError, ValueError, OverflowError):
        return None
    at = int(_number(entry.get("updatedAt"), now))
    if not 0 < tid < 10 ** 12 or not at:
        return None
    media = "tv" if entry.get("media") == "tv" else "movie"
    info: Dict[str, Any] = {
        "title": _text(entry.get("title")),
        "poster": _image(entry.get("poster")),
        "backdrop": _image(entry.get("backdrop")),
        "year": _text(str(entry.get("year") or ""), 4) or None,
        "kind": entry["kind"] if entry.get("kind") in ("movie", "tv", "anime") else media,
        "episodeName": _text(entry.get("episodeName")),
    }
    lang = entry.get("audioLang")
    if isinstance(lang, str) and _LANG.match(lang):
        info["audioLang"] = lang
    season = episode = 0
    if media == "tv":
        season = _season(entry.get("season"))
        episode = int(_number(entry.get("episode"), 99999)) or 1
        if "next" in entry:
            following = entry["next"] if isinstance(entry["next"], dict) else {}
            number = int(_number(following.get("episode"), 99999))
            info["next"] = {"season": _season(following.get("season")), "episode": number,
                            "name": _text(following.get("name"))} if number else None
    return {"media": media, "tid": tid, "season": season, "episode": episode, "at": at,
            "position": round(_number(entry.get("currentTime"), 1e6), 1),
            "duration": round(_number(entry.get("duration"), 1e6), 1),
            "data": json.dumps(info, ensure_ascii=False, separators=(",", ":"))}


def _cleared_at(conn: Any, uid: str) -> int:
    row = conn.execute("SELECT cleared_at FROM watch_cleared WHERE user_id = ?", (uid,)).fetchone()
    return row["cleared_at"] if row else 0


def listing(uid: str) -> Dict[str, Any]:
    conn = db._connect()
    try:
        rows = conn.execute("SELECT * FROM watch_progress WHERE user_id = ? ORDER BY updated_at DESC", (uid,)).fetchall()
        cleared = _cleared_at(conn, uid)
    finally:
        conn.close()
    items: List[Dict[str, Any]] = []
    for row in rows:
        tv = row["media"] == "tv"
        items.append({**json.loads(row["data"]), "id": row["tid"], "media": row["media"],
                      "season": row["season"] if tv else None, "episode": row["episode"] if tv else None,
                      "currentTime": row["position"], "duration": row["duration"], "updatedAt": row["updated_at"]})
    return {"ok": True, "now": _now(), "cleared_at": cleared, "items": items}


def save(uid: str, entries: Any) -> bool:
    """Guarda lo visto. De cada episodio queda lo más reciente, venga del equipo que venga."""
    if not isinstance(entries, list) or len(entries) > MAX_BATCH:
        return False
    now = _now()
    rows = [row for row in (_clean(entry, now) for entry in entries) if row]
    if not rows:
        return True
    conn = db._connect()
    try:
        cleared = _cleared_at(conn, uid)
        conn.executemany(
            """INSERT INTO watch_progress (user_id, media, tid, season, episode, position, duration, data, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (user_id, media, tid, season, episode) DO UPDATE SET
                 position = excluded.position, duration = excluded.duration, data = excluded.data,
                 updated_at = excluded.updated_at
               WHERE excluded.updated_at >= watch_progress.updated_at""",
            [(uid, row["media"], row["tid"], row["season"], row["episode"], row["position"], row["duration"],
              row["data"], row["at"]) for row in rows if row["at"] > cleared])
        conn.execute(
            "DELETE FROM watch_progress WHERE user_id = ? AND rowid NOT IN "
            "(SELECT rowid FROM watch_progress WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?)",
            (uid, uid, MAX_ENTRIES))
        conn.commit()
    finally:
        conn.close()
    return True


def clear(uid: str, at: Any) -> bool:
    """Borra lo visto hasta `at`; los otros equipos lo borran al preguntar."""
    now = _now()
    at = int(_number(at, now))
    if not at:
        return False
    conn = db._connect()
    try:
        conn.execute("DELETE FROM watch_progress WHERE user_id = ? AND updated_at <= ?", (uid, at))
        conn.execute(
            "INSERT INTO watch_cleared (user_id, cleared_at) VALUES (?, ?) "
            "ON CONFLICT (user_id) DO UPDATE SET cleared_at = MAX(cleared_at, excluded.cleared_at)", (uid, at))
        conn.commit()
    finally:
        conn.close()
    return True
