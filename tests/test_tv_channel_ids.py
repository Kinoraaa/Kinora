from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import quote, urlencode, urlsplit

import server
from tests.test_epic_tv import media_headers


def channel(key, slug="", **source):
    return {"id": key, "name": key, "logo": "", "slug": slug or server._slugify(key), "language": "es", "country": "",
            "categoryId": "deportes", "category": "Deportes", "tags": [], "color": "", "url": "", "alternates": [],
            "type": "hls", **source}


class TvChannelIdTests(TestCase):
    """Los ids de Xuper traen «☆», «&» y espacios; antes se rechazaban con 400."""

    ids = ("xu-cyx_UFC", "xu-cyx_UFC☆", "xu-cyx-A&EHD", "xu-cyx_TVC ☆")

    def setUp(self):
        feed = [{"id": "deportes", "label": "Deportes", "channels": [
            channel(key, xuper_slug=key.removeprefix("xu-")) for key in self.ids]}]
        self.enterContext(patch.object(server, "_tv_catalog", side_effect=lambda source: feed if source == "es" else []))
        self.enterContext(patch.object(server, "_without_gone_pluto", side_effect=lambda value: value))
        self.enterContext(patch.object(server, "_pluto_extra", return_value=[]))

    def test_each_channel_opens_itself_by_id_and_by_link(self):
        slugs = [item["slug"] for item in server._tv_channels("es")]
        self.assertEqual(len(set(slugs)), len(self.ids), slugs)
        for key, slug in zip(self.ids, slugs):
            self.assertEqual(server._tv_find(key)["id"], key)
            self.assertEqual(server._tv_find(slug)["id"], key)

    def test_controls_and_huge_ids_are_still_refused(self):
        for value in ("", "a\r\nb", "a\x00", "x" * 161):
            self.assertFalse(server._tv_channel_id_ok(value))

    def test_the_player_opens_and_reports_a_channel_with_symbols(self):
        ip, origin = "192.0.2.77", server.SITE_URL
        source = "http://cdn.example/live/x.m3u8"
        for key in self.ids:
            handler = object.__new__(server.Handler)
            handler.path = "/api/tv/play?" + urlencode({"channel": key})
            handler.headers = {"Host": urlsplit(origin).netloc, **media_headers(ip, origin)}
            handler.client_address = (ip, 5300)
            handler._session_user = Mock(return_value=None)
            handler._turnstile_error = Mock(return_value=None)
            handler.send_json = Mock()
            with (patch.dict("os.environ", {"KINORA_MEDIA_STREAM_RACE": "0"}),
                  patch.object(server, "_RL", server._RateLimiter()),
                  patch.object(server, "_MEDIA_HOURLY", server._RateLimiter()),
                  patch("streams.xuper_live.resolve", return_value={"url": source, "ref": "", "headers": {"A": "b"}}) as resolve,
                  patch("streams.playback_access.issue", return_value="grant")):
                handler.do_GET()
                resolve.assert_called_once_with(key.removeprefix("xu-"))
                self.assertEqual(handler.send_json.call_args.args[0], 200)

                handler.headers = {"X-Kinora-Channel": quote(key, safe=""), "X-Kinora-Played": "1"}
                with patch("streams.tv_health.was_opened", return_value=True), \
                        patch("streams.tv_health.worked") as worked:
                    handler._tv_report("red")
                worked.assert_called_once_with(key)
