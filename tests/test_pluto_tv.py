import unittest
from unittest.mock import patch

import server
from streams import hls_local, pluto_tv, tv_guide

A = "5dcde437229eff00091b6c30"
B = "5f12111c9e6c2c00078ef3bb"
C = "60142258a54aeb0007751c15"
INDEX = {
    "regions": {
        "mx": {"channels": {
            A: {"chno": "18", "name": "Pluto TV Cine Estelar", "group": "Películas",
                "logo": "https://images.pluto.tv/a.png", "programs": [[100, "Rambo"], [200, "Rocky"]]},
            B: {"chno": "2", "name": "Pluto TV Anime", "group": "Anime & Gaming", "logo": "http://insecure/logo.png"},
        }},
        "ar": {"channels": {
            A: {"chno": "18", "name": "Pluto TV Cine Estelar", "group": "Películas"},
        }},
        "cl": {"channels": {
            "aaaaaaaaaaaaaaaaaaaaaaaa": {"name": "Local News Boston", "group": "Local News"},
        }},
        "es": {"channels": {
            C: {"chno": "5", "name": "Pluto TV Series Clásicas", "group": "Retro"},
        }},
    },
}


class PlutoCatalogTests(unittest.TestCase):
    def test_build_maps_regions_groups_and_guide(self):
        catalog, guide = pluto_tv.build(INDEX)
        channels = {c["id"]: c for cat in catalog["categories"] for c in cat["channels"]}
        self.assertEqual(set(channels), {f"pluto-{A}", f"pluto-{B}", f"pluto-{C}"})  # sin duplicados ni región cl
        cine = channels[f"pluto-{A}"]
        self.assertEqual((cine["country"], cine["language"], cine["slug"]), ("MX", "es", "pluto-tv-cine-estelar"))
        self.assertIn(f"/channel/{A}/master.m3u8", cine["url"])
        self.assertEqual(channels[f"pluto-{B}"]["logo"], "")  # solo logos https
        self.assertEqual(channels[f"pluto-{C}"]["country"], "ES")
        labels = {cat["id"]: cat["label"] for cat in catalog["categories"]}
        self.assertEqual(labels["cine"], "Cine")
        self.assertEqual(labels["anime"], "Anime y gaming")
        self.assertIn("entretenimiento", labels)  # "Retro" cae en Entretenimiento
        self.assertEqual(guide[f"pluto-{A}"], [(100, "Rambo"), (200, "Rocky")])

    def test_build_rejects_an_empty_index(self):
        with self.assertRaises(ValueError):
            pluto_tv.build({"regions": {"cl": {"channels": {}}}})

    def test_programmes_infer_the_end_from_the_next_slot(self):
        catalog, guide = pluto_tv.build(INDEX)
        with patch.object(pluto_tv, "_snapshot", (1, catalog, guide)):
            self.assertEqual(pluto_tv.programmes(f"pluto-{A}"), [(100, 200, "Rambo"), (200, None, "Rocky")])
            entries = tv_guide.programmes({"id": f"pluto-{A}", "url": ""}, now=150)
        self.assertEqual(entries[0]["title"], "Rambo")

    def test_server_skips_channels_already_in_the_fixed_catalog(self):
        catalog, guide = pluto_tv.build(INDEX)
        fixed = [{"id": "cine", "label": "Cine", "channels": [{
            "id": "pluto-cine-fijo", "slug": "otro-nombre", "url": f"https://x.pluto.tv/channel/{A}/master.m3u8",
            "alternates": [],
        }, {
            "id": "anime-fijo", "slug": "pluto-tv-anime", "url": "https://example.com/a.m3u8", "alternates": [],
        }]}]
        server._TV_CACHE.pop("pluto", None)
        with patch.object(pluto_tv, "_snapshot", (42, catalog, guide)), patch.object(pluto_tv, "enabled", return_value=True):
            extra = server._pluto_extra(fixed)
        ids = {c["id"] for cat in extra for c in cat["channels"]}
        self.assertEqual(ids, {f"pluto-{C}"})
        server._TV_CACHE.pop("pluto", None)


