import unittest
from unittest.mock import patch

import requests
from requests import adapters

import streams  # noqa: F401  (instala el parche)
from streams import tls_context


class SharedTlsContextTests(unittest.TestCase):
    def pool_kwargs(self, url, verify, cert=None):
        request = requests.Request("GET", url).prepare()
        return adapters._urllib3_request_context(request, verify, cert, None)[1]

    def test_installed_and_only_verified_https_pools_share_the_context(self):
        self.assertTrue(tls_context.install())
        shared = self.pool_kwargs("https://example.com/", True)["ssl_context"]
        self.assertIs(shared, tls_context.shared_context())
        self.assertNotIn("ssl_context", self.pool_kwargs("https://example.com/", False))
        self.assertNotIn("ssl_context", self.pool_kwargs("https://example.com/", "/tmp/bundle.pem"))
        self.assertNotIn("ssl_context", self.pool_kwargs("https://example.com/", True, cert="/tmp/c.pem"))
        self.assertNotIn("ssl_context", self.pool_kwargs("http://example.com/", True))

    def test_certificates_are_not_reloaded_for_shared_pools(self):
        adapter = adapters.HTTPAdapter()
        shared_pool = type("Pool", (), {"conn_kw": {"ssl_context": tls_context.shared_context()}})()
        own_pool = type("Pool", (), {"conn_kw": {}})()
        with patch("os.path.exists", return_value=True):
            adapter.cert_verify(shared_pool, "https://example.com/", True, None)
            adapter.cert_verify(own_pool, "https://example.com/", True, None)
        self.assertEqual(shared_pool.cert_reqs, "CERT_REQUIRED")
        self.assertIsNone(shared_pool.ca_certs)
        self.assertTrue(own_pool.ca_certs)  # sin contexto compartido se carga el bundle como siempre

    def test_shared_context_verifies_certificates(self):
        import ssl

        context = tls_context.shared_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertGreater(len(context.get_ca_certs()), 50)


if __name__ == "__main__":
    unittest.main()
