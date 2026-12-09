"""Conserva conexiones reutilizables y cierra los clientes que dejan de usarse."""

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
import threading
import time


@dataclass
class _Entry:
    session: object
    last_use: float
    users: int = 0


class SessionCache:
    def __init__(self, *, capacity, idle_seconds):
        self._capacity = capacity
        self._idle_seconds = idle_seconds
        self._entries = OrderedDict()
        self._lock = threading.Lock()
        self._reaper = None

    @contextmanager
    def borrow(self, key, create):
        retired = None
        with self._lock:
            now = time.monotonic()
            entry = self._entries.get(key)
            expired = entry is not None and not entry.users and now - entry.last_use >= self._idle_seconds
            if entry is None or expired:
                new_entry = _Entry(create(), now)
                if expired:
                    retired = self._entries.pop(key)
                entry = new_entry
                if len(self._entries) >= self._capacity:
                    idle_key = next((k for k, item in self._entries.items() if not item.users), None)
                    if idle_key is not None:
                        retired = self._entries.pop(idle_key)
                cached = len(self._entries) < self._capacity
                if cached:
                    self._entries[key] = entry
                    if self._reaper is None:
                        self._reaper = threading.Thread(target=self._reap, name="http-idle-sessions", daemon=True)
                        self._reaper.start()
            else:
                cached = True
                self._entries.move_to_end(key)
            entry.users += 1

        try:
            if retired is not None:
                retired.session.close()
            yield entry.session
        finally:
            if cached:
                with self._lock:
                    entry.last_use = time.monotonic()
                    entry.users -= 1
            else:
                entry.session.close()

    def close_idle(self):
        now = time.monotonic()
        with self._lock:
            expired = [key for key, entry in self._entries.items()
                       if not entry.users and now - entry.last_use >= self._idle_seconds]
            sessions = [self._entries.pop(key).session for key in expired]
        for session in sessions:
            session.close()

    def _reap(self):
        while True:
            time.sleep(self._idle_seconds / 2)
            self.close_idle()
            with self._lock:
                if not self._entries:
                    self._reaper = None
                    return


provider_sessions = SessionCache(capacity=96, idle_seconds=30)
