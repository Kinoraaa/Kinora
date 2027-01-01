"""Permisos opacos de reproducción, vinculados al navegador, red y sesión."""

from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
import hmac
from types import SimpleNamespace
from ipaddress import IPv6Address, ip_address, ip_network
import os
import re
import secrets
from threading import Lock
import time
from urllib.parse import urlencode, urlsplit


_COOKIE = "kinora_media"
_VISIT_COOKIE = "kinora_media_visit"
_VISIT_SECONDS = 24 * 3600
_COOKIE_KEY = secrets.token_bytes(32)
# Ventana para estrenar el permiso con la primera petición del player.
# 60 s se quedaba corto: si el navegador insistía con la URL directa (hls.js
# reintenta el manifiesto) o el usuario volvía a un proveedor ya cargado, el
# proxy contestaba 403 playback_expired aunque el stream existiera. El permiso
# sigue atado a navegador, red y origen, así que alargar la ventana no lo
# comparte con nadie.
START_SECONDS = 300
_IDLE_SECONDS = 15 * 60
# Una película en pausa no pide nada: con 15 minutos, al volver había que buscarla de nuevo.
_PAUSED_SECONDS = 3 * 60 * 60
MAX_AGE_SECONDS = 8 * 60 * 60
# Una película pausada en la TV no tiene un reproductor que renueve el permiso.
_CAST_IDLE_SECONDS = 60 * 60
CAST_PATH = "/api/cast"
LIVE_LINK_SECONDS = 120
MAX_SOURCES = 16
_MAX_GRANTS = 8192
_ACTIVE_DEVICE_SECONDS = 90
# Un canal en vivo abierto pide datos cada pocos segundos: si calla este tiempo, ya se cerró.
_ACTIVE_LIVE_SECONDS = 20
_LIMITS = {"manifest": (8, 30), "segment": (96, 360), "download": (4, 12)}
_CHALLENGE_SECONDS = 60
_COOKIE_SECONDS = 90 * 86400
_grants = OrderedDict()
_challenges = OrderedDict()
_titles_by_network = OrderedDict()
_guest_titles = OrderedDict()
_lock = Lock()


@dataclass
class Playback:
    browser: str
    network: str
    origin: str
    user_id: str
    session: str
    kind: str
    sources: tuple
    until: float
    expires: float
    activate_until: float
    active: bool = False
    last_seen: float = 0
    limits: dict = field(default_factory=dict)
    other_networks: set = field(default_factory=set)
    # Permiso para una TV (Chromecast): sin cookies, por /api/cast.
    cast: bool = False
    subtitle: int = 0
    tv_networks: dict = field(default_factory=dict)


def client_network(ip):
    try:
        address = ip_address(ip)
    except ValueError:
        return ""
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ip_network((address, 64), strict=False))
    return str(address)


def _bound_network(ip):
    bind_ip = os.environ.get("KINORA_BIND_PLAYBACK_IP", "1").strip().lower() not in ("0", "false", "no", "off")
    return client_network(ip) if bind_ip else ""


def _digest(value):
    return hmac.digest(_COOKIE_KEY, value.encode("utf-8"), "sha256").hex()


def _cookie_signature(browser, network, expires="", *, purpose="media-cookie"):
    secret = os.environ.get("STREAM_SIGN_KEY", "").encode("utf-8") or _COOKIE_KEY
    return hmac.digest(secret, f"{purpose}\n{browser}\n{network}\n{expires}".encode(), "sha256").hex()


def _cookies(headers):
    # SimpleCookie descarta la cabecera entera si una cookie ajena (publicidad,
    # analítica) trae caracteres raros, y el visitante quedaba bloqueado.
    cookies = {}
    for part in (headers.get("Cookie") or "").split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name.startswith("kinora_"):
            cookies[name] = SimpleNamespace(value=value.strip().strip('"'))
    return cookies


def _browser(cookies, network):
    value = cookies[_COOKIE].value if _COOKIE in cookies else ""
    if re.fullmatch(r"[0-9a-f]{48}\.[0-9]{10}\.[0-9a-f]{64}", value):
        browser, expires, signature = value.split(".")
        if int(expires) > time.time() and hmac.compare_digest(signature, _cookie_signature(browser, network, expires)):
            return browser
    return ""


