"""Búsqueda de GIFs a través de GIPHY sin guardar archivos en la VM.

El navegador nunca ve la API key: pide `/api/gifs` y el servidor consulta a
GIPHY. En comentarios y chat solo se guarda el id del GIF y la imagen se carga
desde `media.giphy.com`, así que ningún GIF pasa por el disco.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List

GIF_ID_RE = re.compile(r"^[A-Za-z0-9]{5,40}$")
_API = "https://api.giphy.com/v1/gifs"
_TTL = 600
_MAX_CACHE = 200
_CACHE: "OrderedDict[str, tuple[float, List[Dict[str, Any]]]]" = OrderedDict()
_LOCK = threading.Lock()


def _key() -> str:
    return (os.environ.get("KINORA_GIPHY_KEY") or "").strip()


def enabled() -> bool:
    return bool(_key())


def clean_gif_id(raw: Any) -> str:
    value = str(raw or "").strip()
    return value if GIF_ID_RE.match(value) else ""


def _item(entry: Dict[str, Any]) -> Dict[str, Any]:
    gid = clean_gif_id(entry.get("id"))
    if not gid:
        return {}
    still = ((entry.get("images") or {}).get("fixed_width") or {})
    try:
        w, h = int(still.get("width") or 200), int(still.get("height") or 200)
    except (TypeError, ValueError):
        w, h = 200, 200
    return {"id": gid, "title": str(entry.get("title") or "")[:80], "w": w, "h": h}


def search(query: str, lang: str = "es", limit: int = 24) -> Dict[str, Any]:
    key = _key()
    if not key:
        return {"ok": False, "error": "gifs_disabled"}
    q = " ".join(str(query or "").split())[:50]
    lang = re.sub(r"[^a-z]", "", str(lang or "es").lower())[:2] or "es"
    limit = max(1, min(int(limit or 24), 30))
    cache_key = f"{lang}:{limit}:{q.lower()}"
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(cache_key)
        if hit and now - hit[0] < _TTL:
            _CACHE.move_to_end(cache_key)
            return {"ok": True, "items": hit[1]}

    params = {"api_key": key, "limit": limit, "rating": "g", "bundle": "messaging_non_clips"}
    if q:
        params.update({"q": q, "lang": lang})
    try:
        import requests

        r = requests.get(f"{_API}/{'search' if q else 'trending'}", params=params, timeout=6)
        if r.status_code != 200:
            print(f"[gifs] giphy {r.status_code}", flush=True)
            return {"ok": False, "error": "gifs_unavailable"}
        data = (r.json() or {}).get("data") or []
    except Exception as exc:
        print(f"[gifs] giphy falló: {type(exc).__name__}", flush=True)
        return {"ok": False, "error": "gifs_unavailable"}

    items = [item for item in (_item(entry) for entry in data if isinstance(entry, dict)) if item]
    with _LOCK:
        _CACHE[cache_key] = (now, items)
        while len(_CACHE) > _MAX_CACHE:
            _CACHE.popitem(last=False)
    return {"ok": True, "items": items}
