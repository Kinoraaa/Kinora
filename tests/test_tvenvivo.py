import unittest
from unittest.mock import Mock, patch

import server
from streams import tvenvivo

CORE = b'<script src="https://cdn.example/stream.php?canal=caracol&amp;target=1&amp;sig=abc"></script>'
PLAYER = b'<script>var hls = "https:\\/\\/cdn.example\\/latam\\/17\\/index.m3u8?token=abc";</script>'


class TvenvivoTests(unittest.TestCase):
    def setUp(self):
        tvenvivo._RESOLVES = tvenvivo.BoundedSemaphore(3)
        server._TV_CACHE.pop("tvenvivo", None)

    def tearDown(self):
        server._TV_CACHE.pop("tvenvivo", None)

    def test_catalog_excludes_adult_channels_and_keeps_plugin_groups(self):
        catalog = tvenvivo.catalog()
        ids = [ch["id"] for cat in catalog["categories"] for ch in cat["channels"]]
        self.assertEqual(len(ids), 86)
        self.assertNotIn("tvv-venus", ids)
        self.assertNotIn("tvv-play-boy", ids)
        self.assertNotIn("tvv-adultos", [cat["id"] for cat in catalog["categories"]])
        caracol = next(ch for cat in catalog["categories"] for ch in cat["channels"] if ch["id"] == "tvv-caracol")
        self.assertEqual(caracol["slug"], "tvv-caracol")
        self.assertEqual(caracol["name"], "Caracol")
        self.assertEqual(caracol["logo"], "https://www.tvenvivo.org/imge/caracol.webp")
        self.assertEqual(caracol["language"], "es")
        colombia = next(cat for cat in catalog["categories"] if cat["id"] == "tvv-co")
        self.assertEqual(colombia["label"], "TV en Vivo · Colombia")
        version, snapshot = tvenvivo.catalog_snapshot()
        self.assertEqual(version, 1.0)
        self.assertEqual(snapshot["categories"][0]["id"], "tvv-deportes")

    def test_manifest_from_accepts_current_format_and_rejects_bad_urls(self):
        markup = 'var u = "https:\\/\\/cdn.example\\/latam\\/17\\/index.m3u8?token=abc";'
        with patch.object(tvenvivo, "_host_ok", return_value=(True, "ok")):
            self.assertEqual(
                tvenvivo._manifest_from(markup),
                "https://cdn.example/latam/17/index.m3u8?token=abc",
            )
            self.assertEqual(tvenvivo._manifest_from('u="http://cdn.example/a.m3u8"'), "")
            self.assertEqual(tvenvivo._manifest_from("sin manifiesto"), "")

    def test_resolve_uses_source_1_and_parses_player_page(self):
        calls = []
        def fake_fetch(session, url, headers=None, **kwargs):
            calls.append((url, headers or {}))
            if "/live/core.php?canal=caracol" in url:
                return CORE
            if url.startswith("https://cdn.example/stream.php"):
                return PLAYER
            return b""
        with (
            patch.object(tvenvivo, "_fetch", side_effect=fake_fetch),
            patch.object(tvenvivo, "_host_ok", return_value=(True, "ok")),
            patch.object(tvenvivo, "_playable", side_effect=lambda session, url, headers: url),
        ):
            resolved = tvenvivo.resolve("caracol")
        self.assertEqual(resolved["url"], "https://cdn.example/latam/17/index.m3u8?token=abc")
        self.assertEqual(resolved["ref"], "")
        self.assertEqual(calls[0][0], "https://www.tvenvivo.org/live/core.php?canal=caracol")
        self.assertEqual(calls[0][1]["Referer"], "https://www.tvenvivo.org/")
        self.assertEqual(calls[1][0], "https://cdn.example/stream.php?canal=caracol&target=1&sig=abc")

    def test_resolve_falls_back_to_source_2_and_returns_none_without_signal(self):
        calls = []
        def fake_fetch(session, url, headers=None, **kwargs):
            calls.append(url)
            if "/live2/core.php?canal=caracol" in url:
                return CORE
            if url.startswith("https://cdn.example/stream.php"):
                return PLAYER
            return b""
        with (
            patch.object(tvenvivo, "_fetch", side_effect=fake_fetch),
            patch.object(tvenvivo, "_host_ok", return_value=(True, "ok")),
            patch.object(tvenvivo, "_playable", side_effect=lambda session, url, headers: url),
        ):
            resolved = tvenvivo.resolve("tvv-caracol")
        self.assertEqual(resolved["url"], "https://cdn.example/latam/17/index.m3u8?token=abc")
        self.assertTrue(any("/live/core.php" in url for url in calls))
        self.assertTrue(any("/live2/core.php" in url for url in calls))
        with (
            patch.object(tvenvivo, "_fetch", return_value=b""),
            patch.object(tvenvivo, "_host_ok", return_value=(True, "ok")),
        ):
            self.assertIsNone(tvenvivo.resolve("caracol"))
        self.assertIsNone(tvenvivo.resolve("no-existe"))

    def test_server_catalog_exposes_tvenvivo_as_playable_without_leaking_slug(self):
        with (
            patch.dict("os.environ", {"KINORA_TVENVIVO_ENABLED": "1"}),
            patch.object(tvenvivo, "catalog_snapshot", return_value=(1.0, tvenvivo.catalog())),
        ):
            cats = server._tv_catalog("tvenvivo")
            rows = [channel for cat in cats for channel in cat["channels"]]
            found = next(channel for channel in rows if channel["id"] == "tvv-caracol")
            self.assertEqual(found["tvenvivo_slug"], "caracol")
            self.assertEqual(server._tv_find("tvv-caracol")["id"], "tvv-caracol")
            public = server._public_tv_catalog("es")
            row = next(
                channel for cat in public["categories"] for channel in cat["channels"]
                if channel["id"] == "tvv-caracol"
            )
        self.assertTrue(row["playable"])
        self.assertNotIn("tvenvivo_slug", row)


if __name__ == "__main__":
    unittest.main()
