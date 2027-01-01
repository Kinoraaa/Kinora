"""
OpenSubtitles.com REST API — búsqueda y descarga de subtítulos.

Env:
  OPENSUBTITLES_API_KEY  (obligatoria)
  OPENSUBTITLES_USER_AGENT  default "Kinora v1.0"
  OPENSUBTITLES_USERNAME / OPENSUBTITLES_PASSWORD  (opcionales, más cuota)
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

_API = "https://api.opensubtitles.com/api/v1"

_token: Optional[str] = None
_token_exp = 0.0

# Caché en memoria para evitar agotar cuota de OpenSubtitles
_SUB_CACHE: Dict[int, Dict[str, Any]] = {}
_SUB_CACHE_LOCK = threading.Lock()
_MAX_SUB_CACHE = 500

# La cuenta gratuita da 20 descargas al día para todo el sitio: lo ya bajado se
# guarda en disco, y con el cupo agotado no se insiste hasta que se renueva.
_DISK = Path(__file__).resolve().parents[1] / "data" / "subs-cache"
_MAX_DISK_FILES = 10_000  # ~65 KB cada uno
# Un cerrojo por archivo (repartidos): dos personas que piden el mismo gastan una sola descarga.
_FILE_LOCKS = tuple(threading.Lock() for _ in range(32))
# De qué título es cada archivo visto en una búsqueda, para anotarlo cuando se descargue.
_SEEN: Dict[int, tuple] = {}
_MAX_SEEN = 5000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS saved_subtitles (
    file_id INTEGER PRIMARY KEY,
    media TEXT NOT NULL,
    tmdb_id TEXT NOT NULL,
    season INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    info TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS saved_subtitles_title ON saved_subtitles (media, tmdb_id, season, episode);
"""
_quota_until = 0.0

# Caché de búsquedas (10 min): /api/subs se llama al abrir el selector
_SEARCH_CACHE: Dict[tuple, tuple] = {}
_MAX_SEARCH_CACHE = 300
_SEARCH_TTL = 600.0

# Rate limit de descargas: max 15 por minuto
_DL_TIMESTAMPS: List[float] = []
_DL_LIMIT_LOCK = threading.Lock()
_MAX_DL_PER_MINUTE = 15


def _cfg():
    """Lee env en cada uso (load_env del server corre después del import)."""
    return {
        "key": (os.environ.get("OPENSUBTITLES_API_KEY") or "").strip(),
        "ua": (os.environ.get("OPENSUBTITLES_USER_AGENT") or "Kinora v1.0").strip(),
        "user": (os.environ.get("OPENSUBTITLES_USERNAME") or "").strip(),
        "password": (os.environ.get("OPENSUBTITLES_PASSWORD") or "").strip(),
    }

# Idiomas prioritarios para el selector (ISO 639-1 / variantes OS)
LANG_OPTIONS = [
    ("es", "Español"),
    ("es-MX", "Español (Latino)"),
    ("es-ES", "Español (España)"),
    ("en", "English"),
    ("pt-BR", "Português (Brasil)"),
    ("pt-PT", "Português"),
    ("fr", "Français"),
    ("it", "Italiano"),
    ("de", "Deutsch"),
    ("ja", "日本語"),
    ("ko", "한국어"),
    ("zh-CN", "中文"),
    ("zh-TW", "繁體中文"),
    ("ar", "العربية"),
    ("ru", "Русский"),
    ("hi", "हिन्दी"),
    ("tr", "Türkçe"),
    ("pl", "Polski"),
    ("nl", "Nederlands"),
    ("sv", "Svenska"),
]


