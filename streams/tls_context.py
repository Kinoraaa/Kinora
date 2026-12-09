"""Un solo contexto TLS verificado para todas las conexiones de `requests`.

`requests` 2.34 crea un contexto nuevo por conexión y vuelve a cargar el
paquete de certificados de certifi en cada una. Con OpenSSL 3.0 eso cuesta
~130 ms de CPU por conexión en la VM: con dos o tres búsquedas a la vez (cada
una abre cientos de conexiones) la CPU se satura y todas agotan su plazo.

Aquí los certificados se cargan una vez y ese contexto se comparte solo entre
los pools con verificación normal (`verify=True` sin certificado de cliente).
Los pools con `verify=False` o con un bundle propio siguen como antes, así
que ningún ajuste de esos pools puede tocar el contexto compartido.
"""
from __future__ import annotations

import threading

_LOCK = threading.Lock()
_context = None
_installed = False


def shared_context():
    global _context
    with _LOCK:
        if _context is None:
            from requests.utils import DEFAULT_CA_BUNDLE_PATH
            from urllib3.util.ssl_ import create_urllib3_context
            import ssl

            context = create_urllib3_context(cert_reqs=ssl.CERT_REQUIRED)
            context.load_verify_locations(DEFAULT_CA_BUNDLE_PATH)
            _context = context
        return _context


def install() -> bool:
    """Aplica el parche una vez; False si esta versión de requests no lo admite."""
    global _installed
    if _installed:
        return True
    try:
        from requests import adapters
    except ImportError:
        return False
    original_context = getattr(adapters, "_urllib3_request_context", None)
    original_verify = getattr(adapters.HTTPAdapter, "cert_verify", None)
    if original_context is None or original_verify is None:
        return False

    def request_context(request, verify, client_cert, poolmanager):
        host_params, pool_kwargs = original_context(request, verify, client_cert, poolmanager)
        if (
            verify is True and client_cert is None and host_params.get("scheme") == "https"
            and "ssl_context" not in pool_kwargs
        ):
            pool_kwargs["ssl_context"] = shared_context()
        return host_params, pool_kwargs

    def cert_verify(self, conn, url, verify, cert):
        original_verify(self, conn, url, verify, cert)
        # El contexto compartido ya tiene los certificados: no recargarlos.
        if verify is True and (getattr(conn, "conn_kw", None) or {}).get("ssl_context") is _context is not None:
            conn.ca_certs = None
            conn.ca_cert_dir = None

    adapters._urllib3_request_context = request_context
    adapters.HTTPAdapter.cert_verify = cert_verify
    _installed = True
    return True
