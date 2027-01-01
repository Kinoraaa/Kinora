"""Inventario de hosters de los scrape JSON de Kinora.

Lee informes `kinora.stream-scrape.v2` (los de `tools/stream_scraper`) y agrupa
por host: cuántas veces aparece y si Kinora ya lo sabe resolver.

  python scripts/hoster_inventory.py                  # .cloud-attachments + ./*.json
  python scripts/hoster_inventory.py informes/*.json  # rutas concretas
  python scripts/hoster_inventory.py --huecos          # solo lo que no está cubierto

Estado de cada host:
  provider:<nombre>  hay un provider registrado para ese host
  hoster:<familia>   hosters.resolve_hoster_url ya lo resuelve
  nuevo              nadie lo cubre: candidato a provider o a familia nueva
"""
import argparse
import glob
import json
import os
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Familias cubiertas por streams/providers/hosters.py (resolve_hoster_url).
_FAMILIES = (
    "streamwish", "vidhide (+morencius, filelions)", "voe", "filemoon", "fembed",
    "fastream", "uqload", "dood", "mp4upload", "mixdrop", "lulu", "vidmoly", "generic/packer",
)

# Hosts cuyo nombre no coincide con el del provider registrado.
_PROVIDER_ALIASES = {
    "ansembed": "voiranime",
    "voembed": "voiranime",
    "promox": "vidnest",
    "embedwave": "",  # nxsha: sin reproductor utilizable
}


# Dominios de analítica, publicidad y librerías: no son reproductores.
_NOISE = (
    "jwpltx", "jwpcdn", "doubleclick", "googletagmanager", "google-analytics",
    "googleapis", "gstatic", "cloudflareinsights", "yandex", "embed.ly",
    "facebook.net", "hotjar", "sentry", "jsdelivr", "jquery", "fontawesome",
)


def _host_of(url):
    """Acepta una URL o un host suelto (`ansembed.net`)."""
    value = str(url or "").strip()
    if not value:
        return ""
    if "://" in value:
        try:
            value = urlparse(value).hostname or ""
        except ValueError:
            return ""
    else:
        value = value.split("/")[0].split(":")[0]
    host = value.lower()
    return host[4:] if host.startswith("www.") else host


def _is_noise(host):
    return any(mark in host for mark in _NOISE)


def _files(argv):
    if argv:
        return [Path(p) for p in argv]
    found = []
    found += glob.glob(str(ROOT / ".cloud-attachments" / "*.txt"))
    found += glob.glob(str(ROOT / ".cloud-attachments" / "*.json"))
    found += glob.glob(str(ROOT / "*.json"))
    return [Path(p) for p in sorted(set(found))]


def _load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != "kinora.stream-scrape.v2":
        return None
    return data


def _classify(host, providers, hosters):
    needle = host.split(".")[0]
    if needle in _PROVIDER_ALIASES:
        name = _PROVIDER_ALIASES[needle]
        return f"provider:{name}" if name else "nuevo"
    for name in providers:
        if name and name in host:
            return f"provider:{name}"
    family = hosters("https://" + host + "/")
    if family and family != "generic":
        return f"hoster:{family}"
    return "nuevo"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--huecos", action="store_true", help="solo hosts sin cubrir")
    args = ap.parse_args()

    from streams.providers import hosters as hosters_mod
    from streams.registry import _builtin

    providers = set(_builtin().keys())
    files = _files(args.paths)

    seen_files = Counter()
    seen_streams = Counter()
    cdns = {}
    pages = {}
    for path in files:
        data = _load(path)
        if not data:
            continue
        hosts = set()
        for item in data.get("providers") or []:
            if isinstance(item, dict) and item.get("embedHost"):
                hosts.add(_host_of(item["embedHost"]))
        for item in data.get("streams") or []:
            if isinstance(item, dict) and item.get("embedHost"):
                hosts.add(_host_of(item["embedHost"]))
        for url in data.get("embeds") or []:
            host = _host_of(url) if isinstance(url, str) else ""
            if host:
                hosts.add(host)
        hosts = {host for host in hosts if host and not _is_noise(host)}
        for host in hosts:
            seen_files[host] += 1
            pages.setdefault(host, set()).add(str(data.get("page") or "")[:70])
        for item in data.get("streams") or []:
            if isinstance(item, dict) and item.get("embedHost"):
                host = _host_of(item["embedHost"])
                if host:
                    seen_streams[host] += 1
                    cdns.setdefault(host, set()).add(_host_of(item.get("url") or ""))

    if not seen_files:
        print("No hay informes kinora.stream-scrape.v2 en", ", ".join(str(p) for p in files[:3]) or "(nada)")
        return

    rows = []
    for host, count in seen_files.items():
        rows.append((host, count, seen_streams.get(host, 0), _classify(host, providers, hosters_mod._host_family)))
    rows.sort(key=lambda r: (-r[1], -r[2], r[0]))

    print(f"{'host':32} {'informes':>8} {'streams':>7}  estado")
    for host, count, streams, state in rows:
        if args.huecos and not state.startswith("nuevo"):
            continue
        print(f"{host:32} {count:>8} {streams:>7}  {state}")

    covered = [r for r in rows if not r[3].startswith("nuevo")]
    new = [r for r in rows if r[3].startswith("nuevo")]
    print(
        f"\n{len(rows)} hosts · {len(covered)} cubiertos · {len(new)} nuevos "
        f"({sum(r[2] for r in new)} streams con enlace)"
    )
    for host, _, streams, _ in new[:12]:
        cdn = ", ".join(sorted(h for h in cdns.get(host, set()) if h))[:60]
        print(f"  nuevo: {host:30} streams={streams} cdn={cdn}")

    print("\nFamilias que hosters.py ya resuelve:\n  " + ", ".join(_FAMILIES))


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
