"""WebSocket mínimo (RFC 6455) para el chat de Kinora.

No se añade ninguna dependencia: el chat vive en el mismo proceso y en el mismo
puerto que el resto de la app (`http.server` ya atiende un hilo por conexión),
así que no hay que abrir puertos nuevos ni tocar el proxy del hosting.

Solo se implementa lo que el chat necesita: frames de texto, ping/pong y cierre.
Sin extensiones (permessage-deflate) y sin frames binarios: el audio viaja por
WebRTC entre los navegadores, el servidor únicamente reenvía señalización.
"""
from __future__ import annotations

import base64
import hashlib
import socket
import struct

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# Un frame mayor que esto se descarta: son mensajes de chat, no archivos.
MAX_FRAME = 16 * 1024

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


def _accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + _GUID).encode("ascii")).digest()).decode("ascii")


def handshake(handler) -> bool:
    """Completa el upgrade. Devuelve False si la petición no era un WebSocket."""
    key = (handler.headers.get("Sec-WebSocket-Key") or "").strip()
    upgrade = (handler.headers.get("Upgrade") or "").strip().lower()
    if not key or upgrade != "websocket":
        return False

    # A partir de aquí el handler ya no habla HTTP: nada de send_response.
    handler.close_connection = True
    try:
        handler.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass

    head = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {_accept(key)}\r\n"
        "\r\n"
    )
    handler.wfile.write(head.encode("ascii"))
    handler.wfile.flush()
    return True


def _frame(opcode: int, payload: bytes) -> bytes:
    head = bytearray([0x80 | opcode])
    size = len(payload)
    if size < 126:
        head.append(size)
    elif size < 65536:
        head.append(126)
        head += struct.pack(">H", size)
    else:
        head.append(127)
        head += struct.pack(">Q", size)
    return bytes(head) + payload


def send_text(wfile, text: str) -> None:
    wfile.write(_frame(OP_TEXT, text.encode("utf-8")))
    wfile.flush()


def send_pong(wfile, data: bytes = b"") -> None:
    wfile.write(_frame(OP_PONG, data[:125]))
    wfile.flush()


def send_close(wfile, code: int = 1000) -> None:
    try:
        wfile.write(_frame(OP_CLOSE, struct.pack(">H", code)))
        wfile.flush()
    except OSError:
        pass


def read_frame(rfile):
    """Lee un frame completo. Devuelve (opcode, payload) o None al cerrar.

    Los frames fragmentados se acumulan: el chat manda textos cortos, pero un
    navegador puede partir un JSON en dos frames.
    """
    chunks: list[bytes] = []
    opcode = None

    while True:
        head = rfile.read(2)
        if not head or len(head) < 2:
            return None

        b1, b2 = head[0], head[1]
        fin = bool(b1 & 0x80)
        op = b1 & 0x0F
        masked = bool(b2 & 0x80)
        size = b2 & 0x7F

        if size == 126:
            raw = rfile.read(2)
            if len(raw) < 2:
                return None
            size = struct.unpack(">H", raw)[0]
        elif size == 127:
            raw = rfile.read(8)
            if len(raw) < 8:
                return None
            size = struct.unpack(">Q", raw)[0]

        if size > MAX_FRAME:
            return (OP_CLOSE, b"")
        if size < 0:
            return None

        mask = rfile.read(4) if masked else b""
        payload = rfile.read(size) if size else b""
        if size and len(payload) < size:
            return None

        if masked and mask:
            payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))

        if op in (OP_CLOSE, OP_PING, OP_PONG):
            return (op, payload)

        if opcode is None:
            opcode = op if op != OP_CONT else OP_TEXT
        chunks.append(payload)
        if fin:
            return (opcode, b"".join(chunks))
