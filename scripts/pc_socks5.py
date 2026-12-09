"""SOCKS5 mínimo (sin auth) para exponer la salida de este PC a la VM.

Uso típico (ver scripts/pc-proxy.sh):
  PC: python scripts/pc_socks5.py        -> escucha 127.0.0.1:10808
  PC: ssh -N -R 10808:127.0.0.1:10808 ubuntu@<vm>
  VM: curl -x socks5h://127.0.0.1:10808 https://api.ipify.org

El DNS lo resuelve este PC (socks5h), no la VM. Es sólo para pruebas de
resolución: los CDN con token atado a IP obligan a reproducir por aquí.
"""
import asyncio
import os
import socket
import struct

PORT = int(os.environ.get("KINORA_PC_PROXY_PORT") or 10808)


async def _pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def _handle(reader, writer):
    try:
        _, count = await reader.readexactly(2)
        methods = await reader.readexactly(count)
        if 0 not in methods:
            writer.write(b"\x05\xff")
            await writer.drain()
            return
        writer.write(b"\x05\x00")
        await writer.drain()

        _, cmd, _, atyp = await reader.readexactly(4)
        if cmd != 1:
            writer.write(b"\x05\x07\x00\x01" + b"\x00" * 6)
            await writer.drain()
            return
        if atyp == 1:
            host = socket.inet_ntoa(await reader.readexactly(4))
        elif atyp == 3:
            length = (await reader.readexactly(1))[0]
            host = (await reader.readexactly(length)).decode()
        elif atyp == 4:
            host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
        else:
            return
        port = struct.unpack("!H", await reader.readexactly(2))[0]

        try:
            up_reader, up_writer = await asyncio.open_connection(host, port)
        except Exception:
            writer.write(b"\x05\x05\x00\x01" + b"\x00" * 6)
            await writer.drain()
            return
        writer.write(b"\x05\x00\x00\x01" + b"\x00" * 6)
        await writer.drain()
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def main():
    server = await asyncio.start_server(_handle, "127.0.0.1", PORT)
    print(f"socks5 listening on 127.0.0.1:{PORT}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
