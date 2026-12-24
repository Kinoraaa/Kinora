"""Sonda de Cinebetix: borde web (403/401), BFHD y API `dramabx` de api-tv.

  python scripts/probe_cinebetix.py
  python scripts/probe_cinebetix.py --scrape ../.cloud-attachments/informe.txt

Compara `requests` plano con `curl_cffi` + huella Chrome (lo que usa Kinora vía
`streams.http_client`), con y sin la cookie `bx_web`/`bx_humano`. Con `--scrape` prueba los enlaces del informe
`kinora.stream-scrape.v2` (stream.m3u8 con su token, redirect al CDN y
manifiesto). No imprime cookies ni tokens: los redacta.
"""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from server import load_env  # noqa: E402

DOC_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}
API_HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json; charset=utf-8",
    "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
    "Origin": "https://cinebetix.com",
    "Referer": "https://cinebetix.com/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
)
BUILD = "rs_691eb41d63c56ad20503ff72"
SOURCES_BODY = {
    "tmdbId": "550", "title": "Fight Club", "originalTitle": "Fight Club",
    "type": "movie", "year": "1999", "quality": "auto", "season": 0,
    "episode": 0, "isAnime": False, "client": "web",
}


def redact(text):
    text = re.sub(r"btx_sec_[A-Za-z0-9_-]+", "btx_sec_<redacted>", str(text))
    text = re.sub(r"(token|license|key)=([^&\s\"']+)", r"\1=<redacted>", text)
    return re.sub(r"\s+", " ", text)


def one_line(response, limit=170):
    try:
        body = response.text if hasattr(response, "text") else response.content.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        body = f"<{type(exc).__name__}>"
    headers = response.headers
    bits = [f"http={response.status_code}", f"len={len(body)}"]
    for key in ("server", "cf-mitigated", "content-type", "location"):
        value = headers.get(key) or headers.get(key.title())
        if value:
            bits.append(f"{key}={redact(value)[:120]}")
    return " ".join(bits), redact(body[:limit])


def _headers(cookie="", *, doc=False):
    headers = dict(DOC_HEADERS if doc else API_HEADERS)
    headers["User-Agent"] = UA
    if cookie:
        headers["Cookie"] = cookie
    return headers


def probe(label, method, url, *, body=None, doc=False, cookie="", redirects=False):
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = _headers(cookie, doc=doc)
    clients = [("requests", None)]
    try:
        from curl_cffi import requests as creq
        clients.append(("curl_cffi/chrome131", creq))
    except Exception:  # noqa: BLE001
        pass
    print(f"\n=== {label}: {method} {redact(url)}")
    for name, mod in clients:
        try:
            if mod is None:
                import requests as mod
                session = mod.Session()
            else:
                session = mod.Session(impersonate="chrome131")
            with session:
                response = session.request(
                    method, url, headers=headers, data=payload,
                    timeout=20, allow_redirects=redirects,
                )
            head, snippet = one_line(response)
            print(f"  {name:20s} {head}")
            if snippet:
                print(f"    body: {snippet}")
        except Exception as exc:  # noqa: BLE001
            print(f"  {name:20s} ERROR {type(exc).__name__}: {exc}")


def fetch_json(url, cookie=""):
    try:
        from curl_cffi import requests as creq
        with creq.Session(impersonate="chrome131") as session:
            r = session.get(url, headers=_headers(cookie), timeout=20)
    except Exception as exc:  # noqa: BLE001
        return 0, None, f"{type(exc).__name__}: {exc}"
    try:
        return r.status_code, r.json(), r.text
    except ValueError:
        return r.status_code, None, r.text


def probe_bfhd(cookie):
    """Catálogo propio 'Bettix Full FHD' y reproducción (necesita bx_web viva)."""
    print("\n## BFHD (Bettix Full FHD)")
    probe("bfhd home (cookie)", "GET", "https://cinebetix.com/api/bfhd/home", cookie=cookie)
    status, hit, text = fetch_json(
        "https://cinebetix.com/api/bfhd/by-tmdb?tmdbId=550&tipo=movie", cookie,
    )
    print(f"  by-tmdb 550 movie: http={status} {redact(text[:140])}")
    if status != 200 or not isinstance(hit, dict) or not hit.get("id"):
        print("  play: se omite (hace falta una cookie bx_web válida)")
        return
    title_id = hit["id"]
    print(f"  by-tmdb: id={title_id} isSeries={hit.get('isSeries')} partes={len(hit.get('partes') or [])}")
    status, play, text = fetch_json(
        f"https://cinebetix.com/api/bfhd/play?id={title_id}&episode=0", cookie,
    )
    print(f"  play: http={status}")
    if status != 200 or not isinstance(play, dict):
        print(f"    body: {redact(text[:160])}")
        return
    qualities = [q for q in (play.get("qualities") or []) if isinstance(q, dict)]
    print(
        f"  play: id={play.get('id')} audio={play.get('primaryAudio')} "
        f"tracks={len(play.get('tracks') or [])} subs={len(play.get('subtitles') or [])} "
        f"calidades={[(q.get('label'), q.get('height')) for q in qualities]}"
    )
    if not qualities:
        return
    first = qualities[0]
    for field in ("url", "urlVps", "urlAudio"):
        value = str(first.get(field) or "")
        if not value:
            continue
        host = urlsplit(value).hostname or ("relativa" if value.startswith("/") else "?")
        print(f"    {field}: host={host} len={len(value)}")
    raw_url = first.get("urlVps") or first.get("url") or ""
    if raw_url.startswith("/"):
        raw_url = "https://cinebetix.com" + raw_url
    if raw_url.startswith("https://"):
        try:
            from curl_cffi import requests as creq
            with creq.Session(impersonate="chrome131") as session:
                r = session.get(
                    raw_url, headers=_headers(cookie), timeout=20, allow_redirects=False, stream=True,
                )
                print(
                    f"    primer salto: http={r.status_code} location_host="
                    f"{urlsplit(r.headers.get('Location') or '').hostname or '-'} "
                    f"content-type={r.headers.get('content-type') or '-'}"
                )
                r.close()
        except Exception as exc:  # noqa: BLE001
            print(f"    primer salto ERROR {type(exc).__name__}: {exc}")


