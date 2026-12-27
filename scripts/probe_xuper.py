"""Prueba el provider `xuper` (portal masnew) sin registrarlo en la cadena.

  python scripts/probe_xuper.py 603             # película (TMDB)
  python scripts/probe_xuper.py 1399 --tv 1 1   # serie, temporada/episodio
  python scripts/probe_xuper.py --activate      # crea data/xuper_seeds.json
  python scripts/probe_xuper.py --status        # hosts vivos y si hay semilla

Nunca imprime la semilla ni los headers firmados: solo longitudes.
"""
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


def redact(headers):
    return {key: f"<{len(str(value))}B>" for key, value in (headers or {}).items()}


def summary(data):
    if not isinstance(data, dict):
        return {"ok": False, "error": f"tipo {type(data).__name__}"}
    candidates = [c for c in (data.get("candidates") or []) if isinstance(c, str)]
    return {
        "ok": bool(data.get("stream_url")) and not data.get("error"),
        "error": data.get("error"),
        "n": len(candidates),
        "type": data.get("stream_type"),
        "quality": data.get("quality"),
        "audio": data.get("audio"),
        "url": (data.get("stream_url") or "")[:110],
        "headers": redact(data.get("stream_headers")),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tmdb_id", nargs="?")
    ap.add_argument("--tv", nargs=2, type=int, metavar=("SEASON", "EPISODE"))
    ap.add_argument("--activate", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()
    load_env()

    from streams import portal

    if args.activate:
        try:
            seed = portal.activate(device=(portal.load_seed() or {}).get("device"))
        except portal.PortalError as exc:
            print(f"RESULT activate {json.dumps({'ok': False, 'error': str(exc)})}")
            return 1
        path = portal.save_seed(seed)
        print(f"RESULT activate {json.dumps({'ok': True, 'sn': seed['sn'][-4:], 'path': str(path)})}")
        return 0

    if args.status:
        seed = portal.load_seed()
        print(f"semilla: {'sí' if seed else 'no'} en {portal.seed_path()}")
        print(f"hosts: {', '.join(portal._host_order()[:4])}")
        return 0

    if not args.tmdb_id:
        ap.error("falta el id de TMDB (o usa --activate/--status)")

    from streams.providers.xuper import XuperProvider

    is_tv = bool(args.tv)
    season, episode = args.tv or (1, 1)
    provider = XuperProvider()

    t0 = time.monotonic()
    try:
        data = provider.resolve(
            str(args.tmdb_id), is_tv=is_tv, season=season, episode=episode
        )
    except Exception as exc:  # noqa: BLE001
        data = {"error": f"{type(exc).__name__}: {str(exc)[:100]}"}
    info = summary(data)
    info["s"] = round(time.monotonic() - t0, 1)

    if info.get("ok"):
        # Comprobar que el CDN acepta los headers firmados (playlist o primer byte).
        from streams import http_client

        try:
            head = http_client.get(
                data["stream_url"],
                headers=dict(data.get("stream_headers") or {}),
                timeout=20,
            )
            head_body = head.content or b""
            info["probe"] = {
                "status": head.status_code,
                "bytes": len(head_body),
                "content_type": (head.headers.get("content-type") or "")[:40],
                "m3u8": head_body[:7] == b"#EXTM3U",
            }
        except Exception as exc:  # noqa: BLE001
            info["probe"] = {"error": f"{type(exc).__name__}: {str(exc)[:80]}"}

    print(f"RESULT xuper {json.dumps(info, ensure_ascii=False)}")
    return 0 if info.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
