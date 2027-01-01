"""Comentarios persistentes de Kinora (SQLite de la stdlib).

Un solo archivo (`data/kinora.db`, WAL) con: usuarios, comentarios, votos,
reportes y notificaciones. Los hilos cuelgan de `title_key`:

    movie:603
    tv:1399:2:5

Las respuestas se aplanan a un nivel (responder a una respuesta recae en el
comentario raíz). Los comentarios ocultos por reportes no se listan; el autor
sí ve los suyos pendientes.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from streams import achievements
from streams.names import MENTION_RE, clean_username, is_forbidden

MAX_BODY = 1200
MAX_PER_DAY = 40
MAX_TAGS = 2
ALLOWED_TAGS = ("theory", "spoiler", "question", "favorite")
NEW_ACCOUNT_SECONDS = 24 * 3600
AUTO_HIDE_REPORTS = 3
TITLE_RE = re.compile(r"^(movie|tv):\d+(:\d+:\d+)?$")
_LINK_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)
_SPAM_RE = re.compile(r"(.)\1{9,}")
_BAD_WORDS = {
    "puta", "puto", "mierda", "pendejo", "pendeja", "cabron", "cabrón",
    "idiota", "imbecil", "imbécil", "retrasado", "retrasada", "maricon",
    "maricón", "negro de mierda", "nazi",
}

MAX_MENTIONS = 5

_LOCK = threading.Lock()
_READY = False
DB_PATH = (
    os.environ.get("KINORA_DB")
    or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "kinora.db")
).strip()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    avatar TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    banned_until INTEGER NOT NULL DEFAULT 0,
    alias TEXT NOT NULL DEFAULT '',
    account_created_at INTEGER NOT NULL DEFAULT 0,
    settings TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title_key TEXT NOT NULL,
    user_id TEXT NOT NULL,
    body TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    gif TEXT NOT NULL DEFAULT '',
    parent_id INTEGER,
    status TEXT NOT NULL DEFAULT 'visible',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_title ON comments(title_key, parent_id, created_at);
CREATE INDEX IF NOT EXISTS idx_comments_parent ON comments(parent_id, created_at);
CREATE INDEX IF NOT EXISTS idx_comments_user ON comments(user_id, created_at);
CREATE TABLE IF NOT EXISTS votes (
    comment_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    value INTEGER NOT NULL,
    PRIMARY KEY (comment_id, user_id)
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    comment_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    UNIQUE (comment_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_reports_comment ON reports(comment_id);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    comment_id INTEGER NOT NULL,
    actor_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'reply',
    achievement TEXT NOT NULL DEFAULT '',
    title_key TEXT NOT NULL DEFAULT '',
    read_at INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, read_at, created_at);
CREATE TABLE IF NOT EXISTS watched (
    user_id TEXT NOT NULL,
    media TEXT NOT NULL,
    tid INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    poster TEXT NOT NULL DEFAULT '',
    watched_at INTEGER NOT NULL,
    hidden_from_profile INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, media, tid)
);
CREATE INDEX IF NOT EXISTS idx_watched_user ON watched(user_id, watched_at);
CREATE TABLE IF NOT EXISTS tv_favorites (
    user_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, channel_id)
);
CREATE TABLE IF NOT EXISTS comment_reactions (
    comment_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    emoji TEXT NOT NULL,
    PRIMARY KEY (comment_id, user_id, emoji)
);
CREATE TABLE IF NOT EXISTS watch_progress (
    user_id TEXT NOT NULL,
    media TEXT NOT NULL,
    tid INTEGER NOT NULL,
    season INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    position REAL NOT NULL,
    duration REAL NOT NULL,
    data TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, media, tid, season, episode)
);
CREATE TABLE IF NOT EXISTS watch_cleared (
    user_id TEXT PRIMARY KEY,
    cleared_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS saved_titles (
    user_id TEXT NOT NULL,
    media TEXT NOT NULL,
    tid INTEGER NOT NULL,
    data TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, media, tid)
);
CREATE TABLE IF NOT EXISTS watched_achievements (
    user_id TEXT NOT NULL,
    achievement TEXT NOT NULL,
    PRIMARY KEY (user_id, achievement)
);
CREATE TABLE IF NOT EXISTS profile_achievements (
    user_id TEXT NOT NULL,
    achievement TEXT NOT NULL,
    PRIMARY KEY (user_id, achievement)
);
INSERT OR IGNORE INTO profile_achievements (user_id, achievement)
SELECT user_id, achievement FROM watched_achievements;
CREATE TABLE IF NOT EXISTS achievement_celebrations (
    user_id TEXT NOT NULL,
    achievement TEXT NOT NULL,
    PRIMARY KEY (user_id, achievement)
);
INSERT OR IGNORE INTO profile_achievements (user_id, achievement)
SELECT user_id, 'marathon100' FROM profile_achievements WHERE achievement = 'titles100';
CREATE TABLE IF NOT EXISTS user_stats (
    user_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, key)
);
CREATE TABLE IF NOT EXISTS profile_images (
    hash TEXT PRIMARY KEY,
    data BLOB NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_misses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_key TEXT NOT NULL,
    title TEXT NOT NULL,
    language TEXT NOT NULL,
    UNIQUE (query_key, language)
);
CREATE TABLE IF NOT EXISTS playback_misses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media TEXT NOT NULL,
    tmdb_id TEXT NOT NULL,
    language TEXT NOT NULL,
    title TEXT NOT NULL,
    year TEXT NOT NULL,
    season INTEGER NOT NULL DEFAULT 0,
    episode INTEGER NOT NULL DEFAULT 0,
    people INTEGER NOT NULL DEFAULT 1,
    UNIQUE (media, tmdb_id, language, season, episode)
);
-- `who` es una huella sin vuelta atrás (play_stats.person): solo sirve para no contar dos veces.
CREATE TABLE IF NOT EXISTS playback_miss_people (
    miss_id INTEGER NOT NULL,
    who TEXT NOT NULL,
    PRIMARY KEY (miss_id, who)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    author_name TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    title TEXT NOT NULL,
    media TEXT NOT NULL,
    tmdb_id INTEGER,
    year TEXT NOT NULL,
    audio TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    reviewed_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_feedback_category ON feedback(category, id);
CREATE TABLE IF NOT EXISTS desktop_signins (
    id TEXT PRIMARY KEY,
    proof_hash TEXT NOT NULL,
    code TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    attempts INTEGER DEFAULT 0 NOT NULL,
    approval TEXT
);
CREATE TABLE IF NOT EXISTS app_downloads (
    platform TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    previous_url TEXT,
    previous_enabled INTEGER,
    code TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS app_download_notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS app_download_notice_reads (
    user_id TEXT NOT NULL,
    notice_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, notice_id)
);
"""


