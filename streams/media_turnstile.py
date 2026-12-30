"""Optional Turnstile verification before Kinora issues playback sources."""

from collections import OrderedDict
from hashlib import sha256
import hmac
import json
import os
import re
from secrets import token_hex
from threading import Lock
from time import monotonic, time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from streams.playback_access import _cookies, _session_fingerprint, client_network


ACTION = "playback"
CHALLENGE_SECONDS = 300
_VERIFIED_SECONDS = 10 * 60
_MAX_VERIFIED = 8192
_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_verified = OrderedDict()
_lock = Lock()


# Navegadores de TV (mismo patrón que src/lib/tvMode.jsx). En ellos el widget
# de Turnstile se quedaba cargando sin fin y bloqueaba la reproducción.
_TV_BROWSER = re.compile(
    r"smart[-_ ]?tv|hbbtv|tizen|web[o0]s|netcast|\btv\b|\bmitv|\bAFT[A-Z0-9]+\b|bravia|\bshield\b"
    r"|chromecast|crkey|vidaa|viera|\broku\b|\b[a-z]*stb[a-z]*\d+|\b[24]k\b|streaming box"
    r"|\bhidpt|\bhi3[57]\d\d",
    re.I,
)


def is_tv_browser(user_agent):
    return bool(user_agent) and bool(_TV_BROWSER.search(str(user_agent)[:512]))


TV_COOKIE = "kinora_tv"


def visitor_agent(headers):
    """User-Agent del visitante; «Smart TV» si la página reconoció una TV.

    Muchas cajas y TV con Android solo dicen su modelo («AI PONT», «V81»): la página
    las distingue porque no tienen pantalla táctil, o porque está en modo TV, y lo
    deja en una cookie. No es más falsificable que el propio User-Agent.
    """
    cookie = _cookies(headers).get(TV_COOKIE)
    if cookie is not None and cookie.value == "1":
        return "Smart TV"
    return headers.get("User-Agent") or ""


def configuration(user, user_agent=""):
    mode = os.environ.get("KINORA_TURNSTILE_MODE", "off").strip().lower()
    # Con sesión iniciada no hay captcha (la cuenta ya pasó por OAuth), salvo
    # en el modo "strict", que lo pide a todos menos a los administradores.
    if mode == "off" or (user and mode != "strict") or is_tv_browser(user_agent):
        return None
    # Administradores (KINORA_ADMINS) nunca ven el captcha: la sesión ya está
    # verificada por OAuth y así pueden probar la reproducción sin fricción.
    uid = str(user.get("id") or "") if isinstance(user, dict) else ""
    if uid:
        from streams.comments import is_admin

        if is_admin(uid):
            return None
    return (
        os.environ.get("KINORA_TURNSTILE_SITE_KEY", "").strip(),
        os.environ.get("KINORA_TURNSTILE_SECRET_KEY", "").strip(),
    )


def _key(headers, browser, ip, origin, config):
    key_digest = sha256(config[1].encode()).digest()
    return (browser, client_network(ip), origin, _session_fingerprint(_cookies(headers)), key_digest)


def verified(headers, *, browser, ip, origin, config):
    # Quien pasó la verificación al entrar al sitio no vuelve a verla en el reproductor.
    if site_passed(headers, origin, ip):
        return True
    if not browser:
        return False
    key = _key(headers, browser, ip, origin, config)
    with _lock:
        return _verified.get(key, 0) > monotonic()


def _siteverify(secret, token):
    request = Request(_VERIFY_URL, data=urlencode({"secret": secret, "response": token}).encode())
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read(16384))


# ── Verificación única al entrar al sitio ───────────────────────────────
# Un solo desafío por navegador al abrir Kinora; deja una cookie firmada que
# el reproductor acepta en lugar de pedir otro captcha por cada título.
SITE_ACTION = "site"
SITE_COOKIE = "kinora_human"


def site_seconds():
    try:
        hours = float(os.environ.get("KINORA_TURNSTILE_SITE_HOURS", "24"))
    except ValueError:
        hours = 24.0
    return int(min(max(hours, 1.0), 24.0 * 30) * 3600)


