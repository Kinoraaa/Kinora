"""
Proxy HLS/MP4 local — todo el media por la misma caja (misma IP de salida).

Reglas:
  - NUNCA 302 al CDN (token/IP binding).
  - Reenviar Range → 200/206 tal cual.
  - Playlists: reescribir segmentos + #EXT-X-KEY + #EXT-X-MAP a /api/hls firmado.
  - UA Chrome + Referer por host.
  - Allowlist de hosts (SSRF).
"""
from __future__ import annotations

import ipaddress
import os
import time
import re
import socket
import threading
from collections import OrderedDict
from contextlib import closing
from typing import Any, Dict, Tuple
from urllib.parse import quote, urljoin, urlparse

import requests

from streams.http_client import aether_media_headers, is_aether_cdn
from streams.playback_access import CAST_PATH, LIVE_LINK_SECONDS, MAX_AGE_SECONDS, is_cast, keep_alive, open_media
from streams.session_cache import SessionCache
from streams.signing import signed_query

# El mismo UA con el que los providers resolvieron y validaron el enlace. Con uno
# distinto (Chrome/131 frente a Chrome/137) cuevana3n.lat servía el MP4 al
# provider y un 403 al proxy, y el reproductor lo daba por irreproducible.
from streams.http_client import UA as _UA  # noqa: E402
_TIMEOUT = 30
# Tope de lectura de playlists: antes se leían enteras sin límite.
_MAX_PLAYLIST_BYTES = int(os.environ.get("STREAM_MAX_PLAYLIST_BYTES", str(2 * 1024 * 1024)))
_LOCK = threading.Lock()
_SESSIONS = SessionCache(capacity=16, idle_seconds=30)

# ── Salida por proxy (CDNs que bloquean la IP del servidor) ──────────
# Algunos hosters (Streamtape, LuluStream) rechazan IPs de datacenter. Resolver
# desde la VM no sirve: el segmento también sale de aquí. Con un proxy de salida
# el CDN ve otra IP, siempre que resolver y reproducir usen la MISMA (si no, los
# tokens atados a IP/ASN como los de VOE dejan de valer).
#
#   PLAYBACK_PROXY_LIST=host:port:user:pass,http://user:pass@host:port
#   PLAYBACK_PROXY_HOSTS=streamtape.com,tapecontent.net  (vacío = todo el media)
#     Listar también el CDN de los segmentos: streamtape sirve desde
#     tapecontent.net y lulustream desde luluvdo.com.
#   PLAYBACK_PROXY_STRICT=1  → sin reintento directo si el proxy falla
# Sin PLAYBACK_PROXY_LIST no se abre ninguna conexión distinta (comportamiento
# de siempre). `PROXY_LIST` se sigue usando solo para resolver.
_PROXY_IDX = 0
_PROXY_LOCK = threading.Lock()
# Un proxy fijo por host: si el manifiesto sale por una IP y los segmentos por
# otra, el CDN (o el token atado a IP) corta la reproducción a la mitad. La
# rotación se queda entre hosts distintos, y el pin caduca para no quedarse con
# un proxy muerto (PLAYBACK_PROXY_TTL, segundos).
_PROXY_PINS: Dict[str, Tuple[str, float]] = {}


def _parse_proxy_list(raw: str) -> list:
    """Mismo formato que `PROXY_LIST` de unlimplay/playlatinsrc."""
    out = []
    for line in (raw or "").replace(";", ",").split(","):
        line = line.strip()
        if not line:
            continue
        parts = line.split(":")
        if "://" in line:
            out.append(line)
        elif len(parts) >= 4:
            host, port, user, passwd = parts[0], parts[1], parts[2], ":".join(parts[3:])
            out.append("http://%s:%s@%s:%s" % (quote(user, safe=""), quote(passwd, safe=""), host, port))
        elif "@" in line:
            out.append("http://" + line)
        elif len(parts) == 2:
            out.append("http://%s:%s" % (parts[0], parts[1]))
    return out


def _proxy_hosts() -> tuple:
    raw = (os.environ.get("PLAYBACK_PROXY_HOSTS") or "").strip().lower()
    return tuple(part.strip().lstrip(".") for part in raw.split(",") if part.strip())


def _proxy_ttl() -> float:
    try:
        return max(0.0, float(os.environ.get("PLAYBACK_PROXY_TTL") or 1800))
    except ValueError:
        return 1800.0


def _pin_proxy(host: str, servers: list) -> str:
    """Proxy fijo de este host mientras dure el pin; si no, el siguiente libre."""
    global _PROXY_IDX
    now = time.time()
    ttl = _proxy_ttl()
    with _PROXY_LOCK:
        pinned = _PROXY_PINS.get(host)
        if pinned and pinned[1] > now and pinned[0] in servers:
            return pinned[0]
        server = servers[_PROXY_IDX % len(servers)]
        _PROXY_IDX += 1
        _PROXY_PINS[host] = (server, now + ttl)
        if len(_PROXY_PINS) > 512:
            for key, value in list(_PROXY_PINS.items()):
                if value[1] <= now:
                    _PROXY_PINS.pop(key, None)
        return server


def playback_proxies(url: str) -> dict:
    """Dict `proxies=` para esta URL, o {} si va directa.

    `PLAYBACK_PROXY_HOSTS` limita el proxy a esos hosters: el resto del media
    sigue saliendo de la VM, sin gastar el ancho de banda del proxy. El host
    conserva su proxy entre peticiones (manifiesto y segmentos por la misma IP).
    """
    if (os.environ.get("PLAYBACK_PROXY_DISABLED") or "0").lower() in ("1", "true", "yes"):
        return {}
    servers = _parse_proxy_list(os.environ.get("PLAYBACK_PROXY_LIST") or "")
    if not servers:
        return {}
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return {}
    if not host:
        return {}
    allowed = _proxy_hosts()
    if allowed and not any(host == suffix or host.endswith("." + suffix) for suffix in allowed):
        return {}
    server = _pin_proxy(host, servers)
    return {"http": server, "https": server}


def _proxy_strict() -> bool:
    return (os.environ.get("PLAYBACK_PROXY_STRICT") or "0").lower() in ("1", "true", "yes")

