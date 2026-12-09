"""Comprueba DESDE LA VM si los enlaces que encontró el scraper sirven a Kinora.

El userscript `tools/stream_scraper/kinora-stream-scraper.user.js` prueba desde tu
navegador; lo que no puede ver es si el enlace está atado a tu IP. Esto lo pide
igual que `streams/hls_local.py`: UA de Chrome, sin cookies y como mucho un
Referer, y revisa la playlist, la variante y el primer segmento.

  python3 tools/stream_scraper/probe_stream_urls.py -                 # pega lo de «Copiar para VM» y Ctrl+D
  python3 tools/stream_scraper/probe_stream_urls.py scrape.json       # también acepta el JSON completo
  python3 tools/stream_scraper/probe_stream_urls.py URL [--referer R]

Los enlaces con token caducan: pruébalos recién copiados.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT = 12
SEGMENT_BYTES = 4095
PLAYLIST_MAX = 2 * 1024 * 1024


def sniff_media(data: bytes) -> str:
    """Qué hay en los primeros bytes de un segmento o un mp4."""
    if not data:
        return "vacío"

    def ts_at(i: int) -> bool:
        return data[i] == 0x47 and (len(data) <= i + 188 or data[i + 188] == 0x47)

    if ts_at(0) or data[:3] == b"ID3":
        return "ts"
    if data[4:8] in (b"ftyp", b"styp", b"moof", b"sidx", b"moov"):
        return "fmp4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if data[:4] == b"\x89PNG" or data[:2] == b"\xff\xd8" or data[:3] == b"GIF":
        for i in range(8, min(len(data) - 188, 2048)):
            if ts_at(i):
                return "ts_disfrazado"
        return "imagen"
    head = data[:64].lstrip().lower()
    if head.startswith(b"<") or head.startswith(b"{"):
        return "html"
    return "desconocido"


def parse_playlist(text: str, base: str) -> Optional[Dict]:
    if "#EXTM3U" not in (text or ""):
        return None
    out: Dict = {"master": False, "variants": [], "segments": [], "count": 0, "duration": 0.0,
                 "key": "", "drm": False, "map": ""}
    lines = [line.strip() for line in text.splitlines()]

    def next_uri(i: int) -> str:
        for line in lines[i + 1:]:
            if line and not line.startswith("#"):
                return urljoin(base, line)
        return ""

    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            out["master"] = True
            match = re.search(r"BANDWIDTH=(\d+)", line)
            bw = int(match.group(1)) if match else 0
            uri = next_uri(i)
            if uri:
                out["variants"].append((bw, uri))
        elif line.startswith("#EXTINF:"):
            try:
                out["duration"] += float(line[8:].split(",")[0] or 0)
            except ValueError:
                pass
            out["count"] += 1
            uri = next_uri(i)
            if uri and len(out["segments"]) < 3:
                out["segments"].append(uri)
        elif line.startswith(("#EXT-X-KEY", "#EXT-X-SESSION-KEY")):
            if "METHOD=" in line and "METHOD=NONE" not in line:
                out["key"] = line.split("METHOD=", 1)[1].split(",")[0]
            low = line.lower()
            if "sample-aes" in low or "com.widevine" in low or "streamingkeydelivery" in low or "playready" in low:
                out["drm"] = True
        elif line.startswith("#EXT-X-MAP") and 'URI="' in line:
            out["map"] = urljoin(base, line.split('URI="', 1)[1].split('"', 1)[0])
    out["variants"].sort(reverse=True)
    return out


class Prober:
    def __init__(self, referer: str = "", origin: str = ""):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept": "*/*"})
        if referer:
            self.session.headers["Referer"] = referer
        if origin:
            self.session.headers["Origin"] = origin

    def get(self, url: str, binary: bool = False) -> Tuple[int, bytes, str]:
        headers = {"Range": f"bytes=0-{SEGMENT_BYTES}"} if binary else {}
        try:
            with self.session.get(url, headers=headers, timeout=TIMEOUT, stream=True, allow_redirects=True) as r:
                limit = SEGMENT_BYTES + 1 if binary else PLAYLIST_MAX
                body = b""
                for chunk in r.iter_content(8192):
                    body += chunk
                    if len(body) >= limit:
                        break
                return r.status_code, body[:limit], r.url
        except requests.RequestException as exc:
            return 0, type(exc).__name__.encode(), url


def probe(item: Dict) -> Dict:
    url = item["url"]
    referer = item.get("referer") or ""
    prober = Prober(referer, item.get("origin") or "")
    result = {"url": url, "host": urlparse(url).hostname or "", "referer": referer, "ok": False, "why": ""}

    is_hls = item.get("type") in ("hls", "live") or ".m3u8" in url.lower()
    if not is_hls:
        status, body, _ = prober.get(url, binary=True)
        kind = sniff_media(body) if 200 <= status < 300 else f"HTTP {status or body.decode(errors='ignore')}"
        result.update(ok=kind in ("fmp4", "webm", "ts"), why=f"mp4 → {kind}")
        return result

    status, body, final = prober.get(url)
    if not 200 <= status < 300:
        result["why"] = f"playlist HTTP {status or body.decode(errors='ignore')}"
        return result
    pl = parse_playlist(body.decode("utf-8", "ignore"), final)
    if not pl:
        result["why"] = "la respuesta no es m3u8"
        return result
    notes = []
    if pl["master"] and pl["variants"]:
        notes.append(f"master {len(pl['variants'])} variantes")
        status, body, final = prober.get(pl["variants"][0][1])
        if not 200 <= status < 300:
            result["why"] = f"variante HTTP {status}"
            return result
        pl = parse_playlist(body.decode("utf-8", "ignore"), final)
        if not pl:
            result["why"] = "la variante no es m3u8"
            return result
    if pl["drm"]:
        result["why"] = "DRM"
        return result
    if pl["count"] and pl["count"] <= 2 and pl["duration"] < 15:
        result["why"] = "playlist señuelo"
        return result
    notes.append(f"{pl['count']} segmentos, {round(pl['duration'] / 60)} min")
    if pl["key"]:
        notes.append(pl["key"])
    first = pl["map"] or (pl["segments"][0] if pl["segments"] else "")
    if not first:
        result["why"] = "playlist sin segmentos"
        return result
    seg_status, seg_body, _ = prober.get(first, binary=True)
    kind = sniff_media(seg_body) if 200 <= seg_status < 300 else f"HTTP {seg_status}"
    notes.append(f"segmento {kind} ({urlparse(first).hostname})")
    result["ok"] = kind in ("ts", "fmp4")
    result["segment_host"] = urlparse(first).hostname or ""
    result["why"] = " · ".join(notes)
    return result


def load_items(source: str, referer: str) -> List[Dict]:
    if source.startswith(("http://", "https://")):
        return [{"url": source, "referer": referer, "type": ""}]
    raw = sys.stdin.read() if source == "-" else open(source, encoding="utf-8").read()
    data = json.loads(raw)
    if isinstance(data, dict):
        data = data.get("items") or data.get("vm_candidates") or data.get("streams") or []
    return [d for d in data if isinstance(d, dict) and str(d.get("url", "")).startswith("http")]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="'-' (stdin), archivo JSON del scraper o una URL")
    parser.add_argument("--referer", default="", help="Referer para una URL suelta")
    args = parser.parse_args()

    items = load_items(args.source, args.referer)
    if not items:
        print("No hay enlaces que probar.")
        return 1
    lines = set()
    for item in items:
        r = probe(item)
        mark = "APTO   " if r["ok"] else "NO APTO"
        print(f"{mark} {r['host']}  {r['why']}")
        print(f"        {r['url'][:160]}")
        if r["ok"]:
            hosts = {r["host"], r.get("segment_host") or ""} - {""}
            for host in sorted(hosts):
                suffix = ".".join(host.split(".")[-2:])
                if r["referer"]:
                    lines.add(f'    ("{suffix}", "{r["referer"]}"),')
                lines.add(f"# STREAM_HOST_ALLOW += {suffix}")
    if lines:
        print("\nPara streams/hls_local.py (_REFERER_BY_SUFFIX) y el allowlist de hosts:")
        print("\n".join(sorted(lines)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
