"""Lote pequeño del motor: vimeos sin bucles, cálculos cancelables, okru y rutas de videoapi."""
import hashlib
import json
import time
import unittest
from html import escape
from unittest.mock import Mock, patch

from streams import cancel, hoster_gate
from streams.providers import embed69, hosters, okru, videoapi


class VimeosNestingTests(unittest.TestCase):
    def test_embeds_that_point_at_each_other_end(self):
        pages = {"a": "b", "b": "a"}
        session = Mock()

        def page(url, **kwargs):
            other = pages[url.split("embed-")[1][0]]
            return Mock(text=f'<iframe src="https://vimeos.net/embed-{other}.html"></iframe>', url=url)

        session.get.side_effect = page
        with patch("streams.guarded_requests.Session") as factory:
            factory.return_value.__enter__.return_value = session
            self.assertEqual(hosters.resolve_vimeos_source("https://vimeos.net/embed-a.html"), ([], {}))
        self.assertEqual(session.get.call_count, hosters._VIMEOS_MAX_NESTED + 1)


class StreamWishMirrorTests(unittest.TestCase):
    def test_mirrors_that_end_on_the_same_page_download_it_once(self):
        moved = Mock(status_code=302, headers={"location": "https://nuevo.invalid/abc123abc123"}, text="")
        with patch.object(hosters.http_client, "get", return_value=moved) as mirrors, \
             patch.object(hosters, "_get", return_value="x" * 900) as page:
            self.assertEqual(hosters.resolve_streamwish("https://streamwish.to/e/abc123abc123"), [])
        self.assertGreater(mirrors.call_count, 5)
        page.assert_called_once()


class HosterFamilyTests(unittest.TestCase):
    def test_every_family_has_a_working_resolver(self):
        for family, name in hosters._RESOLVERS.items():
            with self.subTest(family), patch.object(hosters, "_host_family", return_value=family), \
                 patch.object(hosters, name, return_value=["ok"]) as resolver:
                self.assertEqual(hosters.resolve_hoster_url("https://x.invalid/e/1", "https://page.invalid/"), ["ok"])
                referer = () if family in hosters._OWN_REFERER else ("https://page.invalid/",)
                resolver.assert_called_once_with("https://x.invalid/e/1", *referer)

    def test_a_similar_domain_is_not_the_hoster(self):
        self.assertEqual(hosters._host_family("https://dood.to/e/1"), "dood")
        self.assertEqual(hosters._host_family("https://www.dood.to/e/1"), "dood")
        self.assertEqual(hosters._host_family("https://notdood.to/e/1"), "generic")


class CancellableWorkTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(cancel.set_current, None)

    def _stops(self, work):
        cancel.set_current(cancel.Token(time.monotonic() + 0.15))
        started = time.monotonic()
        with self.assertRaises(cancel.ChainCancelled):
            work()
        self.assertLess(time.monotonic() - started, 1.5)

    def test_the_calculations_stop_when_the_chain_ends(self):
        anubis = json.dumps({"rules": {"difficulty": 40}, "challenge": {"randomData": "x", "id": "1"}})
        self._stops(lambda: embed69._solve_pow("x", 40, "s"))
        self._stops(lambda: embed69._solve_anubis(anubis))
        self._stops(lambda: hoster_gate.solve(
            {"nonce": "00", "salt": "00", "keyPrefix": "f" * 40, "cost": 1000, "algorithm": "PBKDF2/SHA-256"}))

    def test_the_answer_does_not_change(self):
        key = embed69._solve_pow("reto", 2, "sal")
        nonce = next(n for n in range(100000) if hashlib.sha256(f"reto{n}".encode()).hexdigest().startswith("00"))
        self.assertEqual(key, hashlib.sha256(f"reto{nonce}sal".encode()).digest())


class OkRuPageTests(unittest.TestCase):
    def _page(self, *movies):
        return "".join(f'<div data-x="{escape(json.dumps({"movie": m}, separators=(",", ":")))}"></div>' for m in movies)

    def test_the_order_of_the_fields_does_not_matter(self):
        page = self._page(
            {"duration": 5294000, "title": 'La "gran" peli', "id": "11", "href": "/video/11"},
            {"href": "/video/22", "id": "22", "provider": "P", "title": "otra", "x": 1, "duration": 60000},
        )
        self.assertEqual(okru.parse_results(page), [("11", 'La "gran" peli', 5294), ("22", "otra", 60)])

    def test_a_result_without_duration_does_not_take_the_next_ones(self):
        page = self._page({"href": "/video/1", "title": "a"}, {"href": "/video/2", "title": "b", "duration": 9000})
        self.assertEqual(okru.parse_results(page), [("2", "b", 9)])

    def test_unreadable_results_are_reported(self):
        with patch("builtins.print") as log:
            self.assertEqual(okru.parse_results(self._page({"link": "/video/1"})), [])
            log.assert_called_once()
            log.reset_mock()
            self.assertEqual(okru.parse_results("<p>sin resultados</p>"), [])
            log.assert_not_called()


class VideoApiRouteTests(unittest.TestCase):
    def _routes(self, details, outcome):
        with patch.object(videoapi.tmdb_metadata, "details", return_value=details), \
             patch.object(videoapi, "_resolve_kind", side_effect=outcome) as resolve:
            result = videoapi.VideoApiProvider().resolve_tv("37854", 1, 1)
        return result, [call.args[0] for call in resolve.call_args_list]

    def test_each_title_asks_first_where_the_site_keeps_it(self):
        def missing(kind, *_):
            return {"error": "videoapi_no_embed", "kind": kind}

        live = {"original_language": "en", "genres": [{"id": 18}]}
        anime = {"original_language": "ja", "genres": [{"id": 16}]}
        cartoon = {"original_language": "en", "genres": [{"id": 16}]}
        self.assertEqual(self._routes(live, missing)[1], ["tv"])
        self.assertEqual(self._routes(anime, missing)[1], ["anime", "tv"])
        self.assertEqual(self._routes(cartoon, missing)[1], ["tv", "anime"])
        self.assertEqual(self._routes({}, missing)[1], ["tv", "anime"])

    def test_a_site_that_does_not_answer_is_asked_once(self):
        result, asked = self._routes({}, lambda *a: {"error": "videoapi_page_error"})
        self.assertEqual((result["error"], asked), ("videoapi_page_error", ["tv"]))


if __name__ == "__main__":
    unittest.main()
