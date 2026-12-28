"""Clasificación de errores, ids por proveedor y sitios que no responden."""
import unittest
from unittest.mock import MagicMock, patch

from streams import cancel, guarded_requests, registry
from streams.base import BaseProvider, empty_result
from streams.concurrent_lookup import discovery

SITE = "https://sitio.test/buscar?q=algo"
TMDB = "https://api.themoviedb.org/3/movie/603"


class ClassifyErrorTests(unittest.TestCase):
    def test_table(self):
        down, blocked, busy = registry.PROVIDER_DOWN, registry.PROVIDER_BLOCKED, registry.PROVIDER_BUSY
        missing = registry.NO_SOURCE
        for error, detail, expected in (
            # Ids con códigos HTTP dentro: no son un bloqueo ni una caída.
            ("resolve_exception", "HTTPError: 404 Client Error: Not Found for url: https://x.test/tv/14031", missing),
            ("resolve_exception", "HTTPError: 404 Client Error: Not Found for url: https://x.test/tv/1503", missing),
            ("cuevana_no_lang", "https://x.test/tv/403/dns/dead", "cuevana_no_lang"),
            ("not_in_catalog", "tmdb 15040", missing),
            # Códigos de verdad.
            ("resolve_exception", "HTTPError: 403 Client Error: Forbidden for url: https://x.test/a", blocked),
            ("resolve_exception", "HTTPError: 503 Server Error for url: https://x.test/a", down),
            ("vixsrc_http_403", "", blocked),
            ("videoapi_http_503", "", down),
            ("cinebetix_sources_http_522", "", down),
            ("embed69_challenge", "", blocked),
            ("resolve_exception", "ConnectionError: Max retries exceeded with url: /tv/14031", down),
            ("provider_budget_timeout", "", down),
            ("cinebetix_cookie_expired", "", registry.TOKEN_EXPIRED),
            # Errores con nombre propio.
            ("seriesgod_blocked", "", blocked),
            ("cinebetix_blocked", "", blocked),
            ("hdfull_unavailable", "", down),
            ("bettixfullhd_unavailable", "", down),
            ("embed69_page_error", "", down),
            ("videoapi_page_error", "", down),
            ("seriesgod_request_failed", "", down),
            ("vidapi_request_error", "", down),
            ("kingred_busy", "", busy),
            ("okru_rate_limited", "", busy),
            # Respuestas normales.
            ("lookmovie_not_in_catalog", "", missing),
            ("frembed_movies_not_available", "", "frembed_movies_not_available"),
            ("", "", missing),
        ):
            self.assertEqual(registry._classify_error(error, detail), expected, (error, detail))


class ProviderIdsTests(unittest.TestCase):
    def test_title_based_providers_only_get_the_numeric_id(self):
        for name in ("cuevana", "tioplus", "latanime", "n1mwq", "poseidonhd", "vidnest", "meowtv", "megaplay"):
            self.assertEqual(registry._ids_for_provider(name, "603", "tt0133093"), ["603"], name)

    def test_imdb_providers_keep_both(self):
        for name in ("embed69", "lookmovie"):
            self.assertEqual(registry._ids_for_provider(name, "603", "tt0133093"), ["603", "tt0133093"], name)


class _Provider(BaseProvider):
    name = "embed69"

    def __init__(self, lookup):
        self.lookup = lookup
        self.asked = []

    def resolve_movie(self, content_id):
        self.asked.append(content_id)
        return empty_result(self.name, error=self.lookup() or "not_in_catalog")

    def resolve_tv(self, content_id, season=1, episode=1):
        return self.resolve_movie(content_id)


