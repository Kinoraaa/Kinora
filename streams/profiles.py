"""Perfiles públicos: banner, foto, descripción, favoritas y comentarios recientes.

Las imágenes se vuelven a codificar con Pillow (se descartan metadatos y
cualquier contenido que no sea imagen) y se guardan como WebP en SQLite,
direccionadas por su hash. No hay archivos sueltos en disco.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional

from streams import achievements
from streams import comments as db

MAX_BIO = 300
MAX_FAVORITES = 100
MAX_UPLOAD = 700_000
ACCENTS = ("azul", "aurora", "atardecer", "bosque", "noche", "oro", "rosa", "carbon")
NAME_FONTS = ("pacifico", "bungee", "lobster", "press", "marker", "bangers", "righteous")
BIO_FONTS = ("lora", "playfair", "dancing", "caveat", "kalam", "comfortaa", "mono")
_HEX_COLOR = re.compile(r"^#[0-9a-f]{6}$")
RESTRICTED_EFFECTS = ("flame-wrap", "waves", "decrypt", "bloom", "thermal", "holographic", "horizon")
EFFECT_COLOR_FIELDS = ("flame_color", "decrypt_ascii_color", "decrypt_glow_color")
EFFECT_PALETTES = {
    "wave_palette": ("aurora", "ocean", "sunset"),
    "bloom_palette": ("rose", "ocean", "mint", "peach", "lavender", "raspberry", "gold"),
    "thermal_palette": ("infrared", "glacier", "solar"),
    "holographic_finish": ("radiant", "amazing", "vmax", "vstar", "rainbow", "gold"),
}
EFFECT_SETTING_FIELDS = frozenset((*EFFECT_COLOR_FIELDS, *EFFECT_PALETTES))
# Ajustes propios de cada efecto (color o paleta).
EFFECT_FIELDS = {
    "flame-wrap": ("flame_color",),
    "decrypt": ("decrypt_ascii_color", "decrypt_glow_color"),
    "waves": ("wave_palette",),
    "bloom": ("bloom_palette",),
    "thermal": ("thermal_palette",),
    "holographic": ("holographic_finish",),
}
FIELD_EFFECT = {field: name for name, fields in EFFECT_FIELDS.items() for field in fields}
# Recompensa de los logros fundadores: efectos que se desbloquean (y que todos ven).
FOUNDER_EFFECTS = {
    "pioneer": ("flame-wrap", "decrypt", "thermal"),
    "veteran": ("decrypt", "flame-wrap"),
    "mythic": ("flame-wrap",),
}


def founder_effects(badge_id: str) -> tuple:
    return FOUNDER_EFFECTS.get(badge_id or "", ())
HEX_PAIR_RE = re.compile(r"^#[0-9a-f]{6},#[0-9a-f]{6}$")
MAX_WATCHED = 200
MAX_WATCHED_BATCH = 80
SHOW_WATCHED = 30
SIZES = {"avatar": (256, 256), "banner": (1200, 800)}
HASH_RE = re.compile(r"^[0-9a-f]{32}$")
POSTER_RE = re.compile(r"^https://image\.tmdb\.org/t/p/w\d{2,4}/[A-Za-z0-9_-]+\.(?:jpg|png)$")


def _conn():
    return db._connect()


image_url = db.image_url
avatar_of = db._avatar_of


MAX_PIXELS = 25_000_000
# Firma real de cada formato aceptado: se mira el contenido, nunca un nombre o
# una extensión (el navegador manda base64 en JSON, sin nombre de archivo).
_MAGIC = {
    "JPEG": lambda b: b[:3] == b"\xff\xd8\xff",
    "PNG": lambda b: b[:8] == b"\x89PNG\r\n\x1a\n",
    "WEBP": lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP",
}


def _is_webp(data: bytes) -> bool:
    return bool(data) and _MAGIC["WEBP"](data)


def _encode(raw: bytes, kind: str) -> Optional[bytes]:
    """Re-codifica a WebP desde los píxeles: nada del archivo original sobrevive.

    Un «imagen.php.jpg», un JPEG con un script pegado al final o un PNG con
    chunks de texto quedan reducidos a sus píxeles; metadatos, comentarios y
    bytes sobrantes se pierden al dibujar la imagen de nuevo.
    """
    try:
        from PIL import Image, ImageOps

        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        if not any(check(raw) for check in _MAGIC.values()):
            return None
        with Image.open(io.BytesIO(raw)) as img:
            if img.format not in _MAGIC or not _MAGIC[img.format](raw):
                return None
            # La cabecera basta para saber el tamaño: una «bomba» de
            # descompresión se rechaza antes de reservar memoria para ella.
            width, height = img.size
            if width < 1 or height < 1 or width * height > MAX_PIXELS:
                return None
            img.seek(0)  # animaciones: solo el primer fotograma
            img = ImageOps.exif_transpose(img).convert("RGB")
            if kind == "avatar":
                img = ImageOps.fit(img, SIZES[kind], method=Image.Resampling.LANCZOS)
            else:
                img.thumbnail(SIZES[kind], Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, "WEBP", quality=78 if kind == "banner" else 82, method=4)
            data = out.getvalue()
            return data if _is_webp(data) else None
    except Exception as exc:
        print(f"[profile] imagen inválida ({kind}, {len(raw)} B): {type(exc).__name__}: {exc}", flush=True)
        return None


def _pillow_ready() -> bool:
    """¿Esta instancia puede re-codificar a WebP? (Pillow instalado y con libwebp)."""
    try:
        from PIL import features

        return bool(features.check("webp"))
    except Exception as exc:
        print(f"[profile] Pillow/WebP no disponible: {type(exc).__name__}: {exc}", flush=True)
        return False


# gif entra aquí solo para responder «gif_giphy_only» más abajo.
_DATA_URL_RE = re.compile(r"^data:image/(?:jpeg|png|webp|gif);base64$")


def _decode_upload(value: Any) -> Optional[bytes]:
    if not isinstance(value, str):
        return None
    text = value
    if "," in text[:80]:
        prefix, text = text.split(",", 1)
        # Un data URL que se declara otra cosa (svg, html, php…) no entra.
        if not _DATA_URL_RE.match(prefix.strip().lower()):
            return None
    if not text or len(text) > MAX_UPLOAD * 4 // 3 + 8:
        return None
    try:
        raw = base64.b64decode(text, validate=True)
    except Exception:
        return None
    return raw if 0 < len(raw) <= MAX_UPLOAD else None


def get_image(digest: str) -> Optional[bytes]:
    if not HASH_RE.match(digest or ""):
        return None
    conn = _conn()
    try:
        row = conn.execute("SELECT data FROM profile_images WHERE hash = ?", (digest,)).fetchone()
        return bytes(row["data"]) if row else None
    finally:
        conn.close()


def _drop_orphan(conn, digest: str) -> None:
    if not digest:
        return
    used = conn.execute(
        "SELECT 1 FROM users WHERE avatar_img = ? OR banner_img = ? LIMIT 1", (digest, digest)
    ).fetchone()
    if not used:
        conn.execute("DELETE FROM profile_images WHERE hash = ?", (digest,))


def _clean_favorites(value: Any, limit: int = MAX_FAVORITES) -> Optional[List[Dict[str, Any]]]:
    if not isinstance(value, list):
        return None
    out: List[Dict[str, Any]] = []
    seen = set()
    for entry in value[:limit]:
        if not isinstance(entry, dict):
            continue
        media = "tv" if entry.get("media") == "tv" else "movie"
        try:
            tid = int(entry.get("id"))
        except (TypeError, ValueError):
            continue
        if tid <= 0 or (media, tid) in seen:
            continue
        seen.add((media, tid))
        poster = str(entry.get("poster") or "")
        out.append(
            {
                "media": media,
                "id": tid,
                "title": re.sub(r"\s+", " ", str(entry.get("title") or ""))[:80].strip(),
                "poster": poster if POSTER_RE.match(poster) else "",
            }
        )
    return out


def _favorites_of(row: Any) -> List[Dict[str, Any]]:
    try:
        return _clean_favorites(json.loads(row["favorites"] or "[]")) or []
    except (ValueError, TypeError):
        return []


def _clean_accent(value: Any) -> str:
    """Preset por nombre o degradado propio «#rrggbb,#rrggbb»."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        value = ",".join(str(v) for v in value)
    text = str(value or "").strip().lower()
    return text if text in ACCENTS or HEX_PAIR_RE.match(text) else ""


