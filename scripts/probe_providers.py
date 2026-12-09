"""Prueba providers uno por uno para un título, sin tocar métricas ni ranking.

  python scripts/probe_providers.py 308007 --tv 1 1 --chain es-MX
  python scripts/probe_providers.py 308007 --tv 1 1 --only seriesgod,tioplus

Imprime por provider: ok/error, número de streams e idioma declarado.
"""
import argparse
import concurrent.futures as cf
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def summary(data):
    if not isinstance(data, dict):
        return {"ok": False, "error": f"tipo {type(data).__name__}"}
    # Contrato de BaseProvider: stream_url + candidates (no "streams").
    candidates = [c for c in (data.get("candidates") or []) if isinstance(c, dict)]
    langs = sorted({str(c.get("lang") or c.get("audio") or "") for c in candidates} - {""})
    return {
        "ok": bool(data.get("stream_url")) and not data.get("error"),
        "error": data.get("error"),
        "n": len(candidates) or int(bool(data.get("stream_url"))),
        "type": data.get("stream_type"),
        "source": data.get("source"),
        "langs": langs[:6],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tmdb_id")
    ap.add_argument("--tv", nargs=2, type=int, metavar=("SEASON", "EPISODE"))
    ap.add_argument("--chain", default="es-MX")
    ap.add_argument("--only", default="")
    ap.add_argument("--timeout", type=float, default=25)
    args = ap.parse_args()
    load_env()

    from streams.registry import _try_one_provider, chain_for_lang
    from streams.tmdb_metadata import details

    names = [n for n in args.only.split(",") if n] or chain_for_lang(args.chain)
    is_tv = bool(args.tv)
    season, episode = args.tv or (1, 1)

    from streams import cancel

    # Igual que el registro: los providers que piden IMDb (embed69, unlimplay…) lo reciben aparte.
    try:
        imdb = details(args.tmdb_id, "tv" if is_tv else "movie").get("imdb_id") or None
    except Exception:  # noqa: BLE001
        imdb = None
    print(f"imdb={imdb}", flush=True)

    def run(name):
        # Igual que el registro: el idioma pedido viaja en una variable de contexto.
        cancel.audio_language.set(args.chain)
        return _try_one_provider(name, args.tmdb_id, imdb, is_tv, season, episode)

    pool = cf.ThreadPoolExecutor(max_workers=6)
    started = {name: (time.monotonic(), pool.submit(run, name)) for name in names}
    for name, (t0, fut) in started.items():
        try:
            info = summary(fut.result(timeout=max(0.1, args.timeout - (time.monotonic() - t0))))
        except cf.TimeoutError:
            info = {"ok": False, "error": "timeout"}
        except Exception as exc:  # noqa: BLE001
            info = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:80]}"}
        info["s"] = round(time.monotonic() - t0, 1)
        print(f"RESULT {name:16} {json.dumps(info, ensure_ascii=False)}", flush=True)
    pool.shutdown(wait=False, cancel_futures=True)
    os._exit(0)


if __name__ == "__main__":
    main()