class SilentSiteTests(unittest.TestCase):
    """Un sitio que no responde no es «no está en el catálogo»."""

    def setUp(self):
        self._reset()
        self.addCleanup(self._reset)

    def _reset(self):
        registry._CIRCUIT.clear()
        registry._CIRCUIT_FAILS.clear()
        registry._NET_STATE.update(at=-1e9, down=False)

    def run_with(self, replies, lookup=None, net_down=False, provider=None):
        """Ejecuta un proveedor cuyas peticiones contestan `replies` (código HTTP o excepción)."""
        replies = dict(replies)

        def send(session, request, **kwargs):
            reply = replies[request.url]
            if isinstance(reply, Exception):
                raise reply
            return MagicMock(status_code=reply, url=request.url, headers={}, text="")

        def fetch(url):
            try:
                with guarded_requests.Session() as session:
                    session.get(url)
            except guarded_requests.RequestException:
                pass

        provider = provider or _Provider(lookup or (lambda: [fetch(url) for url in replies] and None))
        self.provider = provider
        self.fetch = fetch
        with patch("requests.Session.send", send), \
                patch.object(registry, "get_provider", return_value=provider), \
                patch.object(registry, "network_down", side_effect=lambda **k: net_down and k.get("probe", True)), \
                patch.object(registry.provider_metrics, "record_attempt"), \
                patch.object(registry.provider_metrics, "record_open"):
            return registry._run_provider(cancel.Token(), "embed69", "603", "tt0133093", False, 1, 1)

    def test_dead_site_is_down(self):
        result = self.run_with({SITE: guarded_requests.ConnectionError("sin ruta")})
        self.assertEqual(result["error_class"], registry.PROVIDER_DOWN)
        self.assertEqual(result["error"], "embed69_unavailable")

    def test_forbidden_site_is_blocked_and_asked_once(self):
        result = self.run_with({SITE: 403})
        self.assertEqual(result["error_class"], registry.PROVIDER_BLOCKED)
        self.assertEqual(self.provider.asked, ["603"])

    def test_gateway_error_is_down(self):
        self.assertEqual(self.run_with({SITE: 502})["error_class"], registry.PROVIDER_DOWN)

    def test_empty_search_is_not_in_catalog_and_asked_once(self):
        for status in (200, 404, 500):
            result = self.run_with({SITE: status})
            self.assertEqual((result["error"], result["error_class"]), ("not_in_catalog", registry.NO_SOURCE), status)
            self.assertEqual(self.provider.asked, ["603"])

    def test_one_answer_is_enough(self):
        result = self.run_with({SITE: guarded_requests.ConnectionError("x"), "https://espejo.test/": 200})
        self.assertEqual(result["error_class"], registry.NO_SOURCE)

    def test_tmdb_does_not_count_as_the_site(self):
        result = self.run_with({TMDB: 200, SITE: guarded_requests.ConnectionError("x")})
        self.assertEqual(result["error_class"], registry.PROVIDER_DOWN)
        self.assertEqual(self.run_with({TMDB: 200})["error_class"], registry.NO_SOURCE)

    def test_answers_from_worker_threads_count(self):
        urls = {f"https://e{n}.test/": 200 for n in range(3)}
        urls[SITE] = guarded_requests.ConnectionError("x")
        result = self.run_with(urls, lookup=lambda: discovery.first(self.fetch, list(urls)))
        self.assertEqual(result["error_class"], registry.NO_SOURCE)

    def test_three_silent_answers_open_the_circuit_and_an_answer_resets(self):
        dead = {SITE: guarded_requests.ConnectionError("x")}
        self.run_with(dead)
        self.run_with(dead)
        self.run_with({SITE: 200})
        self.run_with(dead)
        self.run_with(dead)
        self.assertFalse(registry._circuit_open("embed69"))
        self.run_with(dead)
        self.assertTrue(registry._circuit_open("embed69"))

    def test_server_without_network_does_not_open_circuits(self):
        for _ in range(4):
            self.run_with({SITE: guarded_requests.ConnectionError("x")}, net_down=True)
        self.assertFalse(registry._circuit_open("embed69"))

    def test_result_keeps_no_internal_marks(self):
        self.assertFalse([key for key in self.run_with({SITE: 200}) if key.startswith("_")])


class BlockedMajorityTests(unittest.TestCase):
    def test_blocked_providers_do_not_mean_the_title_is_missing(self):
        from tests.test_chain_timeout_reason import ChainTimeoutReasonTests

        outcomes = {"a": {"error": "seriesgod_blocked"}, "b": {"error": "cinebetix_blocked"},
                    "c": {"error": "kingred_busy"}, "d": {"error": "not_in_catalog"}}
        self.assertEqual(ChainTimeoutReasonTests().run_chain(outcomes)["error"], "providers_unreachable")


if __name__ == "__main__":
    unittest.main()
