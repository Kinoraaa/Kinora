import unittest
from concurrent.futures import Future
from unittest.mock import patch

from streams import registry


def _done(result):
    future = Future()
    future.set_result(result)
    return future


class ChainTimeoutReasonTests(unittest.TestCase):
    def run_chain(self, outcomes):
        names = list(outcomes)
        with patch.object(registry, "_PROVIDER_POOL") as pool, \
                patch.object(registry, "chain_for_lang", return_value=names), \
                patch.object(registry, "_ranked_chain", side_effect=list):
            pool.submit.side_effect = [_done(dict(outcomes[name], provider=name)) for name in names]
            return registry.resolve_with_chain(lang="es-MX", content_type="movie", content_id="224756")

    def test_one_slow_provider_does_not_hide_that_the_title_is_missing(self):
        # Dorian Gray im Spiegel der Boulevardpresse: todos terminaron, solo cinecalidad superó su límite.
        outcomes = {name: {"error": "not_in_catalog"} for name in ("a", "b", "c", "d", "e")}
        outcomes["cinecalidad"] = {"error": "provider_budget_timeout"}
        self.assertEqual(self.run_chain(outcomes)["error"], "no_stream")

    def test_mostly_slow_providers_stay_retryable(self):
        outcomes = {"a": {"error": "not_in_catalog"}, "b": {"error": "provider_budget_timeout"},
                    "c": {"error": "provider_budget_timeout"}}
        self.assertEqual(self.run_chain(outcomes)["error"], "provider_timeout")


class NetworkOutageTests(unittest.TestCase):
    def setUp(self):
        registry._NET_STATE.update(at=-1e9, down=False)

    def tearDown(self):
        registry._NET_STATE.update(at=-1e9, down=False)

    def run_chain(self, outcomes):
        return ChainTimeoutReasonTests.run_chain(self, outcomes)

    def test_dns_outage_is_not_reported_as_missing_title(self):
        outcomes = {name: {"error": "not_in_catalog"} for name in ("a", "b", "c")}
        outcomes["pelisplus"] = {"error": "pelisplus_exc:DNSError"}
        with patch("socket.getaddrinfo", side_effect=OSError("getaddrinfo failed")):
            self.assertEqual(self.run_chain(outcomes)["error"], "providers_unreachable")

    def test_without_dns_errors_the_network_is_not_probed(self):
        outcomes = {name: {"error": "not_in_catalog"} for name in ("a", "b", "c")}
        with patch("socket.getaddrinfo") as lookup:
            self.assertEqual(self.run_chain(outcomes)["error"], "no_stream")
        lookup.assert_not_called()

    def test_outage_does_not_open_provider_circuits(self):
        registry._NET_STATE.update(at=registry.time.monotonic(), down=True)
        with patch.object(registry, "_circuit_trip") as trip, \
                patch.object(registry, "_try_one_provider", return_value={"error": "embed_fetch_error"}):
            registry._run_provider(registry._cancel.Token(None), "unlimplay", "1", None, False, 1, 1)
        trip.assert_not_called()


if __name__ == "__main__":
    unittest.main()
