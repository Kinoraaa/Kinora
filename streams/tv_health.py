"""Oculta los canales de TV que no cargan.

Un canal deja de listarse cuando falla a tres usuarios distintos sin que a nadie
le haya cargado entre medias. Vuelve solo tras un descanso (12 h, y el doble cada
vez que recae, hasta 7 días) o en cuanto a alguien le funciona. El enlace directo
sigue abriendo la señal: solo se quita de la lista.

Cuenta como fallo que el servidor no encuentre señal o que el reproductor agote
sus fuentes. No cuenta que el servidor esté ocupado, ni una caída general (muchos
canales fallando a la vez y ninguno funcionando). De los usuarios solo se guarda
una huella corta con sal, nunca la IP.

`KINORA_TV_AUTOHIDE=0` lo apaga; `KINORA_TV_HIDE_USERS` cambia los tres usuarios.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, FrozenSet, List, Tuple

FILE = Path(__file__).resolve().parents[1] / "data" / "tv-health.json"
_WINDOW = 7 * 86400
_REST = 12 * 3600
_MAX_REST = 7 * 86400
# Un partido puede abrirse antes de empezar: no se castiga medio día.
_EVENT_REST = 1800
_OPEN_TTL = 900
_OUTAGE_WINDOW = 900
_OUTAGE_CHANNELS = 6
_MAX_CHANNELS = 4000
_WAIT = 4.0

_lock = threading.Lock()
_local = threading.local()
_state: Dict[str, Any] = {"loaded": False, "salt": "", "channels": {}}
_opened: Dict[Tuple[str, str], float] = {}
_recent: Deque[Tuple[float, str, bool]] = deque(maxlen=200)


def enabled() -> bool:
    return os.environ.get("KINORA_TV_AUTOHIDE", "1").strip().lower() not in ("0", "false", "no", "off")


def _needed() -> int:
    try:
        return max(2, int(os.environ.get("KINORA_TV_HIDE_USERS", "3")))
    except ValueError:
        return 3


# ── Turnos de resolución ─────────────────────────────────────────

def begin() -> None:
    _local.busy = False


def was_busy() -> bool:
    return bool(getattr(_local, "busy", False))


def acquire(slots: Any) -> bool:
    """Espera un turno para resolver. Si no lo hay, no es culpa del canal."""
    if slots.acquire(timeout=_WAIT):
        return True
    _local.busy = True
    return False


# ── Estado ───────────────────────────────────────────────────────

def _load() -> None:
    if _state["loaded"]:
        return
    try:
        saved = json.loads(FILE.read_text(encoding="utf-8"))
        channels = saved["channels"]
        salt = saved["salt"]
        if not isinstance(channels, dict) or not isinstance(salt, str) or not salt:
            raise ValueError("formato")
    except (OSError, ValueError, KeyError, TypeError):
        channels, salt = {}, secrets.token_hex(16)
    _state.update(loaded=True, salt=salt, channels=channels)


def _save(now: float) -> None:
    channels = _state["channels"]
    for cid in [cid for cid, row in channels.items()
                if max(row.get("until", 0), row.get("at", 0)) + _WINDOW < now]:
        del channels[cid]
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary = FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps({"salt": _state["salt"], "channels": channels}), encoding="utf-8")
        temporary.replace(FILE)
    except OSError as exc:
        print(f"[tv-health] no se pudo guardar: {type(exc).__name__}", flush=True)


def _mark(value: str) -> str:
    return hashlib.sha256(f"{_state['salt']}:{value}".encode()).hexdigest()[:16] if value else ""


def opened(channel: str, network: str) -> None:
    """El servidor entregó señal a este usuario: su aviso será creíble un rato."""
    now = time.time()
    with _lock:
        if len(_opened) > 5000:
            for key in [key for key, at in _opened.items() if now - at > _OPEN_TTL]:
                del _opened[key]
        _opened[(channel, network)] = now


def was_opened(channel: str, network: str) -> bool:
    with _lock:
        return time.time() - _opened.get((channel, network), 0) < _OPEN_TTL


def worked(channel: str) -> None:
    now = time.time()
    with _lock:
        _load()
        _recent.append((now, channel, True))
        if _state["channels"].pop(channel, None) is not None:
            _save(now)


def failed(channel: str, network: str, user_id: str = "", *, event: bool = False) -> bool:
    """Apunta un fallo. True si con él el canal queda oculto."""
    if not enabled() or not channel or not network:
        return False
    now = time.time()
    with _lock:
        _load()
        _recent.append((now, channel, False))
        latest = [item for item in _recent if now - item[0] < _OUTAGE_WINDOW]
        if not any(ok for _at, _cid, ok in latest) and len({cid for _at, cid, _ok in latest}) >= _OUTAGE_CHANNELS:
            return False
        channels = _state["channels"]
        if channel not in channels and len(channels) >= _MAX_CHANNELS:
            return False
        row = channels.setdefault(channel, {"fails": [], "strikes": 0, "until": 0})
        if row["until"] > now:
            return False
        fails: List[List[Any]] = [item for item in row["fails"] if now - item[0] < _WINDOW]
        net, user = _mark(network), _mark(user_id)
        # Misma red o misma cuenta = misma persona.
        if any(net == item[1] or (user and user == item[2]) for item in fails):
            return False
        fails.append([int(now), net, user])
        row.update(fails=fails, at=int(now))
        hide = len(fails) >= _needed()
        if hide:
            rest = _EVENT_REST if event else min(_REST * 2 ** min(row["strikes"], 8), _MAX_REST)
            row.update(fails=[], strikes=row["strikes"] + 1, until=int(now + rest))
            print(f"[tv-health] {channel} oculto {rest // 60} min", flush=True)
        _save(now)
        return hide


def hidden() -> FrozenSet[str]:
    if not enabled():
        return frozenset()
    now = time.time()
    with _lock:
        _load()
        return frozenset(cid for cid, row in _state["channels"].items() if row.get("until", 0) > now)


def snapshot() -> Dict[str, Any]:
    """Para el panel de administración: qué está oculto y hasta cuándo."""
    now = time.time()
    with _lock:
        _load()
        rows = [{"id": cid, "until": row["until"], "strikes": row["strikes"]}
                for cid, row in _state["channels"].items() if row.get("until", 0) > now]
    return {"enabled": enabled(), "users": _needed(), "hidden": sorted(rows, key=lambda row: row["until"])}
