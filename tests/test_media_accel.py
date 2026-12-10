import re
import socket
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from streams import hls_local

SEGMENT = "https://cdn.example/hls/seg-001.ts?token=abc"


def _addr(*ips):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))
            for ip in ips]


class MediaAccelTests(TestCase):
    def setUp(self):
        hls_local._ACCEL_SKIP.clear()
        self.addCleanup(hls_local._ACCEL_SKIP.clear)

    def handle(self, url=SEGMENT, headers=None, query=None, access="vod", ips=("93.184.216.34",)):
        handler = Mock(headers={"X-Kinora-Accel": "1", **(headers or {})})
        with (
            patch.object(hls_local, "open_media", return_value=((url, "https://portal.example/", access), 200)),
            patch.object(hls_local, "_host_ok", return_value=(True, "ok")),
            patch.object(hls_local.socket, "getaddrinfo", return_value=_addr(*ips)),
            patch.object(hls_local, "_request_hls") as python_proxy,
            patch.object(hls_local, "_session_for"),
        ):
            hls_local.handle_hls(handler, query or {"p": "permit"})
        sent = {call.args[0]: call.args[1] for call in handler.send_header.call_args_list}
        return sent, python_proxy

    def test_segments_are_handed_to_nginx_with_a_pinned_public_ip(self):
        sent, python_proxy = self.handle()
        python_proxy.assert_not_called()
        self.assertEqual(sent["X-Accel-Redirect"], "/_kinora_media/")
        self.assertEqual(sent["X-Kinora-Addr"], "93.184.216.34:443")
        self.assertEqual(sent["X-Kinora-Host"], "cdn.example")
        self.assertEqual(sent["X-Kinora-Uri"], "/hls/seg-001.ts?token=abc")
        self.assertEqual(sent["X-Kinora-Referer"], "https://portal.example/")
        self.assertEqual(sent["X-Kinora-Origin"], "https://portal.example")

    def test_ipv4_is_preferred_and_ipv6_is_bracketed(self):
        self.assertEqual(self.handle(ips=("2606:2800:220:1::1", "93.184.216.34"))[0]["X-Kinora-Addr"],
                         "93.184.216.34:443")
        self.assertEqual(self.handle(ips=("2606:2800:220:1::1",))[0]["X-Kinora-Addr"], "[2606:2800:220:1::1]:443")

    def test_private_addresses_never_reach_nginx(self):
        for ips in (("127.0.0.1",), ("93.184.216.34", "10.0.0.5"), ("169.254.169.254",)):
            with self.subTest(ips=ips):
                sent, python_proxy = self.handle(ips=ips)
                self.assertNotIn("X-Accel-Redirect", sent)
                python_proxy.assert_called_once()

    def test_python_keeps_what_nginx_cannot_do(self):
        cases = {
            "no_nginx": dict(headers={"X-Kinora-Accel": ""}),
            "playlist": dict(url="https://cdn.example/hls/index.m3u8"),
            "live_tv": dict(access="live"),
            "progressive_root": dict(query={"p": "permit", "k": "0"}),
            # OK.ru: variante firmada en la ruta, sin .m3u8; el rol firmado la delata.
            "okru_variant": dict(url="https://vd296.okcdn.ru/expires/1/srcIp/1.2.3.4/type/2/sig/abc/ct/28/urls/x/",
                                 query={"p": "permit", "m": "manifest"}),
            "range": dict(headers={"Range": "bytes=0-99"}),
            "aether": dict(url="https://a.tnmr.org/seg.ts"),
            "header_injection": dict(url="https://cdn.example/seg.ts?x=1\r\nX-Evil:1"),
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                sent, python_proxy = self.handle(**kwargs)
                self.assertNotIn("X-Accel-Redirect", sent)
                python_proxy.assert_called_once()

    def test_proxy_uses_the_same_user_agent_that_resolved_the_link(self):
        # cuevana3n.lat servía el MP4 con Chrome/137 (provider) y 403 con Chrome/131 (proxy).
        from streams import http_client

        self.assertEqual(hls_local._UA, http_client.UA)
        conf = (Path(__file__).resolve().parents[1] / "deploy" / "nginx-media-cache.conf").read_text(encoding="utf-8")
        version = re.search(r"Chrome/[0-9.]+", http_client.UA)[0]
        self.assertIn(version, conf)

    def test_a_host_that_failed_in_nginx_stays_in_python_for_a_while(self):
        _, python_proxy = self.handle(headers={"X-Kinora-Accel": "", "X-Kinora-Accel-Fallback": "1"})
        python_proxy.assert_called_once()
        sent, python_proxy = self.handle()
        self.assertNotIn("X-Accel-Redirect", sent)
        python_proxy.assert_called_once()
        self.assertIn("X-Accel-Redirect", self.handle(url="https://other-cdn.example/seg.ts")[0])

        with patch.object(hls_local.time, "monotonic", return_value=hls_local.time.monotonic() + 901):
            self.assertIn("X-Accel-Redirect", self.handle()[0])

    def test_unsafe_referers_are_replaced(self):
        with patch.object(hls_local.socket, "getaddrinfo", return_value=_addr("93.184.216.34")):
            target = hls_local._accel_target(SEGMENT, "https://portal.example/a b\r\nX: 1")
        self.assertEqual((target["X-Kinora-Referer"], target["X-Kinora-Origin"]),
                         ("https://cdn.example/", "https://cdn.example"))
