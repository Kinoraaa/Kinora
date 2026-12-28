"""TeleLatino (MPEG-TS por http): su enlace llega al reproductor, pero nunca por delante de otro."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import server
from streams import registry, service, validate

TS = "http://cdn.invalid/vod/a_media.ts?token=1"
HLS = "https://cdn.invalid/film/master.m3u8"


def _found(name, url, kind):
    return {"provider": name, "stream_url": url, "stream_type": kind, "candidates": [url], "validated": True}


class ChainTests(unittest.TestCase):
    def _run(self, answers, **options):
        with (
            ThreadPoolExecutor(max_workers=4) as pool,
            patch.object(registry, "_PROVIDER_POOL", pool),
            patch.object(registry, "_PREFETCH_PROVIDER_POOL", pool),
            patch.object(registry, "chain_for_lang", return_value=list(answers)),
            patch.object(registry, "_ranked_chain", side_effect=lambda chain: chain),
            patch.object(registry, "_run_provider", side_effect=lambda token, name, *a, **k: answers[name]),
            patch.object(registry, "_record_outcome"),
            patch.object(registry, "_save_rank"),
            patch.object(registry.provider_metrics, "record_win"),
        ):
            return registry.resolve_with_chain(lang="es-MX", content_type="movie", content_id="42", **options)

    def test_the_link_found_is_not_thrown_away_at_the_end(self):
        for prefetch in (False, True):
            with self.subTest(prefetch=prefetch):
                found = self._run({"telelatino": _found("telelatino", TS, "ts")}, prefetch=prefetch)
                self.assertEqual((found.get("stream_url"), found.get("error")), (TS, None))

    def test_a_plain_http_playlist_is_still_rejected(self):
        found = self._run({"raro": _found("raro", "http://cdn.invalid/master.m3u8", "hls")})
        self.assertFalse(found.get("stream_url"))

    def test_it_stays_behind_the_rest_however_well_it_ranks(self):
        with patch.object(registry, "_load_rank"), patch.object(registry, "_rank_decay"), \
             patch.object(registry, "_RANK", {"telelatino": [50.0, 0.0, 0.0]}):
            ordered = registry._ranked_chain(["telelatino", "videoapi", "unlimplay", "playlatinsrc"])
        self.assertEqual(ordered, ["videoapi", "unlimplay", "telelatino", "playlatinsrc"])

    def test_it_is_not_remembered_as_the_provider_to_try_first(self):
        for url, kind, remembered in ((TS, "ts", {}), (HLS, "hls", {("movie", "42"): "x"})):
            with self.subTest(kind), patch.object(service, "_PROVIDER_MAP", {}), patch.object(service, "_cache", {}), \
                 patch.object(service, "resolve_with_chain", return_value=_found("x", url, kind)):
                self.assertTrue(service.resolve_stream(media="movie", tmdb_id="42", lang="en")["ok"])
                self.assertEqual({key: value[1] for key, value in service._PROVIDER_MAP.items()}, remembered)


class LiveSearchTests(unittest.TestCase):
    def _events(self, answers, *, direct_only=False):
        """Lo que recibe el navegador cuando la búsqueda ofrece `answers` y acaba con el último."""
        import json

        written = []
        handler = SimpleNamespace(
            headers={}, send_response=lambda *a: None, send_header=lambda *a: None, end_headers=lambda: None,
            _write_raw=lambda raw: written.append(json.loads(raw)) or True,
        )
        payloads = [dict(ok=True, lang="es-MX", provider=name, streams=[{"url": url, "type": kind, "ref": ""}])
                    for name, url, kind in answers]

        def resolve(race, **_):
            for payload in payloads:
                race.offer(payload)
            return payloads[-1]

        with patch("streams.resolve_stream", side_effect=resolve), \
             patch("streams.playback_access.issue", return_value="permiso"), \
             patch("streams.playback_access.renewal_binding", return_value=()), \
             patch("streams.playback_access.root_url", side_effect=lambda grant, index: f"/ver/{index}"), \
             patch.object(server, "_provider_choice_token", return_value=""):
            server.Handler._direct_playback_race(
                handler, {}, browser="b", ip="192.0.2.1", origin="", direct_only=direct_only)
        return written

    def test_the_browser_gets_it_through_the_proxy_when_nobody_else_answers(self):
        primary, done = self._events([("telelatino", TS, "ts")])
        self.assertEqual((primary["event"], done["event"]), ("primary", "done"))
        self.assertEqual(primary["data"]["streams"], [{"type": "ts", "direct": False, "proxy_url": "/ver/0"}])

    def test_another_source_goes_first_and_it_is_not_even_the_backup(self):
        events = self._events([("telelatino", TS, "ts"), ("videoapi", HLS, "hls")])
        self.assertEqual([event["event"] for event in events], ["primary", "done"])
        self.assertEqual(events[0]["data"]["streams"][0]["type"], "hls")

    def test_direct_only_mode_does_not_send_it(self):
        events = self._events([("telelatino", TS, "ts")], direct_only=True)
        self.assertEqual([event["event"] for event in events], ["error"])


class HostHealthTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(validate, "_HOST_FAILS", {})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fail(self, now, host="a"):
        with patch.object(validate.time, "time", return_value=now):
            validate._mark_host(f"https://{host}.invalid/x", False)
            return validate.host_is_down(f"https://{host}.invalid/x")

    def test_only_recent_failures_add_up(self):
        day = 86400
        self.assertEqual([self._fail(day * n) for n in (1, 2, 3, 4)], [False] * 4)
        self.assertEqual([self._fail(9 * day + n) for n in (1, 2, 3)], [False, False, True])

    def test_old_hosts_do_not_pile_up(self):
        for n in range(20):
            self._fail(1000 * n, host=f"h{n}")
        self.assertEqual(len(validate._HOST_FAILS), 1)


if __name__ == "__main__":
    unittest.main()
