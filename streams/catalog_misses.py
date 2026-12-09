"""Registros acotados de búsquedas y reproducciones sin resultados."""

from streams import comments
from streams.catalog_search import normalize

MAX_ENTRIES = 1000
PAGE_SIZE = 30


def _prune(conn, table: str) -> None:
    conn.execute(
        f"DELETE FROM {table} WHERE id <= ("
        f"SELECT id FROM {table} ORDER BY id DESC LIMIT 1 OFFSET ?)",
        (MAX_ENTRIES,),
    )


def record(title: str, language: str) -> None:
    title = " ".join(title.split())[:160]
    query_key = normalize(title)
    if not query_key:
        return
    conn = comments._connect()
    try:
        with conn:
            inserted = conn.execute(
                "INSERT INTO catalog_misses (query_key, title, language) VALUES (?, ?, ?) "
                "ON CONFLICT (query_key, language) DO NOTHING",
                (query_key, title, language),
            ).rowcount
            if inserted:
                _prune(conn, "catalog_misses")
    finally:
        conn.close()


def record_playback(
    media: str, tmdb_id: str, language: str, load_metadata, season: int = 0, episode: int = 0
) -> None:
    # Las películas no tienen episodio; en series se guarda cada episodio aparte.
    if media != "tv":
        season = episode = 0
    conn = comments._connect()
    try:
        rows = conn.execute(
            "SELECT language, title, year, season, episode FROM playback_misses WHERE media = ? AND tmdb_id = ?",
            (media, tmdb_id),
        ).fetchall()
        if any((row["language"], row["season"], row["episode"]) == (language, season, episode) for row in rows):
            return
    finally:
        conn.close()

    # Reutiliza el título y el año si ya se registró en otro idioma o episodio.
    if rows:
        title, year = rows[0]["title"], rows[0]["year"]
    else:
        data = load_metadata()
        title = " ".join((data.get("title") or data.get("name") or "").split())[:160]
        date = data.get("release_date") or data.get("first_air_date") or ""
        year = date[:4] if date[:4].isascii() and date[:4].isdecimal() and len(date) >= 4 else ""
    if not title:
        return

    conn = comments._connect()
    try:
        with conn:
            inserted = conn.execute(
                "INSERT INTO playback_misses (media, tmdb_id, language, title, year, season, episode) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (media, tmdb_id, language, season, episode) DO NOTHING",
                (media, tmdb_id, language, title, year, season, episode),
            ).rowcount
            if inserted:
                _prune(conn, "playback_misses")
    finally:
        conn.close()


def list_recent(before: str | None = None, *, playback: bool = False) -> dict:
    table = "playback_misses" if playback else "catalog_misses"
    fields = "id, title, language, year, media, season, episode" if playback else "id, title, language"
    filters = ""
    params = (PAGE_SIZE + 1,)
    cursor = int(before) if before and len(before) <= 19 and before.isascii() and before.isdecimal() else 0
    if 0 < cursor < 2**63:
        filters = "WHERE id < ?"
        params = (cursor, *params)
    conn = comments._connect()
    try:
        rows = conn.execute(
            f"SELECT {fields} FROM {table} {filters} ORDER BY id DESC LIMIT ?", params
        ).fetchall()
    finally:
        conn.close()
    items = [dict(row) for row in rows[:PAGE_SIZE]]
    return {"ok": True, "items": items, "next": items[-1]["id"] if len(rows) > PAGE_SIZE else None}
