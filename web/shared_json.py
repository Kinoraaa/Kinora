"""Respuestas JSON iguales para todo el mundo: se arman una vez y las reparten todas las visitas.

La lista de canales de TV son ~800 KB que antes se rehacían (y a veces esperaban a
otra web) en cada visita. Aquí queda comprimida: quien llega recibe la copia al
momento y, si ya tiene unos segundos, se renueva por detrás sin hacer esperar a nadie.
"""

import gzip
import hashlib
import json
import threading
import time


class SharedJson:
    def __init__(self, build, *, ttl=60.0, max_stale=900.0, keep=bool):
        self._build = build
        self._ttl = ttl
        # Pasado este tiempo sin visitas la copia es demasiado vieja: se espera a la nueva.
        self._max_stale = max_stale
        self._keep = keep
        self._pages = {}
        self._gates = {}
        self._renewing = set()
        self._lock = threading.Lock()

    def get(self, key):
        """(etag, cuerpo en gzip) de `key`."""
        renew = False
        with self._lock:
            page = self._pages.get(key)
            age = time.monotonic() - page[0] if page else None
            if page and age < self._max_stale:
                renew = age >= self._ttl and key not in self._renewing
                if renew:
                    self._renewing.add(key)
            else:
                page = None
            gate = self._gates.setdefault(key, threading.Lock())
        if page:
            if renew:
                self._renew_later(key)
            return page[1:]
        # Primera visita (o varias a la vez): una arma la respuesta y las demás esperan esa.
        with gate:
            with self._lock:
                page = self._pages.get(key)
                if page and time.monotonic() - page[0] < self._ttl:
                    return page[1:]
            return self._make(key)

    def _make(self, key):
        data = self._build(key)
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        etag = f'"{hashlib.sha256(raw).hexdigest()[:24]}"'
        body = gzip.compress(raw, 6, mtime=0)
        if self._keep(data):
            with self._lock:
                self._pages[key] = (time.monotonic(), etag, body)
        return etag, body

    def _renew_later(self, key):
        def work():
            try:
                self._make(key)
            except Exception as exc:  # noqa: BLE001 - se conserva la copia anterior
                print(f"[shared-json] {key}: {type(exc).__name__}", flush=True)
            finally:
                with self._lock:
                    self._renewing.discard(key)

        try:
            threading.Thread(target=work, name="shared-json", daemon=True).start()
        except RuntimeError:
            with self._lock:
                self._renewing.discard(key)
