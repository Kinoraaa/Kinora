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
import random
import os
import re
import string
import time
from contextlib import closing
from html import unescape
from typing import Dict, List, Optional, Sequence
from urllib.parse import urljoin, urlparse

from streams import host_headers, hoster_gate, http_client
from streams import cancel
from streams.concurrent_lookup import discovery

_TIMEOUT = 7
# Tope para probar los demás espejos de un archivo: con el límite de 16 s por
# proveedor, una lista larga de dominios caídos no puede gastar todo el tiempo.
_MIRROR_SECONDS = 8.0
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
    "streamwish.com",
    "streamwish.fun",
    "embedwish.com",
    "dwish.pro",
    "asnwish.com",
    "jodwish.com",
    "obeywish.com",
    "playerwish.com",
    "wishembed.pro",
    "swdyu.com",
    "iplayerhls.com",
    "ghbrisk.com",
    "nekowish.my.id",
    "wishonly.site",
)

VIDHIDE_MIRRORS = (
    "morencius.com",
    "vidhide.com",
    "vidhidepro.com",
    "filelions.top",
    "filelions.com",
    "callistanise.com",
    "vidhideplus.com",
    "vidhidefast.com",
    "vidhidehub.com",
    "vidhidepre.com",
    "vidhidevip.com",
    "filelions.online",
    "dhtpre.com",
    "earnvids.xyz",
    "javplaya.com",
    "moflix-stream.click",
    "peytonepre.com",
    "ryderjet.com",
    "smoothpre.com",
    "niikaplayerr.com",
    "kinoger.be",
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
    "my3cloud.com",
    "dood.sh",
    "dood.stream",
    "doodstream.co",
    "doods.pro",
    "dooood.com",
    "doply.net",
    "myvidplay.com",
    "all3do.com",
    "do7go.com",
    "dsvplay.com",
    "d-s.io",
)

# Mixdrop rota de dominio y su CDN (mxcontent.net) exige el Origin/Referer del
# mirror que sirvió el embed, no el del portal.
MIXDROP_MIRRORS = (
    "m1xdrop.click",
    "m1xdrop.com",
    "m1xdrop.net",
    "md3b0j6hj.com",
    "mdbekjwqa.pw",
    "mdfx9dc8n.net",
    "mdy48tn97.com",
    "mdzsmutpcvykb.net",
    "miiiixdrop.net",
    "miiixdrop.net",
    "miixdrop.net",
    "mixdroop.co",
    "mixdrop.ag",
    "mixdrop.bz",
    "mixdrop.ch",
    "mixdrop.club",
    "mixdrop.co",
    "mixdrop.is",
    "mixdrop.my",
    "mixdrop.ps",
    "mixdrop.sb",
    "mixdrop.si",
    "mixdrop.sx",
    "mixdrop.to",
    "mixdrop.top",
    "mixdrop21.net",
    "mixdrop23.net",
    "mixdropjmk.pw",
    "mixdrp.click",
    "mixdrp.co",
    "mixdrp.to",
    "mxdrop.sx",
    "mxdrop.to",
    "mxdrop.top",
)

# Savefiles / StreamHLS: el embed no trae player; el player se pide por POST /dl.
SAVEFILES_MIRRORS = ("savefiles.com", "streamhls.to")
# Hexload / Hexupload: embed con POST /download que devuelve JSON `result.url`.
HEXLOAD_MIRRORS = ("hexload.com", "hexupload.net")

FILEMOON_MIRRORS = (
    "filemoon.sx",
    "filemoon.to",
    "filemoon.eu",
    "bysekoze.com",
    "kerapoxy.cc",
)
# Dominio del player nuevo (rutas /es|en/<code>/embed y endpoint /stream).
FILEMOON_NEW_HOSTS = ("filemoon.org",)
# Filemoon y byse.sx ahora usan el frontend Byse (API details/settings/playback).
# Solo se resuelven por ahí con `STREAM_BYSE=1`; apagado, siguen la ruta de siempre.
FILEMOON_BYSE_HOSTS = (
    "filemoon.sx",
    "filemoon.to",
    "byselapuix.com",
    "byse.sx",
)