# Referer por sufijo de host del CDN / embed
_REFERER_BY_SUFFIX: Tuple[Tuple[str, str], ...] = (
    ("vimeos.net", "https://vimeos.net/"),
    ("vimeos.zip", "https://vimeos.net/"),
    ("vimeus.com", "https://vimeus.com/"),
    ("videoapi.la", "https://videoapi.la/"),
    ("mxcontent.net", "https://mxdrop.click/"),
    ("sendvid.com", "https://sendvid.com/"),
    ("vidcache.net", "https://www.yourupload.com/"),
    ("mxdrop", "https://mxdrop.click/"),
    ("mixdrop", "https://mixdrop.ag/"),
    # Uqload (FR): con el Referer del portal que lo embebe sirve publicidad.
    ("uqload", "https://uqload.vc/"),
    ("dood", "https://dood.watch/"),
    ("doodstream", "https://dood.watch/"),
    ("streamwish", "https://streamwish.to/"),
    ("vidhide", "https://vidhidepro.com/"),
    ("filemoon", "https://filemoon.sx/"),
    ("mp4upload", "https://www.mp4upload.com/"),
    ("fastream", "https://fastream.to/"),
    ("voe.sx", "https://voe.sx/"),
    ("brightpathsignals", "https://vidsrc.to/"),
    ("stellarconductor", "https://vidsrc.to/"),
    ("nextgencloudfabric", "https://vidsrc.to/"),
    ("profitablecreatorvault", "https://vidsrc.to/"),
    ("duskanddawn", "https://vidsrc.to/"),
    ("vidsrc.party", "https://vidsrc.party/"),
    ("sololatino", "https://sololatino.net/"),
    ("playlatinsrc", "https://playlatinsrc.co/"),
    # Cuevana 4 (MP4 progresivo de su propio dominio)
    ("cuevana3ai", "https://cuevana3ai.lat/"),
    ("cuevana-4", "https://cuevana3ai.lat/"),
    # VidRift / Orion
    ("vidrift.net", "https://embed.vidrift.in/"),
    ("vidrift.in", "https://embed.vidrift.in/"),
    # VidFast: su CDN rota de host y exige el Referer del reproductor.
    ("goldenkite.top", "https://vidfast.vc/"),
    ("boldpalace.top", "https://vidfast.vc/"),
    ("finalsignal.top", "https://vidfast.vc/"),
    ("steelpeak.top", "https://vidfast.vc/"),
    ("rapidmesa.top", "https://vidfast.vc/"),
    ("mildtrail.top", "https://vidfast.vc/"),
    ("trueatom.top", "https://vidfast.vc/"),
    ("warmsquare.top", "https://vidfast.vc/"),
    ("liquidrocket.top", "https://vidfast.vc/"),
    ("fleetbadge.top", "https://vidfast.vc/"),
    ("royalpine.top", "https://vidfast.vc/"),
    ("ultramoss.top", "https://vidfast.vc/"),
    # JtgFlix: Punkflix (Cinezo/Helium) y VidBolt exigen el Referer del player.
    ("punkflix.net", "https://player.cinezo.live/"),
    ("vidbolt.cymru", "https://vidbolt.xyz/"),
    # VidGold responde 403 a otro Referer; los segmentos van en infinix.st.
    ("vidgold.vip", "https://player.cinezo.live/"),
    ("infinix.st", "https://player.cinezo.live/"),
    ("settlar.io", "https://anipm.pk/"),
)

# Allowlist de CDNs conocidos (además del chequeo anti-SSRF de IP privada).
# Vacío = solo chequeo DNS/IP. Con STREAM_HOST_ALLOW=*.cdn.com,otro.com
_DEFAULT_ALLOW_SUFFIXES = (
    # LAT / hosters clásicos
    "vimeos.net",
    "vimeos.zip",
    "vimeus.com",
    "mxcontent.net",
    "dropcdn.io",
    "mxdrop.click",
    "mixdrop",
    "dood.watch",
    "doodstream",
    "streamwish",
    "vidhide",
    "filemoon",
    "mp4upload.com",
    "mp4upload",
    # SendVid y YourUpload (RetroTVE y catálogos retro).
    "sendvid.com",
    "vidcache.net",
    "fastream.to",
    "fastream",
    "voe.sx",
    "voe-network",
    # CDN real de VOE (dominio rotativo detrás de voe.sx/e/…)
    "latencywriter-uplink.com",
    "streamtape.com",
    "tapecontent.net",
    "uqload",
    "dood",
    # Hosters portados del resolver de Kino
    "vidoza",
    "videzz",
    "streamvid",
    "vidstreamz",
    "streamhide",
    "playhide",
    "goodstream",
    "nupload",
    "wolfstream",
    "aparat.cam",
    "gamovideo",
    # StreamWish / Hlswish CDN mirrors (rotan mucho)
    "swishsrv.com",
    "premilkyway.com",
    "renewableenergydev.cfd",
    "streamwish.to",
    "streamwish.top",
    "flaswish.com",
    "hlswish.com",
    "playerwish.com",
    "strwish.com",
    # VidFast / Rapid-CDN family (rotan hosts de segmentos)
    "goldenkite.top",
    "boldpalace.top",
    "finalsignal.top",
    "steelpeak.top",
    "rapidmesa.top",
    "mildtrail.top",
    "trueatom.top",
    "warmsquare.top",
    "liquidrocket.top",
    "fleetbadge.top",
    "royalpine.top",
    "ultramoss.top",
    "vidfast.vc",
    "vidfast",
    "rapid-cloud",
    "vrapid",
    # VPN84 (player.vpn84.xyz): HLS por IMDb sin Referer.
    "vpn84.xyz",
    # JtgFlix: CDN de Cinezo/Helium (Punkflix) y VidBolt (api/img).
    "punkflix.net",
    "vidbolt.cymru",
    "vidgold.vip",
    "infinix.st",
    # AnimeYT sube sus MP4 aquí y redirige a iaNNN.us.archive.org.
    "archive.org",
    # AniPM: anime doblado al inglés.
    "settlar.io",
    # Vidsrc / embed family
    "brightpathsignals.com",
    "stellarconductornexus.com",
    "nextgencloudfabric.com",
    "profitablecreatorvault.site",
    "duskanddawn.space",
    "vidsrc.to",
    "vidsrc.me",
    "vidsrc.in",
    "vidsrc.party",
    "2embed.skin",
    "fembed.com",
    "feurl.com",
    # Sites LAT
    "videoapi.la",
    "embed69.org",
    "sololatino.net",
    "playlatinsrc.co",
    "pelisplushd",
    "cinecalidad",
    "animeav1",
    "cuevana3",
    "cuevana4",
    "cuevana3ai",
    "cuevana",
    # VidRift / Orion
    "vidrift.net",
    "vidrift.in",
    # French-Stream y sus hosters
    "french-stream.pink",
    "french-stream.one",
    "fsvid",
    "vidzy",
    # Genéricos CDN (.cdn suelto convertía en open proxy a cualquier host
    # que contuviera "cdn")
    "cloudfront.net",
    "akamai",
    "fastly",
    "cloudflare",
)


def _proxy_mode() -> str:
    # full = segmentos + keys por nuestra caja (recomendado Oracle/VPS)
    # manifest_only = solo m3u8 (ahorra egress, rompe si token atado a IP)
    return (os.environ.get("STREAM_PROXY_MODE") or "full").strip().lower()


def _session_for(host: str):
    host = (host or "").lower()

    def new_session():
        session = requests.Session()
        # El límite sólo acota conexiones guardadas. Una transferencia en curso no espera al pool.
        adapter = requests.adapters.HTTPAdapter(pool_connections=2, pool_maxsize=8, max_retries=2)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        if not is_aether_cdn(host):
            session.headers.update({
                "User-Agent": _UA,
                "Accept": "*/*",
                "Accept-Language": "es-419,es;q=0.9,en;q=0.8",
                "Connection": "keep-alive",
            })
        return session

    return _SESSIONS.borrow(host, new_session)


