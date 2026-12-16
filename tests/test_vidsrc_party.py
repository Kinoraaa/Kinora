"""Fallback de VidSrc a vidsrc.party cuando stellar pide Turnstile."""
import unittest
from unittest.mock import patch

from streams.providers.vidsrc_core import stream_resolver as vs


class FakeResponse:
    def __init__(self, status=200, text="", payload=None, headers=None):
        self.status_code = status
        self.text = text
        self._payload = payload
        self.headers = headers or {}
        self.ok = 200 <= status < 400

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")

    def iter_content(self, size=400):
        yield self.text.encode()

    def close(self):
        pass


class VidsrcPartyTests(unittest.TestCase):
    def setUp(self):
        vs._PARTY_CACHE.clear()
        vs._PARTY_LOCKS.clear()

    def _gated_chain(self, content_type="movie", content_id="385687", season=1, episode=1):
        landing = "https://stellarconductornexus.com/embed/movie/385687?vs=fixture"
        player = "https://stellarconductornexus.com/embed/player/movie/385687?vs=fixture"
        config = (
            'window.CONFIG = {"api":"https://data.vidsrc.sh/api.php?type=movie\\u0026tmdb=385687'
            '\\u0026stream_urls","turnstile":true,"apiToken":""};'
        )
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            if url == landing:
                return FakeResponse(200, '<script>var CFG={"playerUrl":"/embed/player/movie/385687?vs=fixture"};</script>')
            if url == player:
                return FakeResponse(200, config)
            if "vidsrc.party/api/play/" in url:
                return FakeResponse(
                    200,
                    payload={"token": "abc", "file": {"playback": "hls", "stream": "/v/abc/stream"}},
                )
            raise AssertionError(f"unexpected request {url}")

        with (
            patch.object(vs, "_vs_src", return_value=(landing, "https://vidsrc.sh/")),
            patch.object(vs._SESSION, "get", side_effect=fake_get),
            patch.object(vs, "_use_vidsrc_party", wraps=vs._use_vidsrc_party),
            patch.object(vs, "_probe_vidsrc_party", return_value=True),
        ):
            result = vs._resolve_chain(content_type, content_id, season, episode)
        return result, calls

    def test_gated_movie_uses_vidsrc_party_without_calling_stream_api(self):
        result, calls = self._gated_chain()
        self.assertEqual(result["stream_url"], "https://vidsrc.party/v/abc/stream")
        self.assertEqual(result["stream_type"], "hls")
        self.assertEqual(result["error"], None)
        self.assertEqual(result["via"], "vidsrc.party")
        self.assertIn("https://vidsrc.party/api/play/movie/385687", calls)
        self.assertFalse(any("data.vidsrc.sh/api.php" in u for u in calls))

    def test_gated_tv_uses_tv_path_with_imdb_id(self):
        result, calls = self._gated_chain("tv", "tt0944947", 1, 2)
        self.assertEqual(result["stream_url"], "https://vidsrc.party/v/abc/stream")
        self.assertIn("https://vidsrc.party/api/play/tv/tt0944947/1/2", calls)

    def test_party_failure_returns_gate_error(self):
        landing = "https://stellarconductornexus.com/embed/movie/385687?vs=fixture"
        player = "https://stellarconductornexus.com/embed/player/movie/385687?vs=fixture"
        config = 'window.CONFIG = {"api":"https://data.vidsrc.sh/api.php","turnstile":true,"apiToken":""};'

        def fake_get(url, **kwargs):
            if url == landing:
                return FakeResponse(200, '{"playerUrl":"/embed/player/movie/385687?vs=fixture"}')
            if url == player:
                return FakeResponse(200, config)
            return FakeResponse(503, "down")

        with (
            patch.object(vs, "_vs_src", return_value=(landing, "https://vidsrc.sh/")),
            patch.object(vs._SESSION, "get", side_effect=fake_get),
        ):
            result = vs._resolve_chain("movie", "385687")
        self.assertIsNone(result["stream_url"])
        self.assertEqual(result["error"], "vidsrc_turnstile_gate")

    def test_party_api_accepts_imdb_prefix_and_probes_hls(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            if url.endswith("/v/abc/stream"):
                return FakeResponse(200, "#EXTM3U\n#EXT-X-VERSION:3\n")
            return FakeResponse(
                200,
                payload={"token": "abc", "file": {"stream": "/v/abc/stream"}},
            )

        with patch.object(vs._SESSION, "get", side_effect=fake_get):
            out = vs._vidsrc_party("tv", "tmdb:336108", 1, 1)
        self.assertEqual(out["stream_url"], "https://vidsrc.party/v/abc/stream")
        self.assertEqual(calls[0], "https://vidsrc.party/api/play/tv/336108/1/1")

    def test_second_resolution_uses_the_shared_cache(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            if url.endswith("/v/abc/stream"):
                return FakeResponse(200, "#EXTM3U\n#EXT-X-VERSION:3\n")
            return FakeResponse(
                200,
                payload={"token": "abc", "file": {"stream": "/v/abc/stream"}},
            )

        with patch.object(vs._SESSION, "get", side_effect=fake_get):
            first = vs._vidsrc_party("movie", "157336")
            second = vs._vidsrc_party("movie", "157336")
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 2)

    def test_a_failure_is_cached_so_the_family_does_not_retry(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            return FakeResponse(404, "missing")

        with patch.object(vs._SESSION, "get", side_effect=fake_get):
            self.assertIsNone(vs._vidsrc_party("movie", "999"))
            self.assertIsNone(vs._vidsrc_party("movie", "999"))
        self.assertEqual(len(calls), 1)

    def test_gated_chain_asks_vidsrc_party_only_once(self):
        landing = "https://stellarconductornexus.com/embed/movie/385687?vs=fixture"
        player = "https://stellarconductornexus.com/embed/player/movie/385687?vs=fixture"
        config = 'window.CONFIG = {"api":"https://data.vidsrc.sh/api.php","turnstile":true,"apiToken":""};'

        def fake_get(url, **kwargs):
            if url == landing:
                return FakeResponse(200, '{"playerUrl":"/embed/player/movie/385687?vs=fixture"}')
            if url == player:
                return FakeResponse(200, config)
            raise AssertionError(f"unexpected request {url}")

        with (
            patch.object(vs, "_vs_src", return_value=(landing, "https://vidsrc.sh/")),
            patch.object(vs._SESSION, "get", side_effect=fake_get),
            patch.object(vs, "_vidsrc_party", return_value=None) as party,
        ):
            result = vs._resolve_chain("movie", "385687")
        self.assertEqual(result["error"], "vidsrc_turnstile_gate")
        party.assert_called_once()

    def test_a_slow_title_does_not_block_another_title(self):
        import threading

        release = threading.Event()
        started = threading.Event()

        def fake_fetch(api_url):
            if api_url.endswith("/movie/1"):
                started.set()
                release.wait(5)
            return {"stream_url": api_url + "/stream", "api_url": api_url}

        with patch.object(vs, "_fetch_vidsrc_party", side_effect=fake_fetch):
            slow = threading.Thread(target=vs._vidsrc_party, args=("movie", "1"))
            slow.start()
            self.assertTrue(started.wait(2))
            try:
                out = vs._vidsrc_party("movie", "2")
                self.assertEqual(out["api_url"], "https://vidsrc.party/api/play/movie/2")
            finally:
                release.set()
                slow.join(5)

    def test_native_token_still_uses_stream_api(self):
        landing = "https://stellarconductornexus.com/embed/movie/385687?vs=fixture"
        player = "https://stellarconductornexus.com/embed/player/movie/385687?vs=fixture"
        config = 'window.CONFIG = {"api":"https://data.vidsrc.sh/api.php?type=movie&tmdb=385687&stream_urls","turnstile":false,"apiToken":"tok"};'
        api = "https://data.vidsrc.sh/api.php?type=movie&tmdb=385687&stream_urls&api_token=tok"

        def fake_get(url, **kwargs):
            if url == landing:
                return FakeResponse(200, '{"playerUrl":"/embed/player/movie/385687?vs=fixture"}')
            if url == player:
                return FakeResponse(200, config)
            if url == api:
                return FakeResponse(200, payload={"data": {"stream_urls": ["https://cdn.example/master.m3u8"]}})
            raise AssertionError(f"unexpected request {url}")

        with (
            patch.object(vs, "_vs_src", return_value=(landing, "https://vidsrc.sh/")),
            patch.object(vs._SESSION, "get", side_effect=fake_get),
            patch.object(vs, "_host_token", return_value="jwt"),
            patch.object(vs, "_probe", return_value=True),
            patch.object(vs, "_use_vidsrc_party", return_value=False) as party,
        ):
            result = vs._resolve_chain("movie", "385687")
        self.assertEqual(result["stream_url"], "https://cdn.example/master.m3u8?token=jwt")
        party.assert_called_once()
        self.assertEqual(party.call_args.args[-1], "primary")
