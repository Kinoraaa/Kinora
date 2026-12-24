"""El celular como control remoto de un televisor.

La TV muestra un QR con `/control#<id>.<secreto>` y deja una petición abierta (`poll`) que
termina cuando el celular manda una tecla (`send`). Todo vive en memoria: si el servidor se
reinicia, la siguiente petición de la TV vuelve a crear su lugar y el vínculo sigue sirviendo.

El `id` es la huella de una clave que solo tiene la TV, y del secreto aquí solo se guarda la
huella: con lo que hay en el servidor nadie puede controlar un televisor.
"""
import hashlib
import hmac
import re
import threading
import time

KEYS = frozenset({
    "up", "down", "left", "right", "ok", "back", "home", "playpause", "rewind", "forward",
    "volup", "voldown", "mute", "chup", "chdown", "text", "bye",
})
HOLD_SECONDS = 20
MAX_ROOMS = 2000
MAX_HELD = 120        # peticiones abiertas a la vez: cada una ocupa un hilo del servidor
MAX_QUEUE = 20
MAX_TEXT = 120
STALE_SECONDS = 6     # una tecla vieja no debe aparecer de golpe cuando vuelve la conexión
ONLINE_SECONDS = 40
ROOM_SECONDS = 180

_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_COND = threading.Condition()
_ROOMS: dict = {}
_held = 0


class _Room:
    __slots__ = ("secret", "queue", "seq", "seen", "phone", "turn", "title", "playing", "arrived")

    def __init__(self, secret, seq):
        self.secret, self.seq = secret, seq
        self.queue = []
        self.seen = self.phone = 0.0
        self.turn = 0
        self.title, self.playing = "", False
        self.arrived = False  # acaba de aparecer un celular: la TV puede quitar el QR


def _text(value, limit):
    clean = "".join(c for c in value if c.isprintable()) if isinstance(value, str) else ""
    return clean.strip()[:limit]


def _clean(now):
    for key in [key for key, room in _ROOMS.items() if now - room.seen > ROOM_SECONDS]:
        del _ROOMS[key]


def poll(body, hold=HOLD_SECONDS):
    """La TV: anuncia qué se ve y espera teclas."""
    global _held
    key, secret, after = body.get("key"), body.get("secret_hash"), body.get("after")
    if (not isinstance(key, str) or not _HEX64.fullmatch(key) or not isinstance(secret, str)
            or not _HEX64.fullmatch(secret) or type(after) is not int or not 0 <= after < 2 ** 50):
        return 400, {"ok": False, "error": "invalid_request"}
    room_id = hashlib.sha256(key.encode()).hexdigest()[:32]
    now = time.monotonic()
    with _COND:
        room = _ROOMS.get(room_id)
        if room is None or room.secret != secret:
            if room is None and len(_ROOMS) >= MAX_ROOMS:
                _clean(now)
                if len(_ROOMS) >= MAX_ROOMS:
                    return 503, {"ok": False, "error": "busy"}
            # Con otro secreto se olvida todo lo del celular anterior.
            room = _ROOMS[room_id] = _Room(secret, after)
        room.turn += 1
        turn = room.turn
        room.seen = now
        room.title, room.playing = _text(body.get("title"), MAX_TEXT), body.get("playing") is True
        _COND.notify_all()  # suelta la petición anterior de esta misma TV

        def news():
            return room.turn != turn or room.arrived or any(seq > after for seq, _at, _key in room.queue)

        if body.get("wait") is True and _held < MAX_HELD:
            _held += 1
            try:
                _COND.wait_for(news, hold)
            finally:
                _held -= 1
        now = time.monotonic()
        if room.turn != turn:
            return 200, {"ok": True, "after": after, "keys": [], "phone": None, "replaced": True}
        room.seen = now
        keys = [key for seq, at, key in room.queue if seq > after and now - at < STALE_SECONDS]
        room.queue.clear()
        room.arrived = False
        return 200, {"ok": True, "after": room.seq, "keys": keys,
                     "phone": round(now - room.phone) if room.phone else None}


def send(body):
    """El celular: manda teclas (o ninguna, solo para saber si la TV sigue ahí)."""
    room_id, secret, keys = body.get("id"), body.get("secret"), body.get("keys")
    if (not isinstance(room_id, str) or not _HEX32.fullmatch(room_id) or not isinstance(secret, str)
            or not _HEX32.fullmatch(secret) or not isinstance(keys, list) or len(keys) > 10):
        return 400, {"ok": False, "error": "invalid_request"}
    items = []
    for item in keys:
        name = item.get("key") if isinstance(item, dict) else None
        if not isinstance(name, str) or name not in KEYS:
            return 400, {"ok": False, "error": "invalid_request"}
        text = _text(item.get("text"), MAX_TEXT) if name == "text" else ""
        if name == "text" and not text:
            return 400, {"ok": False, "error": "invalid_request"}
        items.append({"key": name, **({"text": text} if text else {})})
    now = time.monotonic()
    with _COND:
        room = _ROOMS.get(room_id)
        if room is None or now - room.seen > ONLINE_SECONDS:
            return 404, {"ok": False, "error": "offline"}
        if not hmac.compare_digest(hashlib.sha256(secret.encode()).hexdigest(), room.secret):
            return 403, {"ok": False, "error": "unlinked"}
        room.arrived = room.arrived or not room.phone or now - room.phone > 60
        room.phone = 0.0 if any(item["key"] == "bye" for item in items) else now
        for item in items:
            room.seq += 1
            room.queue.append((room.seq, now, item))
        del room.queue[:-MAX_QUEUE]
        if items or room.arrived:
            _COND.notify_all()
        return 200, {"ok": True, "title": room.title, "playing": room.playing}
