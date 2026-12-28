"""Provider ES: PlayLatinSRC (Mixdrop / hosters latino)."""
from __future__ import annotations

from typing import Any, Dict

from streams.base import BaseProvider, normalize_result


class PlayLatinProvider(BaseProvider):
    name = "playlatinsrc"
    langs = ("es-MX", "es-ES")

    def resolve_movie(self, content_id: str) -> Dict[str, Any]:
        from streams.providers.playlatinsrc_core.stream_resolver import resolve_movie

        return normalize_result(self.name, resolve_movie(content_id))

    def resolve_tv(
        self, content_id: str, season: int = 1, episode: int = 1
    ) -> Dict[str, Any]:
        from streams.providers.playlatinsrc_core.stream_resolver import resolve_tv

        return normalize_result(self.name, resolve_tv(content_id, season, episode))
