"""Subidas propias (VOE/Filemoon): mapeo manual por TMDB id.

Los enlaces viven en `data/manual_streams.json` y se resuelven en runtime con
`hosters.resolve_hoster_url`: VOE y Filemoon rotan/cifran sus URLs directas,
así que no se guardan manifiestos caducados.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result, guess_stream_type
from streams.concurrent_lookup import discovery
from streams.providers.hosters import resolve_hoster_url

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "manual_streams.json"
_CACHE_TTL = 120.0
_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()


def _load() -> Dict[str, Any]:
    try:
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _entries(record: Dict[str, Any], lang: str) -> List[Dict[str, str]]:
    streams = record.get("streams") if isinstance(record, dict) else None
    entries = streams.get(lang) if isinstance(streams, dict) else None
    out: List[Dict[str, str]] = []
    for entry in entries or []:
        if isinstance(entry, str):
            out.append({"url": entry})
        elif isinstance(entry, dict) and entry.get("url"):
            out.append(entry)
    return out


class ManualUploadsProvider(BaseProvider):
    name = "manual"
    langs = ("es", "es-MX", "es-ES", "en")

    def _resolve(self, content_id: str) -> Dict[str, Any]:
        want = str(cancel.audio_language.get() or "es-MX").strip().lower()
        if want.startswith("es"):
            lang = "es"
        elif want.startswith("en"):
            lang = "en"
        else:
            return empty_result(self.name, error="manual_unsupported_lang")
        cid = str(content_id or "").strip()
        now = time.monotonic()
        with _CACHE_LOCK:
            hit = _CACHE.get((cid, lang))
        if hit and now - hit[0] < _CACHE_TTL:
            return dict(hit[1])

        record = _load().get(cid)
        if not isinstance(record, dict):
            return empty_result(self.name, error="not_in_catalog")
        entries = _entries(record, lang)
        if not entries:
            return empty_result(self.name, error="manual_no_stream")

        def try_entry(entry: Dict[str, str]):
            embed = str(entry.get("url") or "")
            if not embed.startswith("https://"):
                return None
            try:
                streams = resolve_hoster_url(embed) or []
            except Exception:
                return None
            urls = [url for url in streams if isinstance(url, str) and url.startswith("https://")]
            if not urls:
                return None
            return embed, urls

        # Filemoon y VOE en paralelo: gana el primero que resuelva y si uno
        # falla el otro queda de respaldo sin agotar el presupuesto del provider.
        won = discovery.first(try_entry, entries, limit=2)
        if not won:
            return empty_result(self.name, error="manual_no_stream")
        embed, urls = won
        result = ok_result(
            self.name,
            urls[0],
            stream_type=guess_stream_type(urls[0]),
            candidates=list(dict.fromkeys(urls)),
            ref_url=embed,
        )
        with _CACHE_LOCK:
            _CACHE[(cid, lang)] = (time.monotonic(), dict(result))
        return result

    def resolve_movie(self, content_id: str):
        return self._resolve(content_id)

    def resolve_tv(self, content_id: str, season: int = 1, episode: int = 1):
        return empty_result(self.name, error="not_in_catalog")
