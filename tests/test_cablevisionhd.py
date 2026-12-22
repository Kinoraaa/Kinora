import base64
import unittest
from unittest.mock import patch

import server
from streams import cablevisionhd

HOME = """
<a class="channel" href="/tudn-en-vivo.php">
  <img src="imge/tudn.webp"><div class="channel-name">TUDN</div>
</a>
<a class="channel" href="/telefe-en-vivo.php">
  <img src="imge/telefe.webp"><div class="channel-name">Telefe</div>
</a>
<a class="channel" href="/canal-24-7-en-vivo.php">
  <img src="imge/247.webp"><div class="channel-name">Canal 24/7</div>
</a>
<a class="channel" href="/canal-raro-en-vivo.php">
  <img src="imge/raro.webp"><div class="channel-name">Canal Raro</div>
</a>
<a class="channel" href="/redes/">
  <img src="imge/mundo.webp"><div class="channel-name">Mundo Latam</div>
</a>
<a class="channel" href="/venus-en-vivo.php">
  <img src="imge/venus.webp"><div class="channel-name">Venus</div>
</a>
"""

SOURCES = """
<script>
const SOURCES = {
  2: "https://www.cablevisionhd.org/live2/core.php?canal=tudn",
  1: "https://www.cablevisionhd.org/live/core.php?canal=tudn",
  1: "https://www.cablevisionhd.org/live/core.php?canal=tudn"
};
</script>
"""