def site_configuration(user_agent=""):
    """Claves de Turnstile para la entrada al sitio, o None si no aplica."""
    mode = os.environ.get("KINORA_TURNSTILE_MODE", "off").strip().lower()
    if mode == "off" or is_tv_browser(user_agent):
        return None
    return (
        os.environ.get("KINORA_TURNSTILE_SITE_KEY", "").strip(),
        os.environ.get("KINORA_TURNSTILE_SECRET_KEY", "").strip(),
    )


def _site_mac(payload):
    secret = (os.environ.get("STREAM_SIGN_KEY") or os.environ.get("KINORA_TURNSTILE_SECRET_KEY") or "").encode()
    return hmac.new(sha256(b"kinora-site-pass:" + secret).digest(), payload.encode(), sha256).hexdigest()[:40]


# Redes desde las que se usó cada verificación. Un teléfono alterna entre wifi y datos;
# la misma cookie en más redes es una copia repartida y vuelve a pedir el captcha.
_MAX_PASS_NETWORKS = 6
_pass_networks = OrderedDict()


def _pass_network_allowed(nonce, ip):
    network = client_network(ip)
    with _lock:
        networks = _pass_networks.setdefault(nonce, set())
        _pass_networks.move_to_end(nonce)
        while len(_pass_networks) > _MAX_VERIFIED:
            _pass_networks.popitem(last=False)
        if network not in networks and len(networks) >= _MAX_PASS_NETWORKS:
            return False
        networks.add(network)
    return True


def site_passed(headers, origin, ip=""):
    cookies = _cookies(headers)
    value = cookies[SITE_COOKIE].value if SITE_COOKIE in cookies else ""
    match = re.fullmatch(r"([0-9]{10})\.([0-9a-f]{16})\.([0-9a-f]{40})", value)
    if not match or int(match[1]) <= time():
        return False
    host = urlsplit(origin or "").hostname or ""
    if not hmac.compare_digest(match[3], _site_mac(f"{match[1]}.{match[2]}.{host}")):
        return False
    return not ip or _pass_network_allowed(match[2], ip)


def site_cookie(origin, *, secure, embed=False):
    expires = int(time()) + site_seconds()
    nonce = token_hex(8)
    host = urlsplit(origin or "").hostname or ""
    value = f"{expires}.{nonce}.{_site_mac(f'{expires}.{nonce}.{host}')}"
    same_site = "SameSite=None; Secure; Partitioned" if embed and secure else "SameSite=Lax" + ("; Secure" if secure else "")
    return f"{SITE_COOKIE}={value}; Path=/; Max-Age={site_seconds()}; HttpOnly; {same_site}"


def site_verify(token, origin, config):
    """'' si el token es válido; si no, un código de error."""
    if not isinstance(token, str) or not 1 <= len(token) <= 2048:
        return "site_turnstile_required"
    try:
        result = _siteverify(config[1], token)
    except (OSError, ValueError):
        return "site_turnstile_unavailable"
    if (
        not isinstance(result, dict)
        or result.get("success") is not True
        or result.get("hostname") != urlsplit(origin or "").hostname
        or result.get("action") != SITE_ACTION
    ):
        return "site_turnstile_failed"
    return ""


def verify(headers, *, browser, ip, origin, config):
    token = headers.get("X-Kinora-Turnstile") or ""
    if not 1 <= len(token) <= 2048:
        return "media_turnstile_required"
    nonce = headers["X-Kinora-Media"].partition(".")[0]
    try:
        result = _siteverify(config[1], token)
    except (OSError, ValueError):
        return "media_turnstile_unavailable"
    if (
        not isinstance(result, dict)
        or result.get("success") is not True
        or result.get("hostname") != urlsplit(origin).hostname
        or result.get("action") != ACTION
        or result.get("cdata") != nonce
    ):
        return "media_turnstile_failed"
    key = _key(headers, browser, ip, origin, config)
    now = monotonic()
    with _lock:
        while _verified and (next(iter(_verified.values())) <= now or len(_verified) >= _MAX_VERIFIED):
            _verified.popitem(last=False)
        _verified.pop(key, None)
        _verified[key] = now + _VERIFIED_SECONDS
    return ""