def browser_id(headers, *, ip):
    return _browser(_cookies(headers), _bound_network(ip))


# Subtítulos: solo para navegadores que pasaron la barrera de /api/stream hace
# poco. Clientes que copian el catálogo (plugins de terceros) no la pasan y
# gastaban la cuota de OpenSubtitles con /api/subs.
_SUBTITLE_TTL = 6 * 3600
_subtitle_browsers = OrderedDict()


def allow_subtitles(headers, *, ip):
    browser = browser_id(headers, ip=ip)
    if not browser:
        return
    key = _digest(browser)
    with _lock:
        _subtitle_browsers[key] = time.monotonic() + _SUBTITLE_TTL
        _subtitle_browsers.move_to_end(key)
        while len(_subtitle_browsers) > _MAX_GRANTS:
            _subtitle_browsers.popitem(last=False)


def subtitles_allowed(headers, *, ip):
    browser = browser_id(headers, ip=ip)
    if not browser:
        return False
    with _lock:
        until = _subtitle_browsers.get(_digest(browser))
    return until is not None and until > time.monotonic()


def has_document_visit(headers, *, ip, origin):
    cookies = _cookies(headers)
    value = cookies[_VISIT_COOKIE].value if _VISIT_COOKIE in cookies else ""
    if not origin or not re.fullmatch(r"[0-9a-f]{48}\.[0-9]{10}\.[0-9a-f]{64}", value):
        return False
    visitor, expires, signature = value.split(".")
    if int(expires) <= time.time():
        return False
    expected = _cookie_signature(visitor, _bound_network(ip), expires, purpose=f"media-visit:{origin}")
    return hmac.compare_digest(signature, expected)


_CHROME_79 = re.compile(r"\bChrome/79\.")


def _fetch_dest(headers, expected):
    """¿Sec-Fetch-Dest es uno de los esperados?

    Chrome 79 (televisores LG de 2021) manda las demás Sec-Fetch-*, pero esta nació en la 80:
    solo a esa versión se le acepta que falte. No abre nada nuevo a un imitador, que igual puede
    escribir la cabecera completa.
    """
    dest = headers.get("Sec-Fetch-Dest")
    return dest in expected or (dest is None and bool(_CHROME_79.search(headers.get("User-Agent") or "")))


def document_visit_cookie(headers, *, ip, origin, embed=False):
    # El iframe de /embed/* carga como documento de marco (Sec-Fetch-Dest: iframe).
    # Fuera de esa ruta se sigue exigiendo una navegación de documento normal.
    dests = ("document", "iframe") if embed else ("document",)
    if not origin or headers.get("Sec-Fetch-Mode") != "navigate" or not _fetch_dest(headers, dests):
        return None
    if has_document_visit(headers, ip=ip, origin=origin):
        return None
    visitor = secrets.token_hex(24)
    expires = str(int(time.time()) + _VISIT_SECONDS)
    signature = _cookie_signature(visitor, _bound_network(ip), expires, purpose=f"media-visit:{origin}")
    # En el iframe de terceros la cookie debe viajar en contexto cross-site.
    flags = "Secure; SameSite=None; Partitioned" if embed else "Secure; SameSite=Lax"
    return (f"{_VISIT_COOKIE}={visitor}.{expires}.{signature}; Path=/; HttpOnly; "
            f"{flags}; Max-Age={_VISIT_SECONDS}")


def _session_fingerprint(cookies):
    from streams.auth_session import COOKIE_NAME

    return _digest(cookies[COOKIE_NAME].value) if COOKIE_NAME in cookies else ""


def renewal_binding(headers, *, browser, ip, origin, user_id):
    session = _session_fingerprint(_cookies(headers)) if user_id else ""
    return (browser, client_network(ip), origin, user_id, session)


def request_origin(value, *, referer=False):
    try:
        url = urlsplit(value)
        if url.scheme not in ("https", "http") or not url.hostname or url.username is not None:
            return ""
        if not referer and (url.path not in ("", "/") or url.query or url.fragment):
            return ""
        port = url.port
    except ValueError:
        return ""
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    default_port = 443 if url.scheme == "https" else 80
    return f"{url.scheme}://{host}" + (f":{port}" if port not in (None, default_port) else "")