# CDN que contestan 429 si reciben cualquier Referer (MovieBox/Cinemaos).
_NO_REFERER_SUFFIXES = ("hakunaymatata.com",)


def _no_referer(host: str) -> bool:
    h = (host or "").lower()
    return any(h == suf or h.endswith("." + suf) for suf in _NO_REFERER_SUFFIXES)


def _referer_for(host: str, explicit: str = "") -> str:
    if explicit:
        return explicit
    h = (host or "").lower()
    if _no_referer(h):
        return ""
    for suf, ref in _REFERER_BY_SUFFIX:
        if h == suf or h.endswith("." + suf) or suf in h:
            return ref
    if h:
        return f"https://{h}/"
    return "https://www.google.com/"


def _allow_suffixes() -> tuple:
    extra = (os.environ.get("STREAM_HOST_ALLOW") or "").strip()
    parts = [p.strip().lower().lstrip(".") for p in extra.split(",") if p.strip()]
    return tuple(_DEFAULT_ALLOW_SUFFIXES) + tuple(parts)


# Hosts descubiertos en playlists ya permitidas (TTL corto).
# VidFast/StreamWish rotan CDNs de segmentos (boldpalace, finalsignal, …).
_TRUSTED_HOSTS: Dict[str, float] = {}
_TRUST_TTL = 600.0  # 10 min
_TRUST_LOCK = _LOCK


def _trust_host(host: str) -> None:
    h = (host or "").lower().strip()
    if not h:
        return
    with _TRUST_LOCK:
        _TRUSTED_HOSTS[h] = time.time() + _TRUST_TTL


def trust_host(value: str) -> None:
    """Marca un host (o una URL) de confianza durante el TTL corto.

    Lo usan los resolvers que validan el enlace ellos mismos y cuyo CDN rota
    de dominio por título: el proxy lo acepta mientras la IP siga pasando el
    chequeo anti-SSRF.
    """
    h = (value or "").strip().lower()
    if "://" in h:
        h = urlparse(h).hostname or ""
    _trust_host(h.split("/")[0])


def _is_trusted(host: str) -> bool:
    h = (host or "").lower()
    now = time.time()
    with _TRUST_LOCK:
        exp = _TRUSTED_HOSTS.get(h)
        if exp is None:
            return False
        if exp < now:
            _TRUSTED_HOSTS.pop(h, None)
            return False
        return True


def _host_allowed(host: str) -> bool:
    """Allowlist de hosts (HOST_SUFFIXES con endswith) para evitar SSRF y proxy abierto."""
    strict = (os.environ.get("STREAM_HOST_STRICT") or "1").lower() not in ("0", "false", "no")
    if not strict:
        return True
    h = (host or "").lower()
    if _is_trusted(h) or is_aether_cdn(h):
        return True
    if h == "player.pelisserieshoy.com":
        return True
    playback_cdns = ("dramiyos-cdn.com", "acek-cdn.com", "97bf1.com")
    if any(h == domain or h.endswith("." + domain) for domain in playback_cdns):
        return True
    for suf in _allow_suffixes():
        if h == suf or h.endswith("." + suf) or suf in h:
            return True
    return False


def _host_ok(url: str, *, catalog: bool = False, signed: bool = False) -> Tuple[bool, str]:
    """Valida el destino antes de abrir la conexión.

    `signed` marca las URLs que llegan dentro de un permiso de reproducción
    firmado por Kinora: el host lo eligió nuestro resolver, no el usuario, así
    que la allowlist no aplica. Los CDNs de StreamWish/Lulu rotan de dominio
    por título (premilkyway.com, learnspanishonline.site, tnmr.org…) y quedaban
    bloqueados con `host_not_allowed` aunque el video estuviera validado. El
    chequeo anti-SSRF (IP pública, puerto, https) se mantiene siempre.
    """
    # Medios por HTTP simple: solo dentro de un permiso firmado (Kinora eligió
    # el CDN; TeleLatino solo entrega MPEG-TS por http). El chequeo de IP
    # pública y puerto se mantiene.
    secure = url.startswith("https://")
    if not secure and not (signed and url.startswith("http://")):
        return False, "solo_https"
    try:
        p = urlparse(url)
        host = (p.hostname or "").lower()
        if not host or p.username or p.password:
            return False, "sin_host"
        # mp4upload y algunos CDN usan puertos altos (183, 2083, …)
        # YourUpload usa vidcache.net:8161 y redirige a sNNN.vidcache.net:8166.
        if p.port not in (None, 443, 80, 183, 8080, 8443, 2083, 2087, 2096):
            if not (
                p.port in (8161, 8166)
                and (host == "vidcache.net" or host.endswith(".vidcache.net"))
            ):
                return False, "puerto_no_permitido"
        if not catalog and not signed and not _host_allowed(host):
            return False, "host_not_allowed"
        for info in socket.getaddrinfo(host, p.port or (443 if secure else 80), type=socket.SOCK_STREAM):
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global or ip.is_multicast:
                return False, "ip_privada"
        return True, "ok"
    except (OSError, ValueError):
        return False, "dns_failed"


def fetch_media(get, url, *, headers, catalog=False, validated=False, redirects=True, timeout=_TIMEOUT, **kwargs):
    """Valida cada destino antes de abrir una conexión y mantiene TLS verificado."""
    for _ in range(5):
        if not validated and not _host_ok(url, catalog=catalog)[0]:
            raise ValueError("media_host_rejected")
        response = get(url, headers=headers, timeout=timeout, allow_redirects=False, **kwargs)
        if not redirects or response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise ValueError("media_redirect_missing")
        url = urljoin(url, location)
        validated = False
    raise ValueError("media_redirect_limit")


def _normalize_vod(text: str) -> str:
    if "#EXT-X-STREAM-INF" in text:
        return text
    if "#EXT-X-ENDLIST" in text:
        return text
    if "#EXT-X-PLAYLIST-TYPE:EVENT" in text or "#EXT-X-PLAYLIST-TYPE:LIVE" in text:
        return text
    if "#EXTINF" not in text:
        return text
    body = text.rstrip() + "\n"
    if "#EXT-X-PLAYLIST-TYPE" not in body:
        body += "#EXT-X-PLAYLIST-TYPE:VOD\n"
    body += "#EXT-X-ENDLIST\n"
    return body


def _is_playlist_url(u: str) -> bool:
    low = (u or "").lower().split("?")[0]
    return (
        low.endswith(".m3u8")
        or low.endswith(".m3u")
        or low.endswith(".txt")  # master.txt / index.txt (VidHide, Filemoon)
        or "/urlset" in low
        or "/playlist" in low
        or low.endswith("/index")
        or ("master" in low and ("m3u" in low or low.endswith("master.txt")))
    )


