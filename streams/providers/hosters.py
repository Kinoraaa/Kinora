"""
Resolvers de hosters (ES/EN) — sin depender de un agregador.

Incluye:
  • StreamWish / Hlswish / Flaswish — carrera de mirrors + packer
  • VidHide / Morencius / Filelions — packer → /stream/.../master.m3u8
  • VOE — ofuscación LUT (César + tabla + doble base64)
  • Detección HLS sin extensión (.jpg segments, format=m3u8-aapl, etc.)
  • Filemoon — attestation ECDSA (esqueleto; necesita challenge vivo)
  • Vidoza, StreamVid, StreamHide, GoodStream, NUpload, WolfStream y Gamovideo
    (portados del resolver de Kino; streamlare ya no existe)

Uso desde embed69 / playlatin / unlimplay:
    from streams.providers.hosters import resolve_hoster_url
    streams = resolve_hoster_url("https://flaswish.com/e/xxxx")
"""
from __future__ import annotations

import base64
import codecs
import json
import re
from html import unescape
from typing import Dict, List, Optional, Sequence
from urllib.parse import urljoin, urlparse

from streams import hoster_gate, http_client
from streams.concurrent_lookup import discovery

_TIMEOUT = 7
# La comprobación del MP4 de FileMoon es opcional: no debe retrasar el HLS.
_MP4_TIMEOUT = 4

# ── Dominios espejo (familia MIRRORS) ─────────────────────────────

STREAMWISH_MIRRORS = (
    # vibuxer/audinifer: destino real de hglink.to; sirven el packer a la VM sin redirigir.
    "vibuxer.com",
    "audinifer.com",
    "flaswish.com",
    "swishsrv.com",
    "streamwish.top",
    "streamwish.to",
    "strwish.com",
    "hglink.to",
    "hlswish.com",
    "swhoi.com",
    "streamwish.site",
)

VIDHIDE_MIRRORS = (
    "morencius.com",
    "vidhide.com",
    "vidhidepro.com",
    "filelions.top",
    "filelions.com",
    "callistanise.com",
    "vidhideplus.com",
)

VOE_MIRRORS = (
    "voe.sx",
    "voe-unblock.com",
    "voeunblock.com",
    "voeun-block.net",
    "voe4k.com",
)
VOE_ALIASES = (*VOE_MIRRORS, "arianathankspecial.com")

FASTREAM_MIRRORS = (
    "fastream.to",
    "fastream.online",
)

HYDRAX_MIRRORS = (
    "hydrax.net",
    "hydrax.to",
    "abyss.to",
    "abysscdn.com",
    "iamcdn.net",
)

UQLOAD_MIRRORS = (
    "uqload.vc",
    "uqload.com",
    "uqload.co",
    "uqload.io",
    "uqload.is",
    "uqload.bz",
    "uqload.net",
)

DOOD_MIRRORS = (
    "dood.to",
    "dood.watch",
    "doodstream.com",
    "dood.la",
    "dood.so",
    "dood.cx",
    "dood.ws",
    "dood.pm",
    "dood.wf",
    "dood.re",
    "dood.yt",
    "ds2play.com",
    "ds2video.com",
    "d0o0d.com",
    "do0od.com",
    "d000d.com",
    "dood.li",
    "dooodster.com",
    "playmogo.com",
)

FILEMOON_MIRRORS = (
    "filemoon.sx",
    "filemoon.to",
    "filemoon.eu",
    "bysekoze.com",
    "kerapoxy.cc",
)
# Dominio del player nuevo (rutas /es|en/<code>/embed y endpoint /stream).
FILEMOON_NEW_HOSTS = ("filemoon.org",)

FEMBED_MIRRORS = (
    "fembed.com",
    "feurl.com",
    "femax20.com",
    "fcdn.stream",
    "dutrag.com",
    "layarkaca21.org",
)

# Familias portadas del resolver de Kino (kino-plugin-kino-resolver).
VIDOZA_MIRRORS = ("vidoza.net", "vidoza.co", "vidoza.org", "videzz.net")
STREAMTAPE_MIRRORS = ("streamtape.com", "streamtape.to", "streamtape.net", "tapecontent.net")

STREAMVID_MIRRORS = ("streamvid.net", "streamvid.cc", "streamvid.co", "vidstreamz.online")

_STREAMHIDE_HOST = "streamhide.to"
STREAMHIDE_MIRRORS = (
    _STREAMHIDE_HOST,
    "streamhide.com",
    "playhide.online",
    "guccihide.com",
    "moviesm4u.com",
    "louishide.com",
    "ahvsh.com",
    "movhide.pro",
)

NUPLOAD_MIRRORS = ("nupload.me", "nupload.my")

# ── Packer (Dean Edwards, sin eval) ───────────────────────────────

_PACKER_RE = re.compile(
    r"eval\(function\(p,a,c,k,e,(?:d|r)\).*?\}\('((?:\\'|[^'])*)',(\d+),(\d+),'((?:\\'|[^'])*)'\.split\('\|'\)",
    re.DOTALL,
)


def _base_n(n: int, base: int) -> str:
    chars = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if n == 0:
        return "0"
    s = ""
    while n:
        s = chars[n % base] + s
        n //= base
    return s


def unpack_packer(html: str) -> str:
    parts: List[str] = []
    for m in _PACKER_RE.finditer(html or ""):
        try:
            payload, a, c, kstr = (
                m.group(1),
                int(m.group(2)),
                int(m.group(3)),
                m.group(4),
            )
            keys = kstr.split("|")
            p = payload
            while c:
                c -= 1
                if c < len(keys) and keys[c]:
                    # lambda: la clave no debe interpretarse como plantilla \1
                    p = re.sub(
                        r"\b" + re.escape(_base_n(c, a)) + r"\b",
                        lambda _m, _k=keys[c]: _k,
                        p,
                    )
            parts.append(p)
        except Exception:
            continue
    return "\n".join(parts)


# ── Detección de streams (sin exigir extensión) ───────────────────

_STREAM_HINTS = (
    ".m3u8",
    ".mp4",
    "format=m3u8",
    "type=hls",
    "mpegurl",
    "/hls2/",
    "/hls3/",
    "/hls4/",
    "/stream/",
    "master.txt",
    "index-v1",
)


def looks_like_stream(url: str) -> bool:
    u = (url or "").lower()
    if not u.startswith("http"):
        return False
    # Demasiado corto o path vacío → basura del packer
    if len(u) < 40:
        return False
    path = u.split("?", 1)[0]
    # Truco .jpg: segmentos TS disfrazados
    if path.endswith((".jpg", ".jpeg", ".png", ".html")):
        return any(h in u for h in ("/hls", "seg-", "segment", "index-", "frag"))
    if ".m3u8" in u or ".mp4" in u or "master.txt" in u:
        return True
    if any(h in u for h in ("/hls2/", "/hls3/", "/hls4/", "format=m3u8", "type=hls")):
        return True
    # /stream/xxx/yyy/master.m3u8 (no solo /stream/)
    if "/stream/" in path and path.count("/") >= 4:
        return True
    return False


