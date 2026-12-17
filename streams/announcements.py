"""Anuncios globales de la campana: changelogs (con botón de feedback) y generales.

Comparten la tabla `app_download_notices` con los avisos de nuevas versiones,
así que la lectura y el contador de no leídas no cambian para el usuario.
"""

import re
import time
from contextlib import closing
from urllib.parse import urlsplit

from streams.comments import _connect

# premiere = estreno de una peli/serie ya disponible: portada de TMDB + enlace a su ficha.
KINDS = ("changelog", "general", "premiere")
# Solo pósters de TMDB (mismo CDN que las tarjetas): nada de URLs arbitrarias en la campana.
_POSTER_RE = re.compile(r"^https://image\.tmdb\.org/t/p/(?:w\d{2,4}|original)/[A-Za-z0-9_-]{1,80}\.(?:jpg|jpeg|png|webp)$")
TITLE_LIMIT = 90
MESSAGE_LIMIT = 2000
LINK_LIMIT = 300
LIST_LIMIT = 30
DUPLICATE_WINDOW = 120
SITE_HOSTS = frozenset({"kinora.com.co", "www.kinora.com.co"})


def internal_link(value):
    """Ruta interna de Kinora ('/series/dune?x=1'), '' si está vacía o None si no es interna.

    Acepta también la URL completa del sitio (https://kinora.com.co/...) y la
    reduce a su ruta: el navegador solo navega dentro de la app, sin recargar.
    """
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return ""
    if len(value) > LINK_LIMIT or "\\" in value:
        return None
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme or parts.netloc:
        if (parts.scheme != "https" or (parts.hostname or "") not in SITE_HOSTS
                or parts.username is not None or parts.password is not None or port is not None):
            return None
    elif not value.startswith("/") or value.startswith("//"):
        # '//host' y '///host' son URLs de otro dominio para el navegador.
        return None
    path = parts.path or "/"
    if not path.startswith("/") or path.startswith("//"):
        return None
    if path.lower() == "/api" or path.lower().startswith("/api/"):
        return None
    return path + (f"?{parts.query}" if parts.query else "")


def poster_image(value):
    """URL de póster de TMDB válida o '' (también para filas antiguas sin columna)."""
    value = value.strip() if isinstance(value, str) else ""
    return value if _POSTER_RE.match(value) else ""


def row_image(row):
    try:
        return poster_image(row["image"])
    except (IndexError, KeyError):
        return ""


def _item(row):
    kind = row["kind"] or "release"
    link = internal_link(row["link"] or "") or ""
    return {
        "id": row["id"], "kind": kind, "platform": row["platform"] if kind == "release" else "",
        "title": row["title"] or "", "message": row["message"], "link": link,
        "image": row_image(row), "created_at": row["created_at"],
    }


def list_recent():
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM app_download_notices ORDER BY id DESC LIMIT ?", (LIST_LIMIT,),
        ).fetchall()
    return {"ok": True, "items": [_item(row) for row in rows]}


def publish(body):
    kind = body.get("kind")
    title, message, link = body.get("title", ""), body.get("message", ""), body.get("link", "")
    image = body.get("image", "")
    if kind not in KINDS or not all(isinstance(value, str) for value in (title, message, link, image)):
        return 400, {"ok": False, "error": "invalid_request"}
    image = image.strip()
    if image and not poster_image(image):
        return 400, {"ok": False, "error": "invalid_image"}
    if kind != "premiere":
        image = ""
    title, message = title.strip(), message.strip()
    if not message:
        return 400, {"ok": False, "error": "message_required"}
    if len(title) > TITLE_LIMIT:
        return 400, {"ok": False, "error": "title_too_long"}
    if len(message) > MESSAGE_LIMIT:
        return 400, {"ok": False, "error": "message_too_long"}
    link = internal_link(link)
    if link is None:
        return 400, {"ok": False, "error": "invalid_link"}
    # Un estreno sin ficha ni portada sería un anuncio general: se exigen los dos.
    if kind == "premiere" and not link:
        return 400, {"ok": False, "error": "premiere_link_required"}
    if kind == "premiere" and not image:
        return 400, {"ok": False, "error": "premiere_image_required"}

    now = int(time.time())
    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        # Doble clic o reintento: no publicar el mismo anuncio dos veces.
        if conn.execute(
            "SELECT 1 FROM app_download_notices WHERE kind = ? AND title = ? AND message = ? AND created_at >= ?",
            (kind, title, message, now - DUPLICATE_WINDOW),
        ).fetchone():
            return 409, {"ok": False, "error": "duplicate"}
        cursor = conn.execute(
            "INSERT INTO app_download_notices (platform, kind, title, message, link, image, created_at)"
            " VALUES ('', ?, ?, ?, ?, ?, ?)",
            (kind, title, message, link, image, now),
        )
        row = conn.execute("SELECT * FROM app_download_notices WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return 200, {"ok": True, "item": _item(row)}


def delete(body):
    notice_id = body.get("id")
    if type(notice_id) is not int or not 0 < notice_id < 2**63:
        return 400, {"ok": False, "error": "invalid_request"}
    with closing(_connect()) as conn, conn:
        removed = conn.execute("DELETE FROM app_download_notices WHERE id = ?", (notice_id,)).rowcount
        conn.execute("DELETE FROM app_download_notice_reads WHERE notice_id = ?", (notice_id,))
    if not removed:
        return 404, {"ok": False, "error": "not_found"}
    return 200, {"ok": True}
