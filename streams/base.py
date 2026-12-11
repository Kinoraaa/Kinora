"""
Contrato común de providers (estilo TMDB-Embed registry).

Cada provider expone resolve_movie / resolve_tv y devuelve un dict
compatible con el player existente:

  {
    "stream_url": str | None,
    "stream_type": "hls" | "mp4" | None,
    "candidates": [str, ...],
    "ref_url": str,
    "error": str | None,
    "provider": str,          # nombre del provider
    "source": str,            # alias (misma familia)
  }
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable


def guess_stream_type(url: str) -> str:
    """`hls` salvo que la URL sea un archivo o el MP4 de Streamtape.

    `get_video` sirve MP4 progresivo sin extensión; sin esto se validaba como
    manifiesto y se descartaba un enlace que sí reproduce.
    """
    low = (url or "").lower().split("?")[0]
    if low.endswith((".mp4", ".mkv")) or low.endswith("/get_video"):
        return "mp4"
    return "hls"


def empty_result(
    provider: str,
    *,
    error: Optional[str] = None,
    ref_url: str = "",
) -> Dict[str, Any]:
    return {
        "stream_url": None,
        "stream_type": None,
        "candidates": [],
        "ref_url": ref_url or "",
        "error": error,
        "provider": provider,
        "source": provider,
    }


def ok_result(
    provider: str,
    stream_url: str,
    *,
    stream_type: Optional[str] = None,
    candidates: Optional[List[str]] = None,
    ref_url: str = "",
    **extra: Any,
) -> Dict[str, Any]:
    cands = list(candidates or [])
    if stream_url and stream_url not in cands:
        cands = [stream_url] + cands
    if stream_type is None:
        stream_type = guess_stream_type(stream_url)
    out: Dict[str, Any] = {
        "stream_url": stream_url,
        "stream_type": stream_type,
        "candidates": cands,
        "ref_url": ref_url or "",
        "error": None,
        "provider": provider,
        "source": provider,
    }
    out.update(extra)
    return out


def normalize_result(provider: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Adapta el dict de un resolver legacy al contrato común."""
    if not isinstance(data, dict):
        return empty_result(provider, error="invalid_result")
    out = dict(data)
    out.setdefault("provider", provider)
    out.setdefault("source", provider)
    out.setdefault("candidates", [])
    out.setdefault("ref_url", out.get("embed_url") or "")
    url = out.get("stream_url")
    if url and not out.get("stream_type"):
        out["stream_type"] = guess_stream_type(str(url))
    if url and not out.get("error"):
        out["error"] = None
    return out


@runtime_checkable
class Provider(Protocol):
    name: str
    # idiomas que este provider puede servir
    langs: tuple  # ("es",) | ("en",) | ("es", "en")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        ...

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        ...


class BaseProvider(Provider):
    """Utilidades y entrada compartida sin acoplar los resolvers de cada sitio."""

    name: str
    langs: tuple = ()
    request_timeout = 8.0
    lookup_timeout: Optional[float] = None

    @classmethod
    def get(cls, url: str, **options: Any) -> Any:
        from streams.http_client import get

        options.setdefault("timeout", cls.request_timeout)
        return get(url, **options)

    @staticmethod
    def tmdb_id(content_id: str, *, allow_prefix: bool = False) -> Optional[str]:
        value = str(content_id or "").strip()
        if allow_prefix and value.lower().startswith("tmdb:"):
            value = value.split(":", 1)[1].strip()
        return value if value.isdigit() else None

    @staticmethod
    def titles(content_id: str, *, is_tv: bool, hint: str = ""):
        from streams.title_match import titles_for

        return titles_for(str(content_id), is_tv=is_tv, hint=hint)

    @staticmethod
    def slug(title: str) -> str:
        normalized = unicodedata.normalize("NFKD", title or "").lower()
        plain = "".join(char for char in normalized if not unicodedata.combining(char))
        return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")

    def resolve(
        self, content_id: str, *, is_tv: bool, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        if is_tv:
            return self.resolve_tv(content_id, season, episode)
        return self.resolve_movie(content_id)