def browser_request(headers, origin, *, native=False, local=False):
    ua = (headers.get("User-Agent") or "").lower()
    if not origin or not ua or any(marker in ua for marker in ("kino/", "okhttp", "dart/")):
        return False
    referrer = headers.get("Referer") or ""
    if request_origin(referrer, referer=True) != origin:
        if not local or urlsplit(request_origin(referrer, referer=True)).hostname not in ("localhost", "127.0.0.1", "::1"):
            return False
    if urlsplit(referrer).path.startswith(("/api/", "/assets/")):
        return False
    site, mode, dest = (headers.get(f"Sec-Fetch-{key}") for key in ("Site", "Mode", "Dest"))
    if site == "same-origin":
        if _fetch_dest(headers, ("empty",)) and mode in ("cors", "same-origin"):
            return True
        return native and _fetch_dest(headers, ("video", "audio")) and mode in ("cors", "no-cors", "same-origin")
    return (native and site is mode is dest is None
            and os.environ.get("KINORA_MEDIA_ALLOW_HEADERLESS") == "1")


def bootstrap(headers, *, ip, secure, origin, challenge_seconds=_CHALLENGE_SECONDS, embed=False):
    browser = browser_id(headers, ip=ip)
    response_headers = None
    if not browser:
        browser = secrets.token_hex(24)
        expires = str(int(time.time()) + _COOKIE_SECONDS)
        signature = _cookie_signature(browser, _bound_network(ip), expires)
        if embed and secure:
            # El reproductor vive en un iframe de terceros: cookie particionada
            # (CHIPS) para que el navegador la envíe dentro de ese marco.
            flags = "SameSite=None; Secure; Partitioned"
        else:
            flags = "SameSite=Strict" + ("; Secure" if secure else "")
        value = f"{_COOKIE}={browser}.{expires}.{signature}; Path=/api; HttpOnly; {flags}; Max-Age={_COOKIE_SECONDS}"
        response_headers = {"Set-Cookie": value}
    nonce = secrets.token_hex(32)
    now = time.monotonic()
    with _lock:
        while _challenges and (next(iter(_challenges.values()))[0] <= now or len(_challenges) >= _MAX_GRANTS):
            _challenges.popitem(last=False)
        _challenges[nonce] = (now + challenge_seconds, browser, client_network(ip), origin)
    return nonce, response_headers


def consume_challenge(headers, *, browser, ip, origin):
    token = headers.get("X-Kinora-Media") or ""
    nonce, _, proof = token.partition(".")
    if not re.fullmatch(r"[0-9a-f]{64}\.[0-9a-f]{64}", token):
        return False
    if not hmac.compare_digest(sha256(nonce.encode()).hexdigest(), proof):
        return False
    with _lock:
        challenge = _challenges.get(nonce)
        if challenge and challenge[0] > time.monotonic() and challenge[1:] == (browser, client_network(ip), origin):
            del _challenges[nonce]
            return True
    return False


def issue(headers, kind, *, ip, origin, sources, user_id=""):
    network = _bound_network(ip)
    cookies = _cookies(headers)
    browser = _browser(cookies, network)
    if not browser:
        return ""
    grant = secrets.token_hex(16)
    now = time.monotonic()
    expires = now + MAX_AGE_SECONDS
    entry = Playback(_digest(browser), network, origin, user_id, _session_fingerprint(cookies) if user_id else "",
                     kind, tuple(sources)[:MAX_SOURCES], now + START_SECONDS, expires, now + START_SECONDS)
    with _lock:
        if len(_grants) >= _MAX_GRANTS:
            for token, old in list(_grants.items()):
                if old.until <= now:
                    del _grants[token]
            if len(_grants) >= _MAX_GRANTS:
                _grants.popitem(last=False)
        _grants[grant] = entry
    return grant