def init_db() -> None:
    global _READY
    with _LOCK:
        if _READY:
            return
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=5)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA)
            # Bases creadas antes de la configuración de usuario.
            cols = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
            for name, ddl in (
                ("alias", "TEXT NOT NULL DEFAULT ''"),
                ("account_created_at", "INTEGER NOT NULL DEFAULT 0"),
                ("settings", "TEXT NOT NULL DEFAULT ''"),
                ("session_epoch", "INTEGER NOT NULL DEFAULT 0"),
                ("username", "TEXT NOT NULL DEFAULT ''"),
                ("bio", "TEXT NOT NULL DEFAULT ''"),
                ("accent", "TEXT NOT NULL DEFAULT ''"),
                ("favorites", "TEXT NOT NULL DEFAULT '[]'"),
                ("avatar_img", "TEXT NOT NULL DEFAULT ''"),
                ("avatar_gif", "TEXT NOT NULL DEFAULT ''"),
                ("banner_img", "TEXT NOT NULL DEFAULT ''"),
                ("banner_gif", "TEXT NOT NULL DEFAULT ''"),
                ("banner_frame", "TEXT NOT NULL DEFAULT ''"),
                ("name_font", "TEXT NOT NULL DEFAULT ''"),
                ("name_color", "TEXT NOT NULL DEFAULT ''"),
                ("bio_font", "TEXT NOT NULL DEFAULT ''"),
                ("card_color", "TEXT NOT NULL DEFAULT ''"),
                ("ring_color", "TEXT NOT NULL DEFAULT ''"),
                ("profile_effect", "TEXT NOT NULL DEFAULT 'hologram'"),
                ("profile_effects_access", "INTEGER NOT NULL DEFAULT 0"),
                ("flame_color", "TEXT NOT NULL DEFAULT ''"),
                ("wave_palette", "TEXT NOT NULL DEFAULT 'aurora'"),
                ("bloom_palette", "TEXT NOT NULL DEFAULT 'rose'"),
                ("thermal_palette", "TEXT NOT NULL DEFAULT 'infrared'"),
                ("holographic_finish", "TEXT NOT NULL DEFAULT 'radiant'"),
                ("decrypt_ascii_color", "TEXT NOT NULL DEFAULT ''"),
                ("decrypt_glow_color", "TEXT NOT NULL DEFAULT ''"),
                ("privacy", "TEXT NOT NULL DEFAULT ''"),
                ("username_changes", "INTEGER NOT NULL DEFAULT 0"),
                ("username_changed_at", "INTEGER NOT NULL DEFAULT 0"),
                # Correo de Google: solo lo usa el reparto de permisos de
                # eventos, nunca se publica ni se devuelve al navegador.
                ("email", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in cols:
                    conn.execute(f"ALTER TABLE users ADD COLUMN {name} {ddl}")
            comment_cols = {row[1] for row in conn.execute("PRAGMA table_info(comments)")}
            if "gif" not in comment_cols:
                conn.execute("ALTER TABLE comments ADD COLUMN gif TEXT NOT NULL DEFAULT ''")
            if "edited_at" not in comment_cols:
                conn.execute("ALTER TABLE comments ADD COLUMN edited_at INTEGER NOT NULL DEFAULT 0")
            notification_cols = {row[1] for row in conn.execute("PRAGMA table_info(notifications)")}
            if "achievement" not in notification_cols:
                conn.execute("ALTER TABLE notifications ADD COLUMN achievement TEXT NOT NULL DEFAULT ''")
            # Anuncios globales (changelog / general) en la misma tabla que los avisos de versión.
            notice_cols = {row[1] for row in conn.execute("PRAGMA table_info(app_download_notices)")}
            for name, ddl in (
                ("kind", "TEXT NOT NULL DEFAULT 'release'"),
                ("title", "TEXT NOT NULL DEFAULT ''"),
                ("link", "TEXT NOT NULL DEFAULT ''"),
                # Portada (póster de TMDB) de los anuncios de estreno.
                ("image", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in notice_cols:
                    conn.execute(f"ALTER TABLE app_download_notices ADD COLUMN {name} {ddl}")
            if "code" not in {row[1] for row in conn.execute("PRAGMA table_info(app_downloads)")}:
                conn.execute("ALTER TABLE app_downloads ADD COLUMN code TEXT NOT NULL DEFAULT ''")
            miss_cols = {row[1] for row in conn.execute("PRAGMA table_info(playback_misses)")}
            if "season" not in miss_cols:
                # La unicidad pasa a incluir el episodio: SQLite exige reconstruir la tabla.
                conn.executescript(
                    """CREATE TABLE playback_misses_v2 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        media TEXT NOT NULL,
                        tmdb_id TEXT NOT NULL,
                        language TEXT NOT NULL,
                        title TEXT NOT NULL,
                        year TEXT NOT NULL,
                        season INTEGER NOT NULL DEFAULT 0,
                        episode INTEGER NOT NULL DEFAULT 0,
                        UNIQUE (media, tmdb_id, language, season, episode)
                    );
                    INSERT INTO playback_misses_v2 (id, media, tmdb_id, language, title, year)
                        SELECT id, media, tmdb_id, language, title, year FROM playback_misses;
                    DROP TABLE playback_misses;
                    ALTER TABLE playback_misses_v2 RENAME TO playback_misses;"""
                )
            if "people" not in miss_cols:
                # Lo anotado antes de contar personas lo buscó, al menos, una.
                conn.execute("ALTER TABLE playback_misses ADD COLUMN people INTEGER NOT NULL DEFAULT 1")
            feedback_cols = {row[1] for row in conn.execute("PRAGMA table_info(feedback)")}
            if "status" not in feedback_cols:
                conn.execute("ALTER TABLE feedback ADD COLUMN status TEXT NOT NULL DEFAULT 'new'")
                # Antes solo existía «revisado».
                conn.execute("UPDATE feedback SET status = 'resolved' WHERE reviewed_at > 0")
            if "follow_up" not in feedback_cols:
                # 1 = la persona escribió después de la última respuesta de moderación.
                conn.execute("ALTER TABLE feedback ADD COLUMN follow_up INTEGER NOT NULL DEFAULT 0")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_feedback_user ON feedback(user_id, id)")
            watched_cols = {row[1] for row in conn.execute("PRAGMA table_info(watched)")}
            if "hidden_from_profile" not in watched_cols:
                conn.execute("ALTER TABLE watched ADD COLUMN hidden_from_profile INTEGER NOT NULL DEFAULT 0")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username) WHERE username <> ''"
            )
            # Sesiones viejas de Google guardaron el correo como nombre; se
            # reemplaza hasta que la persona vuelva a entrar y llegue su nombre.
            conn.execute(
                """UPDATE users
                   SET name = CASE WHEN TRIM(alias) <> '' THEN alias ELSE 'Usuario' END
                   WHERE provider = 'google' AND instr(name, '@') > 0"""
            )
            conn.commit()
        finally:
            conn.close()
        _READY = True


def _connect() -> sqlite3.Connection:
    init_db()
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


# ── usuarios ────────────────────────────────────────────────────────────

_EPOCHS: Dict[str, Tuple[int, float]] = {}


def session_epoch(uid: str) -> int:
    """Versión de sesión del usuario; las cookies con una menor quedan revocadas."""
    uid = str(uid or "")
    hit = _EPOCHS.get(uid)
    now = time.time()
    if hit and now - hit[1] < 30:
        return hit[0]
    conn = _connect()
    try:
        row = conn.execute("SELECT session_epoch FROM users WHERE id = ?", (uid,)).fetchone()
    finally:
        conn.close()
    value = int(row[0]) if row else 0
    _EPOCHS[uid] = (value, now)
    return value


def bump_session_epoch(uid: str) -> int:
    """Cierra la sesión en todos los dispositivos."""
    uid = str(uid or "")
    conn = _connect()
    try:
        conn.execute("UPDATE users SET session_epoch = session_epoch + 1 WHERE id = ?", (uid,))
        conn.commit()
    finally:
        conn.close()
    _EPOCHS.pop(uid, None)
    return session_epoch(uid)


def upsert_user(user: Dict[str, Any]) -> Dict[str, Any]:
    init_db()
    now = int(time.time())
    uid = str(user.get("id") or "")
    conn = _connect()
    try:
        conn.execute(
            """INSERT INTO users (id, name, avatar, provider, created_at, account_created_at, email)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 name = excluded.name,
                 avatar = excluded.avatar,
                 provider = excluded.provider,
                 email = CASE WHEN excluded.email <> '' THEN excluded.email ELSE users.email END,
                 account_created_at = CASE
                   WHEN excluded.account_created_at > 0 THEN excluded.account_created_at
                   ELSE users.account_created_at END""",
            (
                uid,
                str(user.get("name") or "")[:60],
                str(user.get("avatar") or "")[:400],
                str(user.get("provider") or "")[:20],
                now,
                int(user.get("created_at") or 0),
                str(user.get("email") or "").strip().lower()[:160],
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def search_users(prefix: Any, limit: int = 6) -> List[Dict[str, str]]:
    """Autocompletado de @menciones por prefijo del username."""
    q = str(prefix or "").strip().lstrip("@").lower()
    if not re.fullmatch(r"[a-z0-9_.]{1,20}", q):
        return []
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, name, alias, avatar, avatar_img, avatar_gif, username, name_font FROM users WHERE username <> '' AND username LIKE ? ESCAPE '\\' "
            "ORDER BY length(username), username LIMIT ?",
            (q.replace("_", "\\_") + "%", max(1, min(10, limit))),
        ).fetchall()
        return [
            {
                "username": r["username"],
                "name": _display_name(r),
                "avatar": _avatar_of(r),
                "badge": badge_of(r["id"], conn).get("id", ""),
                "font": r["name_font"] or "",
            }
            for r in rows
        ]
    finally:
        conn.close()


# ── preferencias ────────────────────────────────────────────────────────

DEFAULT_SETTINGS: Dict[str, Any] = {
    "alias": "",
    "username": "",
    "ui_locale": "",
    "audio_lang": "",
    "parental": False,
}
AUDIO_LANGS_ALLOWED = {"es-MX", "es-ES", "en", "fr", "pt-BR"}
_ALIAS_OK = re.compile(r"^[\w .\-]{2,24}$", re.UNICODE)


def _clean_alias(raw: Any) -> str:
    """Apodo visible en comentarios; cadena vacía lo borra."""
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    text = "".join(ch for ch in text if ch.isprintable())
    if not text:
        return ""
    if not _ALIAS_OK.match(text) or _LINK_RE.search(text) or is_forbidden(text):
        return ""
    return text[:24]


def get_settings(user_id: str) -> Dict[str, Any]:
    """Preferencias del usuario con los valores por defecto aplicados."""
    uid = str(user_id or "")
    if not uid:
        return dict(DEFAULT_SETTINGS)
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT alias, username, settings, username_changes, username_changed_at FROM users WHERE id = ?", (uid,)
        ).fetchone()
        if not row:
            return dict(DEFAULT_SETTINGS)
        out = dict(DEFAULT_SETTINGS)
        out.update(_username_meta(row["username"], row["username_changes"], row["username_changed_at"]))
        out["alias"] = str(row["alias"] or "")
        out["username"] = str(row["username"] or "")
        try:
            saved = json.loads(row["settings"] or "{}")
        except (TypeError, ValueError):
            saved = {}
        if isinstance(saved, dict):
            for key in DEFAULT_SETTINGS:
                if key in ("alias", "username") or key not in saved:
                    continue
                out[key] = saved[key]
        return out
    finally:
        conn.close()


USERNAME_CHANGES = 3
USERNAME_COOLDOWN = 24 * 3600


def _username_meta(username: Any, changes: Any, changed_at: Any) -> Dict[str, int]:
    """Cambios de @usuario restantes y desde cuándo se puede volver a cambiar.

    Elegirlo por primera vez no cuenta; después hay 3 cambios con 24 h entre cada uno.
    """
    if not username:
        return {"username_left": USERNAME_CHANGES, "username_next": 0}
    left = max(0, USERNAME_CHANGES - int(changes or 0))
    nxt = int(changed_at or 0) + USERNAME_COOLDOWN
    return {"username_left": left, "username_next": nxt if left and nxt > time.time() else 0}


def save_settings(user_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    """Actualiza solo los campos enviados y devuelve el estado completo."""
    uid = str(user_id or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    patch = patch if isinstance(patch, dict) else {}
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT alias, username, settings, username_changes, username_changed_at FROM users WHERE id = ?", (uid,)
        ).fetchone()
        if not row:
            return {"ok": False, "error": "auth_required"}
        changes = int(row["username_changes"] or 0)
        changed_at = int(row["username_changed_at"] or 0)
        alias = str(row["alias"] or "")
        username = str(row["username"] or "")
        try:
            settings = json.loads(row["settings"] or "{}")
        except (TypeError, ValueError):
            settings = {}
        if not isinstance(settings, dict):
            settings = {}
        if "alias" in patch:
            raw = str(patch.get("alias") or "").strip()
            alias = _clean_alias(raw)
            if raw and not alias:
                return {"ok": False, "error": "alias_forbidden" if is_forbidden(raw) else "bad_alias"}
        if "username" in patch:
            username, err = clean_username(str(patch.get("username") or ""))
            if err:
                return {"ok": False, "error": err}
            if username and conn.execute(
                "SELECT 1 FROM users WHERE username = ? AND id <> ?", (username, uid)
            ).fetchone():
                return {"ok": False, "error": "username_taken"}
            current = str(row["username"] or "")
            if username != current:
                now = int(time.time())
                if current:
                    if changes >= USERNAME_CHANGES:
                        return {"ok": False, "error": "username_limit"}
                    if now - changed_at < USERNAME_COOLDOWN:
                        return {
                            "ok": False,
                            "error": "username_cooldown",
                            "retry_at": changed_at + USERNAME_COOLDOWN,
                        }
                    changes += 1
                changed_at = now
        if "ui_locale" in patch:
            code = str(patch.get("ui_locale") or "").strip().lower()
            if code and not re.match(r"^[a-z]{2}(-[a-z]{2,8})?$", code):
                return {"ok": False, "error": "bad_locale"}
            settings["ui_locale"] = code
        if "audio_lang" in patch:
            code = str(patch.get("audio_lang") or "").strip()
            if code and code not in AUDIO_LANGS_ALLOWED:
                return {"ok": False, "error": "bad_audio_lang"}
            settings["audio_lang"] = code
        if "parental" in patch:
            value = patch.get("parental")
            settings["parental"] = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes")
        try:
            conn.execute(
                "UPDATE users SET alias = ?, username = ?, settings = ?, username_changes = ?, "
                "username_changed_at = ? WHERE id = ?",
                (alias, username, json.dumps(settings, ensure_ascii=False), changes, changed_at, uid),
            )
        except sqlite3.IntegrityError:
            return {"ok": False, "error": "username_taken"}
        conn.commit()
        out = dict(DEFAULT_SETTINGS)
        out["alias"] = alias
        out["username"] = username
        out.update(_username_meta(username, changes, changed_at))
        for key in DEFAULT_SETTINGS:
            if key not in ("alias", "username") and key in settings:
                out[key] = settings[key]
        return {"ok": True, "settings": out}
    finally:
        conn.close()


# ── moderación ──────────────────────────────────────────────────────────

def _looks_spam(body: str) -> bool:
    low = body.lower()
    if _LINK_RE.search(low) or _SPAM_RE.search(low):
        return True
    words = set(re.findall(r"[^\W\d_]+", low, flags=re.UNICODE))
    return bool(words & _BAD_WORDS)


def _clean_body(body: Any) -> str:
    text = re.sub(r"\s+", " ", str(body or "")).strip()
    return text[: MAX_BODY * 2]


def _clean_tags(tags: Any) -> List[str]:
    if isinstance(tags, str):
        tags = [tags]
    if not isinstance(tags, (list, tuple)):
        return []
    out: List[str] = []
    for tag in tags:
        tag = str(tag or "").strip().lower()
        if tag in ALLOWED_TAGS and tag not in out:
            out.append(tag)
    return out[:MAX_TAGS]


def _parse_title_key(title_key: Any) -> str:
    key = str(title_key or "").strip()
    return key if TITLE_RE.match(key) else ""


# ── lectura ─────────────────────────────────────────────────────────────

_IMG_HASH_RE = re.compile(r"^[0-9a-f]{32}$")


def image_url(digest: str) -> str:
    """Imagen de perfil guardada en SQLite (ver streams.profiles)."""
    return f"/api/pimg/{digest}.webp" if digest and _IMG_HASH_RE.match(digest) else ""


# ── logros por orden de llegada ─────────────────────────────────────────

BADGE_TIERS = (("pioneer", 55), ("veteran", 111), ("mythic", 222))
_RANKS: Dict[str, int] = {}
_RANKS_AT = 0.0


def _ranks(conn: Optional[sqlite3.Connection] = None) -> Dict[str, int]:
    """Puesto de llegada de las primeras 222 cuentas (no cambia una vez lleno)."""
    global _RANKS, _RANKS_AT
    full = len(_RANKS) >= BADGE_TIERS[-1][1]
    if full or time.time() - _RANKS_AT < 30:
        return _RANKS
    own = conn is None
    conn = conn or _connect()
    try:
        rows = conn.execute(
            "SELECT id FROM users ORDER BY created_at, rowid LIMIT ?", (BADGE_TIERS[-1][1],)
        ).fetchall()
    finally:
        if own:
            conn.close()
    _RANKS = {row["id"]: i + 1 for i, row in enumerate(rows)}
    _RANKS_AT = time.time()
    return _RANKS


def user_font(uid: str) -> str:
    conn = _connect()
    try:
        row = conn.execute("SELECT name_font FROM users WHERE id = ?", (str(uid or ""),)).fetchone()
        return (row["name_font"] if row else "") or ""
    finally:
        conn.close()


def badge_of(uid: str, conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    """{'id': 'pioneer'|'veteran'|'mythic', 'rank': n} o {} — un solo logro por persona."""
    rank = _ranks(conn).get(str(uid or ""), 0)
    for badge, limit in BADGE_TIERS:
        if rank and rank <= limit:
            return {"id": badge, "rank": rank}
    return {}


def _avatar_of(row: Optional[sqlite3.Row]) -> str:
    if row is None:
        return ""
    keys = row.keys()
    if "avatar_gif" in keys and row["avatar_gif"]:
        from streams.gifs import clean_gif_id

        gif = clean_gif_id(row["avatar_gif"])
        if gif:
            return f"https://media.giphy.com/media/{gif}/200w.webp"
    custom = image_url(row["avatar_img"]) if "avatar_img" in keys else ""
    return custom or ((row["avatar"] if "avatar" in keys else "") or "")


def _display_name(author: Optional[sqlite3.Row]) -> str:
    if not author:
        return "Kinora"
    alias = str(author["alias"] or "").strip() if "alias" in author.keys() else ""
    return alias or str(author["name"] or "") or "Kinora"


def fresh_session_user(user: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """La cookie guarda el nombre y la foto del proveedor del momento del login.

    Aquí se sustituyen por lo que la persona eligió en Kinora (apodo y foto
    propia), que es lo que ya se ve en los comentarios.
    """
    if not user or not user.get("id"):
        return user
    try:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (str(user["id"]),)).fetchone()
        finally:
            conn.close()
    except Exception:
        return user
    if row is None:
        return user
    return {
        **user,
        "name": _display_name(row),
        "avatar": _avatar_of(row),
        "username": (row["username"] if "username" in row.keys() else "") or "",
        "admin": is_admin(str(user["id"])),
    }


def admin_ids() -> set:
    """Moderadores: ids de cuenta (p. ej. discord:123) en KINORA_ADMINS."""
    return {x for x in re.split(r"[\s,]+", os.environ.get("KINORA_ADMINS") or "") if x}


def is_admin(uid: str) -> bool:
    return bool(uid) and uid in admin_ids()


def _mention_handles(bodies: List[str]) -> List[str]:
    found: List[str] = []
    for body in bodies:
        for name in MENTION_RE.findall(str(body or "")):
            name = name.lower()
            if name not in found:
                found.append(name)
    return found


def _resolve_mentions(conn: sqlite3.Connection, handles: List[str]) -> Dict[str, Dict[str, str]]:
    """@handle → {id, name} solo para usuarios que existen."""
    handles = handles[:200]
    if not handles:
        return {}
    marks = ",".join("?" for _ in handles)
    out: Dict[str, Dict[str, str]] = {}
    for row in conn.execute(f"SELECT id, name, alias, username FROM users WHERE username IN ({marks})", handles):
        out[row["username"]] = {"id": row["id"], "name": _display_name(row)}
    return out


def _public_comment(
    row: sqlite3.Row,
    author: sqlite3.Row,
    my_vote: int,
    likes: int,
    viewer_id: str,
    known: Optional[Dict[str, Dict[str, str]]] = None,
    reactions: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    mine = row["user_id"] == viewer_id
    body = "" if row["status"] == "deleted" else row["body"]
    return {
        "id": row["id"],
        "body": body,
        "gif": "" if row["status"] == "deleted" else (row["gif"] if "gif" in row.keys() else "") or "",
        "tags": [t for t in str(row["tags"] or "").split(",") if t],
        "likes": int(likes or 0),
        "liked": my_vote == 1,
        "disliked": my_vote == -1,
        "reactions": [] if row["status"] == "deleted" else reactions or [],
        "created_at": int(row["created_at"] or 0),
        "status": row["status"],
        "edited": bool(row["edited_at"]) if "edited_at" in row.keys() else False,
        "mine": mine,
        "author": {
            "name": _display_name(author),
            "avatar": _avatar_of(author),
            "username": (author["username"] if author and "username" in author.keys() else "") or "",
            "badge": badge_of(author["id"]).get("id", "") if author and "id" in author.keys() else "",
            "font": (author["name_font"] if author and "name_font" in author.keys() else "") or "",
        },
        "mentions": {
            handle: (known or {})[handle]["name"]
            for handle in _mention_handles([body])
            if handle in (known or {})
        },
    }


def _reactions(conn: sqlite3.Connection, ids: List[int], viewer: str) -> Dict[int, List[Dict[str, Any]]]:
    """Emojis de cada comentario, en el orden en que llegaron: {e, n, me}, igual que en los chats."""
    out: Dict[int, Dict[str, Dict[str, Any]]] = {}
    marks = ",".join("?" for _ in ids)
    for row in conn.execute(
        f"SELECT comment_id, emoji, user_id FROM comment_reactions WHERE comment_id IN ({marks}) ORDER BY rowid", ids
    ):
        entry = out.setdefault(row["comment_id"], {}).setdefault(row["emoji"], {"e": row["emoji"], "n": 0, "me": False})
        entry["n"] += 1
        entry["me"] = entry["me"] or row["user_id"] == viewer
    return {cid: list(found.values()) for cid, found in out.items()}


def list_comments(
    title_key: str,
    viewer_id: Optional[str] = None,
    sort: str = "new",
    limit: int = 20,
    before: Optional[int] = None,
) -> Dict[str, Any]:
    key = _parse_title_key(title_key)
    if not key:
        return {"ok": False, "error": "bad_title"}
    viewer = str(viewer_id or "")
    limit = max(1, min(30, int(limit or 20)))
    conn = _connect()
    try:
        base = "parent_id IS NULL AND (status = 'visible' OR (user_id = ? AND status = 'pending'))"
        args: List[Any] = [viewer]
        if before:
            base += " AND created_at < ?"
            args.append(int(before))
        order = "created_at DESC"
        if sort == "top":
            order = "(SELECT COALESCE(SUM(value), 0) FROM votes v WHERE v.comment_id = comments.id) DESC, created_at DESC"
        rows = conn.execute(
            f"SELECT * FROM comments WHERE title_key = ? AND {base} ORDER BY {order} LIMIT ?",
            (key, *args, limit + 1),
        ).fetchall()
        more = len(rows) > limit
        rows = rows[:limit]

        ids = [row["id"] for row in rows]
        replies: List[sqlite3.Row] = []
        if ids:
            marks = ",".join("?" for _ in ids)
            replies = conn.execute(
                f"SELECT * FROM comments WHERE parent_id IN ({marks}) "
                "AND (status = 'visible' OR (user_id = ? AND status = 'pending')) "
                "ORDER BY created_at ASC",
                (*ids, viewer),
            ).fetchall()

        all_rows = list(rows) + list(replies)
        all_ids = [row["id"] for row in all_rows]
        authors: Dict[str, sqlite3.Row] = {}
        likes: Dict[int, int] = {}
        votes: Dict[int, int] = {}
        if all_ids:
            marks = ",".join("?" for _ in all_ids)
            for row in conn.execute(f"SELECT * FROM users WHERE id IN (SELECT user_id FROM comments WHERE id IN ({marks}))", all_ids):
                authors[row["id"]] = row
            for row in conn.execute(
                f"SELECT comment_id, COALESCE(SUM(value), 0) AS s FROM votes WHERE comment_id IN ({marks}) GROUP BY comment_id",
                all_ids,
            ):
                likes[row["comment_id"]] = int(row["s"] or 0)
            if viewer:
                for row in conn.execute(
                    f"SELECT comment_id, value FROM votes WHERE user_id = ? AND comment_id IN ({marks})",
                    (viewer, *all_ids),
                ):
                    votes[row["comment_id"]] = int(row["value"] or 0)

        known = _resolve_mentions(conn, _mention_handles([r["body"] for r in all_rows]))
        reactions = _reactions(conn, all_ids, viewer) if all_ids else {}
        items: List[Dict[str, Any]] = []
        by_parent: Dict[int, List[Dict[str, Any]]] = {}
        for row in replies:
            by_parent.setdefault(row["parent_id"], []).append(
                _public_comment(
                    row, authors.get(row["user_id"]), votes.get(row["id"], 0), likes.get(row["id"], 0), viewer, known,
                    reactions.get(row["id"]),
                )
            )
        for row in rows:
            item = _public_comment(
                row, authors.get(row["user_id"]), votes.get(row["id"], 0), likes.get(row["id"], 0), viewer, known,
                reactions.get(row["id"]),
            )
            item["replies"] = by_parent.get(row["id"], [])
            items.append(item)

        total = conn.execute(
            "SELECT COUNT(*) FROM comments WHERE title_key = ? AND status = 'visible' AND parent_id IS NULL",
            (key,),
        ).fetchone()[0]
        return {
            "ok": True,
            "title_key": key,
            "items": items,
            "total": int(total),
            "has_more": more,
            "next_before": int(rows[-1]["created_at"]) if rows and more else None,
        }
    finally:
        conn.close()


# ── escritura ───────────────────────────────────────────────────────────

def add_comment(
    user: Dict[str, Any],
    title_key: Any,
    body: Any,
    tags: Any = None,
    parent_id: Any = None,
    gif: Any = None,
) -> Dict[str, Any]:
    uid = str((user or {}).get("id") or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    key = _parse_title_key(title_key)
    if not key:
        return {"ok": False, "error": "bad_title"}
    from streams.gifs import clean_gif_id

    text = _clean_body(body)
    gif_id = clean_gif_id(gif)
    if gif and not gif_id:
        return {"ok": False, "error": "bad_gif"}
    if not text and not gif_id:
        return {"ok": False, "error": "empty"}
    if len(text) > MAX_BODY:
        return {"ok": False, "error": "too_long"}
    clean_tags = _clean_tags(tags)
    now = int(time.time())

    conn = _connect()
    try:
        profile = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if not profile:
            return {"ok": False, "error": "auth_required"}
        if int(profile["banned_until"] or 0) > now:
            return {"ok": False, "error": "banned"}
        recent = conn.execute(
            "SELECT COUNT(*) FROM comments WHERE user_id = ? AND created_at >= ?",
            (uid, now - 86400),
        ).fetchone()[0]
        if int(recent) >= MAX_PER_DAY:
            return {"ok": False, "error": "daily_limit"}

        parent = None
        if parent_id not in (None, "", 0, "0"):
            try:
                pid = int(parent_id)
            except (TypeError, ValueError):
                return {"ok": False, "error": "bad_parent"}
            parent = conn.execute("SELECT * FROM comments WHERE id = ?", (pid,)).fetchone()
            if not parent or parent["title_key"] != key or parent["status"] != "visible":
                return {"ok": False, "error": "bad_parent"}

        # La antigüedad real de la cuenta la aporta el proveedor (hoy solo
        # Discord). Si no viene (Google no la expone), no se retiene el
        # comentario: quedan el filtro de spam/enlaces y los reportes.
        status = "visible"
        provider_created = int(profile["account_created_at"] or 0)
        if provider_created and now - provider_created < NEW_ACCOUNT_SECONDS:
            status = "pending"
        elif text and _looks_spam(text):
            status = "pending"

        root_id = parent["id"] if parent is not None else None
        if parent is not None and parent["parent_id"]:
            root_id = parent["parent_id"]
        cur = conn.execute(
            "INSERT INTO comments (title_key, user_id, body, tags, gif, parent_id, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (key, uid, text, ",".join(clean_tags), gif_id, root_id, status, now),
        )
        cid = int(cur.lastrowid)
        notified = {uid}
        if parent is not None:
            target = parent["user_id"]
            if parent["parent_id"]:
                root = conn.execute("SELECT user_id FROM comments WHERE id = ?", (root_id,)).fetchone()
                target = root["user_id"] if root else target
            if target and target != uid:
                notified.add(target)
                conn.execute(
                    "INSERT INTO notifications (user_id, comment_id, actor_id, kind, title_key, created_at) "
                    "VALUES (?, ?, ?, 'reply', ?, ?)",
                    (target, cid, uid, key, now),
                )
        known = _resolve_mentions(conn, _mention_handles([text])[:MAX_MENTIONS])
        if status == "visible":
            achievements.grant(conn, uid, "comments", achievements.count_comments(conn, uid))
            for info in known.values():
                if info["id"] in notified:
                    continue
                notified.add(info["id"])
                conn.execute(
                    "INSERT INTO notifications (user_id, comment_id, actor_id, kind, title_key, created_at) "
                    "VALUES (?, ?, ?, 'mention', ?, ?)",
                    (info["id"], cid, uid, key, now),
                )
        conn.commit()
        row = conn.execute("SELECT * FROM comments WHERE id = ?", (cid,)).fetchone()
        author = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return {
            "ok": True,
            "comment": _public_comment(row, author, 0, 0, uid, known),
            "pending": status == "pending",
        }
    finally:
        conn.close()


def vote(user_id: str, comment_id: Any, value: Any) -> Dict[str, Any]:
    try:
        cid = int(comment_id)
        val = int(value)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    if val not in (-1, 0, 1):
        return {"ok": False, "error": "bad_value"}
    uid = str(user_id or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    conn = _connect()
    try:
        row = conn.execute("SELECT id, status, user_id FROM comments WHERE id = ?", (cid,)).fetchone()
        if not row or row["status"] != "visible":
            return {"ok": False, "error": "not_found"}
        previous = conn.execute(
            "SELECT value FROM votes WHERE comment_id = ? AND user_id = ?", (cid, uid)
        ).fetchone()
        if val == 0:
            conn.execute("DELETE FROM votes WHERE comment_id = ? AND user_id = ?", (cid, uid))
        else:
            conn.execute(
                "INSERT INTO votes (comment_id, user_id, value) VALUES (?, ?, ?) "
                "ON CONFLICT(comment_id, user_id) DO UPDATE SET value = excluded.value",
                (cid, uid, val),
            )
        if val == 1 and not (previous and previous["value"] == 1):
            author = str(row["user_id"] or "")
            achievements.on_like(conn, uid, cid, author, is_admin(author))
        conn.commit()
        total = conn.execute(
            "SELECT COALESCE(SUM(value), 0) FROM votes WHERE comment_id = ?", (cid,)
        ).fetchone()[0]
        return {"ok": True, "likes": int(total or 0), "liked": val == 1, "disliked": val == -1}
    finally:
        conn.close()


def react_comment(user_id: str, comment_id: Any, emoji: Any) -> Dict[str, Any]:
    """Pone o quita un emoji. Mismos límites que las reacciones de los chats."""
    from streams.social import MAX_REACTIONS, _clean_emoji

    try:
        cid = int(comment_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    value = _clean_emoji(emoji)
    if not value:
        return {"ok": False, "error": "bad_emoji"}
    uid = str(user_id or "")
    conn = _connect()
    try:
        person = conn.execute("SELECT banned_until FROM users WHERE id = ?", (uid,)).fetchone()
        if not person:
            return {"ok": False, "error": "auth_required"}
        if int(person["banned_until"] or 0) > int(time.time()):
            return {"ok": False, "error": "banned"}
        row = conn.execute("SELECT status FROM comments WHERE id = ?", (cid,)).fetchone()
        if not row or row["status"] != "visible":
            return {"ok": False, "error": "not_found"}
        key = (cid, uid, value)
        if not conn.execute("DELETE FROM comment_reactions WHERE comment_id = ? AND user_id = ? AND emoji = ?", key).rowcount:
            now = _reactions(conn, [cid], uid).get(cid, [])
            if sum(r["me"] for r in now) >= 6 or (len(now) >= MAX_REACTIONS and value not in {r["e"] for r in now}):
                return {"ok": False, "error": "reaction_limit"}
            conn.execute("INSERT OR IGNORE INTO comment_reactions (comment_id, user_id, emoji) VALUES (?, ?, ?)", key)
        conn.commit()
        return {"ok": True, "reactions": _reactions(conn, [cid], uid).get(cid, [])}
    finally:
        conn.close()


def delete_comment(user_id: str, comment_id: Any, admin: bool = False) -> Dict[str, Any]:
    try:
        cid = int(comment_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM comments WHERE id = ?", (cid,)).fetchone()
        if not row or row["status"] == "deleted":
            return {"ok": False, "error": "not_found"}
        if not admin:
            if row["user_id"] != str(user_id or ""):
                return {"ok": False, "error": "forbidden"}
            if int(time.time()) - int(row["created_at"] or 0) > 900:
                return {"ok": False, "error": "too_late"}
        conn.execute("UPDATE comments SET status = 'deleted', body = '' WHERE id = ?", (cid,))
        conn.commit()
        return {"ok": True, "id": cid}
    finally:
        conn.close()


def report_comment(user_id: str, comment_id: Any, reason: Any = "") -> Dict[str, Any]:
    try:
        cid = int(comment_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    uid = str(user_id or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    conn = _connect()
    try:
        row = conn.execute("SELECT id, status, user_id FROM comments WHERE id = ?", (cid,)).fetchone()
        if not row or row["status"] not in ("visible", "pending"):
            return {"ok": False, "error": "not_found"}
        if row["user_id"] == uid:
            return {"ok": False, "error": "own_comment"}
        conn.execute(
            "INSERT OR IGNORE INTO reports (comment_id, user_id, reason, created_at) VALUES (?, ?, ?, ?)",
            (cid, uid, str(reason or "")[:200], int(time.time())),
        )
        count = conn.execute("SELECT COUNT(*) FROM reports WHERE comment_id = ?", (cid,)).fetchone()[0]
        hidden = False
        if int(count) >= AUTO_HIDE_REPORTS:
            conn.execute("UPDATE comments SET status = 'hidden' WHERE id = ?", (cid,))
            hidden = True
        conn.commit()
        return {"ok": True, "reports": int(count), "hidden": hidden}
    finally:
        conn.close()


MOD_VIEWS = ("all", "reported", "hidden", "spoiler")


def _mod_item(row: sqlite3.Row, author: Optional[sqlite3.Row]) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "title_key": row["title_key"],
        "parent_id": row["parent_id"],
        "body": row["body"],
        "gif": row["gif"] or "",
        "tags": [t for t in str(row["tags"] or "").split(",") if t],
        "status": row["status"],
        "created_at": int(row["created_at"] or 0),
        "edited": bool(row["edited_at"]),
        "reports": int(row["reports"] or 0) if "reports" in row.keys() else 0,
        "author": {
            "id": row["user_id"],
            "name": _display_name(author) if author else "",
            "username": (author["username"] if author else "") or "",
            "avatar": _avatar_of(author) if author else "",
        },
    }


def mod_list(view: Any = "all", query: Any = "", offset: Any = 0, limit: int = 30) -> Dict[str, Any]:
    """Lista de moderación: lo más reciente primero, sin los ya borrados."""
    view = str(view or "all").lower()
    if view not in MOD_VIEWS:
        view = "all"
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0
    reports = "(SELECT COUNT(*) FROM reports r WHERE r.comment_id = c.id)"
    where = ["c.status <> 'deleted'"]
    args: List[Any] = []
    if view == "reported":
        where.append(f"{reports} > 0")
    elif view == "hidden":
        where.append("c.status IN ('hidden', 'pending')")
    elif view == "spoiler":
        where.append("(',' || c.tags || ',') LIKE '%,spoiler,%'")
    text = str(query or "").strip().lstrip("@")[:60]
    if text:
        like = "%" + re.sub(r"([\\%_])", r"\\\1", text) + "%"
        where.append(
            "(c.body LIKE ? ESCAPE '\\' OR c.title_key LIKE ? ESCAPE '\\' OR c.user_id IN "
            "(SELECT id FROM users WHERE username LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' OR alias LIKE ? ESCAPE '\\'))"
        )
        args += [like] * 5
    conn = _connect()
    try:
        rows = conn.execute(
            f"SELECT c.*, {reports} AS reports FROM comments c WHERE {' AND '.join(where)} "
            "ORDER BY c.created_at DESC, c.id DESC LIMIT ? OFFSET ?",
            (*args, limit + 1, offset),
        ).fetchall()
        uids = list({r["user_id"] for r in rows})
        authors = {}
        if uids:
            marks = ",".join("?" * len(uids))
            authors = {a["id"]: a for a in conn.execute(f"SELECT * FROM users WHERE id IN ({marks})", uids)}
        items = [_mod_item(r, authors.get(r["user_id"])) for r in rows[:limit]]
        return {"ok": True, "items": items, "more": len(rows) > limit, "view": view}
    finally:
        conn.close()


def moderate(comment_id: Any, action: Any, body: Any = None) -> Dict[str, Any]:
    try:
        cid = int(comment_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_request"}
    action = str(action or "").strip().lower()
    if action not in ("hide", "approve", "delete", "spoiler", "unspoiler", "edit"):
        return {"ok": False, "error": "bad_action"}
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM comments WHERE id = ?", (cid,)).fetchone()
        if not row or row["status"] == "deleted":
            return {"ok": False, "error": "not_found"}
        if action == "hide":
            conn.execute("UPDATE comments SET status = 'hidden' WHERE id = ?", (cid,))
        elif action == "approve":
            conn.execute("UPDATE comments SET status = 'visible' WHERE id = ?", (cid,))
            conn.execute("DELETE FROM reports WHERE comment_id = ?", (cid,))
            uid = row["user_id"]
            achievements.grant(conn, uid, "comments", achievements.count_comments(conn, uid))
        elif action == "delete":
            conn.execute("UPDATE comments SET status = 'deleted', body = '', gif = '' WHERE id = ?", (cid,))
        elif action in ("spoiler", "unspoiler"):
            tags = [t for t in str(row["tags"] or "").split(",") if t and t != "spoiler"]
            if action == "spoiler":
                tags.insert(0, "spoiler")
            conn.execute("UPDATE comments SET tags = ? WHERE id = ?", (",".join(tags), cid))
        else:
            text = _clean_body(body)
            if not text and not row["gif"]:
                return {"ok": False, "error": "empty"}
            if len(text) > MAX_BODY:
                return {"ok": False, "error": "too_long"}
            conn.execute(
                "UPDATE comments SET body = ?, edited_at = ? WHERE id = ?", (text, int(time.time()), cid)
            )
        conn.commit()
        fresh = conn.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM reports r WHERE r.comment_id = c.id) AS reports "
            "FROM comments c WHERE c.id = ?",
            (cid,),
        ).fetchone()
        author = conn.execute("SELECT * FROM users WHERE id = ?", (fresh["user_id"],)).fetchone()
        return {"ok": True, "id": cid, "comment": _mod_item(fresh, author)}
    finally:
        conn.close()


# ── notificaciones ──────────────────────────────────────────────────────

def _unread_notifications(conn, uid: str) -> int:
    return conn.execute(
        """SELECT
            (SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at = 0)
            + (SELECT COUNT(*) FROM app_download_notices n
               WHERE NOT EXISTS (SELECT 1 FROM app_download_notice_reads r
                                 WHERE r.user_id = ? AND r.notice_id = n.id))""",
        (uid, uid),
    ).fetchone()[0]


def notifications(user_id: str, unread_only: bool = False, limit: int = 20) -> Dict[str, Any]:
    uid = str(user_id or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    limit = max(1, min(50, int(limit or 20)))
    conn = _connect()
    try:
        where = "n.user_id = ?" + (" AND n.read_at = 0" if unread_only else "")
        rows = conn.execute(
            f"""SELECT n.*, c.body AS body, c.status AS cstatus, u.name AS actor_name,
                       u.alias AS actor_alias, u.avatar, u.avatar_img, u.avatar_gif,
                       COALESCE(NULLIF(f.message, ''), f.title) AS feedback_text
                FROM notifications n
                LEFT JOIN feedback f ON f.id = n.comment_id AND n.kind LIKE 'feedback%'
                LEFT JOIN comments c ON c.id = n.comment_id AND n.kind IN ('reply', 'mention')
                LEFT JOIN users u ON u.id = n.actor_id
                WHERE {where}
                ORDER BY n.created_at DESC, n.id DESC LIMIT ?""",
            (uid, limit),
        ).fetchall()
        unread = _unread_notifications(conn, uid)
        items = []
        for row in rows:
            body = str(row["body"] or "")
            if row["kind"] == "friend_request":
                # Para aceptar o rechazar desde la campana (id de la solicitud).
                extra = {"request": row["comment_id"], "username": ""}
                actor = conn.execute("SELECT username FROM users WHERE id = ?", (row["actor_id"],)).fetchone()
                if actor is not None:
                    extra["username"] = actor["username"] or ""
            elif row["kind"] == "friend_accept":
                actor = conn.execute("SELECT username FROM users WHERE id = ?", (row["actor_id"],)).fetchone()
                extra = {"username": (actor["username"] or "") if actor is not None else ""}
            elif row["kind"].startswith("feedback"):
                # El chat de ese feedback y, en los cambios de estado, el estado nuevo.
                extra = {"feedback": row["comment_id"], "status": row["achievement"]}
                body = str(row["feedback_text"] or "")
            else:
                extra = {}
            items.append(
                {
                    **extra,
                    "id": row["id"],
                    "comment_id": row["comment_id"],
                    "kind": row["kind"],
                    "achievement": "" if "feedback" in extra else row["achievement"],
                    "title_key": row["title_key"],
                    "snippet": (body[:110] + "…") if len(body) > 110 else body,
                    "read": bool(row["read_at"]),
                    "created_at": int(row["created_at"] or 0),
                    "actor": {
                        "name": (row["actor_alias"] or "").strip() or row["actor_name"] or "Kinora",
                        "avatar": _avatar_of(row),
                    },
                }
            )
        where = "WHERE r.notice_id IS NULL" if unread_only else ""
        notices = conn.execute(
            f"""SELECT n.*, r.notice_id IS NOT NULL AS read
                FROM app_download_notices n
                LEFT JOIN app_download_notice_reads r ON r.notice_id = n.id AND r.user_id = ?
                {where}
                ORDER BY n.id DESC LIMIT ?""",
            (uid, limit),
        )
        # Los avisos tienen IDs negativos para convivir con las notificaciones personales.
        from streams.announcements import internal_link, row_image

        for row in notices:
            item = {"id": -row["id"], "snippet": row["message"], "read": bool(row["read"]),
                    "created_at": row["created_at"]}
            if (row["kind"] or "release") == "release":
                item.update(kind="app_release", platform=row["platform"])
            else:
                item.update(kind="announcement", announcement=row["kind"], title=row["title"] or "",
                            link=internal_link(row["link"] or "") or "", image=row_image(row))
            items.append(item)
        items.sort(key=lambda item: (item["created_at"], abs(item["id"])), reverse=True)
        celebrate = achievements.pending_celebrations(conn, uid, badge_of(uid, conn))
        return {"ok": True, "items": items[:limit], "unread": unread, "celebrate": celebrate}
    finally:
        conn.close()


def public_notices(limit: int = 20) -> Dict[str, Any]:
    """Anuncios y versiones para quien no tiene sesión (lo leído se guarda en su navegador)."""
    from streams.announcements import internal_link, row_image

    limit = max(1, min(50, int(limit or 20)))
    conn = _connect()
    try:
        items = []
        for row in conn.execute("SELECT * FROM app_download_notices ORDER BY id DESC LIMIT ?", (limit,)):
            item = {"id": -row["id"], "snippet": row["message"], "read": False, "created_at": row["created_at"]}
            if (row["kind"] or "release") == "release":
                item.update(kind="app_release", platform=row["platform"])
            else:
                item.update(kind="announcement", announcement=row["kind"], title=row["title"] or "",
                            link=internal_link(row["link"] or "") or "", image=row_image(row))
            items.append(item)
        return {"ok": True, "guest": True, "items": items, "unread": len(items)}
    finally:
        conn.close()


def unlock_achievements(user_ids: Any, achievement: str) -> None:
    """Concede un logro a una o varias cuentas (feedback, sala llena…)."""
    ids = [str(uid) for uid in ([user_ids] if isinstance(user_ids, str) else user_ids or []) if uid]
    if not ids:
        return
    conn = _connect()
    try:
        for uid in dict.fromkeys(ids):
            achievements.unlock(conn, uid, achievement)
        conn.commit()
    finally:
        conn.close()


def live_tv_pulse(user_id: str) -> Dict[str, Any]:
    uid = str(user_id or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        achievements.tv_pulse(conn, uid)
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def celebrate_achievements(user_id: str, ids: Any) -> Dict[str, Any]:
    uid = str(user_id or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    conn = _connect()
    try:
        saved = achievements.celebrate(conn, uid, ids)
        conn.commit()
        return {"ok": True, "saved": saved}
    finally:
        conn.close()


def mark_notifications_read(user_id: str, ids: Optional[Any] = None) -> Dict[str, Any]:
    uid = str(user_id or "")
    if not uid:
        return {"ok": False, "error": "auth_required"}
    conn = _connect()
    try:
        now = int(time.time())
        if isinstance(ids, (list, tuple)) and ids:
            clean = []
            for raw in ids[:100]:
                try:
                    clean.append(int(raw))
                except (TypeError, ValueError, OverflowError):
                    continue
            personal = [item for item in clean if 0 < item < 2**63]
            releases = [-item for item in clean if -(2**63) < item < 0]
            if personal:
                marks = ",".join("?" for _ in personal)
                conn.execute(
                    f"UPDATE notifications SET read_at = ? WHERE user_id = ? AND id IN ({marks}) AND read_at = 0",
                    (now, uid, *personal),
                )
            if releases:
                marks = ",".join("?" for _ in releases)
                conn.execute(
                    f"INSERT OR IGNORE INTO app_download_notice_reads (user_id, notice_id) "
                    f"SELECT ?, id FROM app_download_notices WHERE id IN ({marks})",
                    (uid, *releases),
                )
        else:
            conn.execute(
                "UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at = 0", (now, uid)
            )
            conn.execute(
                "INSERT OR IGNORE INTO app_download_notice_reads (user_id, notice_id) "
                "SELECT ?, id FROM app_download_notices", (uid,),
            )
        conn.commit()
        return {"ok": True, "unread": _unread_notifications(conn, uid)}
    finally:
        conn.close()
