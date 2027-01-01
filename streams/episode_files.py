"""Un mismo archivo de vimeos en dos capítulos de la serie: al menos uno de los dos está mal.

Varios proveedores (videoapi, moviedays…) sacan sus series de ahí, y hay capítulos subidos en el lugar de otro
(Futurama 1x05 abría el 6). Los ya comprobados están en `_WRONG`. Los demás se descubren solos, sin
pedir nada extra al sitio: al ver el segundo capítulo con el mismo archivo ya no se sirve en ninguno
y la cadena sigue con otro proveedor.
"""
from __future__ import annotations

import re
import threading
from typing import Dict, Set, Tuple

# (TMDB, temporada, capítulo) → archivo que en realidad es de otro capítulo.
_WRONG = {
    ("615", 1, 5): {"y4ldob5tmfgb"},  # Futurama: es el 1x06
}
_MAX = 5000
_FILE = re.compile(r"/hls2?/(?:[a-z0-9]+/){1,4}([a-z0-9]{10,16})_", re.I)
_lock = threading.Lock()
_used: Dict[Tuple[str, str], Set[Tuple[int, int]]] = {}


def other_episode(content_id: str, season: int, episode: int, url: str) -> bool:
    """True si ese archivo es de otro capítulo de la serie, o no se sabe de cuál de los dos es."""
    match = _FILE.search(str(url or ""))
    if not match:
        return False
    serie, where, name = str(content_id), (int(season), int(episode)), match.group(1).lower()
    if name in _WRONG.get((serie, *where), ()):
        return True
    with _lock:
        if len(_used) >= _MAX:
            _used.clear()
        places = _used.setdefault((serie, name), set())
        places.add(where)
        repeated = len(places) > 1
    if repeated:
        print(f"[episodios] tmdb={serie}: {name} sale en {sorted(places)}", flush=True)
    return repeated