class CablevisionhdTests(unittest.TestCase):
    def setUp(self):
        cablevisionhd._catalog_state.update(at=0.0, fail_at=None, version=0, data=None)
        server._TV_CACHE.pop("cablevision", None)

    def tearDown(self):
        cablevisionhd._catalog_state.update(at=0.0, fail_at=None, version=0, data=None)
        server._TV_CACHE.pop("cablevision", None)

    def test_parse_home_skips_non_channel_and_adult_links(self):
        channels = cablevisionhd._parse_channels(HOME)
        self.assertEqual([ch["slug"] for ch in channels], [
            "tudn-en-vivo", "telefe-en-vivo", "canal-24-7-en-vivo", "canal-raro-en-vivo",
        ])
        first = channels[0]
        self.assertEqual(first["name"], "TUDN")
        self.assertEqual(first["logo"], "https://www.cablevisionhd.org/imge/tudn.webp")

    def test_build_catalog_groups_by_name_and_puts_unknown_in_otros(self):
        catalog = cablevisionhd._build_catalog(cablevisionhd._parse_channels(HOME))
        groups = {cat["id"]: cat for cat in catalog["categories"]}
        self.assertEqual(groups["cvh-sports"]["label"], "CablevisionHD · Deportes")
        self.assertEqual([ch["id"] for ch in groups["cvh-sports"]["channels"]], ["cvh-tudn-en-vivo"])
        self.assertEqual([ch["id"] for ch in groups["cvh-entertainment"]["channels"]], ["cvh-telefe-en-vivo"])
        self.assertEqual([ch["id"] for ch in groups["cvh-always"]["channels"]], ["cvh-canal-24-7-en-vivo"])
        self.assertEqual([ch["id"] for ch in groups["cvh-otros"]["channels"]], ["cvh-canal-raro-en-vivo"])
        self.assertEqual(groups["cvh-sports"]["channels"][0]["slug"], "cvh-tudn-en-vivo")

    def test_catalog_snapshot_caches_and_keeps_last_good_copy(self):
        with patch.object(cablevisionhd, "_home_channels", return_value=cablevisionhd._parse_channels(HOME)):
            version, catalog = cablevisionhd.catalog_snapshot()
        self.assertEqual(version, 1)
        self.assertEqual(len(catalog["categories"]), 4)
        with patch.object(cablevisionhd, "_home_channels", side_effect=OSError("sin red")):
            same_version, same_catalog = cablevisionhd.catalog_snapshot()
        self.assertEqual(same_version, 1)
        self.assertEqual(same_catalog, catalog)
        cablevisionhd._catalog_state["at"] = 0.0
        with patch.object(cablevisionhd, "_home_channels", side_effect=OSError("sin red")):
            stale_version, stale_catalog = cablevisionhd.catalog_snapshot()
        self.assertEqual(stale_version, 1)
        self.assertEqual(stale_catalog, catalog)
        new_channels = [{"slug": "telefe-en-vivo", "name": "Telefe", "logo": "https://www.cablevisionhd.org/imge/telefe.webp"}]
        with patch.object(cablevisionhd, "_home_channels", return_value=new_channels) as home:
            self.assertEqual(cablevisionhd.catalog_snapshot()[0], 1)  # recién falló: no insiste
            home.assert_not_called()
            cablevisionhd._catalog_state["fail_at"] = None
            new_version, new_catalog = cablevisionhd.catalog_snapshot()
        self.assertEqual(new_version, 2)
        self.assertNotEqual(new_catalog, catalog)

    def test_parse_options_orders_dedupes_and_handles_empty(self):
        options = cablevisionhd._parse_options(SOURCES)
        self.assertEqual(options, [
            "https://www.cablevisionhd.org/live/core.php?canal=tudn",
            "https://www.cablevisionhd.org/live2/core.php?canal=tudn",
        ])
        self.assertEqual(cablevisionhd._parse_options("<html></html>"), [])

    def test_parse_playlist_direct_base64_and_fallback(self):
        self.assertEqual(
            cablevisionhd._parse_playlist('var src = "https:\\/\\/cdn.example\\/a.m3u8?x=1";'),
            "https://cdn.example/a.m3u8?x=1",
        )
        encoded = base64.b64encode(b"https://cdn.example/b.m3u8?x=2").decode()
        self.assertEqual(
            cablevisionhd._parse_playlist(f'var playbackURL = atob("{encoded}");'),
            "https://cdn.example/b.m3u8?x=2",
        )
        self.assertEqual(
            cablevisionhd._parse_playlist('const hls = "https:\\/\\/cdn.example\\/c.m3u8";'),
            "https://cdn.example/c.m3u8",
        )
        self.assertEqual(cablevisionhd._parse_playlist("<html></html>"), "")

    def test_resolve_follows_sources_iframe_player_and_keeps_referer(self):
        calls = []
        def fake_fetch(session, url, headers=None, **kwargs):
            calls.append((url, headers or {}))
            if url == "https://www.cablevisionhd.org/tudn-en-vivo.php":
                return SOURCES.encode()
            if url == "https://www.cablevisionhd.org/live/core.php?canal=tudn":
                return b'<iframe src="https://player.example/stream.php?canal=tudn&amp;target=1"></iframe>'
            if url == "https://player.example/stream.php?canal=tudn&target=1":
                return b'<script>var src = "https:\\/\\/cdn.example\\/latam\\/1\\/index.m3u8?token=x";</script>'
            return b""
        with (
            patch.object(cablevisionhd, "_fetch", side_effect=fake_fetch),
            patch.object(cablevisionhd, "_host_ok", return_value=(True, "ok")),
            patch.object(cablevisionhd, "_playable", side_effect=lambda session, url, headers: url),
        ):
            resolved = cablevisionhd.resolve("tudn-en-vivo")
        self.assertEqual(resolved["url"], "https://cdn.example/latam/1/index.m3u8?token=x")
        self.assertEqual(resolved["headers"]["Referer"], "https://player.example/")
        self.assertEqual(resolved["headers"]["User-Agent"], cablevisionhd._UA)
        self.assertEqual(calls[1][1]["Referer"], "https://www.cablevisionhd.org/tudn-en-vivo.php")
        self.assertEqual(calls[2][1]["Referer"], "https://www.cablevisionhd.org/live/core.php?canal=tudn")

    def test_resolve_falls_back_to_option_2_with_base64_and_returns_none(self):
        encoded = base64.b64encode(b"https://cdn.example/b.m3u8?token=y").decode()
        def fake_fetch(session, url, headers=None, **kwargs):
            if url == "https://www.cablevisionhd.org/telefe-en-vivo.php":
                return SOURCES.replace("tudn", "telefe").encode()
            if url.endswith("/live/core.php?canal=telefe"):
                return b""
            if url.endswith("/live2/core.php?canal=telefe"):
                return b'<iframe src="https://player2.example/embed.php"></iframe>'
            if url == "https://player2.example/embed.php":
                return f'<script>var playbackURL = atob("{encoded}");</script>'.encode()
            return b""
        with (
            patch.object(cablevisionhd, "_fetch", side_effect=fake_fetch),
            patch.object(cablevisionhd, "_host_ok", return_value=(True, "ok")),
            patch.object(cablevisionhd, "_playable", side_effect=lambda session, url, headers: url),
        ):
            resolved = cablevisionhd.resolve("cvh-telefe-en-vivo")
        self.assertEqual(resolved["url"], "https://cdn.example/b.m3u8?token=y")
        self.assertEqual(resolved["headers"]["Referer"], "https://player2.example/")
        with (
            patch.object(cablevisionhd, "_fetch", return_value=b""),
            patch.object(cablevisionhd, "_host_ok", return_value=(True, "ok")),
        ):
            self.assertIsNone(cablevisionhd.resolve("telefe-en-vivo"))
        self.assertIsNone(cablevisionhd.resolve("venus-en-vivo"))
        self.assertIsNone(cablevisionhd.resolve("slug-invalido"))

    def test_server_catalog_exposes_cablevision_as_playable_without_leaking_slug(self):
        catalog = cablevisionhd._build_catalog(cablevisionhd._parse_channels(HOME))
        with (
            patch.dict("os.environ", {"KINORA_CABLEVISION_ENABLED": "1"}),
            patch.object(cablevisionhd, "catalog_snapshot", return_value=(1, catalog)),
        ):
            cats = server._tv_catalog("cablevision")
            rows = [channel for cat in cats for channel in cat["channels"]]
            found = next(channel for channel in rows if channel["id"] == "cvh-tudn-en-vivo")
            self.assertEqual(found["cablevision_slug"], "tudn-en-vivo")
            self.assertEqual(server._tv_find("cvh-tudn-en-vivo")["id"], "cvh-tudn-en-vivo")
            public = server._public_tv_catalog("es")
            row = next(
                channel for cat in public["categories"] for channel in cat["channels"]
                if channel["id"] == "cvh-tudn-en-vivo"
            )
        self.assertTrue(row["playable"])
        self.assertNotIn("cablevision_slug", row)


if __name__ == "__main__":
    unittest.main()