def probe_scrape(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    streams = data.get("streams") or []
    print(f"\n## scrape {path}: {len(streams)} streams")
    seen = []
    for item in streams:
        url = str(item.get("url") or "")
        host = (urlsplit(url).hostname or "").lower()
        if host in ("api-tv.cinebetix.com", "v-mps.crazymaplestudios.com") and url not in seen:
            seen.append(url)
    api_streams = [u for u in seen if "/stream.m3u8" in u]
    print(f"   api-tv streams: {len(api_streams)}; cdn vistos: {len(seen) - len(api_streams)}")
    import requests
    for index, url in enumerate(api_streams[:2]):
        probe(f"scrape stream #{index + 1}", "GET", url)
        try:
            r = requests.get(
                url, headers={"User-Agent": UA, "Referer": "https://cinebetix.com/"},
                timeout=20, allow_redirects=False,
            )
            loc = r.headers.get("Location") or ""
            print(f"  redirect: http={r.status_code} location={redact(loc)[:150]}")
            if loc.startswith("https://v-mps.crazymaplestudios.com/"):
                m = requests.get(loc, headers={"User-Agent": UA, "Referer": "https://cinebetix.com/"}, timeout=20)
                lines = [line.strip() for line in m.text.splitlines() if line.strip()]
                print(
                    f"  cdn m3u8: http={m.status_code} len={len(m.text)} "
                    f"extinf={m.text.count('#EXTINF')} key={'#EXT-X-KEY' in m.text}"
                )
                seg = next((line for line in lines if not line.startswith("#")), "")
                if seg:
                    base = loc.rsplit("/", 1)[0] + "/"
                    s = requests.get(
                        base + seg,
                        headers={"User-Agent": UA, "Referer": "https://cinebetix.com/", "Range": "bytes=0-255"},
                        timeout=20,
                    )
                    raw = s.content[:188]
                    print(
                        f"  primer segmento: http={s.status_code} content-type={s.headers.get('content-type')} "
                        f"sync47={raw[:1] == b'\x47'} id3={raw.startswith(b'ID3')} ftyp={b'ftyp' in raw}"
                    )
        except Exception as exc:  # noqa: BLE001
            print(f"  redirect ERROR {type(exc).__name__}: {exc}")
    found = []
    for item in streams:
        value = str(item.get("foundIn") or "")
        if "/api/dramabx/" in value and value not in found:
            found.append(value)
    for url in found[:2]:
        probe("scrape foundIn", "GET", url)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scrape", help="informe kinora.stream-scrape.v2 con los enlaces capturados")
    args = ap.parse_args()
    load_env()
    from streams import epic_tv
    try:
        cookie = epic_tv.cookie() or ""
    except Exception:  # noqa: BLE001
        cookie = ""
    print(
        f"cookie: {'sí' if cookie else 'no'} ({len(cookie)} B; "
        f"bx_humano={'sí' if 'bx_humano=' in cookie else 'no'})"
    )

    probe("portada", "GET", "https://cinebetix.com/", doc=True)
    probe("vod home", "GET", "https://cinebetix.com/api/vod/home")
    probe("vod home (cookie)", "GET", "https://cinebetix.com/api/vod/home", cookie=cookie)
    probe("vod sources sin cookie", "POST", "https://cinebetix.com/api/vod/sources", body=SOURCES_BODY)
    probe("vod sources con cookie", "POST", "https://cinebetix.com/api/vod/sources", body=SOURCES_BODY, cookie=cookie)
    probe("channels con cookie", "POST", "https://cinebetix.com/api/channels", body={}, cookie=cookie)
    probe("dramabx detail web", "GET", f"https://cinebetix.com/api/dramabx/detail?id={BUILD}")
    probe("dramabx detail api-tv", "GET", f"https://api-tv.cinebetix.com/api/dramabx/detail?id={BUILD}")
    probe("dramabx web.json (cookie)", "GET", "https://cinebetix.com/api/dramabx/web.json", cookie=cookie)
    probe("bfhd humano", "GET", "https://cinebetix.com/api/bfhd/humano")
    probe("api-tv portada", "GET", "https://api-tv.cinebetix.com/")
    probe_bfhd(cookie)
    if args.scrape:
        probe_scrape(args.scrape)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
