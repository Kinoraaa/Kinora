import unittest
from unittest.mock import patch

from streams import cancel, registry
from streams.providers import cinebetix
from streams.title_match import TitleVariants

COOKIE = "bx_web=test-cookie"
SOURCES = {
    "success": True,
    "data": [
        {
            "id": "direct", "name": "Reproducción Directa", "isDirect": True,
            "directIframe": False, "isGdrive": True, "embedUrl": "/api/vod/direct/movie/1368337?token=abc",
            "subtitles": [{"url": "/api/vod/direct/subs/movie/1368337/0?token=abc", "label": "Español"}],
        },
        {
            "id": "unlimplay", "name": "Línea Alternativa 1", "isDirect": False,
            "directIframe": False, "embedUrl": "/api/vod/unlimplay/movie/1368337",
        },
    ],
}
UNLIMPLAY = {
    "success": True,
    "type": "hls",
    "streams": [
        {"url": "/api/vod/hls-proxy?url=https%3A%2F%2Fcdn.example%2Fmaster.m3u8", "type": "hls",
         "language": "Latino", "label": "1080p", "quality": "1080p"},
    ],
}
DIRECT = "https://cinebetix.com/api/vod/direct/movie/1368337?token=abc"
HLS = "https://cinebetix.com/api/vod/hls-proxy?url=https%3A%2F%2Fcdn.example%2Fmaster.m3u8"


