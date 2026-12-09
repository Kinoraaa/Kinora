"""Métricas operativas acotadas, sin registrar datos de la reproducción."""

from collections import Counter, defaultdict, deque
from math import ceil
from threading import Lock


_SAMPLE_SIZE = 256
_lock = Lock()
_attempts = defaultdict(Counter)
_latencies = defaultdict(lambda: deque(maxlen=_SAMPLE_SIZE))
_wins = Counter()
_opens = Counter()
_validation_failures = Counter()
_lookups = deque(maxlen=_SAMPLE_SIZE)


def record_attempt(provider, elapsed_ms, error):
    outcome = error if error in ("cancelled", "circuit_open") else "attempt"
    with _lock:
        _attempts[provider][outcome] += 1
        if outcome not in ("cancelled", "circuit_open"):
            _latencies[provider].append(elapsed_ms)


def record_validation_failure(provider):
    with _lock:
        _validation_failures[provider] += 1


def record_win(provider):
    with _lock:
        _wins[provider] += 1


def record_open(provider):
    with _lock:
        _opens[provider] += 1


def record_lookup(elapsed_ms):
    with _lock:
        _lookups.append(elapsed_ms)


def _percentiles(samples):
    ordered = sorted(samples)
    count = len(ordered)
    return {
        "samples": count,
        "p50_ms": ordered[ceil(count * 0.5) - 1] if count else None,
        "p95_ms": ordered[ceil(count * 0.95) - 1] if count else None,
    }


def snapshot(circuits):
    with _lock:
        return {
            "lookup": _percentiles(_lookups),
            "providers": {
                name: {
                    "wins": _wins[name],
                    "attempts": sum(_attempts[name].values()),
                    "validation_failed": _validation_failures[name],
                    "circuit_open": circuit_open,
                    "circuit_opens": _opens[name],
                    "resolve": _percentiles(_latencies[name]),
                }
                for name, circuit_open in circuits.items()
            },
        }
