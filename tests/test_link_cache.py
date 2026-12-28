"""Caché de enlaces: qué se borra tras un fallo y qué sale cuando se llena."""
import unittest
from unittest.mock import patch

from streams import service

OTHER = {"provider": "cuevana", "stream_url": "https://otro.invalid/v.m3u8", "stream_type": "hls", "validated": True}


class LinkCacheTests(unittest.TestCase):
    def setUp(self):
        for name in ("_cache", "_inflight", "_PROVIDER_MAP"):
            patcher = patch.object(service, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)

    def _ask(self, **kwargs):
        with patch.dict("os.environ", {"TMDB_API_KEY": "", "TMDB_KEY": ""}), \
             patch.object(service, "resolve_with_chain", return_value=dict(OTHER)) as chain:
            result = service.resolve_stream(media="movie", tmdb_id="123", lang="en", **kwargs)
        return result, chain

    def _save(self, provider):
        key = service._cache_key("movie", "123", "en", 1, 1)
        service._cache_set(key, {"ok": True, "provider": provider, "streams": []})
        return key

    def test_a_failed_link_is_not_served_to_the_next_viewer(self):
        key = self._save("videoapi")
        self._ask(exclude=["videoapi"], skip_cache=True, origin="retry")
        self.assertIsNone(service._cache_get(key))
        result, chain = self._ask()
        chain.assert_called_once()
        self.assertEqual(result["provider"], "cuevana")

    def test_a_retry_keeps_a_link_from_a_provider_that_did_not_fail(self):
        key = self._save("cuevana")
        self._ask(exclude=["videoapi"], skip_cache=True, origin="retry")
        self.assertEqual(service._cache_get(key)["provider"], "cuevana")

    def test_changing_provider_by_hand_does_not_touch_the_shared_link(self):
        key = self._save("videoapi")
        self._ask(exclude=["videoapi"], origin="switch")
        self.assertEqual(service._cache_get(key)["provider"], "videoapi")

    def test_the_log_says_how_many_searches_run_at_once(self):
        import io
        import json
        from contextlib import redirect_stdout

        out = io.StringIO()

        def outer(**_):
            with patch.object(service, "resolve_with_chain", return_value={"error": "no_stream"}):
                service.resolve_stream(media="movie", tmdb_id="9", lang="en")
            return dict(OTHER)

        with redirect_stdout(out), patch.dict("os.environ", {"TMDB_API_KEY": "", "TMDB_KEY": ""}), \
             patch.object(service, "resolve_with_chain", side_effect=outer):
            service.resolve_stream(media="movie", tmdb_id="8", lang="en")
            service.resolve_stream(media="movie", tmdb_id="8", lang="en")
        logs = [json.loads(line.split(" lookup ")[1]) for line in out.getvalue().splitlines() if " lookup " in line]
        self.assertEqual([entry.get("active") for entry in logs], [2, 1, None])
        self.assertEqual(service._active, 0)

    def test_a_full_cache_drops_only_the_least_used(self):
        with patch.object(service, "_MAX_CACHE_SIZE", 3):
            for key in "abc":
                service._cache_set(key, {"provider": key})
            service._cache_get("a")
            service._cache_set("d", {"provider": "d"})
            service._cache_set("c", {"provider": "c2"})
        self.assertEqual(set(service._cache), {"a", "c", "d"})

    def test_a_full_provider_map_drops_only_the_least_used(self):
        with patch.object(service, "_MAX_PROVIDER_MAP_SIZE", 2):
            service._set_mapped_provider("movie", "1", "x")
            service._set_mapped_provider("movie", "2", "x")
            service._get_mapped_provider("movie", "1")
            service._set_mapped_provider("movie", "3", "x")
        self.assertEqual({cid for _, cid in service._PROVIDER_MAP}, {"1", "3"})


if __name__ == "__main__":
    unittest.main()