class CinebetixProviderTests(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict("os.environ", {"KINORA_CINEBETIX_VOD_ENABLED": "1"})
        self._env.start()
        self.addCleanup(self._env.stop)
        self._cookie = patch.object(cinebetix.epic_tv, "cookie", return_value=COOKIE)
        self._cookie.start()
        self.addCleanup(self._cookie.stop)
        self._info = patch.object(cinebetix, "_info", return_value=("La Odisea", "The Odyssey", "2026"))
        self._info.start()
        self.addCleanup(self._info.stop)
        self._host = patch.object(cinebetix, "_host_ok", return_value=(True, "ok"))
        self._host.start()
        self.addCleanup(self._host.stop)

    def test_movie_resolves_embed_hls_with_cookie_only_for_cinebetix(self):
        calls = []
        def fake_request(method, url, payload, cookie):
            calls.append((method, url, payload, cookie))
            if url == "https://cinebetix.com/api/vod/sources":
                return 200, SOURCES
            if url == "https://cinebetix.com/api/vod/unlimplay/movie/1368337":
                return 200, UNLIMPLAY
            return 404, None
        with patch.object(cinebetix, "_request_json", side_effect=fake_request):
            result = cinebetix.CinebetixProvider().resolve_movie("1368337")
        self.assertEqual(result["provider"], "cinebetix")
        self.assertEqual(result["stream_url"], HLS)
        self.assertEqual(result["stream_type"], "hls")
        self.assertEqual(result["error"], None)
        self.assertEqual(result["stream_headers"]["Cookie"], COOKIE)
        self.assertEqual(result["stream_headers"]["Referer"], "https://cinebetix.com/")
        method, url, payload, cookie = calls[0]
        self.assertEqual((method, url, cookie), ("POST", "https://cinebetix.com/api/vod/sources", COOKIE))
        self.assertEqual(payload, {
            "tmdbId": "1368337", "title": "La Odisea", "originalTitle": "The Odyssey",
            "type": "movie", "year": "2026", "quality": "auto", "season": 0,
            "episode": 0, "isAnime": False, "client": "web",
        })
        self.assertEqual(calls[1][0], "GET")
        self.assertEqual(calls[1][3], COOKIE)

    def test_external_cdn_stream_does_not_receive_cinebetix_cookie(self):
        sources = {"success": True, "data": [{
            "id": "unlimplay", "isDirect": False, "embedUrl": "/api/vod/unlimplay/movie/1",
        }]}
        embed = {"streams": [{"url": "https://cdn.example/live/master.m3u8", "type": "hls", "language": "Latino"}]}
        def fake_request(method, url, payload, cookie):
            if url.endswith("/api/vod/sources"):
                return 200, sources
            return 200, embed
        with patch.object(cinebetix, "_request_json", side_effect=fake_request):
            result = cinebetix.CinebetixProvider().resolve_movie("1")
        self.assertEqual(result["stream_url"], "https://cdn.example/live/master.m3u8")
        self.assertNotIn("Cookie", result["stream_headers"])
        self.assertEqual(result["stream_headers"]["User-Agent"], cinebetix._UA)

    def test_direct_mp4_is_last_resort_when_embed_fails(self):
        def fake_request(method, url, payload, cookie):
            if url.endswith("/api/vod/sources"):
                return 200, SOURCES
            return 502, None
        with patch.object(cinebetix, "_request_json", side_effect=fake_request):
            result = cinebetix.CinebetixProvider().resolve_movie("1368337")
        self.assertEqual(result["stream_url"], DIRECT)
        self.assertEqual(result["stream_type"], "mp4")
        self.assertEqual(result["stream_headers"]["Cookie"], COOKIE)

    def test_tv_sends_season_episode_and_type_tv(self):
        captured = {}
        def fake_request(method, url, payload, cookie):
            captured.update(payload or {})
            return 200, {"data": [{"id": "direct", "isDirect": True, "embedUrl": "/api/vod/direct/tv/2316?token=x"}]}
        with patch.object(cinebetix, "_request_json", side_effect=fake_request):
            result = cinebetix.CinebetixProvider().resolve_tv("2316", 2, 5)
        self.assertEqual(captured["type"], "tv")
        self.assertEqual(captured["season"], 2)
        self.assertEqual(captured["episode"], 5)
        self.assertEqual(result["stream_type"], "mp4")

    def test_missing_cookie_and_disabled_flag_do_not_call_api(self):
        with (
            patch.dict("os.environ", {"KINORA_CINEBETIX_VOD_ENABLED": "0"}),
            patch.object(cinebetix, "_request_json") as request,
        ):
            disabled = cinebetix.CinebetixProvider().resolve_movie("1368337")
        self.assertEqual(disabled["error"], "cinebetix_disabled")
        request.assert_not_called()
        with (
            patch.object(cinebetix.epic_tv, "cookie", return_value=""),
            patch.object(cinebetix, "_request_json") as request,
        ):
            missing = cinebetix.CinebetixProvider().resolve_movie("1368337")
        self.assertEqual(missing["error"], "cinebetix_no_cookie")
        request.assert_not_called()
        self.assertEqual(cinebetix.CinebetixProvider().resolve_movie("tt123")["error"], "cinebetix_needs_tmdb")

    def test_a_blocked_server_is_not_reported_as_an_expired_cookie(self):
        with patch.object(cinebetix, "_request_json", return_value=(403, None)):
            result = cinebetix.CinebetixProvider().resolve_movie("1368337")
        self.assertEqual(result["error"], "cinebetix_blocked")

    def test_cookie_rejected_returns_clear_error_without_leaking_cookie(self):
        with patch.object(cinebetix, "_request_json", return_value=(401, None)):
            result = cinebetix.CinebetixProvider().resolve_movie("1368337")
        self.assertEqual(result["error"], "cinebetix_cookie_expired")
        self.assertEqual(result["candidates"], [])
        self.assertNotIn("test-cookie", str(result))

    def test_browser_headers_avoid_the_waf_403(self):
        headers = cinebetix._headers(COOKIE, json_body=True)
        self.assertEqual(headers["Accept-Language"], "es-MX,es;q=0.9,en;q=0.8")
        self.assertEqual(headers["Sec-Fetch-Dest"], "empty")
        self.assertEqual(headers["Sec-Fetch-Mode"], "cors")
        self.assertEqual(headers["Sec-Fetch-Site"], "same-origin")
        self.assertEqual(headers["Cookie"], COOKIE)
        internal = cinebetix._stream_headers(DIRECT, COOKIE)
        self.assertEqual(internal["Sec-Fetch-Site"], "same-origin")
        self.assertEqual(internal["Cookie"], COOKIE)
        external = cinebetix._stream_headers("https://cdn.example/x.mp4", COOKIE)
        self.assertNotIn("Cookie", external)
        self.assertNotIn("Sec-Fetch-Site", external)

    def test_provider_is_registered_in_latino_chain(self):
        self.assertIn("cinebetix", registry.chain_for_lang("es-MX"))
        self.assertIn("cinebetix", registry.chain_for_lang("es"))
        self.assertEqual(registry._ids_for_provider("cinebetix", "1368337", None), ["1368337"])
        self.assertEqual(registry.get_provider("cinebetix").name, "cinebetix")

    def test_audio_preference_picks_castellano_or_latino(self):
        streams = [
            {"url": "https://cdn.example/es.m3u8", "language": "Castellano"},
            {"url": "https://cdn.example/lat.m3u8", "language": "Latino"},
        ]
        token = cancel.audio_language.set("es-ES")
        try:
            self.assertEqual(cinebetix._pick_stream(streams)["language"], "Castellano")
        finally:
            cancel.audio_language.reset(token)
        token = cancel.audio_language.set("es-MX")
        try:
            self.assertEqual(cinebetix._pick_stream(streams)["language"], "Latino")
            self.assertIsNone(cinebetix._pick_stream(streams[:1]))
            self.assertIsNotNone(cinebetix._pick_stream([{"url": "https://cdn.example/x.m3u8"}]))
        finally:
            cancel.audio_language.reset(token)


if __name__ == "__main__":
    unittest.main()
