"""Prueba la TV en vivo del portal «masnew» (XuperTV) sin tocar la cadena de TV.

  python scripts/probe_xuper_live.py --list                 # categorías y número de canales
  python scripts/probe_xuper_live.py --search la granja    # filtra por nombre
  python scripts/probe_xuper_live.py --play <channelCode>  # resuelve y prueba playlist + segmento

Necesita la semilla del portal (`python scripts/probe_xuper.py --activate`).
Nunca imprime el token de la firma: solo tamaños y códigos de estado.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_env():
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="categorías y canales")
    ap.add_argument("--search", metavar="TEXTO", default="")
    ap.add_argument("--play", metavar="CHANNEL_CODE", default="")
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()
    load_env()

    from streams import portal, xuper_live

    if not (args.list or args.search or args.play):
        ap.error("usa --list, --search o --play")
    if not portal.load_seed():
        print("ERROR falta la semilla; ejecuta `python scripts/probe_xuper.py --activate`")
        return 1

    if args.list or args.search:
        t0 = time.monotonic()
        try:
            cats = xuper_live.categories()
            version, catalog = xuper_live.catalog_snapshot()
        except portal.PortalError as exc:
            print(f"ERROR {exc}")
            return 1
        print(f"categorías: {[c['name'] for c in cats]}")
        channels = [ch for cat in catalog["categories"] for ch in cat["channels"]]
        print(f"versión={version} canales={len(channels)} en {round(time.monotonic() - t0, 1)}s")
        needle = args.search.strip().lower()
        shown = [ch for ch in channels if not needle or needle in ch["name"].lower()]
        for ch in shown[: args.limit]:
            print(f"  {ch['name'][:48]:48s} {ch['id']}")
        if len(shown) > args.limit:
            print(f"  … y {len(shown) - args.limit} más")
        return 0

    from streams import http_client

    t0 = time.monotonic()
    resolved = xuper_live.resolve(args.play)
    if not resolved:
        print(f"RESULT {json.dumps({'ok': False, 'channel': args.play})}")
        return 1
    info = {"ok": False, "channel": args.play, "url": resolved["url"]}
    headers = resolved["headers"]()
    info["headers"] = {key: f"<{len(value)}B>" for key, value in headers.items()}
    try:
        playlist = http_client.get(resolved["url"], headers=headers, timeout=20)
        body = playlist.content or b""
        info["playlist"] = {"status": playlist.status_code, "bytes": len(body), "m3u8": body[:7] == b"#EXTM3U"}
        segments = [
            line.strip() for line in body.decode("utf-8", "replace").splitlines()
            if line.strip().startswith("http") and ".ts" in line
        ]
        info["segments"] = len(segments)
        if segments:
            segment = http_client.get(segments[0], headers=resolved["headers"](), timeout=20)
            chunk = segment.content or b""
            info["segment"] = {
                "status": segment.status_code,
                "bytes": len(chunk),
                "content_type": (segment.headers.get("content-type") or "")[:30],
                "ts": bool(chunk) and chunk[0] == 0x47,
            }
        info["ok"] = bool(info.get("playlist", {}).get("m3u8"))
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {str(exc)[:100]}"
    info["s"] = round(time.monotonic() - t0, 1)
    print(f"RESULT {json.dumps(info, ensure_ascii=False)}")
    return 0 if info["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
