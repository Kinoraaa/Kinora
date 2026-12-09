"""Refresh permissions for the already-authorized second direct source."""

from collections import OrderedDict
from dataclasses import dataclass
from secrets import token_urlsafe
from threading import Lock
import time
from urllib.parse import parse_qsl, urlsplit

from streams.playback_access import MAX_AGE_SECONDS

_CAP = 4096
_UNKNOWN_AGE = 10 * 60
_RETRY_SECONDS = 30
_lock = Lock()
_permissions = OrderedDict()


def expiry(url):
    """Pick the earliest explicit Unix expiry, ignoring opaque tokens."""
    values = []
    for key, value in parse_qsl(urlsplit(url).query):
        if key.lower() not in {"expire", "expires", "exp", "expires_at"}:
            continue
        if len(value) not in (10, 13) or not value.isascii() or not value.isdecimal():
            continue
        stamp = int(value)
        if len(value) == 13:
            stamp /= 1000
        if 946684800 <= stamp <= 4102444800:
            values.append(stamp)
    return min(values, default=None)


@dataclass
class Permission:
    binding: tuple
    provider: str
    params: dict
    primary_host: str
    audio: str
    ends: float
    due: float
    expires: float | None
    busy: bool = False
    retry_at: float = 0


def _due(expires, now):
    if expires is None:
        return now + _UNKNOWN_AGE
    lead = min(60, max(2, (expires - now) / 3))
    return max(now, expires - lead)


def _metadata(ticket, permission, now):
    if permission.due >= permission.ends:
        return None
    return {
        "ticket": ticket,
        "due_in": max(0, permission.due - now),
        "expires_in": None if permission.expires is None else max(0, permission.expires - now),
        "retry_in": max(0, permission.retry_at - now),
    }


def issue(url, *, binding, provider, params, primary_host, audio=""):
    now = time.time()
    expires = expiry(url)
    ticket = token_urlsafe(18)
    permission = Permission(
        binding, provider, params, primary_host, audio,
        now + MAX_AGE_SECONDS, _due(expires, now), expires,
    )
    metadata = _metadata(ticket, permission, now)
    if metadata is None:
        return None
    with _lock:
        while _permissions and len(_permissions) >= _CAP:
            _permissions.popitem(last=False)
        _permissions[ticket] = permission
    return metadata


def claim(ticket, binding):
    now = time.time()
    with _lock:
        permission = _permissions.get(ticket)
        if permission is None or permission.ends <= now or permission.binding != binding:
            return None, 403
        if permission.busy or now + 1 < permission.due or now < permission.retry_at:
            return None, 429
        permission.busy = True
        _permissions.move_to_end(ticket)
        return permission, 200


def finish(ticket, permission, *, url=None):
    now = time.time()
    with _lock:
        if _permissions.get(ticket) is not permission:
            return None
        permission.busy = False
        permission.retry_at = now + _RETRY_SECONDS
        if url is not None:
            permission.expires = expiry(url)
            permission.due = _due(permission.expires, now)
        return _metadata(ticket, permission, now)