def issue_cast(headers, *, ip, origin, grant, slot, subtitle=0):
    """Permiso para que la TV lea UNA fuente que este navegador ya podía ver.

    La TV no tiene las cookies del navegador, así que el enlace vale por sí solo:
    por eso cubre una sola fuente, hay que abrirlo en los primeros minutos, queda
    atado a la red que lo abre y cada navegador tiene como mucho uno a la vez.
    """
    now = time.monotonic()
    with _lock:
        entry = _grants.get(grant)
        # `until` no se mira: si el video va directo del CDN al navegador, el
        # permiso del proxy no se usa y caduca aunque se siga viendo.
        if (entry is None or entry.cast or entry.expires <= now or not 0 <= slot < len(entry.sources)
                or _mismatch(headers, entry, ip, origin, grant)):
            return ""
        for token in [token for token, old in _grants.items() if old.cast and old.browser == entry.browser]:
            del _grants[token]
        if len(_grants) >= _MAX_GRANTS:
            _grants.popitem(last=False)
        token = secrets.token_hex(16)
        _grants[token] = Playback(entry.browser, entry.network, origin, entry.user_id, entry.session, entry.kind,
                                  (entry.sources[slot],), now + START_SECONDS, now + MAX_AGE_SECONDS,
                                  now + START_SECONDS, cast=True, subtitle=subtitle)
        return token


def is_cast(grant):
    with _lock:
        entry = _grants.get(grant)
        return bool(entry and entry.cast)


def _tv_network_allowed(entry, ip):
    """La primera red que abre el enlace se queda con él (una IPv4 y una IPv6)."""
    network = client_network(ip)
    return bool(network) and entry.tv_networks.setdefault(_family(network), network) == network


def cast_subtitle(grant, *, ip):
    """`file_id` de los subtítulos que se enviaron con este permiso, o 0."""
    with _lock:
        entry = _grants.get(grant)
        if not entry or not entry.cast or entry.until <= time.monotonic() or not _tv_network_allowed(entry, ip):
            return 0
        return entry.subtitle


def _idle_seconds(entry):
    if entry.cast:
        return _CAST_IDLE_SECONDS
    return _PAUSED_SECONDS if entry.kind == "vod" else _IDLE_SECONDS


def root_url(grant, index):
    return "/api/hls?" + urlencode({"p": grant, "k": index})


def _take(entry, role, now):
    burst, per_minute = _LIMITS[role]
    balance, last = entry.limits.get(role, (burst, now))
    balance = min(burst, balance + (now - last) * per_minute / 60)
    if balance < 1:
        return False
    entry.limits[role] = (balance - 1, now)
    return True


def _limits_devices():
    """Tope de dispositivos por cuenta. Ver contenido no exige iniciar sesión."""
    return os.environ.get("KINORA_MEDIA_REQUIRE_LOGIN", "1").strip().lower() in ("1", "true", "yes", "on")


def _device_allowed(entry, now):
    if (entry.active and entry.last_seen > now - _ACTIVE_DEVICE_SECONDS) or not entry.user_id or not _limits_devices():
        return True
    devices = {other.browser for other in _grants.values()
               if other.user_id == entry.user_id and other.active and other.until > now
               and other.last_seen > now - _ACTIVE_DEVICE_SECONDS}
    return entry.browser in devices or len(devices) < 4


def _max_proxied_per_network():
    try:
        return max(0, int(os.environ.get("KINORA_MAX_PROXIED_PER_NETWORK", "6")))
    except ValueError:
        return 6


def _network_allowed(entry, grant, now):
    """Tope de reproducciones por proxy a la vez desde una misma red.

    Solo se cuenta al activar un permiso nuevo: lo que ya se está viendo no se
    corta. Una casa con varias pantallas cabe de sobra; un abuso que abre muchos
    streams desde una IP ya no consume el ancho de banda de la VM. Los canales en
    vivo dejan de contar enseguida: al hacer zapping, los ya cerrados llenaban el
    cupo y el siguiente canal no abría.
    """
    limit = _max_proxied_per_network()
    if entry.active or not limit or not entry.network:
        return True
    playing = sum(
        1 for token, other in _grants.items()
        if token != grant and other.network == entry.network and other.active
        and other.until > now
        and other.last_seen > now - (_ACTIVE_LIVE_SECONDS if other.kind == "live" else _ACTIVE_DEVICE_SECONDS)
    )
    if playing < limit:
        return True
    print(f"[media-security] proxied_stream_limit network={_digest(entry.network)[:12]} active={playing}", flush=True)
    return False


