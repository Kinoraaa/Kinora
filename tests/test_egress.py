"""Salida alternativa por proxy cuando el host bloquea la IP de la VM."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests as _requests

from streams import cf_gate, egress, guarded_requests, http_client


class FakeResponse:
    def __init__(self, status=200, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}
        self.closed = False

    def close(self):
        self.closed = True


class EgressCase(unittest.TestCase):
    def setUp(self):
        egress.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(cf_gate, "CACHE_PATH", Path(self.tmp.name) / "cf.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        env = {
            "STREAM_EGRESS_PROXY_LIST": "",
            "STREAM_EGRESS_TTL": "",
            "KINORA_CF_SOLVER": "0",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            # Deja el entorno en un estado conocido también dentro del test.
            for key, value in env.items():
                if key in os.environ and value == "":
                    os.environ.pop(key, None)
        self.env = mock.patch.dict(os.environ, env, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for key in env:
            os.environ.pop(key, None)
        self.addCleanup(egress.reset)


class DetectionTests(EgressCase):
    def test_cloudflare_ip_block_pages(self):
        denied = FakeResponse(
            403,
            "<title>Access denied | embed69.org used Cloudflare to restrict access</title>",
            {"server": "cloudflare"},
        )
        attention = FakeResponse(
            403, "<title>Attention Required! | Cloudflare</title>", {"server": "cloudflare"},
        )
        self.assertTrue(egress.blocked(denied))
        self.assertTrue(egress.blocked(attention))
        self.assertTrue(egress.blocked(FakeResponse(444, "")))
        self.assertTrue(egress.blocked(FakeResponse(403, "", {"cf-mitigated": "challenge"})))

    def test_normal_responses_are_not_blocks(self):
        self.assertFalse(egress.blocked(FakeResponse(200, "<html>ok</html>")))
        self.assertFalse(egress.blocked(FakeResponse(404, "not found")))
        self.assertFalse(egress.blocked(FakeResponse(403, "video not found in catalog")))
        self.assertFalse(egress.blocked(None))


class ProxyListTests(EgressCase):
    def test_accepts_host_port_user_pass_and_urls(self):
        with mock.patch.dict(
            os.environ,
            {"STREAM_EGRESS_PROXY_LIST": "1.2.3.4:8080:user:p@ss, http://5.6.7.8:3128, socks5h://127.0.0.1:10808"},
        ):
            servers = egress.servers()
        self.assertEqual(len(servers), 3)
        self.assertTrue(servers[0].startswith("http://user:p%40ss@1.2.3.4:8080"))
        self.assertEqual(servers[1], "http://5.6.7.8:3128")
        self.assertEqual(servers[2], "socks5h://127.0.0.1:10808")

    def test_no_list_disables_the_fallback(self):
        self.assertFalse(egress.enabled())
        self.assertIsNone(egress.pinned_proxies("https://a.test/x"))
        self.assertEqual(egress.fallbacks("https://a.test/x"), [])


class HttpClientTests(EgressCase):
    def test_retries_through_the_proxy_and_pins_the_host(self):
        calls = []

        def fake_once(url, **kwargs):
            calls.append(kwargs.get("proxies"))
            if (kwargs.get("proxies") or {}).get("https"):
                return FakeResponse(200, "<html>ok</html>")
            return FakeResponse(403, "<title>Attention Required! | Cloudflare</title>")

        with mock.patch.dict(os.environ, {"STREAM_EGRESS_PROXY_LIST": "http://1.2.3.4:8080"}), \
                mock.patch.object(http_client, "_get_once", side_effect=fake_once):
            first = http_client.get("https://vixsrc.to/api/movie/550")
            second = http_client.get("https://vixsrc.to/api/movie/550")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertIsNone(calls[0])
        self.assertEqual(calls[1], {"http": "http://1.2.3.4:8080", "https": "http://1.2.3.4:8080"})
        # El segundo get ya sale por el proxy fijado, sin intento directo.
        self.assertEqual(calls[2], {"http": "http://1.2.3.4:8080", "https": "http://1.2.3.4:8080"})

    def test_dead_proxy_returns_the_direct_response(self):
        direct = FakeResponse(403, "Attention Required! | Cloudflare")

        def fake_once(url, **kwargs):
            if kwargs.get("proxies"):
                raise OSError("proxy down")
            return direct

        with mock.patch.dict(os.environ, {"STREAM_EGRESS_PROXY_LIST": "http://1.2.3.4:8080"}), \
                mock.patch.object(http_client, "_get_once", side_effect=fake_once):
            response = http_client.get("https://vixsrc.to/api/movie/550")
        self.assertIs(response, direct)
        self.assertFalse(direct.closed)

    def test_without_proxy_env_the_call_is_unchanged(self):
        ok = FakeResponse(403, "Attention Required! | Cloudflare")
        with mock.patch.object(http_client, "_get_once", return_value=ok) as once:
            response = http_client.get("https://vixsrc.to/api/movie/550")
        self.assertIs(response, ok)
        self.assertEqual(once.call_count, 1)

    def test_post_also_retries_through_the_proxy(self):
        calls = []

        def fake_once(url, data, headers, timeout, proxies, plain=False):
            calls.append(proxies)
            if proxies:
                return FakeResponse(200, "ok")
            return FakeResponse(403, "<title>Just a moment...</title>")

        with mock.patch.dict(os.environ, {"STREAM_EGRESS_PROXY_LIST": "http://1.2.3.4:8080"}), \
                mock.patch.object(http_client, "_post_once", side_effect=fake_once):
            response = http_client.post("https://a.test/resolve", data="x=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["https"], "http://1.2.3.4:8080")


class PlainProfileTests(EgressCase):
    def test_waf_444_retries_the_same_proxy_with_plain_profile_and_pins_it(self):
        calls = []

        def fake_once(url, **kwargs):
            calls.append((kwargs.get("proxies"), kwargs.get("plain")))
            if kwargs.get("proxies") and kwargs.get("plain"):
                return FakeResponse(200, "<html>ok</html>")
            if kwargs.get("proxies"):
                return FakeResponse(444, "")
            return FakeResponse(403, "Attention Required! | Cloudflare")

        proxy = {"http": "http://1.2.3.4:8080", "https": "http://1.2.3.4:8080"}
        with mock.patch.dict(os.environ, {"STREAM_EGRESS_PROXY_LIST": "http://1.2.3.4:8080"}), \
                mock.patch.object(http_client, "_get_once", side_effect=fake_once):
            first = http_client.get("https://embed69.org/f/tt7660850")
            second = http_client.get("https://embed69.org/f/tt7660850")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(calls[0], (None, False))
        self.assertEqual(calls[1], (proxy, False))
        self.assertEqual(calls[2], (proxy, True))
        # El segundo get ya sale por el proxy fijado y con perfil plain.
        self.assertEqual(calls[3], (proxy, True))


class GuardedRequestsTests(EgressCase):
    def test_session_retries_and_pins_with_requests_proxies_kwarg(self):
        calls = []

        def fake_send(self, request, **kwargs):
            proxies = kwargs.get("proxies")
            calls.append(proxies)
            if proxies:
                return FakeResponse(200, "<html>ok</html>")
            return FakeResponse(403, "<title>Attention Required! | Cloudflare</title>")

        with mock.patch.dict(os.environ, {"STREAM_EGRESS_PROXY_LIST": "http://1.2.3.4:8080"}), \
                mock.patch.object(_requests.Session, "send", fake_send):
            first = guarded_requests.get("https://vixsrc.to/api/movie/550", timeout=5)
            second = guarded_requests.get("https://vixsrc.to/api/movie/550", timeout=5)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(calls[0])
        self.assertEqual(calls[1]["https"], "http://1.2.3.4:8080")
        self.assertEqual(calls[2]["https"], "http://1.2.3.4:8080")

    def test_caller_proxies_are_not_overwritten_by_a_pin(self):
        egress.remember("https://a.test/x", "http://pinned:1")
        seen = []

        def fake_send(self, request, **kwargs):
            seen.append(kwargs.get("proxies"))
            return FakeResponse(200, "ok")

        with mock.patch.dict(os.environ, {"STREAM_EGRESS_PROXY_LIST": "http://1.2.3.4:8080"}), \
                mock.patch.object(_requests.Session, "send", fake_send):
            guarded_requests.get(
                "https://a.test/x", timeout=5,
                proxies={"http": "http://caller:2", "https": "http://caller:2"},
            )
        self.assertEqual(seen[0]["https"], "http://caller:2")

    def test_failed_retry_keeps_the_direct_response(self):
        direct = FakeResponse(403, "Attention Required! | Cloudflare")

        def fake_send(self, request, **kwargs):
            if (kwargs.get("proxies") or {}).get("https"):
                raise _requests.ConnectionError("proxy down")
            return direct

        with mock.patch.dict(os.environ, {"STREAM_EGRESS_PROXY_LIST": "http://1.2.3.4:8080"}), \
                mock.patch.object(_requests.Session, "send", fake_send):
            response = guarded_requests.get("https://vixsrc.to/api/movie/550", timeout=5)
        self.assertIs(response, direct)
        self.assertFalse(direct.closed)


if __name__ == "__main__":
    unittest.main()
