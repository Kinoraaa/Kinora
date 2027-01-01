from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from streams import backup_links, direct_routes, registry


class DirectRaceTests(TestCase):
    def test_race_emits_primary_before_backup_and_cancels_other_provider(self):
        slow_started = Event()
        cancelled = Event()
        primary = Event()
        events = []

        def emit(event, payload):
            events.append(event)
            if event == "primary":
                primary.set()
            return True

        race = direct_routes.Race(emit, lambda url: True, ip="192.0.2.1")

        def resolve(token, name, *args):
            if name == "slow":
                slow_started.set()
                for _ in range(100):
                    if token.cancelled:
                        cancelled.set()
                        break
                    cancelled.wait(.01)
                return {"provider": name, "error": "cancelled"}
            if name == "first":
                self.assertTrue(slow_started.wait(1))
            else:
                self.assertTrue(primary.wait(1))
            return {"provider": name, "stream_url": f"https://{name}.example/film"}

        def candidate(raw):
            return race.offer({
                "ok": True, "lang": raw["lang"], "provider": raw["provider"],
                "streams": [{"url": raw["stream_url"]}],
            })

        with (
            ThreadPoolExecutor(max_workers=3) as pool,
            patch.object(registry, "_PROVIDER_POOL", pool),
            patch.object(registry, "_PROVIDER_WORKERS", 3),
            patch.object(registry, "chain_for_lang", return_value=["first", "backup", "slow"]),
            patch.object(registry, "_ranked_chain", side_effect=lambda chain: chain),
            patch.object(registry, "_run_provider", side_effect=resolve),
            patch.object(registry, "_record_outcome"),
            patch.object(registry, "_save_rank"),
            patch.dict("os.environ", {"STREAM_FIRST_WAVE": "3", "STREAM_PROVIDER_PER_LOOKUP": "3",
                                      "STREAM_QUALITY_GRACE_SEC": "0"}),
        ):
            registry.resolve_with_chain(
                lang="es-MX", content_type="movie", content_id="42",
                on_candidate=candidate, stopped=race.stopped,
            )
        self.assertEqual(events, ["primary", "backup"])
        self.assertTrue(cancelled.is_set())

    def test_race_remembers_the_provider_of_the_primary_source(self):
        race = direct_routes.Race(lambda event, payload: True, lambda url: True, ip="192.0.2.1")
        race.offer({"ok": True, "lang": "es-MX", "provider": "pelisplus", "streams": [{"url": "https://a.example/m"}]})
        race.offer({"ok": True, "lang": "es-MX", "provider": "other", "streams": [{"url": "https://b.example/m"}]})
        self.assertEqual((race.primary_provider, race.primary_lang), ("pelisplus", "es-MX"))

    def test_lookup_log_counts_a_delivered_primary_as_ok(self):
        import io
        import json
        from contextlib import redirect_stdout
        from types import SimpleNamespace

        from streams import service

        race = SimpleNamespace(primary_provider="pelisplus", primary_lang="es-MX")
        output = io.StringIO()
        with patch.object(service, "_resolve_stream", return_value={"ok": False, "error": "no_stream"}), \
             redirect_stdout(output):
            service.resolve_stream(media="tv", tmdb_id="308007", lang="es-MX", race=race)
        log = json.loads(output.getvalue().split("[stream] lookup ", 1)[1])
        self.assertEqual((log["outcome"], log["provider"], log["served_lang"], log["backup_reason"]),
                         ("ok", "pelisplus", "es-MX", "no_stream"))

    def test_backup_expiry_and_permissions_are_scoped_with_one_active_renewal(self):
        url = "https://backup.example/media?Expires=1797000180000&exp=1797000200"
        self.assertEqual(backup_links.expiry(url), 1797000180.0)
        self.assertIsNone(backup_links.expiry("https://backup.example/media?token=1234&t=7"))
        binding = ("browser", "network", "origin", "user", "cookie")
        with patch.object(backup_links.time, "time", return_value=1797000000):
            issued = backup_links.issue(
                url, binding=binding, provider="videoapi", params={}, primary_host="primary.example",
            )
            self.assertEqual(issued["due_in"], 120)
            self.assertEqual(backup_links.claim(issued["ticket"], binding)[1], 429)
        with patch.object(backup_links.time, "time", return_value=1797000120):
            self.assertEqual(backup_links.claim(issued["ticket"], (*binding[:-1], "different"))[1], 403)
            permission, code = backup_links.claim(issued["ticket"], binding)
            self.assertEqual(code, 200)
            self.assertEqual(backup_links.claim(issued["ticket"], binding)[1], 429)
            renewed = backup_links.finish(
                issued["ticket"], permission, url="https://backup.example/media?exp=1797000300",
            )
            self.assertEqual(renewed["expires_in"], 180)
            self.assertEqual(renewed["due_in"], 120)

    def test_backup_registry_runs_one_provider_with_the_saved_audio_and_episode(self):
        with (
            patch.object(registry, "_builtin", return_value={"frembed": object()}),
            patch.object(registry, "_lang_mismatch", return_value=False),
            patch.object(registry, "_run_provider", return_value={"provider": "frembed"}) as resolve,
        ):
            result = registry.resolve_backup_provider(
                provider="frembed", media="tv", tmdb_id="42", season=2, episode=4,
                imdb_id="tt1234567", lang="fr",
            )
        self.assertEqual(result, {"provider": "frembed"})
        resolve.assert_called_once()
        token, *params = resolve.call_args.args
        self.assertTrue(token.cancelled)
        self.assertEqual(params, ["frembed", "42", "tt1234567", True, 2, 4, "fr"])

    def test_feedback_is_single_use_network_scoped_and_needs_two_failures(self):
        ip, other_ip = "192.0.2.1", "198.51.100.1"
        common = {"browser": "fixture", "origin": "https://kinora.com.co"}
        urls = ["https://cdn-a.example/a", "https://cdn-b.example/b"]
        providers = ["first", "second"]
        for sample in range(2):
            ticket = direct_routes.issue(urls[0], ip=ip, provider="first", **common)
            self.assertFalse(direct_routes.record(ticket, False, ip=other_ip, **common))
            self.assertTrue(direct_routes.record(ticket, False, ip=ip, **common))
            self.assertFalse(direct_routes.record(ticket, False, ip=ip, **common))
            if sample == 0:
                self.assertEqual(direct_routes.rank_providers(providers, ip), providers)
        self.assertEqual(direct_routes.rank_urls(urls, ip), urls[::-1])
        self.assertEqual(direct_routes.rank_providers(providers, ip), providers[::-1])
        self.assertEqual(direct_routes.rank_providers(providers, other_ip), providers)
        self.assertTrue(direct_routes.direct_usable(urls[0], ip))
        second = dict(common, browser="independent")
        ticket = direct_routes.issue(urls[0], ip=ip, **second)
        self.assertTrue(direct_routes.record(ticket, False, ip=ip, **second))
        self.assertFalse(direct_routes.direct_usable(urls[0], ip))
        self.assertTrue(direct_routes.direct_usable(urls[0], other_ip))
        ticket = direct_routes.issue(urls[0], ip=ip, **common)
        self.assertTrue(direct_routes.record(ticket, True, ip=ip, **common))
        self.assertTrue(direct_routes.direct_usable(urls[0], ip))
