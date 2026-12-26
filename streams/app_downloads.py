"""Configuración de los instaladores de Kinora y avisos de publicación."""

import re
import time
from contextlib import closing
from urllib.parse import urlsplit

from streams.comments import _connect

PLATFORMS = ("desktop", "android", "tv")
WINDOWS_URL = "https://app.kinora.com.co/Kinora%20-%20Launcher%20%26%20AI.exe"
MESSAGE_LIMIT = 2000
# Código corto (aftv.news) que se escribe en la app Downloader de la TV en vez del enlace.
CODE_PLATFORM = "tv"
_CODE = re.compile(r"[0-9]{4,10}")


def _entry(platform, row):
    if row is None:
        url = WINDOWS_URL if platform == "desktop" else ""
        return {"url": url, "enabled": bool(url), "revision": 0, "previous": None, "code": ""}
    previous = None if row["previous_url"] is None else {
        "url": row["previous_url"], "enabled": bool(row["previous_enabled"]),
    }
    return {
        "url": row["url"], "enabled": bool(row["enabled"]),
        "revision": row["revision"], "previous": previous, "code": row["code"],
    }


def list_downloads(*, admin=False):
    with closing(_connect()) as conn:
        rows = {row["platform"]: row for row in conn.execute("SELECT * FROM app_downloads")}
    platforms = {key: _entry(key, rows.get(key)) for key in PLATFORMS}
    if not admin:
        for platform, entry in platforms.items():
            url = entry["url"]
            enabled = entry["enabled"] and _valid_url(url)
            platforms[platform] = {"url": url if enabled else "", "enabled": enabled}
            if enabled and entry["code"]:
                platforms[platform]["code"] = entry["code"]
    return {"ok": True, "platforms": platforms}


def _valid_url(value):
    if not isinstance(value, str) or len(value) > 2048 or "\\" in value:
        return False
    if any(char.isspace() or ord(char) < 33 or ord(char) == 127 for char in value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == "https" and bool(url.hostname) and url.username is None and url.port != 0
    except ValueError:
        return False


def save_download(body):
    platform, revision = body.get("platform"), body.get("revision")
    if platform not in PLATFORMS or type(revision) is not int or revision < 0:
        return 400, {"ok": False, "error": "invalid_request"}
    restore = body.get("restore") is True
    url, enabled, message = body.get("url", ""), body.get("enabled", False), body.get("message", "")
    code = body.get("code") if platform == CODE_PLATFORM and not restore else None
    if not restore:
        if not isinstance(url, str) or type(enabled) is not bool or not isinstance(message, str):
            return 400, {"ok": False, "error": "invalid_request"}
        url, message = url.strip(), message.strip()
        if (url or enabled) and not _valid_url(url):
            return 400, {"ok": False, "error": "invalid_url"}
        if code is not None:
            code = re.sub(r"[\s-]", "", code) if isinstance(code, str) else "?"
            if code and not _CODE.fullmatch(code):
                return 400, {"ok": False, "error": "invalid_code"}
        if len(message) > MESSAGE_LIMIT:
            return 400, {"ok": False, "error": "message_too_long"}
        if message and not enabled:
            return 400, {"ok": False, "error": "notice_requires_enabled"}

    with closing(_connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM app_downloads WHERE platform = ?", (platform,)).fetchone()
        current = _entry(platform, row)
        if revision != current["revision"]:
            return 409, {"ok": False, "error": "conflict", "entry": current}
        previous = current["previous"]
        if restore:
            if previous is None:
                return 400, {"ok": False, "error": "no_previous"}
            url, enabled, message = previous["url"], previous["enabled"], ""
        if code is None:
            code = current["code"]
        changed = (url, enabled) != (current["url"], current["enabled"])
        if not changed and code == current["code"] and not message:
            return 200, {"ok": True, "entry": current, "announced": False}
        if changed:
            previous = {"url": current["url"], "enabled": current["enabled"]}
        conn.execute(
            """INSERT INTO app_downloads (platform, url, enabled, revision, previous_url, previous_enabled, code)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(platform) DO UPDATE SET url = excluded.url, enabled = excluded.enabled,
                 revision = excluded.revision, previous_url = excluded.previous_url,
                 previous_enabled = excluded.previous_enabled, code = excluded.code""",
            (platform, url, enabled, revision + 1,
             previous["url"] if previous else None, previous["enabled"] if previous else None, code),
        )
        if message:
            conn.execute(
                "INSERT INTO app_download_notices (platform, message, created_at) VALUES (?, ?, ?)",
                (platform, message, int(time.time())),
            )
    return 200, {
        "ok": True, "announced": bool(message),
        "entry": {"url": url, "enabled": enabled, "revision": revision + 1, "previous": previous, "code": code},
    }