def extract_stream_urls(text: str, base: str = "") -> List[str]:
    found: List[str] = []
    seen = set()

    def add(u: str) -> None:
        u = (u or "").replace("\\/", "/").strip().rstrip("\\")
        if not u or u in seen:
            return
        if u.startswith("//"):
            u = "https:" + u
        elif u.startswith("/") and base:
            u = urljoin(base, u)
        if looks_like_stream(u):
            seen.add(u)
            found.append(u)

    for u in re.findall(r"https?://[^\s\"'<>]+", text or ""):
        add(u)
    for m in re.finditer(
        r'["\'](/stream/[^"\']+)["\']', text or "", re.I
    ):
        add(m.group(1))
    for m in re.finditer(
        r'(?:file|src|source|hls[234]?|image)\s*[:=]\s*["\']([^"\']+)',
        text or "",
        re.I,
    ):
        add(m.group(1))
    return found


# ── HTTP helpers ──────────────────────────────────────────────────

def _get(url: str, referer: str = "", *, session=None) -> str:
    headers = {
        "Sec-Fetch-Dest": "iframe",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "cross-site",
    }
    if referer:
        headers["Referer"] = referer
    response = http_client.get(url, headers=headers, timeout=_TIMEOUT, session=session)
    return (response.text or "") if response.status_code == 200 else ""


def _file_code_from_url(url: str) -> Optional[str]:
    # /e/CODE  or /v/CODE  or /embed-CODE.html
    m = re.search(r"/(?:e|v|f|d)/([A-Za-z0-9]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/embed-([A-Za-z0-9]+)", url)
    return m.group(1) if m else None


def _host_family(url: str) -> str:
    h = (urlparse(url).hostname or "").lower()
    if any(h.endswith(m) or h == m for m in STREAMWISH_MIRRORS):
        return "streamwish"
    if any(h.endswith(m) or h == m for m in VIDHIDE_MIRRORS):
        return "vidhide"
    if h == "sendvid.com" or h.endswith(".sendvid.com"):
        return "sendvid"
    if h == "yourupload.com" or h.endswith(".yourupload.com"):
        return "yourupload"
    if any(h == domain or h.endswith("." + domain) for domain in VOE_ALIASES) or "voe" in h:
        return "voe"
    if any(h.endswith(m) or h == m for m in FILEMOON_MIRRORS) or any(
        h == m or h.endswith("." + m) for m in FILEMOON_NEW_HOSTS
    ):
        return "filemoon"
    if any(h.endswith(m) or h == m for m in HYDRAX_MIRRORS) or "hydrax" in h or "abyss" in h:
        return "hydrax"
    if any(h.endswith(m) or h == m for m in FEMBED_MIRRORS) or "fembed" in h or "feurl" in h:
        return "fembed"
    if any(h.endswith(m) or h == m for m in FASTREAM_MIRRORS) or "fastream" in h:
        return "fastream"
    if any(h.endswith(m) or h == m for m in UQLOAD_MIRRORS) or "uqload" in h:
        return "uqload"
    if any(h.endswith(m) or h == m for m in DOOD_MIRRORS) or h.startswith("dood") or "doodstream" in h:
        return "dood"
    if "mp4upload" in h:
        return "mp4upload"
    if "mixdrop" in h or "mxdrop" in h or "mxdcontent" in h:
        return "mixdrop"
    if any(x in h for x in ("luluvdo", "luluvid", "lulustream")):
        return "lulu"
    if "streamtape" in h or any(h == m or h.endswith("." + m) for m in STREAMTAPE_MIRRORS):
        return "streamtape"
    if any(h == m or h.endswith("." + m) for m in VIDOZA_MIRRORS) or "vidoza" in h or "videzz" in h:
        return "vidoza"
    if any(h == m or h.endswith("." + m) for m in STREAMVID_MIRRORS) or "streamvid" in h or "vidstreamz" in h:
        return "streamvid"
    if any(h == m or h.endswith("." + m) for m in STREAMHIDE_MIRRORS) or any(
        x in h for x in ("streamhide", "playhide", "guccihide", "moviesm4u", "louishide", "ahvsh", "movhide")
    ):
        return "streamhide"
    if "goodstream" in h:
        return "goodstream"
    if any(h == m or h.endswith("." + m) for m in NUPLOAD_MIRRORS) or h.startswith("nupload."):
        return "nupload"
    if "wolfstream" in h or "aparat.cam" in h:
        return "wolfstream"
    if "gamovideo" in h:
        return "gamovideo"
    if "vimeos" in h or "vimeus" in h:
        return "vimeos"
    return "generic"


# ── StreamWish: carrera de mirrors + packer ───────────────────────

def resolve_streamwish(url: str, referer: str = "https://embed69.org/") -> List[str]:
    code = _file_code_from_url(url)
    if not code:
        return []
    candidates = [f"https://{m}/e/{code}" for m in STREAMWISH_MIRRORS]

    def try_one(u: str) -> List[str]:
        try:
            # Desde IPs de datacenter (la VM) algunos mirrors responden
            # 302 → vsembed.com/<slug>, un reproductor sin el enlace en el HTML.
            first = http_client.get(
                u, headers={"Referer": referer, "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate",
                            "Sec-Fetch-Site": "cross-site"},
                timeout=_TIMEOUT, allow_redirects=False,
            )
            location = urljoin(u, first.headers.get("location") or "") if 300 <= first.status_code < 400 else ""
            if location:
                from streams.providers.vsembed import is_vsembed, resolve_vsembed

                if is_vsembed(location):
                    return resolve_vsembed(location, referer=u)
                html = _get(location, referer)
            else:
                html = (first.text or "") if first.status_code == 200 else ""
            if len(html) < 800:
                return []
            streams = extract_stream_urls(html, u)
            if streams:
                return streams
            unpacked = unpack_packer(html)
            return extract_stream_urls(unpacked, u) if unpacked else []
        except Exception:
            return []

    return discovery.first(try_one, candidates) or []


# ── VidHide / Morencius: packer → /stream/ ────────────────────────

