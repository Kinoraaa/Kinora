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
    media: str, tmdb_id: str, language: str, load_metadata, season: int = 0, episode: int = 0, who: str = "",
) -> None:
    """Anota lo que no tiene fuente y cuántas personas distintas (`who`) lo buscaron."""
    # Las películas no tienen episodio; en series se guarda cada episodio aparte.
    if media != "tv":
        season = episode = 0
    conn = comments._connect()
    try:
        rows = conn.execute(
            "SELECT id, language, title, year, season, episode FROM playback_misses WHERE media = ? AND tmdb_id = ?",
            (media, tmdb_id),
        ).fetchall()
        known = next((row["id"] for row in rows
                      if (row["language"], row["season"], row["episode"]) == (language, season, episode)), None)
        if known is not None:
            if who:
                with conn:
                    _count_person(conn, known, who)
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
            # Empieza en 0 y suma a quien la busca; sin saber quién es, cuenta como una persona.
            added = conn.execute(
                "INSERT INTO playback_misses (media, tmdb_id, language, title, year, season, episode, people) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (media, tmdb_id, language, season, episode) DO NOTHING",
                (media, tmdb_id, language, title, year, season, episode, 0 if who else 1),
            ).rowcount
            if who:
                miss = conn.execute(
                    "SELECT id FROM playback_misses WHERE media = ? AND tmdb_id = ? AND language = ?"
                    " AND season = ? AND episode = ?", (media, tmdb_id, language, season, episode),
                ).fetchone()
                _count_person(conn, miss["id"], who)
            if added:
                _prune_playback(conn)
    finally:
        conn.close()


def _count_person(conn, miss_id: int, who: str) -> None:
    if conn.execute("INSERT OR IGNORE INTO playback_miss_people VALUES (?, ?)", (miss_id, who)).rowcount:
        conn.execute("UPDATE playback_misses SET people = people + 1 WHERE id = ?", (miss_id,))


def _prune_playback(conn) -> None:
    """Al llenarse se van los que menos gente buscó, empezando por los más viejos."""
    gone = conn.execute(
        "DELETE FROM playback_misses WHERE id IN ("
        "SELECT id FROM playback_misses ORDER BY people DESC, id DESC LIMIT -1 OFFSET ?)", (MAX_ENTRIES,),
    ).rowcount
    if gone:
        conn.execute("DELETE FROM playback_miss_people WHERE miss_id NOT IN (SELECT id FROM playback_misses)")


def _cursor(value: str | None) -> int:
    number = int(value) if value and len(value) <= 19 and value.isascii() and value.isdecimal() else 0
    return number if 0 < number < 2**63 else 0


def _read(sql: str, params) -> list:
    conn = comments._connect()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def list_recent(before: str | None = None) -> dict:
    cursor = _cursor(before)
    rows = _read(
        f"SELECT id, title, language FROM catalog_misses {'WHERE id < ?' if cursor else ''} ORDER BY id DESC LIMIT ?",
        (cursor, PAGE_SIZE + 1) if cursor else (PAGE_SIZE + 1,),
    )
    items = [dict(row) for row in rows[:PAGE_SIZE]]
    return {"ok": True, "items": items, "next": items[-1]["id"] if len(rows) > PAGE_SIZE else None}


def list_playback(before: str | None = None) -> dict:
    """De lo más buscado a lo menos. El cursor es «personas-id» de la última fila."""
    people, _, last = (before or "").partition("-")
    people, last = _cursor(people), _cursor(last)
    rows = _read(
        "SELECT id, title, language, year, media, season, episode, people FROM playback_misses "
        f"{'WHERE (people, id) < (?, ?)' if people and last else ''} ORDER BY people DESC, id DESC LIMIT ?",
        (people, last, PAGE_SIZE + 1) if people and last else (PAGE_SIZE + 1,),
    )
    items = [dict(row) for row in rows[:PAGE_SIZE]]
    return {"ok": True, "items": items,
            "next": f"{items[-1]['people']}-{items[-1]['id']}" if len(rows) > PAGE_SIZE else None}
