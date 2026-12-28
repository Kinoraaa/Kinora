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
import functools
import threading
import time
from typing import Any, Callable, Optional


class ChainCancelled(BaseException):
    """La cadena ya tiene ganador (o se agotó): este trabajo sobra."""


class Token:
    __slots__ = ("_ev", "deadline", "_parent", "embeds")

    def __init__(
        self, deadline: Optional[float] = None, *, parent: Optional[Token] = None, embeds: Optional[list] = None,
    ) -> None:
        self._ev = threading.Event()
        # Dónde dejar los reproductores embebibles de esta búsqueda (`offer_embeds`).
        self.embeds = embeds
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


# ── ¿Contestó el sitio? ───────────────────────────────────────────
# Muchos proveedores atrapan el error de red y devuelven "no lo tengo", igual
# que una búsqueda vacía. Las funciones de red comunes anotan aquí si se pidió
# algo y si alguien contestó, para no confundir un sitio caído con un título
# que falta.
class Contact:
    __slots__ = ("sent", "answered", "refused", "verified", "embeds")

    def __init__(self) -> None:
        self.sent = self.answered = self.refused = False
        # Enlaces ya comprobados en este intento (los usa `validate_stream`).
        self.verified: dict = {}
        # Hosters que el proveedor abrió para el audio pedido (ver `note_embed`).
        self.embeds: list = []


_contact: contextvars.ContextVar[Optional[Contact]] = contextvars.ContextVar("kinora_contact", default=None)
_REFUSED_STATUS = frozenset({401, 403, 429})
_GATEWAY_STATUS = frozenset({502, 503, 504, *range(520, 531)})


def watch_contact() -> Contact:
    """Empieza a contar de cero en este hilo (y en los que nazcan con `carry`)."""
    contact = Contact()
    _contact.set(contact)
    return contact


def contact_scope(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Lo anotado durante `fn` no pasa a lo siguiente que haga este hilo."""
    @functools.wraps(fn)
    def runner(*args: Any, **kwargs: Any) -> Any:
        previous = _contact.set(None)
        try:
            return fn(*args, **kwargs)
        finally:
            _contact.reset(previous)

    return runner


def verified_links() -> Optional[dict]:
    """Enlaces comprobados en el intento en curso; None fuera de una cadena."""
    contact = _contact.get()
    return contact.verified if contact is not None else None


def note_embed(url: Any) -> None:
    """Anota un hoster que se intentó resolver, por si solo sirve su propio reproductor."""
    contact = _contact.get()
    if contact is not None and isinstance(url, str) and url not in contact.embeds and len(contact.embeds) < 24:
        contact.embeds.append(url)


def offer_embeds(urls: Any) -> None:
    """Pasa lo anotado a la búsqueda. Queda aunque la cadena se corte después."""
    token = _current.get()
    while token is not None and token.embeds is None:
        token = token._parent
    if token is not None:
        token.embeds.extend(url for url in list(urls) if url not in token.embeds)


def _is_metadata(url: Any) -> bool:
    return "://api.themoviedb.org/" in str(url or "")


def note_request(url: Any) -> None:
    contact = _contact.get()
    if contact is not None and not _is_metadata(url):
        contact.sent = True


def note_response(response: Any) -> None:
    contact = _contact.get()
    if contact is None or _is_metadata(getattr(response, "url", "")):
        return
    status = getattr(response, "status_code", None)
    if status in _REFUSED_STATUS:
        contact.refused = True
    elif status not in _GATEWAY_STATUS:
        contact.answered = True


def carry(fn: Callable[..., Any], *, token: Optional[Token] = None) -> Callable[..., Any]:
    """Transporta el permiso de trabajo y el idioma a otro hilo."""
    tok = token if token is not None else _current.get()
    language = audio_language.get()
    original_audio = any_audio.get()
    contact = _contact.get()

    def runner(*args: Any, **kwargs: Any) -> Any:
        previous = _current.set(tok)
        previous_language = audio_language.set(language)
        previous_any = any_audio.set(original_audio)
        previous_contact = _contact.set(contact)
        try:
            check()
            return fn(*args, **kwargs)
        finally:
            _contact.reset(previous_contact)
            any_audio.reset(previous_any)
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
# La cadena «vo» acepta el audio original aunque no sea el pedido (irá con subtítulos).
any_audio = contextvars.ContextVar("provider_any_audio", default=False)
