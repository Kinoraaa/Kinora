"""URLs de reproducción publicadas por PelisSeriesHoy y Vidara."""

import re
from contextlib import closing
from html import unescape
from urllib.parse import parse_qs, urljoin, urlsplit

from streams import cancel, http_client
from streams.providers.hosters import extract_stream_urls

PELISSER_HOST = "player.pelisserieshoy.com"
_OAFSUWB_HOSTS = ("oafsuwb.com", "vidara.to")
_PELISSER_EMBED = re.compile(r"/f/tt[0-9]+(?:-[0-9]+x[0-9]+)?/?$")
_URL = re.compile(r"""(?:https://|//|/p\.php\?)[^\s"'<>]+""", re.I)


def https_url(value):
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and url.username is None and url.port in (None, 443):
            return url
    except ValueError:
        pass
    return None


def _matches_host(url, suffix):
    return url.hostname == suffix or url.hostname.endswith("." + suffix)


def _pelisser_manifest(url):
    if url.hostname != PELISSER_HOST or url.path != "/p.php":
        return False
    query = parse_qs(url.query)
    target = https_url((query.get("url") or [""])[0])
    return bool(query.get("sig") and target and _matches_host(target, "acek-cdn.com")
                and target.path.lower().endswith(".m3u8"))


def _get_document(url, referer):
    try:
        with closing(http_client.get(url, headers={"Referer": referer}, timeout=7, allow_redirects=False)) as response:
            return (response.text or "") if response.status_code == 200 else ""
    except Exception:
        cancel.check()
        return ""


def resolve_pelisser_proxy(url, referer=""):
    parsed = https_url(url)
    if parsed is None or parsed.hostname != PELISSER_HOST:
        return []
    if _pelisser_manifest(parsed):
        return [url]
    if not _PELISSER_EMBED.fullmatch(parsed.path):
        return []

    html = unescape(_get_document(url, referer or f"https://{PELISSER_HOST}/")).replace("\\/", "/")
    candidates = []
    for match in _URL.finditer(html):
        candidate = urljoin(url, match.group())
        parsed = https_url(candidate)
        if parsed is not None and _pelisser_manifest(parsed):
            candidates.append(candidate)
    return list(dict.fromkeys(candidates))


def resolve_oafsuwb(url, referer=""):
    parsed = https_url(url)
    if parsed is None or not any(_matches_host(parsed, host) for host in _OAFSUWB_HOSTS):
        return []
    html = unescape(_get_document(url, referer or url)).replace("\\/", "/")
    candidates = []
    for candidate in extract_stream_urls(html, url):
        media = https_url(candidate)
        if media and _matches_host(media, "97bf1.com") and media.query and media.path.lower().endswith(".m3u8"):
            candidates.append(candidate)
    return candidates
