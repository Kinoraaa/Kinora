"""Optional Turnstile verification before Kinora issues playback sources."""

from collections import OrderedDict
from hashlib import sha256
import json
import os
import re
from threading import Lock
from time import monotonic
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
    r"smart[- ]?tv|hbbtv|tizen|web[o0]s|netcast|(?:android|google) tv|\bAFT[A-Z0-9]+\b|bravia|\bshield\b|tv safari",
    re.I,
)


def is_tv_browser(user_agent):
    return bool(user_agent) and bool(_TV_BROWSER.search(str(user_agent)[:512]))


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
    if not browser:
        return False
    key = _key(headers, browser, ip, origin, config)
    with _lock:
        return _verified.get(key, 0) > monotonic()


def verify(headers, *, browser, ip, origin, config):
    token = headers.get("X-Kinora-Turnstile") or ""
    if not 1 <= len(token) <= 2048:
        return "media_turnstile_required"
    nonce = headers["X-Kinora-Media"].partition(".")[0]
    request = Request(_VERIFY_URL, data=urlencode({"secret": config[1], "response": token}).encode())
    try:
        with urlopen(request, timeout=5) as response:
            result = json.loads(response.read(16384))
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