def _family(network):
    return "v6" if ":" in (network or "") else "v4" if network else "none"


def _mismatch(headers, entry, ip, origin, grant):
    """Motivo por el que la petición no es del navegador que recibió el permiso ("" si lo es)."""
    network = _bound_network(ip)
    if network != entry.network:
        if len(entry.other_networks) < 3:
            entry.other_networks.add(network)
            if len(entry.other_networks) == 3:
                print(f"[media-security] multi_network token={_digest(grant)[:12]} "
                      f"user={_digest(entry.user_id)[:12] if entry.user_id else 'guest'} "
                      f"origin={entry.origin} networks=3", flush=True)
        # Solo la familia (v4/v6), nunca la IP: distingue un cambio IPv4↔IPv6 del mismo equipo.
        return f"network:{_family(entry.network)}->{_family(network)}"
    if not origin or origin != entry.origin:
        return "origin"
    cookies = _cookies(headers)
    browser = _browser(cookies, network)
    if not browser or not hmac.compare_digest(entry.browser, _digest(browser)):
        return "browser"
    if entry.user_id and not (entry.session and hmac.compare_digest(entry.session, _session_fingerprint(cookies))):
        return "session"
    return ""


def _match(headers, entry, ip, origin, grant):
    return not _mismatch(headers, entry, ip, origin, grant)


def _deny(handler, query, reason):
    """403 con motivo en el log: sin esto no se sabía qué condición fallaba."""
    try:
        role = "manifest" if query.get("k") is not None else (query.get("m") or "?")
        grant = (query.get("p") or "")[:6]
        print(f"[media] deny {reason} role={role} grant={grant}", flush=True)
    except Exception:  # noqa: BLE001 - el log nunca debe tumbar la respuesta
        pass
    return None, 403


def _inherit_signing(sources, parsed, *, segment=False):
    """Una playlist hija (variante de calidad) del mismo host que una fuente que
    firma por petición (XuperTV) hereda su getter de cabeceras y el permiso
    http; sin esto el CDN recibía la variante sin `Content-Auth`.

    Los segmentos heredan solo las cabeceras fijas (Vimeos exige su credencial
    `X-XVS-Playback` en cada fragmento y sin ella responde 403); los de XuperTV
    ya van autorizados en la URL y no deben pasar por su firma. Siempre dentro
    del mismo grant y por host exacto; otros hosts siguen como URLs normales.
    """
    if len(parsed) != 2:
        return parsed
    host = (urlsplit(str(parsed[0])).hostname or "").lower()
    for source in sources:
        if len(source) > 2 and not (segment and callable(source[2])) and host and (urlsplit(str(source[0])).hostname or "").lower() == host:
            return (*parsed, *source[2:])
    return parsed


def open_media(handler, query, *, download=False, cast=False):
    """Devuelve (url, ref, tipo) y deniega antes de contactar al origen."""
    grant = query.get("p", "")
    slot = query.get("k")
    if not re.fullmatch(r"[0-9a-f]{32}", grant) or download and slot is None:
        return _deny(handler, query, "bad_grant")
    origin = "" if cast else handler._media_origin(allow_native=not download)
    ip = handler._client_ip()
    now = time.monotonic()
    role = "download" if download else "manifest" if slot is not None else query.get("m")
    if role not in _LIMITS or slot is None and role == "download":
        return _deny(handler, query, "bad_role")
    if slot is not None and not re.fullmatch(r"[0-9]{1,2}", slot):
        return _deny(handler, query, "bad_slot")

    with _lock:
        entry = _grants.get(grant)
        if entry is None:
            return _deny(handler, query, "grant_unknown")
        if entry.until <= now:
            return _deny(handler, query, "grant_expired")
        if entry.cast is not cast:
            return _deny(handler, query, "grant_kind")
        mismatch = ("" if _tv_network_allowed(entry, ip) else "tv_network") if cast else _mismatch(
            handler.headers, entry, ip, origin, grant)
        if mismatch:
            return _deny(handler, query, f"grant_mismatch:{mismatch}")
        if download and entry.kind != "vod":
            return _deny(handler, query, "not_vod")
        if not download and slot is not None and not entry.active:
            if entry.activate_until <= now or not cast and not browser_request(
                handler.headers, origin, native=True, local=handler._local_preview(),
            ):
                return _deny(handler, query, "activation")
        if slot is not None:
            index = int(slot)
            if index >= len(entry.sources):
                return _deny(handler, query, "slot_range")
            parsed = entry.sources[index]
        else:
            if not entry.active:
                return _deny(handler, query, "inactive")
            from streams.signing import verify_signed

            parsed, _ = verify_signed(query)
            if parsed is None:
                return _deny(handler, query, "bad_signature")
            parsed = _inherit_signing(entry.sources, parsed, segment=role != "manifest")
        if not _device_allowed(entry, now):
            return None, 429
        if not download and not _network_allowed(entry, grant, now):
            return None, 429
        if not _take(entry, role, now):
            return None, 429
        if not download:
            entry.active = True
        entry.last_seen = now
        entry.until = min(entry.expires, now + _idle_seconds(entry))
        _grants.move_to_end(grant)
        # Fuentes de 2 elementos: (url, ref). Las que firman por petición añaden
        # (getter_de_cabeceras, permitir_http) y se devuelven tal cual.
        return (*parsed[:2], entry.kind, *parsed[2:]), 200