# Red Byse (sucesora de Filemoon): byseraguci y los byse*.com. Su API exige
# atestación + proof of work antes de devolver el playback cifrado.
BYSE_HOSTS = (
    "byse.sx",
    "bysebuho.com",
    "bysedikamoum.com",
    "bysefujedu.com",
    "bysejikuar.com",
    "bysekoze.com",
    "byselapuix.com",
    "byseqekaho.com",
    "byseraguci.com",
    "bysesayeveum.com",
    "bysesukior.com",
    "bysetayico.com",
    "bysevepoin.com",
    "bysewihe.com",
    "bysezejataos.com",
    "bysezoxexe.com",
    "embedplaybyse.top",
    "streamlyplayero.online",
    "streamlyplayer.online",
    "boosteradx.online",
    "cinegrab.com",
    "moonmov.pro",
    "96ar.com",
    "f16px.com",
    "pomfy-cdn.shop",
)
_BYSE_TIMEOUT = 14
_BYSE_POW_SECONDS = 30.0


def byse_enabled() -> bool:
    """Resolver Byse en el servidor está apagado (dic-2026): ocupa la CPU de la VM.

    El código se conserva, también el de Filemoon: `STREAM_BYSE=1` lo enciende. Apagado
    no se pide nada a sus dominios; el título se ofrece con su reproductor (`streams.iframes`).
    """
    return os.environ.get("STREAM_BYSE", "").strip().lower() in ("1", "true", "yes")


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
STREAMTAPE_MIRRORS = (
    "streamtape.com",
    "streamtape.to",
    "streamtape.net",
    "streamtape.cc",
    "streamtape.site",
    "streamtape.xyz",
    "streamta.pe",
    "streamta.site",
    "tapecontent.net",
    "tapewithadblock.org",
    "tapeadsenjoyer.com",
    "tapeadvertisement.com",
    "tapeblocker.com",
    "tpead.net",
    "watchadsontape.com",
    "strtape.cloud",
    "strtape.site",
    "strtape.tech",
    "strtapeadblock.me",
    "strtpe.link",
    "strcloud.club",
    "strcloud.link",
    "scloud.online",
    "shavetape.cash",
    "stape.fun",
    "adblocktape.wiki",
    "advertape.net",
    "advtpe.com",
    "antiadtape.com",
    "gettapeads.com",
    "streamadblocker.xyz",
    "streamadblockplus.com",
    "streamnoads.com",
    "streamtapeadblock.art",
    "streamtapeadblockuser.xyz",
)

# LuluStream rota de dominio: lulustream.com → lplaygo.com → luplaylu.com.
# luluvdo.com y luluvid.com ya no resuelven DNS. streamhihi.com y cdn1.site
# son mirrors de Lulu (no de Vidhide).
LULU_MIRRORS = (
    "lulustream.com",
    "luplaylu.com",
    "lplaygo.com",
    "luluvido.com",
    "cdn1.site",
    "streamhihi.com",
    "lulust.com",
    "luluvdo.com",
    "luluvid.com",
    "luluvdoo.com",
    "lulu.st",
    "d00ds.site",
    "732eg54de642sa.sbs",
)

# VidMoly: .to y .me fallan seguido; .biz/.net/.org sirven el embed con
# `sources: [{file: "…vmpx.online/hls2/…/master.m3u8"}]`. Rutas: /embed-CODE.html y /w/CODE.
VIDMOLY_MIRRORS = (
    "vidmoly.biz",
    "vidmoly.net",
    "vidmoly.org",
    "vidmoly.to",
    "vidmoly.me",
)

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


def _on(host: str, domains: Sequence[str]) -> bool:
    """¿El host es uno de esos dominios o un subdominio? (`notdood.to` no es `dood.to`)."""
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def is_lulu_host(host: str) -> bool:
    h = (host or "").lower().strip().rstrip(".")
    if h.startswith("www."):
        h = h[4:]
    if not h:
        return False
    return _on(h, LULU_MIRRORS) or any(
        token in h for token in ("luluvdo", "luluvid", "lulustream", "luplaylu", "lplaygo")
    )


