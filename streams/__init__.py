"""
Resolución de streams para CineBusca.

Uso principal:
    from streams import resolve_stream

    result = resolve_stream(
        media="movie",          # movie | tv
        tmdb_id="12345",
        lang="es",              # es | en
        season=1,               # solo tv
        episode=1,              # solo tv
        imdb_id="tt1234567",    # opcional, algunos providers lo prefieren
    )
"""
from __future__ import annotations

import sys

# En Windows la consola usa cp1252: un print con «→» lanzaba UnicodeEncodeError
# dentro del resolver y el provider se marcaba como caído (ProviderDown).
for _output in (sys.stdout, sys.stderr):
    try:
        _output.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

# Antes de cualquier conexión: un solo contexto TLS en vez de recargar certifi
# en cada una (ver streams/tls_context.py).
from streams import tls_context as _tls_context

_tls_context.install()

from streams.service import prefetch_stream, resolve_stream

__all__ = ["resolve_stream", "prefetch_stream"]
