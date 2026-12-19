"""Providers que devolvían un solo stream y fallaban si ese estaba muerto."""
from unittest import TestCase
from unittest.mock import patch

from streams.providers import hosters, vidnest


class VidnestAggregationTests(TestCase):
    def test_collects_candidates_from_every_backend_in_order(self):
        payloads = {
            "/yflix": {"streams": [{"url": "https://dead.example/a.m3u8", "quality": "1080p"}]},
            "/flixhq": {"streams": [{"url": "https://beta.example/b.m3u8", "quality": "720p"}]},
            "/primesrc": None,
            "/ophim": {"streams": [{"url": "https://lamda.example/c.mp4", "type": "mp4"}]},
        }

        def fake_fetch(route, tmdb, **_):
            return payloads[route]

        with patch.object(vidnest, "_fetch", side_effect=fake_fetch):
            result = vidnest._resolve("533535")
        self.assertIsNone(result.get("error"))
        self.assertEqual(result.get("stream_type"), "hls")
        self.assertEqual(
            result.get("candidates"),
            ["https://dead.example/a.m3u8", "https://beta.example/b.m3u8"],
        )

    def test_no_backend_gives_error(self):
        with patch.object(vidnest, "_fetch", return_value=None):
            result = vidnest._resolve("1")
        self.assertTrue(result.get("error"))


class NetuDecoyTests(TestCase):
    def test_netu_pages_are_not_scraped(self):
        decoy = '<script>file:"https://x.example/secip/1/1606597200/master.m3u8"</script>'
        for url in ("https://hqq.tv/e/abc", "https://waaw.to/f/abc", "https://www.netu.tv/watch/abc"):
            with patch.object(hosters, "_get", return_value=decoy) as fetch:
                self.assertEqual(hosters.resolve_hoster_url(url), [])
                fetch.assert_not_called()


class RangeRejectingCdnTests(TestCase):
    """Rumble (cinebel) corta la conexión si el segmento se pide con Range."""

    def test_probe_retries_without_range_after_a_dropped_connection(self):
        from streams import validate

        class _Resp:
            status_code = 200

            def iter_content(self, chunk_size=1024):
                yield b"\x47\x40"

            def close(self):
                pass

        sent = []

        def fake_get(url, headers=None, **_):
            sent.append(dict(headers or {}))
            if "Range" in (headers or {}):
                raise ConnectionError("curl: (56) Connection closed abruptly")
            return _Resp()

        with patch.object(validate, "get", side_effect=fake_get):
            ok, error = validate._probe_bytes("https://cdn.example/seg.tar?r_range=1-2", {}, 5)
        self.assertTrue(ok, error)
        self.assertEqual(["Range" in h for h in sent], [True, False])

    def test_probe_does_not_retry_on_timeout(self):
        from streams import validate

        calls = []

        def fake_get(url, headers=None, **_):
            calls.append(1)
            raise TimeoutError("Operation timed out")

        with patch.object(validate, "get", side_effect=fake_get):
            self.assertEqual(validate._probe_bytes("https://cdn.example/a.ts", {}, 5), (False, validate.ERR_DOWN))
        self.assertEqual(len(calls), 1)