def _host_family(url: str) -> str:
    h = (urlparse(url).hostname or "").lower()
    if _on(h, ("supervideo.cc", "superplayer.ws")):
        return "supervideo"
    if _on(h, SAVEFILES_MIRRORS):
        return "savefiles"
    if _on(h, HEXLOAD_MIRRORS) or "hexload" in h or "hexupload" in h:
        return "hexload"
    if _on(h, STREAMWISH_MIRRORS):
        return "streamwish"
    if _on(h, VIDHIDE_MIRRORS):
        return "vidhide"
    if _on(h, VIDMOLY_MIRRORS) or "vidmoly" in h:
        return "vidmoly"
    if h == "sendvid.com" or h.endswith(".sendvid.com"):
        return "sendvid"
    if h == "yourupload.com" or h.endswith(".yourupload.com"):
        return "yourupload"
    if _on(h, VOE_ALIASES) or "voe" in h:
        return "voe"
    if (
        _on(h, FILEMOON_MIRRORS)
        or _on(h, FILEMOON_NEW_HOSTS)
        or _is_byse_host(url)
    ):
        return "filemoon"
    if _on(h, HYDRAX_MIRRORS) or "hydrax" in h or "abyss" in h:
        return "hydrax"
    if _on(h, FEMBED_MIRRORS) or "fembed" in h or "feurl" in h:
        return "fembed"
    if _on(h, FASTREAM_MIRRORS) or "fastream" in h:
        return "fastream"
    if _on(h, UQLOAD_MIRRORS) or "uqload" in h:
        return "uqload"
    if _on(h, DOOD_MIRRORS) or h.startswith("dood") or "doodstream" in h:
        return "dood"
    if "mp4upload" in h:
        return "mp4upload"
    if _on(h, MIXDROP_MIRRORS) or any(
        token in h
        for token in (
            "mixdrop", "mxdrop", "mxdcontent", "mixdrp", "mixdroop",
            "m1xdrop", "miixdrop", "miiixdrop", "miiiixdrop",
        )
    ):
        return "mixdrop"
    if is_lulu_host(h):
        return "lulu"
    if "streamtape" in h or _on(h, STREAMTAPE_MIRRORS):
        return "streamtape"
    if _on(h, VIDOZA_MIRRORS) or "vidoza" in h or "videzz" in h:
        return "vidoza"
    if _on(h, STREAMVID_MIRRORS) or "streamvid" in h or "vidstreamz" in h:
        return "streamvid"
    if _on(h, STREAMHIDE_MIRRORS) or any(
        x in h for x in ("streamhide", "playhide", "guccihide", "moviesm4u", "louishide", "ahvsh", "movhide")
    ):
        return "streamhide"
    if "goodstream" in h:
        return "goodstream"
    if _on(h, NUPLOAD_MIRRORS) or h.startswith("nupload."):
        return "nupload"
    if "wolfstream" in h or "aparat.cam" in h:
        return "wolfstream"
    if "gamovideo" in h:
        return "gamovideo"
    if "vimeos" in h or "vimeus" in h:
        return "vimeos"
    return "generic"


# ── StreamWish: carrera de mirrors + packer ───────────────────────

# Sin DNS (dic-2026, PC y VM). Siguen en las listas para reconocer un enlace suyo y
# buscar el mismo código en los espejos vivos, pero no se les pide nada.
_GONE_MIRRORS = frozenset({
    "wishembed.pro", "vidhidefast.com", "earnvids.xyz", "kinoger.be", "dsvplay.com", "d-s.io",
})


def _alive(mirrors: Sequence[str]) -> List[str]:
    return [host for host in mirrors if host not in _GONE_MIRRORS]


def resolve_streamwish(url: str, referer: str = "https://embed69.org/") -> List[str]:
    code = _file_code_from_url(url)
    if not code:
        return []
    candidates = [f"https://{m}/e/{code}" for m in _alive(STREAMWISH_MIRRORS)]
    visited = set()  # muchos espejos redirigen a la misma página: se baja una vez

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

                if location in visited:
                    return []
                visited.add(location)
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

def _original_then_mirrors(try_one, targets: Sequence[str]) -> List[str]:
    """La página original y, si no da nada, los espejos de 3 en 3 con un tope de tiempo."""
    return try_one(targets[0]) or discovery.first(
        try_one, targets[1:], deadline=time.monotonic() + _MIRROR_SECONDS
    ) or []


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
        for host in _alive(VIDHIDE_MIRRORS):
            alt = f"https://{host}/embed/{code}"
            if alt not in targets:
                targets.append(alt)
    ref = inline or referer

    def try_one(target: str) -> List[str]:
        try:
            html = _get(target, ref)
        except Exception:
            return []
        if not html or len(html) < 500:
            return []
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
                # El dominio que respondió y unos pocos más: cada candidato se valida.
                for host in (urlparse(target).netloc, *VIDHIDE_MIRRORS[:7]):
                    candidate = f"https://{host}{m.group(1)}"
                    if candidate not in streams:
                        streams.append(candidate)
        return list(dict.fromkeys(streams))

    return _original_then_mirrors(try_one, targets)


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
    if byse_enabled() and "byse frontend" in (html or "").lower():
        byse = resolve_byse(url, referer)
        if byse:
            return byse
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


