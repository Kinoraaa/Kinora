import contextlib
import io
import unittest
from unittest.mock import patch

from streams import epic_tv, registry
from streams.providers import bettixfullhd

COOKIE = "bx_web=test-cookie"


def qualities(content_id="bf-1", height=1080):
    return {
        "id": content_id, "episode": 0, "primaryAudio": "Español",
        "tracks": [{"code": "es", "name": "Español"}], "subtitles": [],
        "qualities": [
            {"label": "720p", "height": 720, "url": "/api/bfhd/v/tok-720", "urlVps": ""},
            {"label": "1080p", "height": height, "url": "/api/bfhd/v/tok-1080",
             "urlVps": f"/api/bfhd/p/{content_id}"},
        ],
    }


class BettixFullHDProviderTests(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict("os.environ", {"KINORA_BETTIXFULLHD_VOD_ENABLED": "1"})
        self._env.start()
        self.addCleanup(self._env.stop)
        self._cookie = patch.object(epic_tv, "cookie", return_value=COOKIE)
        self._cookie.start()
        self.addCleanup(self._cookie.stop)
        self._host = patch.object(bettixfullhd, "_host_ok", return_value=(True, "ok"))
        self._host.start()
        self.addCleanup(self._host.stop)

    def test_movie_resolves_best_mp4_and_only_cinebetix_gets_cookie(self):
        calls = []

        def fake_request(url, cookie):
            calls.append((url, cookie))
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "bf-1", "isSeries": False, "partes": []}
            if "/api/bfhd/play" in url:
                return 200, qualities()
            return 404, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_movie("550")

        self.assertEqual(result["provider"], "bettixfullhd")
        self.assertEqual(result["error"], None)
        self.assertEqual(result["stream_type"], "mp4")
        self.assertEqual(result["stream_url"], "https://cinebetix.com/api/bfhd/v/tok-1080")
        self.assertEqual(result["candidates"], [
            "https://cinebetix.com/api/bfhd/v/tok-1080",
            "https://cinebetix.com/api/bfhd/p/bf-1",
            "https://cinebetix.com/api/bfhd/v/tok-720",
        ])
        self.assertEqual(result["stream_headers"]["Cookie"], COOKIE)
        self.assertEqual(result["stream_headers"]["Sec-Fetch-Site"], "same-origin")
        self.assertIn("tmdbId=550", calls[0][0])
        self.assertIn("tipo=movie", calls[0][0])
        self.assertEqual(calls[0][1], COOKIE)
        self.assertIn("id=bf-1", calls[1][0])
        self.assertIn("episode=0", calls[1][0])

    def test_external_cdn_candidate_does_not_receive_cinebetix_cookie(self):
        def fake_request(url, cookie):
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "bf-1", "isSeries": False}
            return 200, {
                "qualities": [{
                    "label": "1080p", "height": 1080,
                    "url": "https://cdn.example/movie.mp4",
                    "urlVps": "/api/bfhd/p/bf-1",
                }],
                "primaryAudio": "Español",
            }

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(result["stream_url"], "https://cdn.example/movie.mp4")
        self.assertEqual(result["candidates"], ["https://cdn.example/movie.mp4"])
        self.assertEqual(result["stream_headers"]["User-Agent"], bettixfullhd._UA)
        self.assertNotIn("Cookie", result["stream_headers"])
        self.assertNotIn("Sec-Fetch-Site", result["stream_headers"])

    def test_tv_uses_season_content_id_and_episode(self):
        calls = []

        def fake_request(url, cookie):
            calls.append(url)
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "ser-1", "isSeries": True}
            if "/api/bfhd/title" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "ser-1-s1", "episodes": [{"n": 1}, {"n": 2}]},
                    {"season": 2, "contentId": "ser-1-s2", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/play" in url:
                return 200, qualities()
            return 404, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1396", 2, 2)
        self.assertEqual(result["error"], None)
        self.assertIn("tipo=tv", calls[0])
        self.assertIn("id=ser-1", calls[1])
        self.assertIn("id=ser-1-s2", calls[2])
        self.assertIn("episode=2", calls[2])

    def test_tv_parts_concatenate_season_one_episodes(self):
        calls = []

        def fake_request(url, cookie):
            calls.append(url)
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "p1", "isSeries": True, "partes": ["p1", "p2"]}
            if "/api/bfhd/title" in url and "id=p1" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p1-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/title" in url and "id=p2" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p2-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/play" in url:
                return 200, qualities()
            return 404, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 3)
        self.assertEqual(result["error"], None)
        self.assertIn("id=p2-s1", calls[-1])
        self.assertIn("episode=1", calls[-1])

    def test_tv_t1_concat_never_mixes_season_two(self):
        calls = []
        plays = []

        def fake_request(url, cookie):
            calls.append(url)
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "p1", "isSeries": True, "partes": ["p1", "p2"]}
            if "/api/bfhd/title" in url and "id=p1" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p1-s1", "episodes": [{"n": 1}, {"n": 2}]},
                    {"season": 2, "contentId": "p1-s2",
                     "episodes": [{"n": i} for i in range(1, 11)]},
                ]}
            if "/api/bfhd/title" in url and "id=p2" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p2-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/play" in url:
                plays.append(url)
                return 200, qualities()
            return 404, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            third = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 3)
            beyond = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 5)
        self.assertEqual(third["error"], None)
        self.assertEqual(len(plays), 1)
        self.assertIn("id=p2-s1", plays[0])
        self.assertIn("episode=1", plays[0])
        self.assertNotIn("id=p1-s2", plays[0])
        self.assertEqual(beyond["error"], "bettixfullhd_no_episode")
        self.assertGreater(len(calls), 0)

    def test_tv_t1_concat_uses_offset_in_later_part(self):
        calls = []

        def fake_request(url, cookie):
            calls.append(url)
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "p1", "isSeries": True, "partes": ["p1", "p2"]}
            if "/api/bfhd/title" in url and "id=p1" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p1-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/title" in url and "id=p2" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p2-s1",
                     "episodes": [{"n": i} for i in range(1, 11)]},
                ]}
            if "/api/bfhd/play" in url:
                return 200, qualities()
            return 404, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 3)
        self.assertEqual(result["error"], None)
        self.assertIn("id=p2-s1", calls[-1])
        self.assertIn("episode=1", calls[-1])
        self.assertNotIn("episode=3", calls[-1])

    def test_tv_season_one_never_uses_a_season_two_only_block(self):
        plays = []

        def fake_request(url, cookie):
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "ser-2", "isSeries": True}
            if "/api/bfhd/title" in url:
                return 200, {"seasons": [
                    {"season": 2, "contentId": "ser-2-s2",
                     "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/play" in url:
                plays.append(url)
                return 200, qualities()
            return 404, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("2000", 1, 1)
        self.assertEqual(result["error"], "bettixfullhd_no_episode")
        self.assertEqual(plays, [])

    def test_tv_secondary_part_failures_are_skipped(self):
        calls = []

        def fake_request(url, cookie):
            calls.append(url)
            if "/api/bfhd/by-tmdb" in url:
                return 200, {
                    "id": "p1", "isSeries": True, "partes": ["p1", "p2", "p3", "p4"],
                }
            if "/api/bfhd/title" in url and "id=p1" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p1-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/title" in url and "id=p2" in url:
                return 500, None
            if "/api/bfhd/title" in url and "id=p3" in url:
                raise RuntimeError("parte rota")
            if "/api/bfhd/title" in url and "id=p4" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p4-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/play" in url:
                return 200, qualities()
            return 404, None

        output = io.StringIO()
        with (
            patch.object(bettixfullhd, "_request_json", side_effect=fake_request),
            contextlib.redirect_stdout(output),
        ):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 3)
        self.assertEqual(result["error"], None)
        self.assertIn("id=p4-s1", calls[-1])
        self.assertIn("episode=1", calls[-1])
        self.assertIn("parte p2 omitida (HTTP 500)", output.getvalue())
        self.assertIn("parte p3 omitida (RuntimeError)", output.getvalue())
        self.assertNotIn(COOKIE, output.getvalue())

    def test_tv_secondary_failure_without_episode_returns_no_episode(self):
        def fake_request(url, cookie):
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "p1", "isSeries": True, "partes": ["p1", "p2"]}
            if "/api/bfhd/title" in url and "id=p1" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p1-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/title" in url and "id=p2" in url:
                return 500, None
            if "/api/bfhd/play" in url:
                return 200, qualities()
            return 404, None

        output = io.StringIO()
        with (
            patch.object(bettixfullhd, "_request_json", side_effect=fake_request),
            contextlib.redirect_stdout(output),
        ):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 3)
        self.assertEqual(result["error"], "bettixfullhd_no_episode")

    def test_tv_primary_title_failure_aborts(self):
        def fake_request(url, cookie):
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "p1", "isSeries": True, "partes": ["p1", "p2"]}
            return 500, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 1)
        self.assertEqual(result["error"], "bettixfullhd_title_http_500")

    def test_tv_skips_secondary_parts_when_primary_has_the_episode(self):
        calls = []

        def fake_request(url, cookie):
            calls.append(url)
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "p1", "isSeries": True, "partes": ["p1", "p2"]}
            if "/api/bfhd/title" in url and "id=p1" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p1-s1", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/play" in url:
                return 200, qualities()
            raise AssertionError(f"no debía pedir {url}")

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 1, 2)
        self.assertEqual(result["error"], None)
        self.assertIn("episode=2", calls[-1])

    def test_tv_secondary_part_supplies_missing_season(self):
        calls = []

        def fake_request(url, cookie):
            calls.append(url)
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "p1", "isSeries": True, "partes": ["p1", "p2"]}
            if "/api/bfhd/title" in url and "id=p1" in url:
                return 200, {"seasons": [
                    {"season": 1, "contentId": "p1-s1", "episodes": [{"n": 1}]},
                ]}
            if "/api/bfhd/title" in url and "id=p2" in url:
                return 200, {"seasons": [
                    {"season": 2, "contentId": "p2-s2", "episodes": [{"n": 1}, {"n": 2}]},
                ]}
            if "/api/bfhd/play" in url:
                return 200, qualities()
            return 404, None

        with patch.object(bettixfullhd, "_request_json", side_effect=fake_request):
            result = bettixfullhd.BettixFullHDProvider().resolve_tv("1000", 2, 2)
        self.assertEqual(result["error"], None)
        self.assertIn("id=p2-s2", calls[-1])
        self.assertIn("episode=2", calls[-1])

    def test_disabled_flag_and_missing_inputs_do_not_call_api(self):
        with (
            patch.dict("os.environ", {"KINORA_BETTIXFULLHD_VOD_ENABLED": "0"}),
            patch.object(bettixfullhd, "_request_json") as request,
        ):
            disabled = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(disabled["error"], "bettixfullhd_disabled")
        request.assert_not_called()

        with (
            patch.object(epic_tv, "cookie", return_value=""),
            patch.object(bettixfullhd, "_request_json") as request,
        ):
            missing = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(missing["error"], "bettixfullhd_no_cookie")
        request.assert_not_called()
        with patch.object(bettixfullhd, "_request_json") as request:
            self.assertEqual(
                bettixfullhd.BettixFullHDProvider().resolve_movie("tt123")["error"],
                "bettixfullhd_needs_tmdb",
            )
        request.assert_not_called()

    def test_errors_for_expired_cookie_turnstile_and_missing_title(self):
        with patch.object(bettixfullhd, "_request_json", return_value=(401, {
            "code": "HUMAN_VERIFICATION_REQUIRED",
        })):
            expired = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(expired["error"], "bettixfullhd_cookie_expired")

        def human_required(url, cookie):
            if "/api/bfhd/by-tmdb" in url:
                return 200, {"id": "bf-1", "isSeries": False}
            return 403, {"code": "HUMANO_REQUERIDO"}

        with patch.object(bettixfullhd, "_request_json", side_effect=human_required):
            human = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(human["error"], "bettixfullhd_human_required")

        with patch.object(bettixfullhd, "_request_json", return_value=(403, None)):
            blocked = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(blocked["error"], "bettixfullhd_blocked")

        with patch.object(bettixfullhd, "_request_json", return_value=(200, {"id": "bf-1", "isSeries": True})):
            mismatch = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(mismatch["error"], "bettixfullhd_no_source")

        with patch.object(bettixfullhd, "_request_json", return_value=(200, {})):
            missing = bettixfullhd.BettixFullHDProvider().resolve_movie("550")
        self.assertEqual(missing["error"], "bettixfullhd_no_match")

    def test_browser_headers_and_registration_behind_flag(self):
        headers = bettixfullhd._headers(COOKIE)
        self.assertEqual(headers["Accept-Language"], "es-MX,es;q=0.9,en;q=0.8")
        self.assertEqual(headers["Sec-Fetch-Dest"], "empty")
        self.assertEqual(headers["Sec-Fetch-Mode"], "cors")
        self.assertEqual(headers["Sec-Fetch-Site"], "same-origin")
        self.assertEqual(headers["Cookie"], COOKIE)

        with patch.dict("os.environ", {"KINORA_BETTIXFULLHD_VOD_ENABLED": "1"}):
            chain = registry.chain_for_lang("es-MX")
            self.assertIn("bettixfullhd", chain)
            self.assertLess(chain.index("cinebetix"), chain.index("bettixfullhd"))
            self.assertEqual(
                registry._ids_for_provider("bettixfullhd", "550", "tt0137523"), ["550"],
            )
            self.assertEqual(registry.get_provider("bettixfullhd").name, "bettixfullhd")
        with patch.dict("os.environ", {"KINORA_BETTIXFULLHD_VOD_ENABLED": "0"}):
            self.assertNotIn("bettixfullhd", registry.chain_for_lang("es-MX"))
        with patch.dict("os.environ", {"KINORA_BETTIXFULLHD_VOD_ENABLED": ""}):
            self.assertFalse(bettixfullhd.enabled())


if __name__ == "__main__":
    unittest.main()