def _headers(auth: bool = False) -> Dict[str, str]:
    c = _cfg()
    h = {
        "Api-Key": c["key"],
        "User-Agent": c["ua"],
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if auth and _token:
        h["Authorization"] = f"Bearer {_token}"
    return h


def _ensure_login() -> None:
    global _token, _token_exp
    c = _cfg()
    if not c["user"] or not c["password"]:
        return
    if _token and time.time() < _token_exp - 60:
        return
    try:
        r = requests.post(
            f"{_API}/login",
            headers=_headers(),
            json={"username": c["user"], "password": c["password"]},
            timeout=20,
        )
        if r.status_code >= 400:
            print(f"[subs] login fail {r.status_code}: {r.text[:120]}")
            return
        data = r.json()
        _token = data.get("token") or data.get("jwt") or None
        # tokens suelen durar ~24h; refrescamos a las 20h
        _token_exp = time.time() + 20 * 3600
        print("[subs] login ok")
    except Exception as exc:
        print(f"[subs] login error: {exc}")


def _norm_imdb(imdb: Optional[str]) -> Optional[str]:
    if not imdb:
        return None
    s = str(imdb).strip()
    if s.startswith("tt"):
        s = s[2:]
    s = s.lstrip("0") or "0"
    return s if s.isdigit() else None


def _db():
    from streams import comments

    conn = comments._connect()
    conn.executescript(_SCHEMA)
    return conn


def _title_of(attrs: Dict[str, Any], is_tv: bool) -> Optional[tuple]:
    """Título al que pertenece según OpenSubtitles: lo que pide el navegador no sirve para guardarlo."""
    feature = attrs.get("feature_details") or {}
    try:
        if is_tv:
            return ("tv", str(int(feature["parent_tmdb_id"])), int(feature["season_number"]), int(feature["episode_number"]))
        return ("movie", str(int(feature["tmdb_id"])), 0, 0)
    except (KeyError, TypeError, ValueError):
        return None


def _save_index(rows) -> None:
    rows = [(sub["file_id"], *title, json.dumps(sub, ensure_ascii=False)) for title, sub in rows]
    if not rows:
        return
    try:
        conn = _db()
        try:
            with conn:
                conn.executemany("INSERT OR IGNORE INTO saved_subtitles VALUES (?, ?, ?, ?, ?, ?)", rows)
        finally:
            conn.close()
    except (OSError, sqlite3.Error) as exc:
        print(f"[subs] no se pudo anotar: {type(exc).__name__}", flush=True)


def _saved_subs(title: tuple, languages: str) -> List[Dict[str, Any]]:
    """Los que ya están en el servidor para ese título: no gastan cupo."""
    wanted = {code.strip().lower() for code in languages.split(",")}
    try:
        conn = _db()
        try:
            rows = conn.execute(
                "SELECT info FROM saved_subtitles WHERE media = ? AND tmdb_id = ? AND season = ? AND episode = ?", title,
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return []
    subs = [json.loads(row[0]) for row in rows]
    return [dict(sub, saved=True) for sub in subs
            if sub["language"] in wanted and (_DISK / f"{sub['file_id']}.vtt").exists()]


def search_subs(
    *,
    tmdb_id: Optional[str] = None,
    media: str = "movie",
    season: Optional[int] = None,
    episode: Optional[int] = None,
    languages: str = "es,en",
    page: int = 1,
    **rest,
) -> Dict[str, Any]:
    """Los guardados en el servidor primero; si OpenSubtitles falla, al menos esos."""
    result = _search_remote(
        tmdb_id=tmdb_id, media=media, season=season, episode=episode, languages=languages, page=page, **rest,
    )
    if page != 1 or not str(tmdb_id or "").isdigit() or result.get("error") == "missing_opensubtitles_api_key":
        return result
    is_tv = (media or "").lower() in ("tv", "serie", "series", "anime")
    if is_tv and (season is None or episode is None):
        return result
    saved = _saved_subs(
        ("tv", str(int(tmdb_id)), int(season), int(episode)) if is_tv else ("movie", str(int(tmdb_id)), 0, 0), languages,
    )
    if not saved:
        return result
    saved.sort(key=lambda sub: -(sub.get("downloads") or 0))
    known = {sub["file_id"] for sub in saved}
    return {
        "languages": LANG_OPTIONS, "total": None, **(result if result.get("ok") else {}), "ok": True,
        "subs": (saved + [sub for sub in result.get("subs") or [] if sub["file_id"] not in known])[:40],
    }


def _search_remote(
    *,
    tmdb_id: Optional[str] = None,
    imdb_id: Optional[str] = None,
    media: str = "movie",
    season: Optional[int] = None,
    episode: Optional[int] = None,
    languages: str = "es,en",
    page: int = 1,
) -> Dict[str, Any]:
    if not _cfg()["key"]:
        return {"ok": False, "error": "missing_opensubtitles_api_key", "subs": []}

    _ensure_login()
    params: Dict[str, Any] = {
        "languages": languages.replace(" ", ""),
        "order_by": "download_count",
        "order_direction": "desc",
        "page": page,
    }
    mid = _norm_imdb(imdb_id)
    if mid:
        params["imdb_id"] = mid
    if tmdb_id and str(tmdb_id).isdigit():
        params["tmdb_id"] = int(tmdb_id)

    is_tv = (media or "").lower() in ("tv", "serie", "series", "anime")
    if is_tv:
        params["type"] = "episode"
        if season is not None:
            params["season_number"] = int(season)
        if episode is not None:
            params["episode_number"] = int(episode)
    else:
        params["type"] = "movie"

    ck = (
        str(params.get("imdb_id") or params.get("tmdb_id") or ""),
        params.get("type"),
        params.get("season_number"),
        params.get("episode_number"),
        params.get("languages"),
        page,
    )
    with _SUB_CACHE_LOCK:
        hit = _SEARCH_CACHE.get(ck)
        if hit and hit[0] > time.time():
            return dict(hit[1])
        if hit:
            _SEARCH_CACHE.pop(ck, None)

    try:
        r = requests.get(
            f"{_API}/subtitles",
            headers=_headers(auth=True),
            params=params,
            timeout=25,
        )
        if r.status_code == 401 and _cfg()["user"]:
            # token viejo
            global _token
            _token = None
            _ensure_login()
            r = requests.get(
                f"{_API}/subtitles",
                headers=_headers(auth=True),
                params=params,
                timeout=25,
            )
        if r.status_code >= 400:
            return {
                "ok": False,
                "error": f"os_http_{r.status_code}",
                "detail": r.text[:200],
                "subs": [],
            }
        data = r.json()
    except Exception as exc:
        return {"ok": False, "error": f"os_request:{exc}", "subs": []}

    out: List[Dict[str, Any]] = []
    titles: Dict[int, tuple] = {}
    for item in data.get("data") or []:
        attrs = item.get("attributes") or {}
        files = attrs.get("files") or []
        if not files:
            continue
        f0 = files[0]
        lang = (attrs.get("language") or "").lower()
        title = _title_of(attrs, is_tv)
        if title and isinstance(f0.get("file_id"), int):
            titles[f0["file_id"]] = title
        out.append(
            {
                "id": str(item.get("id") or ""),
                "file_id": f0.get("file_id"),
                "file_name": f0.get("file_name") or attrs.get("release") or "",
                "language": lang,
                "label": _lang_label(lang),
                "downloads": attrs.get("download_count") or 0,
                "hearing_impaired": bool(attrs.get("hearing_impaired")),
                "ai_translated": bool(attrs.get("ai_translated")),
                "machine_translated": bool(attrs.get("machine_translated")),
                "fps": attrs.get("fps"),
                "release": attrs.get("release") or "",
            }
        )

    # dedupe por language+file_id, orden por downloads
    seen = set()
    unique = []
    for s in sorted(out, key=lambda x: -x["downloads"]):
        k = (s["language"], s["file_id"])
        if k in seen or not s["file_id"]:
            continue
        seen.add(k)
        unique.append(s)

    listed = [(titles[sub["file_id"]], sub) for sub in unique[:40] if sub["file_id"] in titles]
    # Lo descargado antes de llevar este índice se anota al volver a verlo.
    _save_index(row for row in listed if (_DISK / f"{row[1]['file_id']}.vtt").exists())
    with _SUB_CACHE_LOCK:
        for row in listed:
            _SEEN.pop(row[1]["file_id"], None)
            _SEEN[row[1]["file_id"]] = row
        while len(_SEEN) > _MAX_SEEN:
            del _SEEN[next(iter(_SEEN))]

    result = {
        "ok": True,
        "subs": unique[:40],
        "total": data.get("total_count"),
        "languages": LANG_OPTIONS,
    }
    with _SUB_CACHE_LOCK:
        if len(_SEARCH_CACHE) >= _MAX_SEARCH_CACHE:
            for k in list(_SEARCH_CACHE.keys())[:50]:
                _SEARCH_CACHE.pop(k, None)
        _SEARCH_CACHE[ck] = (time.time() + _SEARCH_TTL, dict(result))
    return result


def _read_disk(fid: int) -> Optional[str]:
    path = _DISK / f"{fid}.vtt"
    try:
        text = path.read_text(encoding="utf-8") or None
        os.utime(path)  # al llenarse la carpeta se borra lo que hace más que nadie usa
        return text
    except (OSError, ValueError):
        return None


def _write_disk(fid: int, vtt: str) -> None:
    try:
        _DISK.mkdir(parents=True, exist_ok=True)
        temp = _DISK / f"{fid}.{threading.get_ident()}.tmp"
        temp.write_text(vtt, encoding="utf-8")
        temp.replace(_DISK / f"{fid}.vtt")
        files = sorted(_DISK.glob("*.vtt"), key=lambda path: path.stat().st_mtime)
        for old in files[:-_MAX_DISK_FILES]:
            old.unlink()
    except OSError as exc:
        print(f"[subs] no se pudo guardar en disco: {exc}", flush=True)


def _quota_reset(response) -> float:
    """Hasta cuándo esperar cuando OpenSubtitles contesta que no quedan descargas."""
    try:
        reset = str(response.json().get("reset_time_utc") or "").replace("Z", "+00:00")
        until = datetime.datetime.fromisoformat(reset).timestamp()
    except (AttributeError, ValueError):
        until = 0.0
    now = time.time()
    return until if now < until < now + 86400 else now + 3600


def download_sub(file_id: int) -> Dict[str, Any]:
    """Pide link de descarga a OS y devuelve el contenido en VTT (texto). Protegido con caché y rate limit."""
    if not file_id:
        return {"ok": False, "error": "missing_file_id"}

    try:
        fid = int(file_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "invalid_file_id"}

    with _FILE_LOCKS[fid % len(_FILE_LOCKS)]:
        return _download(fid)


def _request_link(fid: int):
    return requests.post(
        f"{_API}/download",
        headers=_headers(auth=True),
        json={"file_id": fid},
        timeout=25,
    )


def _download(fid: int) -> Dict[str, Any]:
    # 1. Chequeo de caché en memoria (ahorra cuota de descarga y sirve inmediato)
    with _SUB_CACHE_LOCK:
        hit = _SUB_CACHE.get(fid)
        if hit:
            return dict(hit)
    saved = _read_disk(fid)
    if saved:
        return {"ok": True, "vtt": saved, "remaining": None, "file_name": ""}

    if not _cfg()["key"]:
        return {"ok": False, "error": "missing_opensubtitles_api_key"}
    global _quota_until, _token
    if time.time() < _quota_until:
        return {"ok": False, "error": "subs_quota"}

    # 2. Rate limit: evitar agotar cuota por llamadas repetidas o bots
    with _DL_LIMIT_LOCK:
        now = time.time()
        _DL_TIMESTAMPS[:] = [t for t in _DL_TIMESTAMPS if now - t < 60]
        if len(_DL_TIMESTAMPS) >= _MAX_DL_PER_MINUTE:
            return {
                "ok": False,
                "error": "rate_limit_exceeded",
                "detail": "Demasiadas descargas de subtítulos por minuto. Por favor espera un momento.",
            }
        _DL_TIMESTAMPS.append(now)

    _ensure_login()
    try:
        r = _request_link(fid)
        if r.status_code == 401 and _token:
            # La sesión caducó antes de tiempo: sin esto fallaban todas hasta el día siguiente.
            _token = None
            _ensure_login()
            r = _request_link(fid)
        if r.status_code == 406:
            _quota_until = _quota_reset(r)
            print(f"[subs] cupo diario agotado; se reintenta en {int(_quota_until - time.time())} s", flush=True)
            return {"ok": False, "error": "subs_quota"}
        if r.status_code >= 400:
            print(f"[subs] descarga: HTTP {r.status_code}", flush=True)
            return {"ok": False, "error": f"os_dl_{r.status_code}"}
        info = r.json()
        link = info.get("link") or info.get("url")
        if not link:
            return {"ok": False, "error": "no_download_link", "raw": info}
        fr = requests.get(link, timeout=30, headers={"User-Agent": _cfg()["ua"]})
        if fr.status_code >= 400:
            return {"ok": False, "error": f"fetch_{fr.status_code}"}
        raw = fr.content
        # detectar encoding
        text = _decode_sub(raw)
        vtt = srt_to_vtt(text) if _looks_srt(text) else (
            text if text.lstrip().startswith("WEBVTT") else srt_to_vtt(text)
        )
        if "-->" not in vtt:
            return {"ok": False, "error": "empty_subtitle"}
        res = {
            "ok": True,
            "vtt": vtt,
            "remaining": info.get("remaining"),
            "file_name": info.get("file_name") or "",
        }
        with _SUB_CACHE_LOCK:
            if len(_SUB_CACHE) >= _MAX_SUB_CACHE:
                to_del = list(_SUB_CACHE.keys())[:50]
                for k in to_del:
                    _SUB_CACHE.pop(k, None)
            _SUB_CACHE[fid] = dict(res)
        _write_disk(fid, vtt)
        with _SUB_CACHE_LOCK:
            seen = _SEEN.get(fid)
        _save_index([seen] if seen else [])
        return res
    except Exception as exc:
        return {"ok": False, "error": f"download:{exc}"}


def _lang_label(code: str) -> str:
    c = (code or "").lower().replace("_", "-")
    if not c:
        return "Unknown"
    # Match exacto primero: "es-mx" debe ser Latino, no el genérico "es".
    for k, lab in LANG_OPTIONS:
        if k.lower() == c:
            return lab
    for k, lab in LANG_OPTIONS:
        kl = k.lower()
        if c.startswith(kl + "-") or kl.startswith(c + "-"):
            return lab
    base = c.split("-")[0]
    for k, lab in LANG_OPTIONS:
        if k.lower().split("-")[0] == base:
            return lab
    return code.upper()


def _decode_sub(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    # Detección real: cp1252 fijo convertía ar/ru/tr en mojibake.
    try:
        from charset_normalizer import from_bytes

        best = from_bytes(raw).best()
        if best is not None and best.encoding:
            text = str(best)
            if text:
                return text
    except Exception:
        pass
    for enc in ("cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _looks_srt(text: str) -> bool:
    t = text.lstrip()
    if t.startswith("WEBVTT"):
        return False
    return bool(re.search(r"\d+\s*\n\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->", t))


def srt_to_vtt(srt: str) -> str:
    """Convierte SRT a WebVTT básico."""
    body = srt.replace("\r\n", "\n").replace("\r", "\n").strip()
    if body.startswith("WEBVTT"):
        return body if body.endswith("\n") else body + "\n"
    # comas de milisegundos SRT → punto VTT
    body = re.sub(
        r"(\d{2}:\d{2}:\d{2}),(\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}),(\d{3})",
        r"\1.\2 --> \3.\4",
        body,
    )
    # Quitar solo los índices de bloque (número seguido de la línea de tiempo).
    # Antes se borraba cualquier línea numérica, incluido un diálogo "1984".
    lines = body.split("\n")
    kept = []
    i = 0
    while i < len(lines):
        line = lines[i]
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if re.fullmatch(r"\d+", line.strip()) and "-->" in nxt:
            i += 1
            continue
        kept.append(line)
        i += 1
    return "WEBVTT\n\n" + "\n".join(kept).strip() + "\n"