def _streamtape_robotlink(text: str) -> str:
    """URL armada por la asignación JS de `robotlink`.

    El div `robotlink` trae un token señuelo (`…cde`); el válido se construye con
    `'//stream…' + ('xcd<code>&…&token=…').substring(2).substring(1)`.
    """
    match = re.search(
        r"""getElementById\(['"]robotlink['"]\)\.innerHTML\s*=\s*(.+?);""", text, re.I
    )
    if not match:
        return ""
    expr = match.group(1)
    payload = re.search(r"""\(\s*['"]([^'"]+)['"]\s*\)((?:\s*\.substring\(\d+\))*)""", expr)
    if not payload:
        return ""
    value = payload.group(1)
    for start in re.findall(r"\.substring\((\d+)\)", payload.group(2)):
        value = value[int(start):]
    prefix = "".join(re.findall(r"""['"]([^'"]*)['"]""", expr[: payload.start()]))
    link = (prefix + value).strip()
    if link.startswith("//"):
        return "https:" + link
    if link.startswith("/"):
        return "https://" + link.lstrip("/")
    return link if link.startswith("http") else ""


def streamtape_url(html: str) -> str:
    """Enlace directo del embed de Streamtape.

    El player esconde la URL en `id="robotlink"`, partida en trozos de JS. Se
    prefiere la asignación JS, que lleva el token válido. Como respaldo, la
    parte útil aparece repetida y lleva `ip=`, así que se toma ese trozo tal
    cual y se le antepone `/get_video?`. Si el mirror ya sirve el enlace armado,
    se usa el texto del propio `robotlink`.
    """
    text = unescape(html or "")
    js_link = _streamtape_robotlink(text)
    if js_link:
        return js_link
    found = re.findall(r"id=[^']*", text)
    for previous, current in zip(found, found[1:]):
        if previous == current and "ip=" in current:
            return "https://streamtape.com/get_video?" + current
    match = re.search(r"id=[\"']robotlink[\"'][^>]*>([^<]+)<", text)
    if match:
        link = match.group(1).strip()
        if link.startswith("//"):
            return "https:" + link
        if link.startswith("/"):
            return "https://" + link.lstrip("/")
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


