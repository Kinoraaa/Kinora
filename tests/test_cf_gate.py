import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from streams import cf_gate, http_client


class FakeResponse:
    def __init__(self, status=200, text="", headers=None, url=""):
        self.status_code = status
        self.text = text
        self.headers = headers or {}
        self.url = url
        self.closed = False

    def close(self):
        self.closed = True


class CloudflareDetectionTests(unittest.TestCase):
    def test_detects_the_mitigated_header(self):
        self.assertTrue(cf_gate.looks_challenged(
            FakeResponse(403, "<html>blocked</html>", {"cf-mitigated": "challenge"}),
        ))

    def test_detects_the_interstitial_body(self):
        page = "<html><title>Just a moment...</title><script>cf_chl_opt</script></html>"
        self.assertTrue(cf_gate.looks_challenged(FakeResponse(403, page, {"server": "cloudflare"})))

    def test_normal_responses_are_not_challenges(self):
        self.assertFalse(cf_gate.looks_challenged(FakeResponse(200, "<html>ok</html>")))
        self.assertFalse(cf_gate.looks_challenged(FakeResponse(404, "not found")))
        self.assertFalse(cf_gate.looks_challenged(None))


class ClearanceCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "cf_clearance.json"
        patcher = mock.patch.object(cf_gate, "CACHE_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_roundtrip_and_expiry(self):
        cf_gate.remember("https://filemoon.sx/e/abc", "cf_clearance=xyz")
        self.assertEqual(cf_gate.cookie_header("https://filemoon.sx/e/abc"), "cf_clearance=xyz")
        data = json.loads(self.path.read_text("utf-8"))
        self.assertIn("filemoon.sx", data)
        data["filemoon.sx"]["expires"] = 1
        self.path.write_text(json.dumps(data), "utf-8")
        self.assertEqual(cf_gate.cookie_header("https://filemoon.sx/e/abc"), "")
        self.assertEqual(json.loads(self.path.read_text("utf-8")), {})

    def test_escalates_only_when_challenged(self):
        challenge = FakeResponse(403, "Just a moment", {"cf-mitigated": "challenge"})
        self.assertEqual(cf_gate.escalated(FakeResponse(200, "ok"), "https://a.test/"), "")
        self.assertEqual(cf_gate.escalated(challenge, "https://a.test/"), "")

    def test_escalation_uses_the_cache_before_any_solver(self):
        cf_gate.remember("https://a.test/x", "cf_clearance=cached")
        challenge = FakeResponse(403, "", {"cf-mitigated": "challenge"})
        with mock.patch.object(cf_gate, "solve") as solver:
            self.assertEqual(cf_gate.escalated(challenge, "https://a.test/x"), "cf_clearance=cached")
        solver.assert_not_called()

    def test_solver_is_off_unless_enabled(self):
        with mock.patch.dict("os.environ", {"KINORA_CF_SOLVER": "0"}):
            self.assertEqual(cf_gate.solve("https://a.test/x"), "")


class HttpClientEscalationTests(unittest.TestCase):
    def test_retries_once_with_the_cookie(self):
        first = FakeResponse(403, "Just a moment", {"cf-mitigated": "challenge"})
        second = FakeResponse(200, "<html>ok</html>")
        calls = []

        def fake_once(url, **kwargs):
            calls.append(kwargs.get("headers") or {})
            return first if len(calls) == 1 else second

        with mock.patch.object(http_client, "_get_once", fake_once), \
                mock.patch.object(cf_gate, "escalated", return_value="cf_clearance=abc"):
            response = http_client.get("https://a.test/x", headers={"Referer": "https://a.test/"})
        self.assertIs(response, second)
        self.assertTrue(first.closed)
        self.assertEqual(calls[0], {"Referer": "https://a.test/"})
        self.assertEqual(calls[1]["Cookie"], "cf_clearance=abc")
        self.assertEqual(calls[1]["Referer"], "https://a.test/")

    def test_does_not_retry_a_normal_response(self):
        ok = FakeResponse(200, "<html>ok</html>")
        with mock.patch.object(http_client, "_get_once", return_value=ok) as once, \
                mock.patch.object(cf_gate, "escalated", return_value=""):
            self.assertIs(http_client.get("https://a.test/x"), ok)
        self.assertEqual(once.call_count, 1)


if __name__ == "__main__":
    unittest.main()
