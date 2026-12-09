"""`requests` con el plazo y la cancelación de la cadena de providers.

Uso en un provider: `from streams import guarded_requests as requests` (misma API:
Session, get, post, head, excepciones, utils…).

Con `requests` a secas, un provider que perdía la carrera seguía haciendo
peticiones de 14-20 s y ocupaba un hilo del pool compartido aunque otro ya
hubiera ganado. Aquí cada petición:
- lanza ChainCancelled si su cadena ya terminó, así el hilo queda libre;
- recorta el timeout al tiempo que le queda a la cadena;
- separa conexión y lectura: un host que no acepta la conexión falla en
  STREAM_CONNECT_TIMEOUT s sin acortar la lectura de los que sí responden.
Fuera de una cadena (sin token) solo aplica el límite de conexión.
"""
from __future__ import annotations

from threading import current_thread
from typing import Any

import requests as _requests
from streams.cancel import check
from streams.http_client import checked_response, requests_timeout
from streams.session_cache import provider_sessions


def __getattr__(name: str) -> Any:
    return getattr(_requests, name)


class Session(_requests.Session):
    def send(self, request: Any, **kwargs: Any) -> Any:
        kwargs["timeout"] = requests_timeout(kwargs.get("timeout"))
        try:
            response = super().send(request, **kwargs)
        except _requests.RequestException:
            check()
            raise
        return checked_response(response)


def session() -> Session:
    return Session()


def request(method: str, url: Any, **kwargs: Any) -> Any:
    if kwargs.get("stream"):
        with Session() as session:
            return session.request(method, url, **kwargs)

    def new_session():
        session = Session()
        for scheme in ("https://", "http://"):
            session.mount(scheme, _requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=1))
        return session

    key = ("requests", current_thread(), kwargs.get("verify") is False)
    with provider_sessions.borrow(key, new_session) as pooled:
        try:
            return pooled.request(method, url, **kwargs)
        finally:
            pooled.cookies.clear()


def get(url: Any, params: Any = None, **kwargs: Any) -> Any:
    return request("get", url, params=params, **kwargs)


def post(url: Any, data: Any = None, json: Any = None, **kwargs: Any) -> Any:
    return request("post", url, data=data, json=json, **kwargs)


def head(url: Any, **kwargs: Any) -> Any:
    kwargs.setdefault("allow_redirects", False)
    return request("head", url, **kwargs)
