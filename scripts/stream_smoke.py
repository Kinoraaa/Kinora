"""Smoke real por tipo de contenido y audio, sin publicar URLs ni credenciales."""

import json
import os
from pathlib import Path
import sys
import time


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server


CASES = (
    ("Inception", "movie", "27205", 1, 1),
    ("Gumball", "tv", "291904", 2, 1),
    ("Fullmetal Alchemist: Brotherhood", "anime", "31911", 1, 1),
)
LANGS = ("es-MX", "en")


def main():
    server.load_env()
    output = sys.stdout
    if not os.environ.get("TMDB_API_KEY"):
        print("Smoke omitido. Falta la credencial TMDB_API_KEY.", file=output)
        return 0 if os.environ.get("GITHUB_ACTIONS") == "true" else 2

    # Algunos resolvers escriben URLs en su diagnóstico. El CI solo recibe el resumen.
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    from streams.registry import resolve_with_chain

    failed = 0
    for title, media, cid, season, episode in CASES:
        try:
            kind = "movie" if media == "movie" else "tv"
            imdb = server.tmdb(f"{kind}/{cid}/external_ids").get("imdb_id")
        except Exception as error:
            imdb = None
            print(f"{title} · TMDB · {type(error).__name__}", file=output, flush=True)
        for lang in LANGS:
            started = time.monotonic()
            try:
                result = resolve_with_chain(
                    lang=lang, content_type=media, content_id=cid,
                    season=season, episode=episode, alt_id=imdb,
                )
                valid = bool(result.get("validated") and result.get("stream_url") and not result.get("error"))
                outcome = "validado" if valid else "sin fuente validada"
            except Exception as error:
                valid = False
                outcome = type(error).__name__
            failed += not valid
            print(json.dumps({
                "title": title,
                "lang": lang,
                "outcome": outcome,
                "duration_ms": round((time.monotonic() - started) * 1000),
            }, ensure_ascii=False), file=output, flush=True)

    if failed:
        print(f"::warning::{failed} de {len(CASES) * len(LANGS)} casos sin fuente validada", file=output, flush=True)
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
