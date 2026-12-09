"""Movies and episodes from the source used by Aether's public player."""
from urllib.parse import urlsplit

from streams import guarded_requests as requests

from streams import cancel
from streams.base import BaseProvider, empty_result, ok_result
from streams.http_client import AETHER_ORIGIN, is_aether_cdn


_API = "https://lul.raccoonunbutteredbagel.zip"
_BROKER = "cflul.bx5.workers.dev"
_REF = AETHER_ORIGIN + "/"


class AetherProvider(BaseProvider):
    name = "aether"
    langs = ("en",)

    def resolve_movie(self, content_id):
        return self._resolve(content_id)

    def resolve_tv(self, content_id, season=1, episode=1):
        return self._resolve(content_id, season, episode)

    def _resolve(self, content_id, season=None, episode=None):
        cid = str(content_id)
        if not cid.isascii() or not cid.isdigit():
            return empty_result(self.name, error="aether_needs_tmdb")

        path = f"/movie/{cid}" if season is None else f"/tv/{cid}/{season}/{episode}"
        try:
            cancel.check()
            with requests.Session() as session:
                session.headers.update({"Origin": AETHER_ORIGIN, "Referer": _REF})
                response = session.get(_API + path, timeout=5, allow_redirects=False)
                if response.status_code != 200:
                    return empty_result(self.name, error=f"aether_http_{response.status_code}")

                payload = response.json()
                broker_url = payload.get("stream") if isinstance(payload, dict) else None
                if not isinstance(broker_url, str):
                    return empty_result(self.name, error="aether_no_stream")
                broker = urlsplit(broker_url)
                if broker.scheme != "https" or broker.netloc != _BROKER or not broker.path.startswith("/vid/"):
                    return empty_result(self.name, error="aether_unknown_broker")

                cancel.check()
                redirect = session.get(broker_url, timeout=5, allow_redirects=False, stream=True)
                with redirect:
                    media_url = redirect.headers.get("Location", "")
                    media = urlsplit(media_url)
                    if (
                        redirect.is_redirect and media.scheme == "https" and media.netloc == media.hostname
                        and is_aether_cdn(media.hostname) and media.path.endswith(".m3u8")
                    ):
                        return ok_result(self.name, media_url, stream_type="hls", ref_url=_REF)
        except requests.Timeout:
            return empty_result(self.name, error="aether_timeout")
        except (requests.RequestException, ValueError):
            return empty_result(self.name, error="aether_bad_response")
        return empty_result(self.name, error="aether_no_stream")
