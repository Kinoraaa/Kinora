"""Short-lived browser results for direct playback, scoped to a client network."""

from collections import OrderedDict, deque
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from streams.playback_access import client_network

_HORIZON = 15 * 60
_TICKET_LIFETIME = 120
_CAP = 4096
_lock = Lock()
_tickets = OrderedDict()
_history = OrderedDict()
_provider_hosts = OrderedDict()


def _remember(store, key, value):
    store[key] = value
    store.move_to_end(key)
    if len(store) > _CAP:
        store.popitem(last=False)


def issue(url, *, browser, ip, origin, provider=None):
    ticket = token_urlsafe(18)
    host = urlsplit(url).hostname
    now = monotonic()
    binding = (browser, client_network(ip), origin)
    with _lock:
        _remember(_tickets, ticket, (binding, host, provider, now + _TICKET_LIFETIME))
    return ticket


def record(ticket, played, *, browser, ip, origin):
    binding = (browser, client_network(ip), origin)
    now = monotonic()
    with _lock:
        entry = _tickets.get(ticket)
        if not entry or entry[0] != binding or entry[3] <= now:
            return False
        del _tickets[ticket]
        _, host, provider, _ = entry
        key = (binding[1], host)
        samples = _history.get(key, deque(maxlen=8))
        samples.append((now, played, browser))
        _remember(_history, key, samples)
        if provider:
            _remember(_provider_hosts, (binding[1], provider), (now, host))
    return True


def _score(network, host, now):
    recent = [played for at, played, _ in _history.get((network, host), ()) if now - at <= _HORIZON]
    # At least two results are needed to move an address. Never blacklist it.
    return (sum(recent) - recent.count(False)) / (len(recent) + 2) if len(recent) >= 2 else 0


def rank_urls(urls, ip):
    network = client_network(ip)
    now = monotonic()
    with _lock:
        return sorted(urls, key=lambda url: _score(network, urlsplit(url).hostname, now), reverse=True)


def direct_usable(url, ip):
    """Usa proxy para la red solo con fallos recientes de dos navegadores distintos."""
    network = client_network(ip)
    now = monotonic()
    with _lock:
        recent = [
            (played, browser) for at, played, browser in _history.get((network, urlsplit(url).hostname), ())
            if now - at <= _HORIZON
        ]
    return any(played for played, _ in recent) or len({browser for _, browser in recent}) < 2


def rank_providers(names, ip):
    network = client_network(ip)
    now = monotonic()
    with _lock:
        scores = {}
        for name in names:
            at, host = _provider_hosts.get((network, name), (0, None))
            scores[name] = _score(network, host, now) if host and now - at <= _HORIZON else 0
        return sorted(names, key=scores.__getitem__, reverse=True)


class Race:
    """Publishes no more than two distinct hosts over a single owned request."""

    def __init__(self, emit, valid_url, *, ip):
        self.emit = emit
        self.valid_url = valid_url
        self.ip = ip
        self.hosts = set()
        self.finished = False
        self.last_ping = monotonic()
        self.lock = Lock()
        self.primary_lang = None
        # Provider de la fuente "primary" ya enviada: el log de la búsqueda la
        # cuenta como éxito aunque luego no aparezca respaldo.
        self.primary_provider = None
        self.primary_height = None

    def rank(self, names):
        return rank_providers(names, self.ip)

    def offer(self, payload):
        with self.lock:
            if self.finished or not payload.get("ok") or payload.get("lang_mismatch"):
                return self.finished
            lang = payload.get("lang")
            if self.primary_lang is not None and lang != self.primary_lang:
                return False
            by_url = {s["url"]: s for s in payload["streams"] if self.valid_url(s["url"])}
            for url in rank_urls(by_url, self.ip):
                host = urlsplit(url).hostname
                if host in self.hosts:
                    continue
                if not self.emit("backup" if self.hosts else "primary",
                                 dict(payload, streams=[by_url[url]])):
                    self.finished = True
                    break
                if not self.hosts:
                    self.primary_provider = payload.get("provider")
                    self.primary_height = by_url[url].get("height")
                self.hosts.add(host)
                self.primary_lang = lang
                if len(self.hosts) >= 2:
                    self.finished = True
                    break
            return self.finished

    def stopped(self):
        with self.lock:
            if not self.finished and monotonic() - self.last_ping >= 2:
                self.last_ping = monotonic()
                self.finished = not self.emit("waiting", None)
            return self.finished

    def close(self):
        with self.lock:
            self.finished = True