class GonePlutoChannelTests(unittest.TestCase):
    def test_channels_pluto_removed_are_hidden_or_fall_back(self):
        gone = "61b3e21d56fee300087e4cba"
        feed = [{"id": "novelas", "label": "Novelas", "channels": [
            {"id": "turco", "url": pluto_tv._STITCH.format(id=gone), "alternates": []},
            {"id": "vivo", "url": pluto_tv._STITCH.format(id=A), "alternates": []},
            {"id": "mixto", "url": pluto_tv._STITCH.format(id=gone), "alternates": ["https://cdn.example.com/a.m3u8"]},
            {"id": "otro", "url": f"https://example.com/channel/{gone}/x.m3u8", "alternates": []},
        ]}]
        with patch.object(pluto_tv, "gone_ids", return_value=frozenset({gone})) as check:
            out = server._without_gone_pluto(feed)
        self.assertEqual(set(check.call_args[0][0]), {gone, A})  # solo URLs de pluto.tv
        channels = {c["id"]: c for c in out[0]["channels"]}
        self.assertEqual(set(channels), {"vivo", "mixto", "otro"})
        self.assertEqual((channels["mixto"]["url"], channels["mixto"]["alternates"]), ("https://cdn.example.com/a.m3u8", []))
        with patch.object(pluto_tv, "gone_ids", return_value=frozenset()):
            self.assertIs(server._without_gone_pluto(feed), feed)

    def test_partial_indexes_are_not_trusted(self):
        self.assertIsNone(pluto_tv._all_ids(INDEX))
        many = {"regions": {"us": {"channels": {f"{i:024x}": {} for i in range(150)}}}}
        self.assertEqual(len(pluto_tv._all_ids(many)), 150)

    def test_only_ids_missing_from_the_index_and_answering_404_are_gone(self):
        missing, removed = "b" * 24, "c" * 24
        self.enterContext(patch.object(pluto_tv, "_snapshot", (1, {}, {})))
        self.enterContext(patch.object(pluto_tv, "_known", frozenset({A})))
        self.enterContext(patch.object(pluto_tv, "_gone", frozenset()))
        self.enterContext(patch.object(pluto_tv, "_gone_checked", {}))
        self.enterContext(patch.object(pluto_tv, "_checking", False))
        statuses = {missing: 200, removed: 404}

        class Response:
            def __init__(self, url):
                self.status_code = statuses[url]

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with (
            patch.object(pluto_tv, "stitch_url", side_effect=lambda url: pluto_tv._LEGACY_STITCH.fullmatch(url)[1]),
            patch.object(pluto_tv.requests, "get", side_effect=lambda url, **kw: Response(url)) as get,
            patch.object(pluto_tv, "Thread") as thread,
        ):
            self.assertEqual(pluto_tv.gone_ids([A, missing, removed]), frozenset())
            target = thread.call_args.kwargs["target"]
            target(*thread.call_args.kwargs["args"])
            self.assertEqual(get.call_count, 2)  # A está en el índice: no se consulta
            self.assertEqual(pluto_tv.gone_ids([A, missing, removed]), frozenset({removed}))
            self.assertEqual(thread.call_count, 1)  # ya comprobados: no se repite


class PlutoSessionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(pluto_tv, "_session", None))
        self.enterContext(patch.object(pluto_tv, "_session_retry_at", 0.0))

    def test_legacy_template_is_rewritten_with_the_boot_session(self):
        legacy = pluto_tv._STITCH.format(id=A)
        session = (float("inf"), "https://stitch.pluto.tv", "sid=1&deviceType=web", "tok")
        with patch.object(pluto_tv, "_boot_session", return_value=session) as boot:
            url = pluto_tv.stitch_url(legacy)
            pluto_tv.stitch_url(legacy)
        boot.assert_called_once()  # la sesión se reutiliza
        self.assertEqual(
            url, f"https://stitch.pluto.tv/v2/stitch/hls/channel/{A}/master.m3u8?sid=1&deviceType=web&jwt=tok&masterJWTPassthrough=true",
        )

    def test_other_urls_and_boot_failures_are_left_alone(self):
        self.assertIsNone(pluto_tv.stitch_url("https://example.com/x.m3u8"))
        with patch.object(pluto_tv, "_boot_session", side_effect=ValueError) as boot:
            self.assertIsNone(pluto_tv.stitch_url(pluto_tv._STITCH.format(id=A)))
            self.assertIsNone(pluto_tv.stitch_url(pluto_tv._STITCH.format(id=A)))
        boot.assert_called_once()  # espera antes de reintentar


class DirectSegmentTests(unittest.TestCase):
    PLAYLIST = (
        "#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\n"
        "https://siloh-ns1.plutotv.net/a/seg1.ts\n#EXTINF:6,\nhttps://ads.example.com/ad1.ts\n"
    )

    def test_pluto_segments_go_direct_and_the_rest_through_the_proxy(self):
        out = hls_local._rewrite_playlist(
            self.PLAYLIST, "https://service-stitcher.clusters.pluto.tv/v/x.m3u8", "", grant="a" * 32, live=True,
        )
        self.assertIn("https://siloh-ns1.plutotv.net/a/seg1.ts", out)
        self.assertNotIn("ads.example.com", out)
        self.assertIn("/api/hls?", out)

    def test_other_origins_still_trip_the_guard(self):
        with patch.object(hls_local, "_DIRECT_SEGMENT_SUFFIXES", ()):
            out = hls_local._rewrite_playlist(self.PLAYLIST, "https://cdn.example.com/x.m3u8", "", grant="a" * 32, live=True)
        self.assertNotIn("plutotv.net", out)

    def test_only_https_hosts_on_the_list_qualify(self):
        self.assertTrue(hls_local._direct_segment("https://siloh-ns1.plutotv.net/seg.ts"))
        self.assertFalse(hls_local._direct_segment("http://siloh-ns1.plutotv.net/seg.ts"))
        self.assertFalse(hls_local._direct_segment("https://plutotv.net.evil.com/seg.ts"))
        self.assertFalse(hls_local._direct_segment("https://user@x.plutotv.net/seg.ts"))


if __name__ == "__main__":
    unittest.main()