def _public_origin(handler: Any) -> str:
    """Origen público para reescribir playlists.

    En desarrollo, las listas siguen en el mismo servidor que el reproductor.
    Detrás de Nginx se conserva STREAM_PUBLIC_ORIGIN.
    """
    req_host = (handler.headers.get("Host") or "localhost:8000").strip()
    if handler._direct_local() and re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", req_host, re.I):
        return ""
    env = (os.environ.get("STREAM_PUBLIC_ORIGIN") or "").strip().rstrip("/")
    if env:
        return env
    if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{3,255}", req_host):
        req_host = "localhost:8000"
    xf = (handler.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip()
    scheme = xf if xf in ("http", "https") else "http"
    return f"{scheme}://{req_host}"


def _cf_image_trick(url: str) -> str:
    """Opcional: .ts → .jpg en la URL proxy (CF a veces trata como imagen)."""
    if (os.environ.get("STREAM_CF_TS_JPG") or "0").lower() not in ("1", "true", "yes"):
        return url
    if ".ts" in url:
        return re.sub(r"\.ts(\?|$)", r".jpg\1", url, count=1)
    return url


def _inherit_query(child: str, parent: str) -> str:
    """Hereda el query del manifiesto padre (token de CDN) en rutas relativas.

    vidsrc/ythd/hnembed y vixsrc firman cada URL con `?token=…`; las playlists
    hijas vienen como ruta relativa y urljoin descarta el query, así que el CDN
    respondía 403. Solo dentro del mismo host, para no filtrar el token.
    """
    if not parent:
        return child
    try:
        parent_parts = urlparse(parent)
        child_parts = urlparse(child)
    except ValueError:
        return child
    if (
        not parent_parts.query
        or child_parts.query
        or (parent_parts.hostname or "") != (child_parts.hostname or "")
        # OK.ru firma la variante en la ruta (/expires/…/sig/…); con el query del
        # master (`cmd=videoPlayerCdn`) el CDN devuelve otra vez el master.
        or "/sig/" in child_parts.path
    ):
        return child
    return child_parts._replace(query=parent_parts.query).geturl()


_RESOLUTION = re.compile(r"RESOLUTION=(\d+)x(\d+)", re.IGNORECASE)
# CDNs de segmentos comprobados: CORS `*` y sin atadura a la IP que pidió la
# playlist. Sus segmentos van del CDN al navegador; el proxy solo reescribe la
# playlist (unos KB). Pluto TV: playlists con CORS solo para pluto.tv, pero los
# segmentos de *.plutotv.net abiertos.
_DIRECT_SEGMENT_SUFFIXES = ("plutotv.net",)


def _direct_segment(url: str) -> bool:
    extra = (os.environ.get("STREAM_DIRECT_SEGMENT_HOSTS") or "").lower().split(",")
    suffixes = _DIRECT_SEGMENT_SUFFIXES + tuple(part.strip() for part in extra if part.strip())
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.port not in (None, 443) or not host:
        return False
    return any(host == suffix or host.endswith("." + suffix) for suffix in suffixes)


def _proxy_max_height() -> int:
    """Altura máxima de las variantes que sirve el proxy (0 = sin tope).

    Solo afecta a lo que pasa por esta caja: en entrega directa el navegador ve
    todas las calidades y el ancho de banda no es nuestro.
    """
    try:
        return max(0, int(os.environ.get("STREAM_PROXY_MAX_HEIGHT", "1080")))
    except ValueError:
        return 1080


def _cap_variants(text: str, max_height: int) -> str:
    """Quita del master las variantes por encima de `max_height`.

    Las variantes sin RESOLUTION se conservan. Si todas superan el tope se deja
    la más baja, para que el título siga reproduciéndose.
    """
    if max_height <= 0 or "#EXT-X-STREAM-INF" not in text.upper():
        return text
    lines = text.splitlines()
    variants = []  # (índice de STREAM-INF, índice de la URI, altura o None)
    for index, line in enumerate(lines):
        if not line.strip().upper().startswith("#EXT-X-STREAM-INF:"):
            continue
        uri = next((j for j in range(index + 1, len(lines))
                    if lines[j].strip() and not lines[j].strip().startswith("#")), None)
        if uri is None:
            continue
        match = _RESOLUTION.search(line)
        variants.append((index, uri, int(match[2]) if match else None))
    sized = [v for v in variants if v[2] is not None]
    over = [v for v in sized if v[2] > max_height]
    if not over:
        return text
    if len(over) == len(variants):
        over.remove(min(over, key=lambda v: v[2]))
    dropped = {i for v in over for i in v[:2]}
    kept = [line for index, line in enumerate(lines) if index not in dropped]
    return "\n".join(kept) + ("\n" if text.endswith("\n") else "")


def _rewrite_playlist(
    text: str,
    base_url: str,
    ref: str,
    origin: str = "",
    *,
    mode: str = "full",
    grant: str = "",
    live: bool = False,
    allow_http: bool = False,
    path: str = "/api/hls",
) -> str:
    """
    mode=full: segmentos + KEY + MAP por /api/hls (misma IP).
    mode=manifest_only: solo playlists anidadas por proxy.
    """
    prefix = (origin or "").rstrip("/") + path
    mode = (mode or "full").lower()
    # Cada byte por proxy lo paga la VM: 1440p/4K cuestan 2-4 veces más que 1080p.
    text = _cap_variants(text, _proxy_max_height())

    def prox(u: str, *, manifest: bool = False) -> str:
        if grant and not u.startswith("https://") and not (allow_http and u.startswith("http://")):
            raise ValueError("media_uri_rejected")
        ttl = LIVE_LINK_SECONDS if live and not manifest else MAX_AGE_SECONDS
        role = "manifest" if manifest else "segment"
        return f"{prefix}?{signed_query(_cf_image_trick(u), ref=ref, ttl=ttl, grant=grant, role=role)}"

    direct = []

    def map_uri(abs_u: str, *, manifest: bool) -> str:
        abs_u = _inherit_query(abs_u, base_url)
        if not manifest and not _is_playlist_url(abs_u) and _direct_segment(abs_u):
            direct.append(abs_u)
            return abs_u
        # Confiar hosts de segmentos descubiertos en playlists ya permitidas
        try:
            h = (urlparse(abs_u).hostname or "").lower()
            if h:
                _trust_host(h)
        except Exception:
            pass
        if mode == "full":
            return prox(abs_u, manifest=manifest or _is_playlist_url(abs_u))
        if _is_playlist_url(abs_u):
            return prox(abs_u, manifest=True)
        return abs_u

    def map_attr_uri(abs_u: str, *, manifest: bool = False) -> str:
        """#EXT-X-KEY / #EXT-X-MAP siempre por el proxy.

        En manifest_only quedaban apuntando al CDN y la clave/map fallaba
        (403 por Referer/IP), así que el player no podía descifrar.
        """
        abs_u = _inherit_query(abs_u, base_url)
        try:
            h = (urlparse(abs_u).hostname or "").lower()
            if h:
                _trust_host(h)
        except Exception:
            pass
        return prox(abs_u, manifest=manifest or _is_playlist_url(abs_u))

    out = []
    next_manifest = False
    for line in text.splitlines():
        stripped = line.strip()
        if grant and stripped.startswith(("#EXT-X-CONTENT-STEERING:", "#EXT-X-SESSION-DATA:")):
            continue
        if not stripped or stripped.startswith("#"):
            if stripped.startswith("#EXT-X-STREAM-INF:"):
                next_manifest = True
            if grant and 'URI="' in stripped:
                manifest = stripped.startswith(("#EXT-X-MEDIA:", "#EXT-X-I-FRAME-STREAM-INF:", "#EXT-X-RENDITION-REPORT:"))
                def replace_uri(match):
                    mapped = map_attr_uri(urljoin(base_url, match[1]), manifest=manifest)
                    return f'URI="{mapped}"'
                out.append(re.sub(r'URI="([^"]+)"', replace_uri, stripped))
                continue
            if 'URI="' in stripped:
                m = re.search(r'URI="([^"]+)"', stripped)
                if m:
                    try:
                        abs_u = urljoin(base_url, m.group(1))
                        mapped = map_attr_uri(abs_u)
                        out.append(
                            re.sub(
                                r'URI="[^"]+"',
                                f'URI="{mapped}"',
                                stripped,
                                count=1,
                            )
                        )
                        continue
                    except Exception:
                        pass
            out.append(line)
            continue
        try:
            abs_u = urljoin(base_url, stripped)
            out.append(map_uri(abs_u, manifest=next_manifest))
        except Exception:
            if grant:
                raise ValueError("media_uri_rejected")
            out.append(line)
        next_manifest = False
    rewritten = "\n".join(out) + ("\n" if text.endswith("\n") else "")
    # Los segmentos de CDNs comprobados son las únicas URLs de origen permitidas.
    checked = "\n".join(line for line in out if line not in direct)
    if grant and (re.search(r"https?://", checked, re.IGNORECASE) or 'URI="//' in checked):
        raise ValueError("media_playlist_contains_origin")
    return rewritten if live else _normalize_vod(rewritten)


# ── Entrega de segmentos por Nginx (X-Accel-Redirect + caché compartida) ──
#
# Python autoriza (permiso, anti-SSRF, límites) y Nginx descarga el segmento
# con su caché: si muchos ven lo mismo, cada segmento sale una vez del CDN.
# Solo cuando Nginx lo anuncia con `X-Kinora-Accel: 1` (ver deploy/nginx-kinora.conf).
# Si Nginx falla con un host, reintenta aquí con `X-Kinora-Accel-Fallback: 1`
# y ese host vuelve al proxy de Python durante un rato.
_ACCEL_PATH = "/_kinora_media/"
_ACCEL_SKIP: Dict[str, float] = {}
_ACCEL_SKIP_SECONDS = 900.0
_ACCEL_SAFE = re.compile(r"[\x21-\x7e]{1,4096}")


def _accel_wanted(handler: Any, url: str, host: str, *, catalog: bool, root_request: bool) -> bool:
    if _no_referer(host):
        return False
    if (handler.headers.get("X-Kinora-Accel-Fallback") or "").strip() == "1":
        with _LOCK:
            _ACCEL_SKIP[host] = time.monotonic() + _ACCEL_SKIP_SECONDS
        print(f"[media-accel] fallback host={host}", flush=True)
        return False
    if (handler.headers.get("X-Kinora-Accel") or "").strip() != "1":
        return False
    # Listas (se reescriben), en vivo, MP4 progresivo (rangos de un archivo
    # enorme) y Aether (cliente HTTP propio) siguen por Python.
    if catalog or root_request or handler.headers.get("Range") or _is_playlist_url(url) or is_aether_cdn(host):
        return False
    with _LOCK:
        until = _ACCEL_SKIP.get(host)
        if until is not None and until <= time.monotonic():
            _ACCEL_SKIP.pop(host, None)
            until = None
    return until is None


def _accel_target(url: str, ref: str):
    """Cabeceras internas para Nginx, con la IP ya validada (sin re-resolver DNS)."""
    # urlparse quita \r\n y tabuladores en silencio: se valida la URL tal cual llegó.
    if not _ACCEL_SAFE.fullmatch(url or ""):
        return None
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").lower()
        port = parts.port or 443
    except ValueError:
        return None
    uri = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    if parts.scheme != "https" or not host or not _ACCEL_SAFE.fullmatch(host) or not _ACCEL_SAFE.fullmatch(uri):
        return None
    if not _ACCEL_SAFE.fullmatch(ref or ""):
        ref = f"https://{host}/"
    chosen = None
    try:
        for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global or ip.is_multicast:
                return None
            if chosen is None or (ip.version == 4 and chosen.version == 6):
                chosen = ip
    except (OSError, ValueError):
        return None
    if chosen is None:
        return None
    addr = f"{chosen}:{port}" if chosen.version == 4 else f"[{chosen}]:{port}"
    ref_parts = urlparse(ref)
    return {
        "X-Kinora-Addr": addr,
        "X-Kinora-Host": host if port == 443 else f"{host}:{port}",
        "X-Kinora-Sni": host,
        "X-Kinora-Uri": uri,
        "X-Kinora-Referer": ref,
        "X-Kinora-Origin": f"{ref_parts.scheme}://{ref_parts.netloc}",
    }


def _send_accel(handler: Any, target: Dict[str, str]) -> None:
    handler.send_response(200)
    handler.send_header("X-Accel-Redirect", _ACCEL_PATH)
    for name, value in target.items():
        handler.send_header(name, value)
    handler.send_header("Content-Length", "0")
    handler.send_header("Cache-Control", "private, no-store")
    handler.end_headers()


def handle_hls(handler: Any, query: Dict[str, str], *, cast: bool = False) -> None:
    grant = query.get("p", "")
    parsed, status = open_media(handler, query, cast=cast)
    if status == 429:
        return handler.send_rate_limited(retry=2)
    if parsed is None:
        return _json_err(handler, 403, "playback_expired")
    url, ref, access, *extra = parsed
    source_headers = extra[0] if extra else None
    allow_http = bool(extra[1]) if len(extra) > 1 else False
    catalog = access == "live"
    if catalog:  # solo cambia la plantilla antigua de Pluto (ver pluto_tv.stitch_url)
        from streams.pluto_tv import stitch_url

        url = stitch_url(url) or url
    ok, reason = _host_ok(url, catalog=catalog, signed=True)
    host = (urlparse(url).hostname or "").lower()
    if not ok:
        print(f"[media] deny {reason} host={host}", flush=True)
        # DNS caído (red del servidor): es temporal; 503 deja que el player espere
        # y reintente. Lo demás (IP privada, puerto, https) sí es un rechazo.
        return _json_err(handler, 503 if reason == "dns_failed" else 403, reason)

    if not catalog:
        _trust_host(host)
    # El rol firmado manda sobre la forma de la URL: OK.ru firma sus variantes en
    # la ruta (/type/2/sig/…, sin .m3u8) y por Nginx llegaban sin reescribir, con
    # segmentos relativos que el navegador pedía a /api/MEDIUM00000.ts (404).
    manifest = "k" in query or query.get("m") == "manifest"
    # Nginx no conoce las cabeceras propias de la fuente: esas van por Python. Las de
    # la TV también: la respuesta de Nginx no lleva el CORS que exige el Chromecast.
    if not cast and not source_headers and _accel_wanted(handler, url, host, catalog=catalog, root_request=manifest):
        target = _accel_target(url, _referer_for(host, ref))
        if target:
            return _send_accel(handler, target)
    with _session_for(host) as session:
        return _request_hls(
            handler, session, url, ref, host, grant, catalog, root_request="k" in query,
            source_headers=source_headers, allow_http=allow_http,
        )


_HOST_LOCKS: Dict[str, threading.Lock] = {}
_HOST_LOCKS_GUARD = threading.Lock()
# Si el turno tarda más, se sigue sin él (mejor un 409 reintentado que un visor
# colgado detrás de una conexión lenta).
_SOURCE_LOCK_WAIT = 8.0
# Las listas firmadas pesan unos KB y llegan en ~0,1 s: quien tiene el turno no lo retiene.
_SOURCE_TIMEOUT = (4, 6)


def _source_lock(host: str) -> threading.Lock:
    """El turno para pedir listas firmadas (XuperTV) a un CDN.

    Contesta 409 si le llegan dos a la vez desde este servidor, aunque sean de canales
    y permisos distintos (medido en dic-2026: a la vez fallan, por turnos ninguna).
    """
    with _HOST_LOCKS_GUARD:
        return _HOST_LOCKS.setdefault(host, threading.Lock())


class _BufferedUpstream:
    """Respuesta ya leída: deja soltar el lock antes de escribir al cliente."""

    def __init__(self, upstream: Any, limit: int) -> None:
        self.status_code = upstream.status_code
        self.headers = upstream.headers
        self.url = getattr(upstream, "url", None)
        chunks, total = [], 0
        try:
            for chunk in upstream.iter_content(chunk_size=64 * 1024):
                if chunk:
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > limit:
                        break
        finally:
            upstream.close()
        self._body = b"".join(chunks)

    def iter_content(self, chunk_size: int = 64 * 1024):
        for start in range(0, len(self._body), chunk_size):
            yield self._body[start:start + chunk_size]

    def copy(self) -> "_BufferedUpstream":
        twin = object.__new__(_BufferedUpstream)
        twin.__dict__.update(self.__dict__)
        return twin

    def is_playlist(self) -> bool:
        return self.status_code == 200 and self._body.lstrip().startswith(b"#EXTM3U")

    def close(self) -> None:
        self._body = b""


class _LiveCopies:
    """Última lista buena de cada canal firmado (XuperTV).

    Tras varios 409 seguidos el CDN rechaza todo durante 30-90 s, también con un solo
    espectador (medido en dic-2026). Insistir lo alarga: se le deja descansar y mientras
    tanto se entrega la última lista, que el reproductor toma como «aún no hay nada nuevo».
    """

    FRESH = 1.5  # quien pide el mismo canal a la vez comparte la respuesta
    STALE = 40.0
    RESTS = (3.0, 6.0, 10.0)
    LIMIT = 64

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # url → [lista, cuándo, rechazos seguidos, descansa hasta]
        self._items: "OrderedDict[str, list]" = OrderedDict()

    def _item(self, url: str) -> list:
        item = self._items.setdefault(url, [None, 0.0, 0, 0.0])
        self._items.move_to_end(url)
        while len(self._items) > self.LIMIT:
            self._items.popitem(last=False)
        return item

    def look(self, url: str) -> Tuple[Any, bool, int]:
        """(lista o None, ¿preguntar al CDN?, rechazos seguidos)."""
        now = time.monotonic()
        with self._lock:
            kept, at, conflicts, until = self._item(url)
            age = now - at
            usable = kept.copy() if kept is not None and age < self.STALE else None
            return usable, not (now < until or (usable is not None and age < self.FRESH)), conflicts

    def good(self, url: str, upstream: _BufferedUpstream) -> None:
        with self._lock:
            self._item(url)[:] = [upstream.copy(), time.monotonic(), 0, 0.0]

    def conflict(self, url: str) -> None:
        with self._lock:
            item = self._item(url)
            item[3] = time.monotonic() + self.RESTS[min(item[2], len(self.RESTS) - 1)]
            item[2] += 1


_LIVE_COPIES = _LiveCopies()


def _request_hls(
    handler, sess, url, ref, host, grant, catalog, *, root_request=False,
    source_headers=None, allow_http=False,
):
    """Fuentes firmadas (XuperTV): la petición al CDN va por turnos
    y la respuesta se lee entera dentro del lock, que se suelta antes de
    escribir al cliente. Así un visor lento no frena a los demás.

    Las cabeceras fijas (credencial o cookie) no necesitan turno: con él se
    encolaban los fragmentos y los de más de 2 MB llegaban cortados."""
    lock = _source_lock(host) if callable(source_headers) else None
    return _request_hls_unlocked(
        handler, sess, url, ref, host, grant, catalog, root_request=root_request,
        source_headers=source_headers, allow_http=allow_http, lock=lock,
    )


def _request_hls_unlocked(
    handler, sess, url, ref, host, grant, catalog, *, root_request=False,
    source_headers=None, allow_http=False, lock=None,
):
    ref_final = _referer_for(host, ref)

    headers = {
        "User-Agent": _UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Accept-Language": "es-419,es;q=0.9,en;q=0.8",
    }
    if ref_final:
        headers["Referer"] = ref_final
        try:
            headers["Origin"] = f"{urlparse(ref_final).scheme}://{urlparse(ref_final).netloc}"
        except Exception:
            pass

    # Fuentes que firman por petición (XuperTV): el getter se llama en cada
    # petición para que `start_moment`/`sign2` viajen frescos.
    def sign():
        try:
            extra = source_headers() if callable(source_headers) else source_headers
        except Exception as exc:  # noqa: BLE001
            print(f"[hls-proxy] cabeceras de origen: {type(exc).__name__}", flush=True)
            extra = {}
        for key, value in (extra or {}).items():
            if isinstance(value, str) and value:
                headers[key] = value

    if source_headers:
        sign()

    # Range crítico para seek (206)
    range_hdr = (handler.headers.get("Range") or "").strip()
    if range_hdr and re.fullmatch(r"bytes=\d*-\d*", range_hdr):
        headers["Range"] = range_hdr

    playlist_url = _is_playlist_url(url)
    progressive_range = root_request and not catalog and not playlist_url and "Range" in headers
    range_timeout = (6, 10) if progressive_range else _TIMEOUT if lock is None else _SOURCE_TIMEOUT
    media_headers = aether_media_headers(url, headers)
    session_headers = media_headers if media_headers is not None else headers

    # Salida por proxy solo si PLAYBACK_PROXY_LIST la habilita para este host.
    out_proxies = playback_proxies(url)

    def fetch_session(extra=None, *, via_proxy=True):
        kwargs = {"proxies": out_proxies} if (out_proxies and via_proxy) else {}
        try:
            return fetch_media(
                sess.get, url, headers={**session_headers, **(extra or {})}, catalog=catalog,
                validated=True, stream=True, redirects=media_headers is None,
                timeout=range_timeout, **kwargs,
            )
        except Exception:
            # Un proxy caído no debe dejar sin video: se reintenta desde la VM
            # (salvo PLAYBACK_PROXY_STRICT=1, cuando el host bloquea esa IP).
            if not kwargs or _proxy_strict():
                raise
            print("[hls-proxy] proxy falló, reintento directo", flush=True)
            return fetch_session(extra, via_proxy=False)

    _t_req = time.time()
    reopen_range = kept = None
    held = lock is not None and lock.acquire(timeout=_SOURCE_LOCK_WAIT)
    try:
        upstream, ask, conflicts = None, True, 0
        if lock is not None:
            kept, ask, conflicts = _LIVE_COPIES.look(url)
        if held and ask:
            # La firma lleva la hora y el CDN rechaza las que llegan desordenadas: la de
            # antes de hacer cola ya no vale.
            sign()
        if not ask:
            if kept is None:
                return _json_err(handler, 502, "source_busy", origin=host)
            upstream = kept
        elif media_headers is not None:
            upstream = fetch_session()
            reopen_range = fetch_session
        # Reuse TLS sessions for fragments and progressive files.
        if upstream is None and not playlist_url:
            try:
                upstream = fetch_session()
                reopen_range = fetch_session
            except Exception:
                pass
        if upstream is None:
            try:
                from curl_cffi import requests as creq

                upstream = fetch_media(creq.get, url, headers=headers, catalog=catalog, validated=True,
                                       stream=True, impersonate="chrome131",
                                       timeout=_TIMEOUT if lock is None else _SOURCE_TIMEOUT,
                                       **({"proxies": out_proxies} if out_proxies else {}))
            except Exception:
                upstream = fetch_session()
                reopen_range = fetch_session
        for pause in (0.3, 0.7) if source_headers and not conflicts else ():
            # XuperTV: otra petición coincidió con esta (otro proceso, o alguien que
            # siguió sin turno). Se repite con firma nueva, salvo que ya venga rechazando.
            if upstream is None or upstream.status_code != 409:
                break
            upstream.close()
            time.sleep(pause)
            sign()
            upstream = fetch_session()
        if upstream is not None and upstream.status_code in (401, 403):
            # Algunos CDN comparan la huella TLS: `requests` recibe 403 y
            # curl_cffi sirve el mismo manifiesto/fragmento (Flussonic, TV Plus).
            upstream.close()
            reopen_range = None
            try:
                from curl_cffi import requests as creq

                upstream = fetch_media(creq.get, url, headers=headers, catalog=catalog, validated=True,
                                       stream=True, impersonate="chrome131",
                                       **({"proxies": out_proxies} if out_proxies else {}))
            except Exception as exc:  # noqa: BLE001 - sin curl_cffi no hay reintento TLS
                print(f"[hls-proxy] reintento TLS: {type(exc).__name__}", flush=True)
                return _json_err(handler, 502, "upstream_unavailable", origin=host)
        if lock is not None and upstream is not None:
            # Playlist pequeña: se lee aquí para soltar el lock antes de enviar.
            upstream = _BufferedUpstream(upstream, _MAX_PLAYLIST_BYTES)
            reopen_range = None
            if ask and upstream.is_playlist():
                _LIVE_COPIES.good(url, upstream)
            elif ask:
                if upstream.status_code == 409:
                    _LIVE_COPIES.conflict(url)
                if kept is not None and upstream.status_code not in _DEAD_LINK:
                    upstream = kept
    except Exception as exc:
        print(f"[hls-proxy] upstream fail: {type(exc).__name__}", flush=True)
        if kept is None:
            return _json_err(handler, 502, "upstream_unavailable", origin=host)
        upstream = kept
    finally:
        if held:
            lock.release()

    with closing(upstream):
        return _send_hls(
            handler, upstream, url, ref_final, host, grant, catalog, media_headers, time.time() - _t_req,
            reopen_range=reopen_range if progressive_range else None, allow_http=allow_http,
        )


def _mp4_range(upstream, final):
    if upstream.status_code != 206 or upstream.headers.get("Content-Encoding", "identity").lower() != "identity":
        return None
    mime = upstream.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    mp4_path = urlparse(final).path.lower().endswith(".mp4")
    if mime != "video/mp4" and not (mp4_path and mime in ("", "application/octet-stream")):
        return None
    bounds = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", upstream.headers.get("Content-Range", ""))
    etag = upstream.headers.get("ETag", "").strip()
    if not bounds or not re.fullmatch(r'"[^"\r\n]*"', etag):
        return None
    first, last, size = map(int, bounds.groups())
    if not (first <= last < size):
        return None
    length = upstream.headers.get("Content-Length")
    if length is not None and length != str(last - first + 1):
        return None
    return first, last, size, etag


def _continuous_mp4(handler, upstream, final, chunks, bounds, reopen_range, grant):
    first, last, size, etag = bounds
    offset = first
    try:
        for chunk in chunks:
            data = chunk[:last + 1 - offset]
            offset += len(data)
            yield data
            if offset > last:
                return
    except (requests.exceptions.RequestException, OSError):
        pass

    if grant and (handler._ip_ban_reject() or not keep_alive(grant)):
        raise OSError("mp4_playback_ended")
    upstream.close()
    with closing(reopen_range({"Range": f"bytes={offset}-{last}", "If-Range": etag})) as resumed:
        resumed_url = getattr(resumed, "url", None) or final
        if resumed_url != final or _mp4_range(resumed, resumed_url) != (offset, last, size, etag):
            raise OSError("mp4_range_mismatch")
        print(f"[hls-proxy] resumed MP4 byte range at {offset}", flush=True)
        for chunk in resumed.iter_content(chunk_size=64 * 1024):
            data = chunk[:last + 1 - offset]
            offset += len(data)
            yield data
            if offset > last:
                return
    raise OSError("mp4_range_incomplete")


_DEAD_LINK = (401, 403, 404, 410)


def _send_key(handler, key: bytes) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "application/octet-stream")
    handler.send_header("Content-Length", str(len(key)))
    handler.send_header("Cache-Control", "private, no-store")
    handler.end_headers()
    try:
        handler.wfile.write(key)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _send_hls(handler, upstream, url, ref_final, host, grant, catalog, media_headers, _ttfb, *,
              reopen_range=None, allow_http=False):
    final = getattr(upstream, "url", None) or url
    status = upstream.status_code
    # Nunca redirigimos al cliente: si el upstream es 3xx ya lo siguió requests.
    if status in (301, 302, 303, 307, 308):
        return _json_err(handler, 502, f"unexpected_redirect:{status}", origin=host)

    ctype = (upstream.headers.get("Content-Type") or "").lower()

    peek = b""
    # Un solo generador para todo el cuerpo: abandonar iter_content y volver a
    # llamarlo reabre/cierra el stream de requests y devolvía sólo el primer
    # bloque (un playlist de 730 segmentos se quedaba en 61 → 10 minutos).
    stream_iter = upstream.iter_content(chunk_size=64 * 1024)
    resume_bounds = _mp4_range(upstream, final) if reopen_range else None
    if resume_bounds:
        stream_iter = _continuous_mp4(handler, upstream, final, stream_iter, resume_bounds, reopen_range, grant)
    try:
        for chunk in stream_iter:
            if chunk:
                peek = chunk
                break
    except Exception:
        return _json_err(handler, 502, "upstream_read_failed", origin=host)

    is_pl = (
        "mpegurl" in ctype
        or "m3u8" in ctype
        or ".m3u8" in final.lower()
        or peek.lstrip().startswith(b"#EXTM3U")
    )

    if is_pl or (".m3u8" in final.lower() and not peek.startswith(b"\x00")):
        chunks = [peek] if peek else []
        total = len(peek)
        for chunk in stream_iter:
            if not chunk:
                continue
            total += len(chunk)
            if total > _MAX_PLAYLIST_BYTES:
                print(
                    f"[hls-proxy] playlist truncada a {_MAX_PLAYLIST_BYTES}B host={host}",
                    flush=True,
                )
                break
            chunks.append(chunk)
        body = b"".join(chunks)
        try:
            text = body.decode("utf-8", errors="replace")
        except Exception:
            text = body.decode("latin-1", errors="replace")

        if text.lstrip().startswith("#EXTM3U"):
            if (os.environ.get("HLS_DEBUG") or "0") in ("1", "true", "yes"):
                print(
                    f"[hls-proxy] dbg bytes={len(body)} "
                    f"segs={text.count('#EXTINF')} endlist={'#EXT-X-ENDLIST' in text}",
                    flush=True,
                )
            try:
                rewritten = _rewrite_playlist(text, final, ref_final, origin="" if grant else _public_origin(handler),
                                              mode="full" if grant or media_headers else _proxy_mode(),
                                              grant=grant, live=catalog, allow_http=allow_http,
                                              path=CAST_PATH if grant and is_cast(grant) else "/api/hls")
            except (ValueError, RuntimeError):
                return _json_err(handler, 502, "playlist_unavailable", origin=host)
            data = rewritten.encode("utf-8")
            handler.send_response(200)
            handler.send_header("Content-Type", "application/vnd.apple.mpegurl")
            handler.send_header("Content-Length", str(len(data)))
            handler.send_header("Cache-Control", "private, no-store")
            handler.end_headers()
            try:
                handler.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if status == 200 and len(body) == 16:
            # Pluto etiqueta como lista de video la clave AES-128 del canal, que son 16 bytes
            # justos: al rechazarla, esos canales no abrían nunca.
            return _send_key(handler, body)
        print(
            f"[hls-proxy] not_playlist status={status} bytes={len(body)}",
            flush=True,
        )
        if status in _DEAD_LINK:
            # Enlace vencido o canal caído. Como 502 el reproductor lo tomaba por una caída de
            # red y esperaba un minuto; con 404 pide otro enlace o pasa a la siguiente fuente.
            return _json_err(handler, 404, "playlist_missing", origin=host)
        return _json_err(handler, 502, "not_a_playlist", origin=host)

    # Segmento / MP4 — passthrough con el mismo status (200 o 206)
    if status in (404, 410):
        # El origen ya no tiene ese segmento (pasa en CDNs como tiktokcdn). Como 502
        # el reproductor lo tomaba por una caída de red y se quedaba un minuto
        # reintentándolo; con 404 sabe que debe saltarlo.
        return _json_err(handler, 404, "segment_missing")
    if catalog and status in _DEAD_LINK:
        return _json_err(handler, 404, "segment_missing", origin=host)  # el permiso del canal venció
    if status not in (200, 206):
        return _json_err(handler, 502, f"upstream_status:{status}", origin=host)
    if ctype.startswith(("text/html", "application/json", "application/xhtml+xml")):
        return _json_err(handler, 502, "media_unavailable", origin=host)

    handler.send_response(status)
    handler.send_header(
        "Access-Control-Expose-Headers",
        "Content-Length, Content-Range, Accept-Ranges",
    )
    out_ctype = upstream.headers.get("Content-Type") or "application/octet-stream"
    if "html" in (out_ctype or "").lower() and status in (200, 206):
        out_ctype = "video/mp4"
    if final.lower().split("?")[0].endswith(".mp4"):
        out_ctype = upstream.headers.get("Content-Type") or "video/mp4"
    if final.lower().split("?")[0].endswith(".ts"):
        out_ctype = "video/mp2t"
    handler.send_header("Content-Type", out_ctype)
    for h in ("Content-Length", "Content-Range", "Accept-Ranges"):
        # El cliente HTTP puede descomprimir el cuerpo: el tamaño del
        # contenido codificado dejaría incompleta la respuesta del navegador.
        if h == "Content-Length" and upstream.headers.get("Content-Encoding", "identity").lower() != "identity":
            continue
        v = upstream.headers.get(h)
        if v:
            handler.send_header(h, v)
    if not upstream.headers.get("Accept-Ranges"):
        # Necesario para que el browser haga Range y bufferice MP4 por tramos
        handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Cache-Control", "private, no-store")
    handler.end_headers()
    _sent = 0
    _t_body = time.time()
    renew_at = time.monotonic() + 60
    try:
        if peek:
            handler.wfile.write(peek)
            _sent += len(peek)
        for chunk in stream_iter:
            if chunk:
                handler.wfile.write(chunk)
                _sent += len(chunk)
                now = time.monotonic()
                if grant and now >= renew_at:
                    if handler._ip_ban_reject() or not keep_alive(grant):
                        handler.close_connection = True
                        break
                    renew_at = now + 60
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        handler.close_connection = True
    except (requests.exceptions.RequestException, OSError) as exc:
        handler.close_connection = True
        print(f"[hls-proxy] media transfer interrupted: {type(exc).__name__}", flush=True)
    finally:
        if resume_bounds:
            stream_iter.close()
        # Diagnóstico de buffering: ¿tarda el hoster en responder (ttfb) o va
        # lento el flujo? Solo se anotan transferencias grandes o arranques lentos.
        _secs = max(time.time() - _t_body, 0.001)
        if _sent >= 2_000_000 or _ttfb > 2.5:
            print(
                f"[hls-proxy] {host} {status} ttfb={_ttfb:.2f}s "
                f"{_sent / 1e6:.1f}MB en {_secs:.1f}s ({_sent * 8 / _secs / 1e6:.1f} Mbps)",
                flush=True,
            )


_json_err_counts: dict = {}


def _json_err(handler: Any, status: int, error: str, *, origin: str = "") -> None:
    import json

    if status >= 500 or error in ("segment_missing", "playlist_missing"):
        # Por alojamiento: así el registro dice quién falla, no solo que algo falla.
        key = (status, error[:120], origin)
        if len(_json_err_counts) > 2000:
            _json_err_counts.clear()
        _json_err_counts[key] = _json_err_counts.get(key, 0) + 1
        count = _json_err_counts[key]
        if count <= 5 or count % 50 == 0:
            print(f"[hls-proxy] {status} {error[:160]} host={origin or '?'} x{count}", flush=True)
    body = json.dumps({"error": error}).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass
