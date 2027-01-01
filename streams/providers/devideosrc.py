"""German movies and series from the DeVideoSrc public player."""
from html import unescape
import re
from urllib.parse import urlsplit

from streams import guarded_requests as requests

from streams import cancel
from streams.concurrent_lookup import discovery
from streams.base import BaseProvider, empty_result, ok_result
from streams.providers.hosters import looks_like_stream, resolve_hoster_url


_BASE = "https://devideosrc.co"
_IMDB = re.compile(r"tt[0-9]+")
_TOKEN = re.compile(r'data-resolve-token="([^"]+)"')
_EMBED_HOSTS = {"dr0pstream.com", "superplayer.ws", "supervideo.cc", "doodstream.com", "mxdrop.to"}
_MEDIA_DOMAINS = ("dropcdn.io", "supercdn.ws", "mxcontent.net", "doodcdn.io", "supervideo.tv")


def _media_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    return (
        parts.scheme == "https" and parts.netloc == host and looks_like_stream(url)
        and any(host == domain or host.endswith("." + domain) for domain in _MEDIA_DOMAINS)
    )


class DeVideoSrcProvider(BaseProvider):
    name = "devideosrc"
    langs = ("de",)

    def resolve_movie(self, content_id):
        return self._resolve(content_id)

    def resolve_tv(self, content_id, season=1, episode=1):
        return self._resolve(content_id, season, episode)

    def _resolve(self, imdb_id, season=None, episode=None):
        if not _IMDB.fullmatch(str(imdb_id)):
            return empty_result(self.name, error="needs_imdb")

        is_tv = season is not None
        path = f"serial/{imdb_id}/{season}/{episode}" if is_tv else f"movie/{imdb_id}"
        player = f"{_BASE}/custom/{path}"

        try:
            cancel.check()
            with requests.Session() as session:
                page = session.get(player, timeout=4, allow_redirects=False)
                if page.status_code != 200:
                    return empty_result(self.name, error=f"devideosrc_http_{page.status_code}")
                token = _TOKEN.search(page.text)
                if not token:
                    return empty_result(self.name, error="devideosrc_no_player_session")

                cancel.check()
                response = session.post(
                    f"{_BASE}/api/resolve",
                    json={
                        "type": "tv" if is_tv else "movie", "id": imdb_id,
                        "season": season, "episode": episode, "mode": "custom",
                        "token": unescape(token[1]),
                    },
                    headers={"Origin": _BASE, "Referer": player},
                    timeout=4, allow_redirects=False,
                )
                if response.status_code != 200:
                    return empty_result(self.name, error=f"devideosrc_http_{response.status_code}")
                data = response.json()
        except requests.Timeout:
            return empty_result(self.name, error="devideosrc_timeout")
        except (requests.RequestException, ValueError):
            return empty_result(self.name, error="devideosrc_bad_response")

        if not isinstance(data, dict) or not data.get("ok") or data.get("imdb_id") != imdb_id:
            return empty_result(self.name, error="devideosrc_not_found")
        if is_tv and (data.get("season"), data.get("episode")) != (season, episode):
            return empty_result(self.name, error="devideosrc_wrong_episode")

        checked = {}
        for item in data.get("sources") or []:
            if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                continue
            embed = item["url"]
            parts = urlsplit(embed)
            if parts.scheme != "https" or parts.netloc not in _EMBED_HOSTS or embed in checked:
                continue
            if len(checked) == 2:
                break
            checked[embed] = None

        def lookup(embed):
            media = [url for url in resolve_hoster_url(embed, referer=player) if _media_url(url)]
            if media:
                return ok_result(
                    self.name, media[0], candidates=media[:3], ref_url=f"https://{urlsplit(embed).netloc}/",
                )
            return None

        return discovery.first(lookup, checked, limit=2) or empty_result(self.name, error="devideosrc_no_stream")
