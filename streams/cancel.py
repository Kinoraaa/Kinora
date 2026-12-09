"""Cancelación cooperativa de la cadena de proveedores.

`ThreadPoolExecutor.shutdown(cancel_futures=True)` solo descarta las tareas que
aún no han empezado: un proveedor que ya está en marcha sigue haciendo
peticiones y sondeos 15-30 s después de que otro haya ganado (UnlimPlay llegaba
a lanzar 26 sondeos de 12 s), y en una VM pequeña eso le quita CPU y red a la
reproducción que sí está en curso.

Cada cadena crea un `Token`; los hilos de la cadena lo llevan en un
`ContextVar`, y las funciones de red comunes lo consultan con `check()`. Al
terminar la cadena se marca el token y el siguiente `check()` de cada hilo
perdedor corta el trabajo.

`ChainCancelled` hereda de BaseException a propósito: los proveedores tienen
muchos `except Exception` que tragarían la cancelación y seguirían con el
siguiente candidato (o la contarían como un fallo del host).
"""
from __future__ import annotations

import contextvars
import threading
import time
from typing import Any, Callable, Optional


class ChainCancelled(BaseException):
    """La cadena ya tiene ganador (o se agotó): este trabajo sobra."""


class Token:
    __slots__ = ("_ev", "deadline", "_parent")

    def __init__(self, deadline: Optional[float] = None, *, parent: Optional[Token] = None) -> None:
        self._ev = threading.Event()
        self.deadline = deadline
        self._parent = parent

    def cancel(self) -> None:
        self._ev.set()

    @property
    def cancelled(self) -> bool:
        return (
            self._ev.is_set()
            or (self._parent is not None and self._parent.cancelled)
            or (self.deadline is not None and time.monotonic() >= self.deadline)
        )


_current: contextvars.ContextVar[Optional[Token]] = contextvars.ContextVar("kinora_cancel", default=None)


def set_current(token: Optional[Token]) -> None:
    _current.set(token)


def current() -> Optional[Token]:
    return _current.get()


def check() -> None:
    """Lanza ChainCancelled si la cadena de este hilo ya terminó."""
    tok = _current.get()
    if tok is not None and tok.cancelled:
        raise ChainCancelled()


def request_timeout(seconds: float) -> float:
    """Recorta una petición al tiempo que le queda a la cadena."""
    check()
    tok = current()
    if tok is None or tok.deadline is None:
        return seconds
    return min(seconds, max(0.001, tok.deadline - time.monotonic()))


def carry(fn: Callable[..., Any], *, token: Optional[Token] = None) -> Callable[..., Any]:
    """Transporta el permiso de trabajo y el idioma a otro hilo."""
    tok = token if token is not None else _current.get()
    language = audio_language.get()

    def runner(*args: Any, **kwargs: Any) -> Any:
        previous = _current.set(tok)
        previous_language = audio_language.set(language)
        try:
            check()
            return fn(*args, **kwargs)
        finally:
            audio_language.reset(previous_language)
            _current.reset(previous)

    return runner


def _install_excepthook() -> None:
    previous = threading.excepthook

    def hook(args: "threading.ExceptHookArgs") -> None:
        if isinstance(args.exc_value, ChainCancelled):
            return  # salida normal, no merece traza
        previous(args)

    threading.excepthook = hook


_install_excepthook()


audio_language = contextvars.ContextVar("provider_audio_language", default="en")
