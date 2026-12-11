"""Salida por proxy en la reproducción (`PLAYBACK_PROXY_*`)."""
import os
from unittest import TestCase
from unittest.mock import patch

from streams import hls_local


ENV = {
    "PLAYBACK_PROXY_LIST": "",
    "PLAYBACK_PROXY_HOSTS": "",
    "PLAYBACK_PROXY_STRICT": "",
    "PLAYBACK_PROXY_DISABLED": "",
    "PLAYBACK_PROXY_TTL": "",
}


def _env(**values):
    merged = dict(ENV)
    merged.update(values)
    return patch.dict(os.environ, merged, clear=False)


class ParseTests(TestCase):
    def test_accepts_host_port_user_pass_and_urls(self):
        servers = hls_local._parse_proxy_list(
            "1.2.3.4:8080:user:p@ss, http://5.6.7.8:3128, socks5://9.9.9.9:1080"
        )
        self.assertEqual(len(servers), 3)
        self.assertTrue(servers[0].startswith("http://user:p%40ss@1.2.3.4:8080"))
        self.assertEqual(servers[1], "http://5.6.7.8:3128")
        self.assertEqual(servers[2], "socks5://9.9.9.9:1080")

    def test_empty_list_means_no_proxy(self):
        with _env():
            self.assertEqual(hls_local.playback_proxies("https://cdn.example.com/a.m3u8"), {})


class RoutingTests(TestCase):
    def test_all_media_uses_the_proxy_when_no_host_list(self):
        with _env(PLAYBACK_PROXY_LIST="http://1.2.3.4:8080"):
            proxies = hls_local.playback_proxies("https://srv.streamtape.com/x/index.m3u8")
        self.assertEqual(proxies, {"http": "http://1.2.3.4:8080", "https": "http://1.2.3.4:8080"})

    def test_host_list_limits_the_proxy(self):
        with _env(
            PLAYBACK_PROXY_LIST="http://1.2.3.4:8080",
            PLAYBACK_PROXY_HOSTS="streamtape.com,tapecontent.net,luluvdo.com",
        ):
            self.assertTrue(hls_local.playback_proxies("https://tapecontent.net/seg.ts"))
            self.assertTrue(hls_local.playback_proxies("https://a.luluvdo.com/seg.ts"))
            # Otro CDN sigue saliendo de la VM.
            self.assertEqual(hls_local.playback_proxies("https://srv.vidsrc.sh/a.m3u8"), {})

    def test_one_proxy_per_host_for_the_whole_playback(self):
        # Manifiesto y segmentos del mismo host deben salir por la misma IP.
        hls_local._PROXY_PINS.clear()
        with _env(PLAYBACK_PROXY_LIST="http://1.1.1.1:1,http://2.2.2.2:2"):
            first = hls_local.playback_proxies("https://a.example.com/master.m3u8")
            second = hls_local.playback_proxies("https://a.example.com/seg-1.ts")
            third = hls_local.playback_proxies("https://a.example.com/seg-2.ts")
        self.assertEqual(first["http"], second["http"])
        self.assertEqual(first["http"], third["http"])

    def test_different_hosts_can_use_different_proxies(self):
        hls_local._PROXY_PINS.clear()
        with _env(PLAYBACK_PROXY_LIST="http://1.1.1.1:1,http://2.2.2.2:2"):
            first = hls_local.playback_proxies("https://a.example.com/x")
            second = hls_local.playback_proxies("https://b.example.com/x")
        self.assertNotEqual(first["http"], second["http"])

    def test_pin_expires_after_the_ttl(self):
        hls_local._PROXY_PINS.clear()
        with _env(PLAYBACK_PROXY_LIST="http://1.1.1.1:1,http://2.2.2.2:2", PLAYBACK_PROXY_TTL="0"):
            first = hls_local.playback_proxies("https://a.example.com/x")
            second = hls_local.playback_proxies("https://a.example.com/x")
        self.assertNotEqual(first["http"], second["http"])

    def test_disabled_switch_wins(self):
        with _env(PLAYBACK_PROXY_LIST="http://1.2.3.4:8080", PLAYBACK_PROXY_DISABLED="1"):
            self.assertEqual(hls_local.playback_proxies("https://tapecontent.net/a.m3u8"), {})

    def test_strict_switch_is_read(self):
        with _env(PLAYBACK_PROXY_STRICT="1"):
            self.assertTrue(hls_local._proxy_strict())
        with _env():
            self.assertFalse(hls_local._proxy_strict())
