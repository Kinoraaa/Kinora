"""Salida filtrada: con KINORA_LOG_ERRORS_ONLY=1 solo se conservan los errores.

La app escribe cientos de avisos de proveedores que van bien; en la VM tapan los
fallos. stderr (trazas de excepciones) no se filtra nunca.
"""
import re
import sys
import threading
import time

_ERROR = re.compile(
    r"error|exception|excepci[oó]n|traceback|fail|fall[oóa]|timeout|\bhttp [45]\d\d\b|aviso|inv[aá]lid|"
    r"rechazad|vencid|ilegible|interrupted|perdido|no disponible|no se pud|no coincide|sin (?:se[ñn]al|respuesta|"
    r"red|ficha|reproductor|licencia|canal|eventos)|discard|\bdown\b|\bempty\b|\bdeny\b|_limit\b|multi_network|"
    r"circuit-open|missing/unavailable|sin client hints",
    re.I,
)
_LOOKUP = "[stream] lookup "


def is_error(line):
    # El resumen de búsqueda trae claves "error"/"reason" también cuando va bien.
    if line.startswith(_LOOKUP):
        return '"outcome":"ok"' not in line
    return bool(_ERROR.search(line))


class ErrorOnlyStream:
    """Junta cada línea por hilo (print escribe texto y salto por separado)."""

    def __init__(self, target):
        self._target = target
        self._local = threading.local()

    def write(self, text):
        *lines, rest = (getattr(self._local, "rest", "") + text).split("\n")
        self._local.rest = rest
        kept = "".join(
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n" for line in lines if is_error(line)
        )
        if kept:
            self._target.write(kept)
            self._target.flush()
        return len(text)

    def flush(self):
        self._target.flush()

    def __getattr__(self, name):
        return getattr(self._target, name)


def install():
    if not isinstance(sys.stdout, ErrorOnlyStream):
        sys.stdout = ErrorOnlyStream(sys.stdout)
