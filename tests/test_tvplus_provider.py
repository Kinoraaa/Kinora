import os
import threading
import unittest
from unittest.mock import Mock, patch

import server
from streams import cancel, tvplus_provider as tvplus


class TvPlusTests(unittest.TestCase):
    def test_discovery_reads_all_pages_without_guessing_channels(self):
        def card(i):
            return (f'<a href="/channel-{i}-en-vivo.php" class="channel" data-category="Regionales">'
                    f'<img src="/imge/{i}.webp" alt="Canal {i}"></a>')

        pages = {
            tvplus.ORIGIN + "/": "".join(map(card, range(29))) + '<link rel="next" href="/more">',
            tvplus.ORIGIN + "/more": card(28) + card(29) + card(30)
            + '<a href="https://offsite.example/" rel="next">Siguiente</a>'
            + '<a href="/redes/" class="channel">Redes oficiales</a>',
        }

        with patch.object(tvplus, "_read", side_effect=lambda session, url, **kw: pages[url].encode()):
            catalog = tvplus.discover()

        channels = catalog["categories"][0]["channels"]
        self.assertEqual(len(channels), 31)
        self.assertEqual(channels[-1]["id"], "tvplus-channel-30")
        self.assertTrue(channels[-1]["logo"].endswith("/imge/30.webp"))
        self.assertFalse(any("url" in channel for channel in channels))

    def test_race_returns_first_valid_player_and_cancels_a_slower_one(self):
        started = threading.Event()
        cancelled = threading.Event()
        winner = "https://deportes.ksdjugfssddeports.com/live.m3u8"
        html = "".join(f'<button data-src="/live{i}/core.php?canal=test"></button>' for i in range(1, 4))

        def player(page, option):
            if "/live1/" in option:
                started.set()
                try:
                    while not cancelled.wait(0.01):
                        cancel.check()
                except cancel.ChainCancelled:
                    cancelled.set()
                    raise
            if "/live2/" in option:
                return None
            if started.wait(1):
                return winner, option

        with patch.object(tvplus, "_read", return_value=html.encode()), patch.object(tvplus, "_player", player):
            found = tvplus.resolve("test")
            self.assertEqual(found["url"], winner)
            self.assertTrue(found["ref"].endswith("/live3/core.php?canal=test"))
            self.assertTrue(cancelled.wait(1))

    def test_media_requests_use_a_browser_fingerprint(self):
        with patch("curl_cffi.requests.get", return_value="ok") as impersonated:
            get = tvplus._impersonated(Mock())
            self.assertEqual(get("https://media.example/live.m3u8", headers={"Referer": "x"}), "ok")
            impersonated.assert_called_once_with(
                "https://media.example/live.m3u8", impersonate="chrome131", headers={"Referer": "x"},
            )

    def test_only_a_real_fragment_with_the_player_referer_wins(self):
        master = "https://deportes.ksdjugfssddeports.com/live.m3u8"
        referer = "https://deportes.ksdjugfssddeports.com/stream.php?canal=test&sig=fixture"
        calls = []

        def read(session, url, *, headers, limit, get=None, **options):
            self.assertEqual(headers["Referer"], referer)
            self.assertTrue(callable(get))
            calls.append(url)
            if url == master:
                return b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1024\nvariant.m3u8"
            if url.endswith("variant.m3u8"):
                return b"#EXTM3U\n#EXTINF:5,\nfragment.ts"
            return b"\x47" + b"\x00" * 187

        with patch.object(tvplus, "_read", read):
            self.assertEqual(tvplus._playable(Mock(), master, referer), master.replace("live", "variant"))
        self.assertEqual(len(calls), 3)
        with patch.object(tvplus, "_read", return_value=b"#EXTM3U\n#EXTINF:5,\nhttps://offsite.example/v.ts") as read:
            self.assertFalse(tvplus._playable(Mock(), master, referer))
            read.assert_called_once()
        with patch.object(tvplus, "_read", side_effect=[b"#EXTM3U\n#EXTINF:5,\nfragment.ts", b"<html>"]):
            self.assertFalse(tvplus._playable(Mock(), master, referer))

    def test_visits_share_one_refresh_and_keep_the_catalog_on_error(self):
        cached = (1, {"categories": [{"id": "fixture"}]})
        fresh = {"categories": [{"id": "updated"}]}
        with (
            patch.multiple(tvplus, _catalog_snapshot=cached, _catalog_refreshing=False, _catalog_refresh_at=0),
            patch.object(tvplus, "Thread") as worker,
            patch.object(tvplus, "discover", side_effect=[fresh, ValueError("upstream unavailable")]),
        ):
            tvplus.refresh_catalog()
            tvplus.refresh_catalog()
            worker.assert_called_once()
            self.assertEqual(tvplus.catalog_snapshot(), cached)
            worker.call_args.kwargs["target"]()
            tvplus.refresh_catalog()
            worker.assert_called_once()
            self.assertEqual(tvplus.catalog_snapshot()[1], fresh)
            tvplus._refresh_catalog()
            self.assertEqual(tvplus.catalog_snapshot()[1], fresh)
            self.assertFalse(tvplus._catalog_refreshing)

    def test_catalog_is_enabled_by_default_and_exposes_only_channel_metadata(self):
        with patch.dict(os.environ, {"KINORA_TVPLUS_ENABLED": "0"}):
            self.assertIsNone(server._tv_find("tvplus-unicable"))
        with patch.dict(os.environ):
            os.environ.pop("KINORA_TVPLUS_ENABLED", None)
            channel = server._tv_find("tvplus-unicable")
            self.assertEqual(channel["tvplus_slug"], "unicable")
            public = [row for group in server._public_tv_catalog("es")["categories"] for row in group["channels"]]
            row = next(entry for entry in public if entry["id"] == "tvplus-unicable")
            self.assertTrue(row["playable"])
            self.assertNotIn("url", row)
            self.assertNotIn("tvplus_slug", row)