def keep_alive(grant, *, download=False):
    """Continúa una respuesta abierta sin consumir otro uso del presupuesto."""
    now = time.monotonic()
    with _lock:
        entry = _grants.get(grant)
        if not entry or (not entry.active and not download) or entry.until <= now:
            return False
        entry.last_seen = now
        entry.until = min(entry.expires, now + _idle_seconds(entry))
        _grants.move_to_end(grant)
        return True


def allow_title(ip, title):
    """Acota títulos distintos por red usando una ventana de un minuto."""
    key = client_network(ip)
    now = time.monotonic()
    with _lock:
        if key not in _titles_by_network:
            if len(_titles_by_network) >= _MAX_GRANTS:
                _titles_by_network.popitem(last=False)
            _titles_by_network[key] = (now + 60, set())
        until, titles = _titles_by_network[key]
        if until <= now:
            until, titles = _titles_by_network[key] = (now + 60, set())
        _titles_by_network.move_to_end(key)
        if title in titles:
            return True
        if len(titles) >= 16:
            if len(titles) == 16:
                print(f"[media-security] distinct_title_limit network={_digest(key)[:12]}", flush=True)
                titles.add("")
            return False
        titles.add(title)
        return True


# Títulos distintos que un invitado puede buscar desde una red: (por hora, por día).
# La red que más ve pide unos 18 por hora y 21 en un día; quien copia el catálogo pide
# cientos. Quien no pasó el captcha (navegadores de TV, donde no carga) tiene la mitad:
# decir «soy una TV» es solo una cabecera y no puede valer más que verificarse.
GUEST_TITLES = {True: (60, 200), False: (30, 100)}


def allow_guest_title(ip, title, *, verified, purpose="play"):
    """Tope por hora y por día; volver a un título ya contado no gasta cupo."""
    key = (client_network(ip), purpose)
    now = time.monotonic()
    hourly, daily = GUEST_TITLES[bool(verified)]
    with _lock:
        titles = _guest_titles.setdefault(key, OrderedDict())
        _guest_titles.move_to_end(key)
        while len(_guest_titles) > _MAX_GRANTS:
            _guest_titles.popitem(last=False)
        while titles and next(iter(titles.values())) <= now - 86400:
            titles.popitem(last=False)
        if title in titles:
            return True
        if len(titles) < daily and sum(1 for at in titles.values() if at > now - 3600) < hourly:
            titles[title] = now
            return True
    print(f"[media-security] guest_title_limit network={_digest(key[0])[:12]} "
          f"verified={int(bool(verified))} {purpose}", flush=True)
    return False


def revoke(*, prefix="", user_id=""):
    with _lock:
        matches = [grant for grant, entry in _grants.items()
                   if (prefix and (grant.startswith(prefix) or _digest(grant).startswith(prefix)))
                   or (user_id and entry.user_id == user_id)]
        for grant in matches:
            del _grants[grant]
        return len(matches)