def resolve_vidhide(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """VidHide / Morencius / Filelions: packer → master.m3u8.

    Los mirrors de Filelions (filelions.top/.com) ya no resuelven DNS desde la
    VM; el mismo código sigue vivo en morencius.com/embed/{code} y
    callistanise.com/embed/{code}. Se prueban el host original y esos mirrors.
    """
    page, inline = _split_referer(url)
    code = _file_code_from_url(page)
    targets = [page]
    if code:
        for host in VIDHIDE_MIRRORS:
            alt = f"https://{host}/embed/{code}"
            if alt not in targets:
                targets.append(alt)
    ref = inline or referer
    for target in targets:
        try:
            html = _get(target, ref)
        except Exception:
            continue
        if not html or len(html) < 500:
            continue
        streams = extract_stream_urls(html, target)
        unpacked = unpack_packer(html)
        blob = html + "\n" + (unpacked or "")
        # claves hls4/hls2 entre comillas (Filelions) que el extractor genérico no ve
        for key in ("hls4", "hls2"):
            for m in re.finditer(
                r'["\']' + key + r'["\']\s*:\s*["\']([^"\']+)["\']',
                blob,
                re.I,
            ):
                candidate = _absolute(m.group(1), target)
                if candidate.startswith("http") and candidate not in streams:
                    streams.append(candidate)
        if unpacked:
            streams.extend(extract_stream_urls(unpacked, target))
            # mirrors del mismo path /stream/...
            for m in re.finditer(r'["\'](/stream/[^"\']+?\.m3u8[^"\']*)["\']', unpacked, re.I):
                path = m.group(1)
                for host in VIDHIDE_MIRRORS:
                    candidate = f"https://{host}{path}"
                    if candidate not in streams:
                        streams.append(candidate)
        streams = list(dict.fromkeys(streams))
        if streams:
            return streams
    return []


# ── VOE LUT deobfuscation ─────────────────────────────────────────
#
# Algoritmo (ecosistema VOE / reportes públicos):
#   1) César letras: mayúsculas -= 52 (mod-ish via chr), minúsculas -= 84
#   2) Borrar substrings de una tabla LUT fija
#   3) base64 decode
#   4) restar 3 a cada byte
#   5) invertir
#   6) base64 decode → JSON con "source" / file
#
# Si el HTML trae otra tabla LUT inline, se usa esa.

_VOE_LUT_DEFAULT = [
    "$$#??", "??$$#", "#$$??", "??#$$",
    "@#@#@", "#@#@#", "!!!", "###",
]


def _voe_caesar(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if 65 <= o <= 90:  # A-Z
            out.append(chr(((o - 65 - 52) % 26) + 65))
        elif 97 <= o <= 122:  # a-z
            out.append(chr(((o - 97 - 84) % 26) + 97))
        else:
            out.append(ch)
    return "".join(out)


def _voe_strip_lut(s: str, lut: Sequence[str]) -> str:
    for token in sorted(lut, key=len, reverse=True):
        if token:
            s = s.replace(token, "")
    return s


def _decode_voe_payload(encoded: str) -> Optional[str]:
    try:
        raw = base64.b64decode(encoded + "===")
        raw = bytes((b - 3) & 0xFF for b in raw)
        raw = raw[::-1]
        text = base64.b64decode(raw + b"===").decode("utf-8", errors="replace")
        return text
    except Exception:
        return None


def voe_deobfuscate(blob: str, lut: Optional[Sequence[str]] = None) -> Optional[str]:
    return _decode_voe_payload(_voe_strip_lut(_voe_caesar(blob), lut or _VOE_LUT_DEFAULT))


_VOE_JSON_SCRIPT = re.compile(
    r"""<script\b[^>]*\btype\s*=\s*["']application/json["'][^>]*>(.*?)</script\s*>""",
    re.I | re.S,
)


def _voe_json_source(html: str) -> Optional[str]:
    for block in _VOE_JSON_SCRIPT.findall(html):
        try:
            entries = json.loads(block)
        except ValueError:
            continue
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, str) or len(entry) > 16_384:
                continue
            encoded = re.sub(r"[^A-Za-z0-9+/=]", "", codecs.decode(entry, "rot_13"))
            try:
                payload = json.loads(_decode_voe_payload(encoded) or "")
            except ValueError:
                continue
            source = payload.get("source") if isinstance(payload, dict) else None
            if isinstance(source, str) and source.startswith("https://") and looks_like_stream(source):
                return source
    return None


_VOE_REDIRECT = re.compile(r"""window\.location\.href\s*=\s*['"](https://[^'"\s]+)['"]""")


def _voe_code_from_url(url: str) -> Optional[str]:
    """Código de archivo de VOE: /e/CODE o el formato nuevo /CODE."""
    code = _file_code_from_url(url)
    if code:
        return code
    segments = [part for part in urlparse(url).path.split("/") if part]
    if not segments:
        return None
    candidate = segments[-1]
    if candidate.lower() in ("embed", "watch"):
        return None
    return candidate if re.fullmatch(r"[A-Za-z0-9]{6,}", candidate) else None


def voe_redirect(html: str, url: str) -> Optional[str]:
    """Destino de la página "Redirecting..." de voe (mismo código de archivo), o None."""
    if not html or len(html) > 5000:
        return None
    match = _VOE_REDIRECT.search(html)
    if not match:
        return None
    target = match.group(1)
    code = _voe_code_from_url(url)
    if code:
        segments = [part for part in urlparse(target).path.split("/") if part]
        if not segments or segments[-1] != code:
            return None
    return target


def resolve_voe(url: str, referer: str = "https://embed69.org/") -> List[str]:
    # Probar mirrors si el host principal 403
    hosts_to_try = [url]
    code = _voe_code_from_url(url)
    if code:
        for m in VOE_MIRRORS:
            alt = f"https://{m}/e/{code}"
            if alt not in hosts_to_try:
                hosts_to_try.append(alt)

    def try_one(u: str) -> List[str]:
        try:
            html = _get(u, referer)
            # voe.sx responde "Redirecting..." y manda por JS a un dominio
            # rotativo (loritrainingstate.com…), que es el que trae el vídeo.
            target = voe_redirect(html, u)
            if target:
                u = target
                html = _get(u, referer)
            # El mirror vivo pide "Confirm you're human": ALTCHA (PoW PBKDF2).
            # Se resuelve en memoria; ningún navegador hace falta para esto.
            if hoster_gate.gate_present(html):
                html = hoster_gate.pass_gate(u, referer) or ""
        except Exception:
            return []
        if len(html) < 500:
            return []
        source = _voe_json_source(html)
        if source:
            return [source]
        # El reproductor también puede incluir un MP4 de demostración en el HTML.
        streams = [
            stream for stream in extract_stream_urls(html, u)
            if urlparse(stream).hostname != "test-videos.co.uk"
        ]
        if streams:
            return streams
        # LUT table inline
        lut = list(_VOE_LUT_DEFAULT)
        m_lut = re.search(r"(?:lut|LUT)\s*[=:]\s*(\[[^\]]+\])", html)
        if m_lut:
            try:
                lut = json.loads(m_lut.group(1).replace("'", '"'))
            except Exception:
                pass
        # blobs base64 largos
        for m in re.finditer(
            r'["\']([A-Za-z0-9+/=]{60,})["\']', html
        ):
            blob = m.group(1)
            dec = voe_deobfuscate(blob, lut)
            if not dec:
                continue
            streams = extract_stream_urls(dec, u)
            if streams:
                return streams
            # JSON source
            try:
                data = json.loads(dec)
                for key in ("source", "file", "src", "direct_access_url"):
                    val = data.get(key) if isinstance(data, dict) else None
                    if isinstance(val, str) and val.startswith("http"):
                        return [val]
            except Exception:
                if "http" in dec and ".m3u8" in dec:
                    streams = extract_stream_urls(dec, u)
                    if streams:
                        return streams
        unpacked = unpack_packer(html)
        if unpacked:
            streams = extract_stream_urls(unpacked, u)
            if streams:
                return streams
        return []

    return discovery.first(try_one, hosts_to_try) or []


# ── Filemoon ────────────────────────────────────────────────────

def _filemoon_api_hosts(url: str) -> List[str]:
    host = (urlparse(url).hostname or "").lower()
    hosts = [host] if host else []
    hosts.extend(mirror for mirror in FILEMOON_MIRRORS if mirror != host)
    return hosts


def _filemoon_api(url: str, code: str) -> List[str]:
    """API del player nuevo: `sources` cifradas dentro de `playback`."""
    for host in _filemoon_api_hosts(url):
        page = f"https://{host}/e/{code}"
        try:
            response = http_client.get(
                f"https://{host}/api/videos/{code}",
                headers={"Accept": "application/json", "Referer": page},
                timeout=_TIMEOUT,
            )
        except Exception:
            continue
        if response.status_code != 200:
            continue
        try:
            data = response.json()
        except (ValueError, AttributeError):
            continue
        sources = hoster_gate.decrypt_filemoon((data or {}).get("playback") or {})
        streams = [str(source.get("url") or "") for source in sources]
        streams = [stream for stream in streams if stream.startswith("http")]
        if streams:
            return list(dict.fromkeys(streams))
    return []


def _filemoon_html(url: str, referer: str) -> List[str]:
    try:
        html = _get(url, referer)
    except Exception:
        return []
    streams = extract_stream_urls(html, url)
    if streams:
        return streams
    unpacked = unpack_packer(html)
    if unpacked:
        streams = extract_stream_urls(unpacked, url)
        if streams:
            return streams
    return []


def filemoon_mp4(url: str) -> str:
    """Variante MP4 del mismo manifiesto: `/hls2/` → `/download/`, `.m3u8` → `.mp4`.

    Truco del player de FileMoon: el token vale para las dos rutas y el MP4 sirve
    en players que no abren HLS. Cada CDN decide si lo permite; si responde 403
    no se añade.
    """
    if "/hls2/" not in url or ".m3u8" not in url:
        return ""
    base, _, query = url.partition("?")
    mp4 = base.replace("/hls2/", "/download/", 1).replace(".m3u8", ".mp4")
    return f"{mp4}?{query}" if query else mp4


def _filemoon_mp4_ok(url: str) -> bool:
    try:
        response = http_client.head(
            url, headers={"Referer": "https://filemoon.sx/"}, timeout=_MP4_TIMEOUT
        )
    except Exception:
        return False
    return response.status_code == 200


def _with_filemoon_mp4(streams: List[str]) -> List[str]:
    """HLS primero y el MP4 al final: último candidato del player."""
    out = list(streams)
    alt = filemoon_mp4(out[0]) if out else ""
    if alt and alt not in out and _filemoon_mp4_ok(alt):
        out.append(alt)
    return out


def streamtape_url(html: str) -> str:
    """Enlace directo del embed de Streamtape.

    El player esconde la URL en `id="robotlink"`, partida en trozos de JS. La
    parte útil aparece repetida y lleva `ip=`, así que se toma ese trozo tal
    cual y se le antepone `/get_video?`. Si el mirror ya sirve el enlace armado,
    se usa el texto del propio `robotlink`.
    """
    text = unescape(html or "")
    found = re.findall(r"id=[^']*", text)
    for previous, current in zip(found, found[1:]):
        if previous == current and "ip=" in current:
            return "https://streamtape.com/get_video?" + current
    match = re.search(r"id=[\"']robotlink[\"'][^>]*>([^<]+)<", text)
    if match:
        link = match.group(1).strip()
        if link.startswith("//"):
            return "https:" + link
        if link.startswith("http"):
            return link
    return ""


def resolve_streamtape(url: str, referer: str = "") -> List[str]:
    """Embed `/e/<code>` → MP4 directo de `get_video`.

    El CDN exige el Referer del propio embed; el token caduca pronto, así que el
    enlace se pide justo antes de devolverlo.
    """
    try:
        html = _get(url, referer or url)
    except Exception:
        return []
    direct = streamtape_url(html)
    return [direct] if direct else []


def _filemoon_code_from_url(url: str) -> Optional[str]:
    """Código de Filemoon: /e/CODE, /embed-CODE o el formato nuevo /es|en/CODE/embed."""
    code = _file_code_from_url(url)
    if code:
        return code
    segments = [part for part in urlparse(url).path.split("/") if part]
    if not segments:
        return None
    if segments[-1].lower() in ("embed", "watch") and len(segments) >= 2:
        candidate = segments[-2]
    else:
        candidate = segments[-1]
    return candidate if re.fullmatch(r"[A-Za-z0-9]{6,}", candidate) else None


def _filemoon_page_stream(url: str, code: str) -> List[str]:
    """Player nuevo (filemoon.org): el HTML trae `data-hls-url` y `/stream?hls=1`
    entrega el manifiesto HLS (solo exige UA/Referer, sin cookies)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return []
    pages: List[str] = []
    if parsed.path.lower().endswith("/embed"):
        pages.append(url)
    for lang in ("es", "en"):
        candidate = f"https://{host}/{lang}/{code}/embed"
        if candidate not in pages:
            pages.append(candidate)
    for page in pages:
        try:
            html = _get(page, f"https://{host}/")
        except Exception:
            continue
        if not html:
            continue
        hls_url = ""
        match = re.search(r"""data-hls-url=["']([^"']+)["']""", html, re.I)
        if match:
            hls_url = unescape(match.group(1))
        if not hls_url:
            quality = re.search(r"""data-quality-sources=['"]([^'"]+)['"]""", html, re.I)
            if quality:
                try:
                    sources = json.loads(unescape(quality.group(1)))
                except (ValueError, TypeError):
                    sources = []
                for source in sources or []:
                    candidate = str((source or {}).get("url") or "")
                    if candidate.startswith("https://"):
                        hls_url = candidate
                        break
        if not hls_url:
            continue
        try:
            response = http_client.get(
                hls_url,
                headers={"Accept": "*/*", "Referer": page},
                timeout=_TIMEOUT,
            )
        except Exception:
            continue
        body = (response.text or "").lstrip() if response.status_code == 200 else ""
        if body.startswith("#EXTM3U"):
            return [hls_url]
    return []


def resolve_filemoon(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """Filemoon: SPA + /api/videos/{code} con las fuentes cifradas (AES-256-GCM).

    Desde 2026 el embed sirve un HTML de Vite sin nada del vídeo: el player pide
    el JSON y descifra `playback` en el navegador. El HTML viejo (packer) queda
    como respaldo para los mirrors que todavía lo usan. En filemoon.org las
    rutas nuevas (/es|en/<code>/embed) publican `data-hls-url` y /stream?hls=1.
    """
    code = _filemoon_code_from_url(url)
    if code:
        host = (urlparse(url).hostname or "").lower()
        path = (urlparse(url).path or "").lower()
        new_embed = any(host == m or host.endswith("." + m) for m in FILEMOON_NEW_HOSTS) or path.endswith(
            ("/embed", "/watch")
        )
        if new_embed:
            streams = _filemoon_page_stream(url, code)
            if streams:
                return _with_filemoon_mp4(streams)
        streams = _filemoon_api(url, code)
        if streams:
            return _with_filemoon_mp4(streams)
        if not new_embed:
            streams = _filemoon_page_stream(url, code)
            if streams:
                return _with_filemoon_mp4(streams)
    return _filemoon_html(url, referer)


def resolve_fembed(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """Extractor para familia fembed/feurl vía endpoint /api/source/{code}."""
    code = _file_code_from_url(url)
    if not code:
        return []
    parsed = urlparse(url)
    host = parsed.netloc or "fembed.com"
    api_url = f"{parsed.scheme or 'https'}://{host}/api/source/{code}"
    try:
        r = http_client.post(
            api_url,
            headers={"Referer": url, "X-Requested-With": "XMLHttpRequest"},
            data={"r": referer, "d": host},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            j = r.json()
            if j.get("success") and j.get("data"):
                streams = []
                for item in j["data"]:
                    file_u = item.get("file")
                    if file_u:
                        streams.append(file_u)
                if streams:
                    return streams
    except Exception:
        pass
    return []


# ── Dispatcher ────────────────────────────────────────────────────

def resolve_fastream(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """Fastream (familia xupload/jwplayer + packer) → master.m3u8."""
    try:
        html = _get(url, referer)
    except Exception:
        return []
    streams = extract_stream_urls(html, url)
    unpacked = unpack_packer(html)
    if unpacked:
        streams.extend(extract_stream_urls(unpacked, url))
    # file:"https://sXX.fastream.to/hls2/..."
    for m in re.finditer(
        r'(?:file|src)\s*:\s*["\'](https?://[^"\']+\.m3u8[^"\']*)["\']',
        html + "\n" + (unpacked or ""),
        re.I,
    ):
        streams.append(m.group(1).replace("\\/", "/"))
    return list(dict.fromkeys(streams))



def resolve_uqload(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """Uqload: JW8 con sources:[{file:"…master.m3u8"}] dentro de un packer.

    El player viejo traía `sources:["https://….mp4"]` en claro; desde 2026 el
    setup va empaquetado (Dean Edwards) y devuelve un HLS `…_n/master.m3u8`
    con token en la query. Hay que desempacar antes de buscar, y probar la URL
    dada antes que los mirrors (7 mirrors en serie costaban ~12 s).
    """
    code = _file_code_from_url(url)
    hosts = [url]
    if code:
        for m in UQLOAD_MIRRORS:
            hosts.append(f"https://{m}/embed-{code}.html")
    for u in list(dict.fromkeys(hosts)):
        try:
            html = _get(u, referer)
        except Exception:
            continue
        if len(html) < 200 or "restricted" in html.lower():
            continue
        unpacked = unpack_packer(html) or ""
        for blob in (html, unpacked):
            if not blob:
                continue
            m = re.search(
                r'sources:\s*\[\s*(?:\{\s*)?file\s*:\s*["\'](https?://[^"\']+)["\']',
                blob,
                re.I,
            )
            if m:
                return [m.group(1).replace("\\/", "/")]
            m = re.search(r'sources:\s*\[\s*["\'](https?://[^"\']+)["\']', blob, re.I)
            if m:
                return [m.group(1).replace("\\/", "/")]
            streams = extract_stream_urls(blob, u)
            if streams:
                return streams
    return []


def _dood_wall(html: str) -> bool:
    """¿dood devolvió el cascarón con Turnstile en vez del player?"""
    low = (html or "").lower()
    return "turnstile" in low and "/pass_md5" not in low


def resolve_dood(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """DoodStream: /pass_md5/{hash} + token → mp4.

    El embed suele redirigir a otro dominio de la familia (playmogo.com,
    doodstream.com…): el `/pass_md5` y el prefijo del vídeo se piden a ESE host,
    no al de la URL original. Pedirlos al host original devolvía la página
    HTML en vez del prefijo y el hoster moría como «last_status=200».
    """
    import random
    import string as _string
    import time as _time

    code = _file_code_from_url(url)
    pages = [url]
    if code:
        for mirror in DOOD_MIRRORS:
            alt = f"https://{mirror}/e/{code}"
            if alt not in pages:
                pages.append(alt)
    walls = 0
    for page in pages:
        body = ""
        token = ""
        try:
            with http_client.session() as session:
                headers = {
                    "Sec-Fetch-Dest": "iframe",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Site": "cross-site",
                }
                if referer:
                    headers["Referer"] = referer
                response = http_client.get(page, headers=headers, timeout=_TIMEOUT, session=session)
                if response.status_code != 200:
                    continue
                landed = str(getattr(response, "url", "") or page)
                html = response.text or ""
                if len(html) < 500 or "just a moment" in html.lower():
                    continue
                match = re.search(r"(/pass_md5/[^\s\"']+)", html)
                if not match:
                    streams = extract_stream_urls(html, landed)
                    if streams:
                        return streams
                    # IP de datacenter: dood sirve el cascarón del player y pide
                    # Turnstile antes de soltar /pass_md5. Todos los mirrors
                    # comparten el muro, así que no se prueban los 18.
                    if _dood_wall(html):
                        walls += 1
                        if walls >= 2:
                            print("[DOOD] muro Turnstile sin pass_md5 (IP marcada)", flush=True)
                            return []
                    continue
                token_m = re.search(r"[?&]token=([a-zA-Z0-9]+)", html) or re.search(
                    r"token\"?\s*[:=]\s*\"?([a-zA-Z0-9]{8,})", html,
                )
                token = token_m.group(1) if token_m else ""
                parsed = urlparse(landed)
                base = f"{parsed.scheme}://{parsed.netloc}"
                prefix = http_client.get(
                    base + match.group(1).replace("&amp;", "&"),
                    headers={"Referer": landed, "Accept": "*/*", "Sec-Fetch-Dest": "empty"},
                    timeout=_TIMEOUT,
                    session=session,
                )
                body = (prefix.text or "").strip() if prefix.status_code == 200 else ""
        except Exception:
            continue
        if not body.startswith("http") or "<" in body[:20]:
            continue
        # dood appends 10 random chars al prefijo; el token va en la query.
        suffix = "".join(random.choice(_string.ascii_letters + _string.digits) for _ in range(10))
        final = body + suffix
        if token:
            separator = "&" if "?" in final else "?"
            final = f"{final}{separator}token={token}&expiry={int(_time.time() * 1000)}"
        return [final]
    return []



def resolve_mp4upload(url: str, referer: str = "https://www.mp4upload.com/") -> List[str]:
    """Embed mp4upload -> URL directa video.mp4."""
    try:
        html = _get(url, "https://www.mp4upload.com/")
    except Exception:
        return []
    streams: List[str] = []
    for m in re.finditer(
        r'["\'](https?://[^"\']*mp4upload\.com[^"\']*video\.mp4[^"\']*)["\']',
        html,
        re.I,
    ):
        streams.append(m.group(1).replace("\\/", "/"))
    for m in re.finditer(
        r'(?:src|file|source)\s*[:=]\s*["\'](https?://[^"\']+\.mp4[^"\']*)["\']',
        html,
        re.I,
    ):
        u = m.group(1).replace("\\/", "/")
        if "mp4upload" in u.lower():
            streams.append(u)
    streams.extend(extract_stream_urls(html, url))
    clean: List[str] = []
    for s in streams:
        low = s.lower().split("?")[0]
        if any(x in low for x in (".css", ".js", ".json", ".png", ".jpg", ".svg", ".swf")):
            continue
        if s not in clean:
            clean.append(s)
    return clean


def resolve_mixdrop(url: str, referer: str = "https://mixdrop.ag/") -> List[str]:
    try:
        html = _get(url, referer)
    except Exception:
        return []
    streams = extract_stream_urls(html, url)
    unpacked = unpack_packer(html)
    blob = html + "\n" + (unpacked or "")
    if unpacked:
        streams.extend(extract_stream_urls(unpacked, url))
    for m in re.finditer(
        r'(?:wurl|file|src)\s*[:=]\s*["\'](//[^"\']+|https?://[^"\']+)["\']',
        blob,
        re.I,
    ):
        u = m.group(1)
        if u.startswith("//"):
            u = "https:" + u
        if any(x in u.lower() for x in (".mp4", ".m3u8", "mxdcontent", "mixdrop")):
            streams.append(u)
    return list(dict.fromkeys(streams))


# luluvdo.com / luluvid.com ya no resuelven DNS; el mismo código de archivo
# sigue vivo en lulustream.com.
_LULU_MIRROR = "lulustream.com"


def resolve_lulu(url: str, referer: str = "https://luluvdo.com/") -> List[str]:
    targets = [url]
    host = (urlparse(url).hostname or "").lower()
    if host != _LULU_MIRROR:
        targets.append(urlparse(url)._replace(netloc=_LULU_MIRROR).geturl())
    for target in targets:
        try:
            html = _get(target, referer)
        except Exception:
            continue
        streams = extract_stream_urls(html, target)
        unpacked = unpack_packer(html)
        if unpacked:
            streams.extend(extract_stream_urls(unpacked, target))
        if streams:
            return list(dict.fromkeys(streams))
    return []



def resolve_hydrax(url: str, referer: str = "") -> List[str]:
    """Hydrax / Abyss.to: decodifica Base64 de `PLAYER(atob("..."))`.

    El embed antiguo publica un JSON en Base64 con `domain`, `id` y `sources`
    (sd/hd/fullHd). El MP4 se sirve en `https://{domain}/{prefix}{id}` con
    prefijos "", "www" y "whw" para 360p, 720p y 1080p. Devuelve todos los
    candidatos para que el validador elija el que responde.
    """
    page, inline = _split_referer(url)
    try:
        html = _get(page, inline or referer or page)
    except Exception:
        return []
    if not html:
        return []
    streams: List[str] = []
    for m in re.finditer(r'PLAYER\(atob\(\s*["\']([^"\']+)', html):
        try:
            raw = base64.b64decode(m.group(1) + "===").decode("utf-8", "replace")
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        domain = str(data.get("domain") or "").strip().strip("/")
        vid = str(data.get("id") or data.get("vid") or "").strip()
        if not domain or not vid:
            continue
        sources = data.get("sources") if isinstance(data.get("sources"), list) else []
        for key, prefix in (("fullHd", "whw"), ("hd", "www"), ("sd", "")):
            if not sources or key in sources:
                candidate = f"https://{domain}/{prefix}{vid}"
                if candidate not in streams:
                    streams.append(candidate)
    streams.extend(extract_stream_urls(html, page))
    return list(dict.fromkeys(streams))


# ── Hosters portados del resolver de Kino ────────────────────────

def _split_referer(url: str) -> tuple:
    """`page|referer`: algunos embeds pasan el Referer dentro de la URL."""
    page, _, inline = (url or "").partition("|")
    return page, inline


def _absolute(url: str, base: str) -> str:
    url = (url or "").replace("\\/", "/").strip()
    if url.startswith("//"):
        return "https:" + url
    return urljoin(base, url) if base else url


def resolve_vidoza(url: str, referer: str = "https://vidoza.net/") -> List[str]:
    """Embed vidoza/videzz → mp4 de cada calidad (la mejor primero)."""
    page = (url or "").replace("%7B", "").replace("%7D", "")
    try:
        html = _get(page, referer)
    except Exception:
        return []
    if not html or re.search(r"Page not found|File was deleted", html, re.I):
        return []
    streams: List[str] = []
    block = re.search(r"sourcesCode\s*:\s*(\[\{.*?\}\])", html, re.S)
    if block:
        blob = re.sub(r'([{,]\s*)(src|file|type|label|res)\s*:', r'\1"\2":', block.group(1))
        try:
            for entry in json.loads(blob):
                if not isinstance(entry, dict):
                    continue
                source = entry.get("src") or entry.get("file")
                if isinstance(source, str) and looks_like_stream(source):
                    streams.append(source.replace("\\/", "/"))
        except ValueError:
            streams = []
    if not streams:
        streams = extract_stream_urls(html, page)
    # El host publica de menor a mayor calidad; el reproductor quiere la mejor.
    return list(dict.fromkeys(reversed(streams)))


def resolve_streamvid(url: str, referer: str = "") -> List[str]:
    """familia streamvid/vidstreamz: `src:"…"` tras el packer."""
    page, inline = _split_referer(url)
    try:
        html = _get(page, inline or referer)
    except Exception:
        return []
    if not html or re.search(r"<title>\s*Not Found", html, re.I):
        return []
    streams: List[str] = []
    for text in (html, unpack_packer(html)):
        if not text:
            continue
        for candidate in re.findall(r'src\s*:\s*"([^"]+)"', text):
            candidate = _absolute(candidate, page)
            if looks_like_stream(candidate) and candidate not in streams:
                streams.append(candidate)
        if streams:
            break
    return streams


def resolve_streamhide(url: str, referer: str = "") -> List[str]:
    """familia streamhide (playhide, guccihide…): `sources: [{file:"…"}]`."""
    page, inline = _split_referer(url)
    parsed = urlparse(page)
    if (parsed.hostname or "").lower() in STREAMHIDE_MIRRORS[1:]:
        page = parsed._replace(netloc=_STREAMHIDE_HOST).geturl()
    try:
        html = _get(page, inline or referer)
    except Exception:
        return []
    if not html or re.search(r"Not Found|File was deleted|is no longer available", html, re.I):
        return []
    match = re.search(r'sources:\s*\[\{file:"([^"]+)"', html)
    if not match:
        match = re.search(r'file:"([^"]+)"', unpack_packer(html) or "")
    if match:
        return [_absolute(match.group(1), page)]
    return extract_stream_urls(html, page)


def resolve_goodstream(url: str, referer: str = "https://goodstream.one/") -> List[str]:
    """goodstream: el embed sirve `file: "…m3u8"` (a veces tras el packer)."""
    page, inline = _split_referer(url)
    try:
        html = _get(page, inline or referer)
    except Exception:
        return []
    if not html or re.search(
        r"File (is )?(no longer available|not found|was deleted|has been deleted)|Error 404",
        html,
        re.I,
    ):
        return []
    for text in (html, unpack_packer(html)):
        match = re.search(r'\bfile\s*:\s*"([^"]+\.m3u8[^"]*)"', text or "")
        if match:
            return [_absolute(match.group(1), page)]
    return []


def resolve_nupload(url: str, referer: str = "") -> List[str]:
    """nupload.me/.my: el embed arma la ruta con un array base64 y `sesz`."""
    page, inline = _split_referer(url)
    parsed = urlparse(page)
    if not parsed.scheme or not parsed.netloc:
        return []
    origin = f"{parsed.scheme}://{parsed.netloc}"
    try:
        html = _get(page, inline or referer or origin + "/")
    except Exception:
        return []
    name_match = re.search(
        r"([A-Za-z]+)\.forEach\s*\(\s*function\s+\w+\s*\(value\)\s*\{[^}]*atob", html
    )
    if not name_match:
        return []
    name = name_match.group(1)
    offset_match = re.search(re.escape(name) + r"\.forEach[^-]+-\s*(\d+)", html)
    list_match = re.search(r"var\s+" + re.escape(name) + r"\s*=\s*(\[[^\]]+\])", html)
    sesz_match = re.search(r'var sesz\s*=\s*"([^"]+)"', html)
    if not (offset_match and list_match and sesz_match):
        return []
    path = ""
    try:
        offset = int(offset_match.group(1))
        for piece in re.findall(r'"([^"]+)"', list_match.group(1)):
            digits = re.sub(r"\D", "", base64.b64decode(piece + "===").decode("utf-8", "replace"))
            path += chr(int(digits) - offset)
    except (ValueError, TypeError, UnicodeDecodeError):
        return []
    if not path:
        return []
    return [_absolute(path + "?s=" + sesz_match.group(1), origin + "/")]


def resolve_wolfstream(url: str, referer: str = "") -> List[str]:
    """wolfstream/aparat.cam: `{file:"…"}` o `file:"…m3u8…"`."""
    page, inline = _split_referer(url)
    try:
        html = _get(page, inline or referer or page)
    except Exception:
        return []
    if not html or re.search(r"File (was deleted|not found|is no longer)|404 Not Found", html, re.I):
        return []
    match = re.search(r'\{file:"([^"]+)"\}', html) or re.search(r'file:"([^"]+\.m3u8[^"]*)"', html)
    if not match:
        match = re.search(r'file:"([^"]+\.m3u8[^"]*)"', unpack_packer(html) or "")
    streams = extract_stream_urls(html, page)
    if match:
        streams.insert(0, _absolute(match.group(1), page))
    return list(dict.fromkeys(streams))


def resolve_gamovideo(url: str, referer: str = "https://gamovideo.com/") -> List[str]:
    """gamovideo: `file: "…"` tras el packer; usa su propio Referer."""
    page, inline = _split_referer(url)
    try:
        html = _get(page, inline or referer)
    except Exception:
        return []
    if not html:
        return []
    for text in (unpack_packer(html), html):
        match = re.search(r'file:\s*"([^"]+)"', text or "")
        if match:
            return [_absolute(match.group(1), page)]
    return extract_stream_urls(html, page)


_NETU_HOSTS = ("hqq.tv", "hqq.to", "hqq.ac", "netu.tv", "netu.ac", "waaw.tv", "waaw.to", "waaw1.tv")
_VIMEOS_EMBED_RE = re.compile(r"https?://(?:www\.)?vimeos\.net/embed-[A-Za-z0-9]+\.html[^\"'\s<>]*", re.I)
_VIMEOS_M3U8_RE = re.compile(r'https?://[^"\'\s<>\\]+\.m3u8[^"\'\s<>\\]*', re.I)


def _vimeos_streams(html: str) -> List[str]:
    text = unescape((html or "").replace("\\/", "/").replace('\\"', '"'))
    found: List[str] = []
    for match in _VIMEOS_M3U8_RE.finditer(text):
        url = match.group(0).rstrip('\\').rstrip('\",;')
        if url.startswith("http") and url not in found:
            found.append(url)
    return found


def _vimeos_grant(html: str) -> Dict[str, str]:
    text = unescape((html or "").replace("\\/", "/").replace('\\"', '"'))
    match = re.search(r'"credential"\s*:\s*"([0-9a-f]{64})"', text, re.I)
    return {"X-XVS-Playback": match.group(1)} if match else {}


def _vimeos_form(html: str):
    form = re.search(r'<form[^>]*id=["\']playback["\'][^>]*>.*?</form>', html or "", re.I | re.S)
    if not form:
        return "", {}
    block = form.group(0)
    action = re.search(r'<form[^>]*\baction=["\']([^"\']+)["\']', block, re.I)
    if not action:
        return "", {}
    data = {}
    for tag in re.findall(r"<input\b[^>]*>", block, re.I):
        name = re.search(r'\bname=["\']([^"\']+)["\']', tag, re.I)
        if not name:
            continue
        value = re.search(r'\bvalue=["\']([^"\']*)["\']', tag, re.I)
        data[name.group(1)] = unescape(value.group(1)) if value else ""
    return unescape(action.group(1)), data


def resolve_vimeos_source(
    url: str, referer: str = "https://videoapi.la/"
) -> tuple[List[str], Dict[str, str]]:
    """Vimeos/Vimeus: POST de proof-of-work + credencial para el CDN.

    El HTML inicial trae un formulario `playback` (pg_challenge); al enviarlo
    devuelve el player con el m3u8 firmado y `pgRuntimeGrant.credential`. Esa
    credencial viaja como cabecera `X-XVS-Playback` en cada petición al CDN.
    """
    from streams import guarded_requests as requests_g

    def once(sess, target: str, page_ref: str):
        try:
            response = sess.get(target, headers={"Referer": page_ref}, timeout=12)
        except Exception:
            return [], {}
        html = response.text or ""
        streams = _vimeos_streams(html)
        if streams:
            return streams, _vimeos_grant(html)
        embed = _VIMEOS_EMBED_RE.search(html)
        if embed and embed.group(0) != target:
            nested, headers = once(sess, embed.group(0), target)
            if nested:
                return nested, headers
        action, data = _vimeos_form(html)
        if not action or not data:
            return [], {}
        final = urljoin(str(getattr(response, "url", "") or target), action)
        try:
            posted = sess.post(
                final, data=data,
                headers={"Referer": str(getattr(response, "url", "") or target), "Origin": "https://vimeos.net"},
                timeout=12,
            )
        except Exception:
            return [], {}
        posted_html = posted.text or ""
        return _vimeos_streams(posted_html), _vimeos_grant(posted_html)

    try:
        with requests_g.Session() as sess:
            sess.headers.update(http_client.browser_headers(Referer=referer))
            return once(sess, url, referer)
    except Exception:
        return [], {}


def resolve_vimeos(url: str, referer: str = "https://videoapi.la/") -> List[str]:
    return resolve_vimeos_source(url, referer)[0]


def resolve_sendvid(url: str, referer: str = "https://sendvid.com/") -> List[str]:
    """SendVid: el embed publica el MP4 firmado en `<source>` y `video_source`."""
    page, inline = _split_referer(url)
    code_match = re.search(r"/embed/([A-Za-z0-9]+)", page)
    code = code_match.group(1) if code_match else None
    target = f"https://sendvid.com/embed/{code}" if code else page
    try:
        html = _get(target, inline or referer or "https://sendvid.com/")
    except Exception:
        return []
    if not html:
        return []
    streams: List[str] = []
    patterns = (
        r'<source[^>]+src=["\']([^"\']+)["\']',
        r'<meta[^>]+property=["\']og:video(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:video',
        r'video_source\s*=\s*["\']([^"\']+)["\']',
    )
    for pattern in patterns:
        for match in re.finditer(pattern, html, re.I):
            candidate = unescape(match.group(1)).replace("\\/", "/").strip()
            if candidate.startswith("//"):
                candidate = "https:" + candidate
            low = candidate.lower()
            if not candidate.startswith("http"):
                continue
            if ".mp4" not in low and ".m3u8" not in low:
                continue
            if candidate not in streams:
                streams.append(candidate)
    return streams


def resolve_yourupload(url: str, referer: str = "https://www.yourupload.com/") -> List[str]:
    """YourUpload: el embed trae `og:video` y `jwplayerOptions.file` (vidcache)."""
    page, inline = _split_referer(url)
    try:
        html = _get(page, inline or referer)
    except Exception:
        return []
    if not html:
        return []
    streams: List[str] = []
    patterns = (
        r'<meta[^>]+property=["\']og:video(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:video',
        r'\bfile\s*:\s*["\']([^"\']+)["\']',
        r'<source[^>]+src=["\']([^"\']+)["\']',
    )
    for pattern in patterns:
        for match in re.finditer(pattern, html, re.I):
            candidate = unescape(match.group(1)).replace("\\/", "/").strip()
            if candidate.startswith("//"):
                candidate = "https:" + candidate
            low = candidate.lower()
            if not candidate.startswith("http"):
                continue
            if "novideo.mp4" in low:
                continue
            if ".mp4" not in low and ".m3u8" not in low and "vidcache.net" not in low:
                continue
            if candidate not in streams:
                streams.append(candidate)
    return streams


def resolve_hoster_url(
    url: str, referer: str = "https://embed69.org/"

) -> List[str]:

    """Resuelve una URL de embed de hoster a lista de m3u8/mp4."""

    if not url or not url.startswith("http"):
        return []
    from streams.providers.hosters_scrape_extra import PELISSER_HOST, https_url, resolve_oafsuwb, resolve_pelisser_proxy

    parsed = https_url(url)
    if parsed and parsed.hostname == PELISSER_HOST:
        return resolve_pelisser_proxy(url, referer)
    if parsed and parsed.hostname in ("oafsuwb.com", "vidara.to", "www.oafsuwb.com", "www.vidara.to"):
        return resolve_oafsuwb(url, referer)
    from streams.providers.vsembed import is_vsembed, resolve_vsembed

    if is_vsembed(url):
        return resolve_vsembed(url, referer)
    family = _host_family(url)
    if family == "vimeos":
        return resolve_vimeos(url, referer)
    if family == "streamwish":
        return resolve_streamwish(url, referer)
    if family == "vidhide":
        return resolve_vidhide(url, referer)
    if family == "sendvid":
        return resolve_sendvid(url, referer)
    if family == "yourupload":
        return resolve_yourupload(url, referer)
    if family == "voe":
        return resolve_voe(url, referer)
    if family == "filemoon":
        return resolve_filemoon(url, referer)
    if family == "hydrax":
        return resolve_hydrax(url, referer)
    if family == "fembed":
        return resolve_fembed(url, referer)
    if family == "fastream":
        return resolve_fastream(url, referer)
    if family == "uqload":
        return resolve_uqload(url, referer)
    if family == "dood":
        return resolve_dood(url, referer)
    if family == "mp4upload":
        return resolve_mp4upload(url, referer)
    if family == "mixdrop":
        return resolve_mixdrop(url, referer)
    if family == "lulu":
        return resolve_lulu(url, referer)
    if family == "streamtape":
        return resolve_streamtape(url, referer)
    if family == "vidoza":
        # vidoza no usa el Referer del sitio: firma su propio embed.
        return resolve_vidoza(url)
    if family == "streamvid":
        return resolve_streamvid(url, referer)
    if family == "streamhide":
        return resolve_streamhide(url, referer)
    if family == "goodstream":
        return resolve_goodstream(url, referer)
    if family == "nupload":
        return resolve_nupload(url, referer)
    if family == "wolfstream":
        return resolve_wolfstream(url, referer)
    if family == "gamovideo":
        # gamovideo exige su propio Referer, no el de la página que lo embebe.
        return resolve_gamovideo(url)
    # netu/hqq: la página trae un m3u8 señuelo fijo (caducado en 2020 y atado a
    # otra IP) y el real exige su reproductor JS. El genérico lo daba por bueno
    # y la validación perdía tiempo con un enlace que nunca reproduce.
    if parsed and (parsed.hostname or "").lower().removeprefix("www.") in _NETU_HOSTS:
        return []
    # genérico: GET + packer
    try:
        html = _get(url, referer)
    except Exception:
        return []
    streams = extract_stream_urls(html, url)
    unpacked = unpack_packer(html)
    if unpacked:
        streams.extend(extract_stream_urls(unpacked, url))
    return list(dict.fromkeys(streams))


def resolve_hoster_source(url: str, referer: str = "https://embed69.org/") -> tuple[List[str], Dict[str, str]]:
    """Como resolve_hoster_url, pero conserva las cabeceras que exige el CDN."""
    if _host_family(url) == "vimeos":
        return resolve_vimeos_source(url, referer)
    return resolve_hoster_url(url, referer), {}


def resolve_embeds_ex(embeds, *, referer: str, accept=None):
    """Fuentes del primer embed que resuelve + sus cabeceras de origen."""
    def try_embed(url):
        try:
            streams, headers = resolve_hoster_source(url, referer=referer)
        except Exception:
            return None
        streams = list(dict.fromkeys(
            source for source in streams or []
            if source and source.startswith("http") and (accept is None or accept(source))
        ))
        return (streams, headers) if streams else None

    return discovery.first(try_embed, dict.fromkeys(embeds)) or ([], {})


def resolve_embeds(embeds, *, referer: str, accept=None) -> List[str]:
    """Devuelve las fuentes del primer embed que resuelve."""
    return resolve_embeds_ex(embeds, referer=referer, accept=accept)[0]


# ── Truco .jpg en playlists HLS ───────────────────────────────────
#
# Algunos CDN sirven segmentos MPEG-TS con extensión .jpg para
# esquivar reglas de caché/vídeo. El proxy HLS no debe filtrarlos.
# Usar looks_like_stream() / rewrite que preserve cualquier URI del
# manifiesto, no solo *.ts / *.m3u8.

_SEG_EXT_OK = re.compile(
    r"\.(ts|m4s|mp4|jpg|jpeg|png|html|txt)(\?|$)",
    re.I,
)


