"""French TV episodes from the Frembed public player."""
import os
from urllib.parse import urlsplit

from streams import guarded_requests as requests

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.providers.hosters import UQLOAD_MIRRORS, VOE_ALIASES, looks_like_stream, resolve_hoster_url


_BASES = (
    "https://frembed.rest",
    "https://frembed.shop",
    "https://frembed.bar",
    "https://frembed.click",
)
_EMBED_HOSTS = frozenset((*UQLOAD_MIRRORS, *VOE_ALIASES))
_MEDIA_DOMAINS = (*UQLOAD_MIRRORS, "voe-network.net")
_FIELDS = (
    ("vf", ("link4", "link", "link1", "link2", "link3", "link5", "link6", "link7")),
    ("vostfr", ("link4vostfr", "link_vostfr", "link1vostfr", "link2vostfr", "link3vostfr")),
)


def _bases():
    """Dominios del player, en orden de prueba.

    Frembed rota de dominio (pics → shop/bar/click → rest) y la API sólo acepta
    el Referer del host FINAL de la redirección: pedir `/api/series` con el
    Referer de un TLD viejo devuelve 403 «Invalid Referer». Por eso se prueban
    los candidatos hasta que uno responde 200 con su propio Referer.
    """
    extra = [base.strip().rstrip("/") for base in (os.environ.get("FREMBED_BASE_URL") or "").split(",") if base.strip()]
    return tuple(dict.fromkeys([*extra, *_BASES]))


def _media_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    return (
        parts.scheme == "https" and parts.netloc == host and looks_like_stream(url)
        and any(host == domain or host.endswith("." + domain) for domain in _MEDIA_DOMAINS)
    )


class FrembedProvider(BaseProvider):
    name = "frembed"
    langs = ("fr",)

    def resolve_movie(self, content_id):
        return empty_result(self.name, error="frembed_movies_not_available")

    def resolve_tv(self, content_id, season=1, episode=1):
        cid = str(content_id)
        if not cid.isascii() or not cid.isdigit():
            return empty_result(self.name, error="frembed_needs_tmdb")

        error = "frembed_bad_response"
        for base in _bases():
            player = f"{base}/embed/serie/{cid}?sa={season}&epi={episode}"
            try:
                cancel.check()
                with requests.Session() as session:
                    session.headers.update({"Referer": player})
                    response = session.get(
                        f"{base}/api/series",
                        params={"id": cid, "idType": "tmdb", "sa": season, "epi": episode},
                        timeout=5, allow_redirects=False,
                    )
                    if response.status_code != 200:
                        error = f"frembed_http_{response.status_code}"
                        continue
                    data = response.json()
                    if not isinstance(data, dict) or (
                        str(data.get("tmdb")), data.get("sa"), data.get("epi")
                    ) != (cid, season, episode):
                        error = "frembed_wrong_episode"
                        continue
                    return self._sources(session, data, player, base)
            except requests.Timeout:
                error = "frembed_timeout"
            except (requests.RequestException, ValueError):
                error = "frembed_bad_response"
        return empty_result(self.name, error=error)

    def _sources(self, session, data, player, base):
        attempted = set()
        for audio, fields in _FIELDS:
            for field in fields:
                route = data.get(field)
                if not isinstance(route, str) or not route.startswith("/api/stream?") or route in attempted:
                    continue
                if len(attempted) >= 4:
                    return empty_result(self.name, error="frembed_no_stream")
                attempted.add(route)
                cancel.check()
                try:
                    response = session.get(base + route, timeout=3, allow_redirects=False)
                except requests.RequestException:
                    continue
                link = response.headers.get("Location", "")
                parts = urlsplit(link)
                if not response.is_redirect or parts.scheme != "https" or parts.netloc not in _EMBED_HOSTS:
                    continue
                media = [url for url in resolve_hoster_url(link, referer=player) if _media_url(url)][:3]
                if media:
                    return ok_result(
                        self.name, media[0], candidates=media,
                        ref_url=f"https://{parts.netloc}/", audio_by_url=dict.fromkeys(media, audio),
                    )
        return empty_result(self.name, error="frembed_no_stream")
