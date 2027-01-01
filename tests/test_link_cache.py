"""Caché de enlaces: qué se borra tras un fallo y qué sale cuando se llena."""
import unittest
from unittest.mock import patch

from streams import service

OTHER = {"provider": "cuevana", "stream_url": "https://otro.invalid/v.m3u8", "stream_type": "hls", "validated": True}


class LinkCacheTests(unittest.TestCase):
    def setUp(self):
        for name in ("_cache", "_alternates", "_inflight", "_PROVIDER_MAP"):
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

    def _link(self, provider, height=0, **extra):
        url = f"https://{provider}.invalid/v.m3u8"
        return {"ok": True, "provider": provider, "lang": "en", "streams": [{"url": url, "height": height}], **extra}

    def _remember(self, *links):
        key = service._cache_key("movie", "123", "en", 1, 1)
        for link in links:
            service._alternate_set(key, link, 60)

    def test_changing_provider_uses_what_others_already_found(self):
        self._ask()
        result, chain = self._ask(exclude=["videoapi"], origin="switch")
        chain.assert_not_called()
        self.assertEqual((result["provider"], result["cached"]), ("cuevana", True))
        # El que ya se está viendo no cuenta: ahí sí hay que buscar.
        _, chain = self._ask(exclude=["cuevana"], origin="switch")
        chain.assert_called_once()

    def test_the_best_saved_quality_comes_first_and_ts_last(self):
        self._remember(self._link("telelatino", 1080), self._link("vidsrc", 720), self._link("cinemaos", 1080))
        seen = []
        for _ in range(3):
            result, _chain = self._ask(exclude=["videoapi", *seen], origin="switch")
            seen.append(result["provider"])
        self.assertEqual(seen, ["cinemaos", "vidsrc", "telelatino"])

    def test_a_failed_provider_is_forgotten_but_the_rest_stay(self):
        self._remember(self._link("videoapi"), self._link("vidsrc"))
        result, chain = self._ask(exclude=["videoapi"], skip_cache=True, origin="retry")
        chain.assert_not_called()
        self.assertEqual(result["provider"], "vidsrc")
        key = service._cache_key("movie", "123", "en", 1, 1)
        self.assertEqual(set(service._alternates[key]), {"vidsrc"})

    def test_only_the_requested_audio_over_https_is_saved(self):
        plain = self._link("vidsrc")
        plain["streams"][0]["url"] = "http://vidsrc.invalid/v.m3u8"
        self._remember(self._link("cinemaos", lang_fallback=True), self._link("videoapi", lang_mismatch=True), plain)
        self.assertEqual(service._alternates, {})

    def test_the_backup_also_comes_from_what_is_saved(self):
        from streams.direct_routes import Race

        sent = []
        self._save("videoapi")
        key = service._cache_key("movie", "123", "en", 1, 1)
        service._cache_set(key, self._link("videoapi"))
        self._remember(self._link("vidsrc"))
        race = Race(lambda event, data: sent.append((event, data["provider"])) or True, lambda url: True, ip="127.0.0.1")
        _, chain = self._ask(race=race)
        chain.assert_not_called()
        self.assertEqual(sent, [("primary", "videoapi"), ("backup", "vidsrc")])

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
