import time
import unittest
from unittest.mock import patch

from streams import hls_local, playback_access

MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="es",URI="audio.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=8000000,RESOLUTION=1920x1080,AUDIO="a"
1080.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2800000,RESOLUTION=1280x720,AUDIO="a"
720.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1200000,RESOLUTION=854x480,AUDIO="a"
480.m3u8
"""


class VariantCapTests(unittest.TestCase):
    def test_drops_variants_above_the_cap(self):
        capped = hls_local._cap_variants(MASTER, 720)
        self.assertNotIn("1080.m3u8", capped)
        self.assertNotIn("1920x1080", capped)
        self.assertIn("720.m3u8", capped)
        self.assertIn("480.m3u8", capped)
        self.assertIn('URI="audio.m3u8"', capped)

    def test_keeps_the_lowest_when_every_variant_is_over(self):
        capped = hls_local._cap_variants(MASTER, 360)
        self.assertEqual(capped.count("#EXT-X-STREAM-INF"), 1)
        self.assertIn("480.m3u8", capped)

    def test_zero_or_media_playlists_are_untouched(self):
        self.assertEqual(hls_local._cap_variants(MASTER, 0), MASTER)
        media = "#EXTM3U\n#EXTINF:4,\nseg1.ts\n#EXT-X-ENDLIST\n"
        self.assertEqual(hls_local._cap_variants(media, 720), media)

    def test_variants_without_resolution_are_kept(self):
        master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=900000\nlow.m3u8\n" \
                 "#EXT-X-STREAM-INF:BANDWIDTH=9000000,RESOLUTION=3840x2160\nuhd.m3u8\n"
        capped = hls_local._cap_variants(master, 720)
        self.assertIn("low.m3u8", capped)
        self.assertNotIn("uhd.m3u8", capped)

    def test_proxy_rewrite_applies_the_env_cap(self):
        with patch.dict("os.environ", {"STREAM_PROXY_MAX_HEIGHT": "720"}):
            out = hls_local._rewrite_playlist(MASTER, "https://cdn.example.com/master.m3u8", "")
        self.assertEqual(out.count("#EXT-X-STREAM-INF"), 2)

    def test_default_cap_keeps_1080p_and_drops_4k(self):
        master = MASTER + "#EXT-X-STREAM-INF:BANDWIDTH=16000000,RESOLUTION=3840x2160\n2160.m3u8\n"
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("STREAM_PROXY_MAX_HEIGHT", None)
            out = hls_local._rewrite_playlist(master, "https://cdn.example.com/master.m3u8", "")
        self.assertIn("1920x1080", out)
        self.assertNotIn("3840x2160", out)


class ProxiedStreamLimitTests(unittest.TestCase):
    def entry(self, network="1.2.3.4", active=False, now=None):
        now = now or time.monotonic()
        return playback_access.Playback(
            "browser", network, "https://kinora.com.co", "", "", "vod", (), now + 600, now + 600, now + 600,
            active=active, last_seen=now,
        )

    def test_new_streams_stop_at_the_network_limit(self):
        now = time.monotonic()
        grants = {f"g{i}": self.entry(active=True, now=now) for i in range(3)}
        grants["other-net"] = self.entry(network="5.6.7.8", active=True, now=now)
        with patch.object(playback_access, "_grants", grants), \
                patch.dict("os.environ", {"KINORA_MAX_PROXIED_PER_NETWORK": "3"}):
            self.assertFalse(playback_access._network_allowed(self.entry(now=now), "new", now))
            # Lo que ya se está viendo nunca se corta.
            self.assertTrue(playback_access._network_allowed(grants["g0"], "g0", now))
            # Otra red no cuenta.
            self.assertTrue(playback_access._network_allowed(self.entry("9.9.9.9", now=now), "new", now))

    def test_idle_streams_free_their_slot(self):
        now = time.monotonic()
        stale = self.entry(active=True, now=now - 600)
        stale.until = now + 60
        with patch.object(playback_access, "_grants", {"old": stale}), \
                patch.dict("os.environ", {"KINORA_MAX_PROXIED_PER_NETWORK": "1"}):
            self.assertTrue(playback_access._network_allowed(self.entry(now=now), "new", now))

    def test_closed_live_channels_free_their_slot_sooner(self):
        now = time.monotonic()
        for kind, idle, allowed in (("live", 30, True), ("live", 10, False), ("vod", 30, False)):
            other = self.entry(active=True, now=now - idle)
            other.kind, other.until = kind, now + 60
            with patch.object(playback_access, "_grants", {"old": other}), \
                    patch.dict("os.environ", {"KINORA_MAX_PROXIED_PER_NETWORK": "1"}):
                self.assertEqual(playback_access._network_allowed(self.entry(now=now), "new", now), allowed)


if __name__ == "__main__":
    unittest.main()