def on_byse_network(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host.startswith("byse") or _on(host, BYSE_HOSTS)


def _is_byse_host(url: str) -> bool:
    if not byse_enabled():
        return False
    host = (urlparse(url).hostname or "").lower()
    return on_byse_network(url) or _on(host, FILEMOON_BYSE_HOSTS)


def resolve_filemoon(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """Filemoon: SPA + /api/videos/{code} con las fuentes cifradas (AES-256-GCM).

    Desde 2026 el embed sirve un HTML de Vite sin nada del vídeo: el player pide
    el JSON y descifra `playback` en el navegador. El HTML viejo (packer) queda
    como respaldo para los mirrors que todavía lo usan. En filemoon.org las
    rutas nuevas (/es|en/<code>/embed) publican `data-hls-url` y /stream?hls=1.
    La red Byse (byseraguci, byse*) usa otro flujo con atestación y proof of
    work: ver `resolve_byse`.
    """
    if _is_byse_host(url):
        return resolve_byse(url, referer)
    code = _filemoon_code_from_url(url)
    if code:
        host = (urlparse(url).hostname or "").lower()
        path = (urlparse(url).path or "").lower()
        new_embed = _on(host, FILEMOON_NEW_HOSTS) or path.endswith(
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


def _byse_code(url: str) -> Optional[str]:
    path = urlparse(url).path or ""
    match = re.search(r"/(?:e|d|embed)/([A-Za-z0-9]{6,32})(?:/|$)", path)
    if not match:
        match = re.search(r"/embed-([A-Za-z0-9]{6,32})\.html$", path)
    return match.group(1) if match else None


def _byse_headers(origin: str, referer: str) -> Dict[str, str]:
    return {
        "User-Agent": hoster_gate.BYSE_UA,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": origin,
        "Referer": referer,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "X-Requested-With": "XMLHttpRequest",
    }


def resolve_byse(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """Red Byse (byseraguci, byse*, filemoon): sources del playback cifrado."""
    return resolve_byse_source(url, referer)[0]


def resolve_byse_source(url: str, referer: str = "https://embed69.org/") -> tuple[List[str], Dict[str, str]]:
    """Red Byse: details → settings → captcha → playback (atestación + PoW).

    El player exige una atestación con firma ECDSA P-256 y resolver un proof of
    work antes de entregar `playback` (AES-256-GCM, igual que Filemoon). El
    flujo vive aquí sin navegador; los retos están en `streams.hoster_gate`.
    El CDN exige el mismo UA móvil del player: se devuelve en las cabeceras y
    se guarda por host para que el proxy lo use aunque el provider no las pase.
    """
    if not byse_enabled():
        return [], {}
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    code = _byse_code(url) if host else None
    if not code:
        return [], {}
    origin = f"https://{host}"
    headers = _byse_headers(origin, url)
    api_origin = origin

    def get_json(target: str) -> Dict[str, Any]:
        try:
            response = http_client.get(target, headers=headers, timeout=_BYSE_TIMEOUT)
        except Exception:
            return {}
        if response.status_code != 200:
            return {}
        try:
            data = response.json()
        except (ValueError, AttributeError):
            return {}
        return data if isinstance(data, dict) else {}

    def post_json(target: str, payload: Any = None, extra: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        if not target.startswith("https://"):
            return {}
        headers_now = dict(headers)
        if extra:
            headers_now.update(extra)
        headers_now["Content-Type"] = "application/json"
        try:
            response = http_client.post(
                target,
                data=json.dumps(payload if payload is not None else {}).encode("utf-8"),
                headers=headers_now,
                timeout=_BYSE_TIMEOUT,
            )
        except Exception:
            return {}
        if response.status_code != 200:
            return {}
        try:
            data = response.json()
        except (ValueError, AttributeError):
            return {}
        return data if isinstance(data, dict) else {}

    details = get_json(f"{api_origin}/api/videos/{code}/details")
    if not details:
        details = get_json(f"{api_origin}/api/videos/{code}/embed/details")
    frame = str(details.get("embed_frame_url") or "")
    frame_parsed = urlparse(frame)
    if frame_parsed.scheme == "https" and frame_parsed.hostname:
        api_origin = f"https://{frame_parsed.hostname}"
        headers["Origin"] = api_origin
        headers["Referer"] = api_origin + "/"
        headers["X-Embed-Parent"] = url
    base = f"{api_origin}/api/videos/{code}"
    settings = get_json(f"{base}/embed/settings")
    if not settings:
        settings = get_json(f"{base}/settings")
    if not details and not settings:
        return [], {}
    captcha_required = bool(settings.get("captcha_required"))

    def attested_fingerprint() -> Optional[Dict[str, Any]]:
        challenge = post_json(f"{api_origin}/api/videos/access/challenge", {})
        if not (challenge.get("challenge_id") and challenge.get("nonce")):
            return None
        attest = post_json(
            f"{api_origin}/api/videos/access/attest",
            hoster_gate.byse_attest(challenge, headers["User-Agent"]),
        )
        token = str(attest.get("token") or "")
        if not token:
            return None
        return {
            "token": token,
            "viewer_id": attest.get("viewer_id") or "",
            "device_id": attest.get("device_id") or "",
            "confidence": attest.get("confidence"),
        }

    def solve_playback(fingerprint: Dict[str, Any]) -> Dict[str, Any]:
        captcha = post_json(f"{base}/embed/captcha", {"fingerprint": fingerprint})
        if not captcha:
            captcha = post_json(f"{base}/captcha", {"fingerprint": fingerprint})
        nonce = captcha.get("pow_nonce")
        pow_token = captcha.get("pow_token")
        if not nonce or not pow_token:
            return {}
        solution = hoster_gate.byse_pow(
            str(nonce), int(captcha.get("pow_difficulty") or 0), seconds=_BYSE_POW_SECONDS
        )
        if solution is None:
            return {}
        verify_body = {"pow_token": pow_token, "solution": solution, "fingerprint": fingerprint}
        verify = post_json(f"{base}/embed/captcha/verify", verify_body)
        if not verify:
            verify = post_json(f"{base}/captcha/verify", verify_body)
        if str(verify.get("status") or "") != "ok" or not verify.get("token"):
            return {}
        extra = {"X-Captcha-Token": str(verify["token"])}
        playback_body = {"fingerprint": fingerprint}
        data = post_json(f"{base}/embed/playback", playback_body, extra)
        if not data:
            data = post_json(f"{base}/playback", playback_body, extra)
        return data

    data: Dict[str, Any] = {}
    if captcha_required:
        fingerprint = attested_fingerprint()
        data = solve_playback(fingerprint or hoster_gate.byse_fingerprint())
    else:
        data = post_json(f"{base}/embed/playback", {"fingerprint": hoster_gate.byse_fingerprint()})
        if not data:
            fingerprint = attested_fingerprint()
            data = solve_playback(fingerprint or hoster_gate.byse_fingerprint())

    sources = hoster_gate.decrypt_filemoon(data.get("playback") or {}) if isinstance(data.get("playback"), dict) else []
    if not sources and isinstance(data.get("sources"), list):
        sources = [source for source in data["sources"] if isinstance(source, dict)]
    streams: List[str] = []
    for source in sources:
        stream = str(source.get("url") or "")
        if stream.startswith("/"):
            stream = urljoin(api_origin + "/", stream)
        if stream.startswith("http") and stream not in streams:
            streams.append(stream)
    stream_headers = {
        "User-Agent": hoster_gate.BYSE_UA,
        "Referer": api_origin + "/",
        "Origin": api_origin,
    }
    for stream in streams:
        host_headers.remember(stream, stream_headers)
        host = (urlparse(stream).hostname or "").lower()
        if host:
            try:
                from streams.hls_local import trust_host

                trust_host(host)
            except Exception:
                pass
    return streams, stream_headers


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
    """¿dood devolvió el cascarón con Turnstile o «Not Found» en vez del player?"""
    low = (html or "").lower()
    if "/pass_md5" in low:
        return False
    return "turnstile" in low or "video you are looking for is not found" in low


def _dood_page(page: str, referer: str) -> tuple[List[str], bool]:
    """(enlaces, muro) de un dominio de DoodStream."""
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
                return [], False
            landed = str(getattr(response, "url", "") or page)
            html = response.text or ""
            # /d/CODE es la página de descarga: muestra el player en /e/CODE.
            if (urlparse(landed).path or "").startswith("/d/"):
                code = _file_code_from_url(landed)
                if code:
                    parts = urlparse(landed)
                    embed = f"{parts.scheme}://{parts.netloc}/e/{code}"
                    headers["Referer"] = landed
                    retry = http_client.get(embed, headers=headers, timeout=_TIMEOUT, session=session)
                    if retry.status_code == 200:
                        landed = str(getattr(retry, "url", "") or embed)
                        html = retry.text or ""
            if len(html) < 500 or "just a moment" in html.lower():
                return [], False
            match = re.search(r"(/pass_md5/[^\s\"']+)", html)
            if not match:
                streams = extract_stream_urls(html, landed)
                return streams, not streams and _dood_wall(html)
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
        return [], False
    if not body.startswith("http") or "<" in body[:20]:
        return [], False
    # dood appends 10 random chars al prefijo; el token va en la query.
    final = body + "".join(random.choice(string.ascii_letters + string.digits) for _ in range(10))
    if token:
        separator = "&" if "?" in final else "?"
        final = f"{final}{separator}token={token}&expiry={int(time.time() * 1000)}"
    return [final], False


def resolve_dood(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """DoodStream: /pass_md5/{hash} + token → mp4.

    El embed suele redirigir a otro dominio de la familia (playmogo.com,
    doodstream.com…): el `/pass_md5` y el prefijo del vídeo se piden a ESE host,
    no al de la URL original. Pedirlos al host original devolvía la página
    HTML en vez del prefijo y el hoster moría como «last_status=200».
    """
    streams, wall = _dood_page(url, referer)
    code = _file_code_from_url(url)
    if streams or not code:
        return streams
    walls = int(wall)
    mirrors = [alt for alt in (f"https://{mirror}/e/{code}" for mirror in _alive(DOOD_MIRRORS)) if alt != url]
    with closing(discovery.results(
        lambda page: _dood_page(page, referer), mirrors, deadline=time.monotonic() + _MIRROR_SECONDS
    )) as results:
        for streams, wall in results:
            if streams:
                return streams
            # IP de datacenter: dood sirve el cascarón del player y pide Turnstile
            # antes de soltar /pass_md5. Todos los espejos comparten el muro, así
            # que con dos basta para no probar el resto.
            walls += wall
            if walls >= 2:
                print("[DOOD] muro/Not Found sin pass_md5 (IP marcada o archivo no disponible)", flush=True)
                break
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


def resolve_mixdrop(url: str, referer: str = "") -> List[str]:
    """Mixdrop: packer → `wurl`. El CDN exige el propio mirror como Referer/Origin."""
    parsed = urlparse(url)
    origin = f"{parsed.scheme or 'https'}://{parsed.netloc}" if parsed.netloc else "https://mixdrop.ag"
    try:
        html = _get(url, origin + "/")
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
        if any(x in u.lower() for x in (".mp4", ".m3u8", "mxdcontent", "mxcontent", "mixdrop")):
            streams.append(u)
    # Un mirror aparcado devuelve scripts (.js) que mencionan el dominio en la query.
    result = [stream for stream in dict.fromkeys(streams) if looks_like_stream(stream)]
    own_headers = {"Referer": origin + "/", "Origin": origin}
    for stream in result:
        host_headers.remember(stream, own_headers)
    return result


def resolve_hexload(url: str, referer: str = "") -> List[str]:
    """Hexload/Hexupload: el embed publica un POST /download con `data` y devuelve JSON."""
    code = _file_code_from_url(url)
    if not code:
        return []
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    candidates: List[str] = []
    if parsed.scheme in ("http", "https") and parsed.netloc:
        candidates.append(url)
    for h in dict.fromkeys(h for h in (host, "hexload.com") if h):
        for candidate in (f"https://{h}/embed-{code}.html", f"https://{h}/embed-{code}"):
            if candidate not in candidates:
                candidates.append(candidate)
    for embed in candidates:
        embed_parsed = urlparse(embed)
        embed_host = (embed_parsed.hostname or "").lower().removeprefix("www.")
        origin = f"{embed_parsed.scheme or 'https'}://{embed_parsed.netloc}"
        try:
            html = _get(embed, referer or origin + "/")
        except Exception:
            continue
        if not html:
            continue
        block = re.search(r"data:\s*\{([\s\S]*?)\}", html)
        if not block:
            continue
        data = dict(re.findall(r"(\w+)\s*:\s*['\"]([^'\"]*)['\"]", block.group(1)))
        if not data:
            continue
        target_match = re.search(r"url:\s*['\"](https?://[^'\"]+)['\"]", html)
        target = target_match.group(1) if target_match else f"{origin}/download"
        target_host = (urlparse(target).hostname or "").lower().removeprefix("www.")
        if target_host not in (embed_host, "hexload.com", "hexupload.net"):
            target = f"{origin}/download"
        try:
            response = http_client.post(
                target,
                headers={
                    "Referer": embed,
                    "Origin": origin,
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "X-Requested-With": "XMLHttpRequest",
                },
                data=data,
                timeout=_TIMEOUT,
            )
        except Exception:
            continue
        if response.status_code != 200:
            continue
        try:
            payload = response.json()
        except Exception:
            try:
                payload = json.loads(response.text or "")
            except Exception:
                continue
        result = payload.get("result") if isinstance(payload, dict) else None
        stream = result.get("url") if isinstance(result, dict) else None
        if isinstance(stream, str) and stream.startswith("http"):
            host_headers.remember(stream, {"Referer": embed, "Origin": origin})
            return [stream]
    return []


def resolve_savefiles(url: str, referer: str = "") -> List[str]:
    """Savefiles/StreamHLS: POST /dl con `op=embed` y el código → `sources[].src`."""
    code = _file_code_from_url(url)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if not code or not host:
        return []
    origin = f"{parsed.scheme or 'https'}://{parsed.netloc}"
    embed = f"{origin}/e/{code}"
    try:
        response = http_client.post(
            origin + "/dl",
            headers={
                "Referer": embed,
                "Origin": origin,
                "Accept": "text/html",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"op": "embed", "file_code": code, "auto": "1", "referer": ""},
            timeout=_TIMEOUT,
        )
    except Exception:
        return []
    if response.status_code != 200:
        return []
    html = response.text or ""
    blob = html + "\n" + (unpack_packer(html) or "")
    for pattern in (
        r'sources\s*:\s*\[\s*\{[^}]*?(?:src|file)\s*:\s*["\']([^"\']+)["\']',
        r'sources\s*:\s*\[\s*["\']([^"\']+)["\']',
        r'\b(?:src|file)\s*:\s*["\'](https?://[^"\']+)["\']',
    ):
        match = re.search(pattern, blob, re.I)
        if not match:
            continue
        candidate = match.group(1).replace("\\/", "/").replace("&amp;", "&")
        if candidate.startswith("http") and looks_like_stream(candidate):
            host_headers.remember(candidate, {"Referer": origin + "/dl", "Origin": origin})
            return [candidate]
    return []


def resolve_lulu(url: str, referer: str = "https://lulustream.com/") -> List[str]:
    targets = [url]
    host = (urlparse(url).hostname or "").lower()
    for mirror in LULU_MIRRORS[:2]:
        if mirror == host:
            continue
        candidate = urlparse(url)._replace(netloc=mirror).geturl()
        if candidate not in targets:
            targets.append(candidate)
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


def _vidmoly_code(url: str) -> Optional[str]:
    code = _file_code_from_url(url)
    if code:
        return code
    match = re.search(r"/w/([A-Za-z0-9]+)", urlparse(url).path or "")
    return match.group(1) if match else None


def resolve_vidmoly(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """VidMoly: /embed-CODE.html o /w/CODE → master.m3u8 en `*.vmpx.online`.

    Prueba la URL dada y luego los mirrors; el HTML trae `sources: [{file:"…"}]`
    (a veces dentro de un packer). El CDN rota de subdominio, así que se marca
    con `trust_host()` para que el proxy lo acepte.
    """
    page, inline = _split_referer(url)
    code = _vidmoly_code(page)
    targets = [page]
    if code:
        for host in VIDMOLY_MIRRORS:
            for path in (f"/embed-{code}.html", f"/w/{code}"):
                alt = f"https://{host}{path}"
                if alt not in targets:
                    targets.append(alt)
    ref = inline or referer or page

    def try_one(target: str) -> List[str]:
        try:
            html = _get(target, ref)
        except Exception:
            return []
        if not html or len(html) < 500:
            return []
        streams: List[str] = []
        for blob in (html, unpack_packer(html) or ""):
            if not blob:
                continue
            for match in re.finditer(
                r'sources\s*:\s*\[\s*\{\s*file\s*:\s*["\']([^"\']+)["\']',
                blob,
                re.I,
            ):
                candidate = _absolute(match.group(1), target)
                if candidate.startswith("http") and candidate not in streams:
                    streams.append(candidate)
            if streams:
                break
        if not streams:
            streams = [
                candidate
                for candidate in extract_stream_urls(html, target)
                if looks_like_stream(candidate)
            ]
        if streams:
            from streams.hls_local import trust_host

            for stream in streams:
                host = (urlparse(stream).hostname or "").lower()
                if host == "vmpx.online" or host.endswith(".vmpx.online"):
                    trust_host(host)
        return list(dict.fromkeys(streams))

    return discovery.first(try_one, targets) or []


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
_VIMEOS_MAX_NESTED = 3  # embeds dentro de embeds; dos páginas que se citan no acababan nunca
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

    def once(sess, target: str, page_ref: str, depth: int = 0):
        try:
            response = sess.get(target, headers={"Referer": page_ref}, timeout=12)
        except Exception:
            return [], {}
        html = response.text or ""
        streams = _vimeos_streams(html)
        if streams:
            return streams, _vimeos_grant(html)
        embed = _VIMEOS_EMBED_RE.search(html)
        if embed and embed.group(0) != target and depth < _VIMEOS_MAX_NESTED:
            nested, headers = once(sess, embed.group(0), target, depth + 1)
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


def resolve_supervideo(url: str, referer: str = "https://embed69.org/") -> List[str]:
    """SuperVideo / SuperPlayer: página empaquetada → master.m3u8 de supercdn.ws/dropcdn.io."""
    from streams.providers.supervideo import resolve_supervideo as resolve

    return resolve(url, referer)


# Familia de `_host_family` → función que la resuelve. Se guarda el nombre para que
# las pruebas puedan sustituir la función.
_RESOLVERS = {
    "supervideo": "resolve_supervideo",
    "vimeos": "resolve_vimeos",
    "streamwish": "resolve_streamwish",
    "vidhide": "resolve_vidhide",
    "sendvid": "resolve_sendvid",
    "yourupload": "resolve_yourupload",
    "voe": "resolve_voe",
    "filemoon": "resolve_filemoon",
    "hydrax": "resolve_hydrax",
    "fembed": "resolve_fembed",
    "fastream": "resolve_fastream",
    "uqload": "resolve_uqload",
    "dood": "resolve_dood",
    "mp4upload": "resolve_mp4upload",
    "mixdrop": "resolve_mixdrop",
    "hexload": "resolve_hexload",
    "savefiles": "resolve_savefiles",
    "lulu": "resolve_lulu",
    "vidmoly": "resolve_vidmoly",
    "streamtape": "resolve_streamtape",
    "vidoza": "resolve_vidoza",
    "streamvid": "resolve_streamvid",
    "streamhide": "resolve_streamhide",
    "goodstream": "resolve_goodstream",
    "nupload": "resolve_nupload",
    "wolfstream": "resolve_wolfstream",
    "gamovideo": "resolve_gamovideo",
}
# Firman su propio embed: el Referer de la página que los incluye no sirve.
_OWN_REFERER = frozenset({"vidoza", "gamovideo"})


def resolve_hoster_url(
    url: str, referer: str = "https://embed69.org/"

) -> List[str]:

    """Resuelve una URL de embed de hoster a lista de m3u8/mp4."""

    if not url or not url.startswith("http"):
        return []
    cancel.note_embed(url)
    if on_byse_network(url) and not byse_enabled():
        # Su vídeo solo sale tras una verificación en el navegador: aquí no hay nada
        # que pedir. Lo ofrece `streams.iframes` con el reproductor del propio Byse.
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
    resolver = _RESOLVERS.get(family)
    if resolver:
        return globals()[resolver](url, *(() if family in _OWN_REFERER else (referer,)))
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
    cancel.note_embed(url)
    if _host_family(url) == "vimeos":
        return resolve_vimeos_source(url, referer)
    if _is_byse_host(url):
        return resolve_byse_source(url, referer)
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