def _clean_banner_frame(value: Any) -> Optional[Dict[str, float]]:
    if not isinstance(value, dict):
        return None
    try:
        x, y, z = (float(value.get(key, default)) for key, default in (("x", 50), ("y", 50), ("z", 1)))
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(map(math.isfinite, (x, y, z))):
        return None
    return {
        "x": round(min(100, max(0, x)), 1),
        "y": round(min(100, max(0, y)), 1),
        "z": round(min(3, max(1, z)), 2),
    }


def _clean_banner_gif(value: Any) -> Optional[str]:
    """{id, x, y, z}: GIF de GIPHY como banner, con encuadre y zoom."""
    if not value:
        return ""
    frame = _clean_banner_frame(value)
    if frame is None:
        return None
    from streams.gifs import clean_gif_id

    gid = clean_gif_id(value.get("id"))
    if not gid:
        return None
    return json.dumps({"id": gid, **frame}, separators=(",", ":"))


def _banner_gif_of(row: Any) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(row["banner_gif"] or "null")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("id") else None


def _banner_frame_of(row: Any) -> Optional[Dict[str, float]]:
    try:
        return _clean_banner_frame(json.loads(row["banner_frame"] or "null"))
    except (TypeError, ValueError):
        return None


def _privacy_of(row: Any) -> Dict[str, bool]:
    try:
        data = json.loads(row["privacy"] or "{}")
    except (TypeError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    # «lists» es el ajuste antiguo (ocultaba ambas): se respeta como valor inicial.
    legacy = bool(data.get("lists"))
    return {
        "profile": bool(data.get("profile")),
        "favorites": bool(data.get("favorites", legacy)),
        "history": bool(data.get("history", legacy)),
        "comments": bool(data.get("comments")),
    }


def add_watched(uid: str, items: Any, clear: bool = False) -> Dict[str, Any]:
    """Sincroniza el historial de reproducción (localStorage) con el «Historial» del perfil."""
    if not uid:
        return {"ok": False, "error": "auth_required"}
    raw = items if isinstance(items, list) else []
    clean = _clean_favorites(raw, limit=MAX_WATCHED_BATCH)
    if clean is None:
        return {"ok": False, "error": "bad_items"}
    now = int(time.time())
    seen_at: Dict[Any, int] = {}
    for entry in raw[:MAX_WATCHED_BATCH]:
        if isinstance(entry, dict):
            try:
                at = int(entry.get("at") or 0)
                key = ("tv" if entry.get("media") == "tv" else "movie", int(entry.get("id")))
            except (TypeError, ValueError):
                continue
            if 0 < at <= now:
                seen_at.setdefault(key, at)
    conn = _conn()
    try:
        if clear:
            conn.execute("BEGIN IMMEDIATE")
            achievements.grant(conn, uid, "history", achievements.count_history(conn, uid))
            conn.execute("DELETE FROM watched WHERE user_id = ?", (uid,))
        for offset, item in enumerate(clean):
            at = seen_at.get((item["media"], item["id"]), now - offset)
            conn.execute(
                "INSERT INTO watched (user_id, media, tid, title, poster, watched_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, media, tid) DO UPDATE SET title = excluded.title, "
                "poster = CASE WHEN excluded.poster <> '' THEN excluded.poster ELSE watched.poster END, "
                "watched_at = MAX(watched.watched_at, excluded.watched_at)",
                (uid, item["media"], item["id"], item["title"], item["poster"], at),
            )
        if clean:
            achievements.grant(conn, uid, "history", achievements.count_history(conn, uid))
            if max(seen_at.values(), default=0) >= now - 6 * 3600:
                achievements.touch_streak(conn, uid, now)
        conn.execute(
            "DELETE FROM watched WHERE user_id = ? AND rowid NOT IN "
            "(SELECT rowid FROM watched WHERE user_id = ? ORDER BY watched_at DESC LIMIT ?)",
            (uid, uid, MAX_WATCHED),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def watched_titles(uid: str) -> list[tuple[str, int]]:
    """Historial propio para recomendaciones, incluidas las filas ocultas en el perfil."""
    conn = _conn()
    try:
        return [(row["media"], row["tid"]) for row in conn.execute(
            "SELECT media, tid FROM watched WHERE user_id = ? "
            "ORDER BY watched_at DESC, rowid DESC LIMIT ?",
            (uid, MAX_WATCHED),
        )]
    finally:
        conn.close()


def update_profile(uid: str, body: Dict[str, Any]) -> Dict[str, Any]:
    if not uid:
        return {"ok": False, "error": "auth_required"}
    conn = _conn()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if not row:
            return {"ok": False, "error": "auth_required"}
        sets: Dict[str, Any] = {}
        if "bio" in body:
            bio = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(body.get("bio") or ""))
            bio = re.sub(r"\n{3,}", "\n\n", bio).strip()
            if len(bio) > MAX_BIO:
                return {"ok": False, "error": "bio_too_long"}
            if bio and db._looks_spam(bio):
                return {"ok": False, "error": "bio_links"}
            sets["bio"] = bio
        if "accent" in body:
            sets["accent"] = _clean_accent(body.get("accent"))
        if "name_font" in body:
            font = str(body.get("name_font") or "")
            sets["name_font"] = font if font in NAME_FONTS else ""
        if "name_color" in body:
            color = str(body.get("name_color") or "").strip().lower()
            sets["name_color"] = color if _HEX_COLOR.fullmatch(color) or HEX_PAIR_RE.fullmatch(color) else ""
        if "bio_font" in body:
            font = str(body.get("bio_font") or "")
            sets["bio_font"] = font if font in BIO_FONTS else ""
        effect = body.get("profile_effect")
        full_access = db.is_admin(uid) or bool(row["profile_effects_access"])
        rewarded = founder_effects(db.badge_of(uid, conn).get("id", ""))
        if not full_access and rewarded:
            # Fundador sin acceso completo: solo sus efectos de recompensa y sus ajustes.
            if (effect in RESTRICTED_EFFECTS and effect not in rewarded) or any(
                FIELD_EFFECT[key] not in rewarded for key in body if key in FIELD_EFFECT
            ):
                return {"ok": False, "error": "forbidden"}
            requires_grant = False
        else:
            edits_restricted_effect = effect in RESTRICTED_EFFECTS or not EFFECT_SETTING_FIELDS.isdisjoint(body)
            requires_grant = edits_restricted_effect and not db.is_admin(uid)
            if requires_grant and not row["profile_effects_access"]:
                return {"ok": False, "error": "forbidden"}
        if "profile_effect" in body:
            sets["profile_effect"] = effect if effect in ("none", *RESTRICTED_EFFECTS) else "hologram"
        for field in EFFECT_COLOR_FIELDS:
            if field in body:
                color = str(body.get(field) or "").strip().lower()
                sets[field] = color if _HEX_COLOR.fullmatch(color) else ""
        for field, palettes in EFFECT_PALETTES.items():
            if field in body:
                palette = body[field]
                sets[field] = palette if palette in palettes else palettes[0]
        if "ring_color" in body:
            color = str(body.get("ring_color") or "").strip().lower()
            sets["ring_color"] = color if _HEX_COLOR.fullmatch(color) or HEX_PAIR_RE.fullmatch(color) else ""
        if "card_color" in body:
            color = str(body.get("card_color") or "").strip().lower()
            sets["card_color"] = color if _HEX_COLOR.match(color) else ""
        if "banner_gif" in body:
            gif = _clean_banner_gif(body.get("banner_gif"))
            if gif is None:
                return {"ok": False, "error": "bad_gif"}
            sets["banner_gif"] = gif
        if "banner_frame" in body:
            frame = _clean_banner_frame(body["banner_frame"])
            if frame is None:
                return {"ok": False, "error": "bad_frame"}
            sets["banner_frame"] = json.dumps(frame, separators=(",", ":"))
        if "privacy" in body:
            raw = body.get("privacy") if isinstance(body.get("privacy"), dict) else {}
            current = _privacy_of(row)
            if "lists" in raw:
                current["favorites"] = current["history"] = bool(raw["lists"])
            for key in ("profile", "favorites", "history", "comments"):
                if key in raw:
                    current[key] = bool(raw[key])
            sets["privacy"] = json.dumps(current, separators=(",", ":"))
        if "favorites" in body:
            favs = _clean_favorites(body.get("favorites"))
            if favs is None:
                return {"ok": False, "error": "bad_favorites"}
            sets["favorites"] = json.dumps(favs, ensure_ascii=False, separators=(",", ":"))
        hidden_watched = []
        if "hide_watched" in body:
            requested = body["hide_watched"]
            hidden_watched = _clean_favorites(requested, limit=SHOW_WATCHED)
            if hidden_watched is None or len(hidden_watched) != len(requested):
                return {"ok": False, "error": "bad_hidden_watched"}
        stale: List[str] = []
        if "avatar_gif" in body:
            from streams.gifs import clean_gif_id

            gif = clean_gif_id(body["avatar_gif"])
            if not gif:
                return {"ok": False, "error": "bad_gif"}
            sets["avatar_gif"] = gif
            sets["avatar_img"] = ""
            stale.append(row["avatar_img"])
        for kind in ("avatar", "banner"):
            if kind not in body:
                continue
            column = f"{kind}_img"
            if kind == "avatar":
                sets["avatar_gif"] = ""
            stale.append(row[column])
            if not body.get(kind):
                sets[column] = ""
                continue
            raw = _decode_upload(body.get(kind))
            if raw and raw.startswith((b"GIF87a", b"GIF89a")):
                return {"ok": False, "error": "gif_giphy_only"}
            webp = _encode(raw, kind) if raw else None
            if not webp:
                # Distingue «la imagen no vale» de «el servidor no puede procesarla».
                if not _pillow_ready():
                    return {"ok": False, "error": "image_unavailable"}
                return {"ok": False, "error": "bad_image"}
            digest = hashlib.sha256(webp).hexdigest()[:32]
            conn.execute(
                "INSERT OR IGNORE INTO profile_images (hash, data, created_at) VALUES (?, ?, ?)",
                (digest, webp, int(time.time())),
            )
            sets[column] = digest
        if sets:
            assign = ", ".join(f"{name} = ?" for name in sets)
            grant_filter = " AND profile_effects_access = 1" if requires_grant else ""
            updated = conn.execute(f"UPDATE users SET {assign} WHERE id = ?{grant_filter}", (*sets.values(), uid))
            if requires_grant and not updated.rowcount:
                return {"ok": False, "error": "forbidden"}
            if "favorites" in sets:
                achievements.grant(conn, uid, "favorites", len(favs))
            for digest in stale:
                _drop_orphan(conn, digest)
        if hidden_watched:
            conn.executemany(
                "UPDATE watched SET hidden_from_profile = 1 WHERE user_id = ? AND media = ? AND tid = ?",
                [(uid, item["media"], item["id"]) for item in hidden_watched],
            )
        if sets or hidden_watched:
            conn.commit()
        return {"ok": True, "profile": _profile(conn, uid, uid)}
    finally:
        conn.close()


def _viewer_has_effects_access(conn, uid: str) -> bool:
    if not uid:
        return False
    return db.is_admin(uid) or conn.execute(
        "SELECT 1 FROM users WHERE id = ? AND profile_effects_access = 1", (uid,)
    ).fetchone() is not None


def _profile(conn, uid: str, viewer_id: str) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if not row:
        return None
    mine = uid == viewer_id
    privacy = _privacy_of(row)
    badge = db.badge_of(uid, conn)
    effect = row["profile_effect"] or "hologram"
    can_use_effects = bool(row["profile_effects_access"]) or db.is_admin(uid)
    rewarded = founder_effects(badge.get("id", ""))
    effect_colors = {field: row[field] or "" for field in EFFECT_COLOR_FIELDS}
    default_palettes = {field: palettes[0] for field, palettes in EFFECT_PALETTES.items()}
    effect_palettes = {field: row[field] or default for field, default in default_palettes.items()}
    if can_use_effects and (mine or _viewer_has_effects_access(conn, viewer_id)):
        shown = RESTRICTED_EFFECTS
    else:
        # Los efectos de recompensa de los fundadores los ve cualquiera.
        shown = rewarded
    if effect in RESTRICTED_EFFECTS and effect not in shown:
        effect = "none"
    effect_colors = {f: v if FIELD_EFFECT[f] in shown else "" for f, v in effect_colors.items()}
    effect_palettes = {
        f: v if FIELD_EFFECT[f] in shown else default_palettes[f] for f, v in effect_palettes.items()
    }
    base = {
        "name": db._display_name(row),
        "username": row["username"] or "",
        "avatar": avatar_of(row),
        "banner": image_url(row["banner_img"]),
        "banner_gif": _banner_gif_of(row),
        "banner_frame": _banner_frame_of(row),
        "accent": row["accent"] or "",
        "badge": badge.get("id", ""),
        "font": row["name_font"] or "",
        "name_color": row["name_color"] or "",
        "bio_font": row["bio_font"] or "",
        "card": row["card_color"] or "",
        "ring": row["ring_color"] or "",
        "profile_effect": effect,
        **effect_colors,
        **effect_palettes,
        "privacy": privacy,
        "mine": mine,
    }
    if mine:
        base["login_avatar"] = row["avatar"] or ""
        base["can_use_effects"] = can_use_effects
        base["effects"] = list(RESTRICTED_EFFECTS if can_use_effects else rewarded)
    admin_view = privacy["profile"] and not mine and db.is_admin(viewer_id)
    if privacy["profile"] and not (mine or admin_view):
        return {**base, "private": True}
    favorites_hidden = privacy["favorites"] and not (mine or admin_view)
    history_hidden = privacy["history"] and not (mine or admin_view)
    lists_hidden = favorites_hidden and history_hidden
    comments_hidden = privacy["comments"] and not (mine or admin_view)
    favorites = [] if favorites_hidden else _favorites_of(row)
    watched = []
    if not history_hidden:
        watched = [
            {"media": w["media"], "id": w["tid"], "title": w["title"], "poster": w["poster"], "at": w["watched_at"]}
            for w in conn.execute(
                "SELECT media, tid, title, poster, watched_at FROM watched "
                "WHERE user_id = ? AND hidden_from_profile = 0 ORDER BY watched_at DESC LIMIT ?",
                (uid, SHOW_WATCHED),
            )
        ]
    recent = [] if comments_hidden else conn.execute(
        "SELECT id, title_key, body, gif, created_at FROM comments "
        "WHERE user_id = ? AND status = 'visible' ORDER BY created_at DESC LIMIT 6",
        (uid,),
    ).fetchall()
    stats = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM((SELECT COUNT(*) FROM votes v "
        "WHERE v.comment_id = c.id AND v.value = 1)), 0) AS likes "
        "FROM comments c WHERE c.user_id = ? AND c.status = 'visible'",
        (uid,),
    ).fetchone()
    unlocked = achievements.earned(conn, uid)
    if mine:
        achievements.check_profile(
            conn, uid, joined=int(row["created_at"] or 0), comments=int(stats["n"] or 0),
            favorites=len(favorites), unlocked=unlocked,
        )
        if conn.in_transaction:
            conn.commit()
    badges = achievements.visible(
        unlocked, badge, {"history": history_hidden, "favorites": favorites_hidden, "comments": comments_hidden}
    )
    return {
        **base,
        "private": False,
        "lists_hidden": lists_hidden,
        "favorites_hidden": favorites_hidden,
        "history_hidden": history_hidden,
        "comments_hidden": comments_hidden,
        "bio": row["bio"] or "",
        "joined": int(row["created_at"] or 0),
        "favorites": favorites,
        "watched": watched,
        "achievements": badges,
        "stats": {"comments": int(stats["n"] or 0), "likes": int(stats["likes"] or 0)},
        "recent": [
            {
                "id": item["id"],
                "title_key": item["title_key"],
                "body": item["body"][:280],
                "gif": item["gif"] or "",
                "created_at": int(item["created_at"] or 0),
            }
            for item in recent
        ],
    }


def get_profile(username: str = "", uid: str = "", viewer_id: str = "") -> Dict[str, Any]:
    conn = _conn()
    try:
        if username:
            row = conn.execute(
                "SELECT id FROM users WHERE username = ?", (str(username).lower().lstrip("@")[:20],)
            ).fetchone()
            uid = row["id"] if row else ""
        profile = _profile(conn, uid, viewer_id) if uid else None
        if not profile:
            return {"ok": False, "error": "not_found"}
        if viewer_id and viewer_id != uid:
            from streams.social import relation

            try:
                profile["friend"] = relation(viewer_id, uid)
            except (OSError, sqlite3.Error):
                pass
        return {"ok": True, "profile": profile}
    finally:
        conn.close()
