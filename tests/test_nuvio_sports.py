import base64
import json
import threading
import unittest
from unittest.mock import patch

import server
from streams import nuvio_sports


def meta(ref, name, logo="https://nuviosports.xyz/logo.png"):
    return {
        "id": ref,
        "name": name,
        "logo": logo,
        "poster": "https://nuviosports.xyz/img/match?title=Test",
    }


class NuvioSportsTests(unittest.TestCase):
    def setUp(self):
        nuvio_sports._catalog_state.update(at=0.0, version=0, data=None)
        nuvio_sports._tries.clear()
        nuvio_sports._resolves = threading.BoundedSemaphore(3)
        patcher = patch.object(nuvio_sports, "_stream_playable", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        server._TV_CACHE.pop("nuvio", None)

    def tearDown(self):
        nuvio_sports._catalog_state.update(at=0.0, version=0, data=None)
        nuvio_sports._tries.clear()
        server._TV_CACHE.pop("nuvio", None)

    def test_base_url_encodes_addon_settings(self):
        with patch.dict("os.environ", {
            "KINORA_NUVIO_SPORTS_LANGUAGES": "Spanish, English",
            "KINORA_NUVIO_SPORTS_SPORTS": "football, tennis",
            "KINORA_NUVIO_SPORTS_TEAMS": "Boca Juniors, Real Madrid",
            "KINORA_NUVIO_SPORTS_TIMEZONE": "America/Bogota",
        }, clear=False):
            url = nuvio_sports._base_url()
        self.assertTrue(url.startswith("https://nuviosports.xyz/"))
        encoded = url.rsplit("/", 1)[1]
        self.assertNotIn("=", encoded)
        decoded = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode())
        self.assertEqual(decoded["languages"], "Spanish, English")
        self.assertEqual(decoded["sports"], "football,tennis")
        self.assertEqual(decoded["teams"], "Boca Juniors, Real Madrid")
        self.assertEqual(decoded["timezone"], "America/Bogota")
        self.assertEqual(decoded["webStreams"], "disabled")

    def test_catalog_builds_categories_and_channels(self):
        cats = (
            ("live", "nuvio_sports_live", "En vivo ahora", None),
            ("football", "nuvio_sports_football", "Fútbol", "football"),
        )
        def fake_fetch_json(path, timeout):
            if path == "/catalog/tv/nuvio_sports_live.json":
                return {"metas": [
                    meta("nuvio_sport_dlv_event_1", "🔴 LIVE: Boca vs River"),
                    meta("bad-id", "Ignorado"),
                    meta("nuvio_sport_dlv_event_1", "Duplicado"),
                    {"id": "nuvio_sport_cdn_ch_1", "name": "📺 Canal Deportes", "poster": "https://img.example/poster.png"},
                ]}
            if path == "/catalog/tv/nuvio_sports_football.json":
                return {"metas": [meta("nuvio_sport_cdn_ch_2", "Canal 24/7")]}
            return None
        with (
            patch.object(nuvio_sports, "_CATEGORIES", cats),
            patch.object(nuvio_sports, "_fetch_json", side_effect=fake_fetch_json),
        ):
            version, snapshot = nuvio_sports.catalog_snapshot()
        self.assertEqual(version, 1)
        self.assertEqual([cat["id"] for cat in snapshot["categories"]], ["ns-live", "ns-football"])
        live = snapshot["categories"][0]
        self.assertEqual(snapshot["categories"][1]["label"], "Nuvio Sports · Fútbol")
        self.assertEqual(live["label"], "Nuvio Sports · En vivo ahora")
        self.assertEqual([ch["id"] for ch in live["channels"]], [
            "ns-nuvio_sport_dlv_event_1", "ns-nuvio_sport_cdn_ch_1",
        ])
        first = live["channels"][0]
        self.assertEqual(first["slug"], "ns-nuvio_sport_dlv_event_1")
        self.assertEqual(first["name"], "LIVE: Boca vs River")
        self.assertEqual(first["logo"], "https://nuviosports.xyz/logo.png")
        self.assertEqual(live["channels"][1]["logo"], "https://img.example/poster.png")

    def test_networks_are_hidden_by_default_and_enabled_with_flag(self):
        with patch.dict("os.environ", {"KINORA_NUVIO_SPORTS_NETWORKS_ENABLED": "0"}):
            self.assertNotIn("networks", [cat[0] for cat in nuvio_sports._selected_categories()])
        with patch.dict("os.environ", {"KINORA_NUVIO_SPORTS_NETWORKS_ENABLED": "1"}):
            self.assertIn("networks", [cat[0] for cat in nuvio_sports._selected_categories()])

    def test_catalog_paging_requests_skip_until_short_page(self):
        calls = []
        def fake_get_json(path, budgets):
            calls.append(path)
            if path.endswith("/nuvio_sports_live.json"):
                return {"metas": [meta(f"nuvio_sport_a{i}", f"A {i}") for i in range(100)]}
            if path.endswith("/nuvio_sports_live/skip=100.json"):
                return {"metas": [meta(f"nuvio_sport_b{i}", f"B {i}") for i in range(5)]}
            return {"metas": []}
        cat = ("live", "nuvio_sports_live", "En vivo ahora", None)
        with patch.object(nuvio_sports, "_get_json", side_effect=fake_get_json):
            metas = nuvio_sports._load_category(cat)
        self.assertEqual(len(metas), 105)
        self.assertEqual(calls, [
            "/catalog/tv/nuvio_sports_live.json",
            "/catalog/tv/nuvio_sports_live/skip=100.json",
        ])

    def test_catalog_caches_and_keeps_last_good_copy(self):
        cats = (("live", "nuvio_sports_live", "En vivo ahora", None),)
        first = {"metas": [meta("nuvio_sport_a", "A")]}
        with (
            patch.object(nuvio_sports, "_CATEGORIES", cats),
            patch.object(nuvio_sports, "_fetch_json", return_value=first),
        ):
            version, catalog = nuvio_sports.catalog_snapshot()
        self.assertEqual(version, 1)
        with patch.object(nuvio_sports, "_fetch_json", side_effect=nuvio_sports._HttpError(503)):
            same_version, same_catalog = nuvio_sports.catalog_snapshot()
        self.assertEqual(same_version, 1)
        self.assertEqual(same_catalog, catalog)
        nuvio_sports._catalog_state["at"] = 0.0
        with (
            patch.object(nuvio_sports, "_CATEGORIES", cats),
            patch.object(nuvio_sports, "_fetch_json", side_effect=nuvio_sports._HttpError(503)),
        ):
            stale_version, stale_catalog = nuvio_sports.catalog_snapshot()
        self.assertEqual(stale_version, 1)
        self.assertEqual(stale_catalog, catalog)
        nuvio_sports._catalog_state["at"] = 0.0
        with (
            patch.object(nuvio_sports, "_CATEGORIES", cats),
            patch.object(nuvio_sports, "_fetch_json", return_value={"metas": [meta("nuvio_sport_b", "B")]}),
        ):
            new_version, new_catalog = nuvio_sports.catalog_snapshot()
        self.assertEqual(new_version, 2)
        self.assertNotEqual(new_catalog, catalog)

    def test_resolve_prefers_language_and_score_and_rotates_copies(self):
        payload = {"streams": [
            {"name": "English", "url": "https://cdn.example/en.m3u8", "language": "English", "score": 99},
            {"name": "Spanish low", "url": "https://cdn.example/es-low.m3u8", "language": "Spanish", "score": 60},
            {"name": "Spanish high", "url": "https://cdn.example/es-high.m3u8", "language": "Spanish", "score": 80},
            {"name": "Support", "title": "sin url"},
        ]}
        with patch.object(nuvio_sports, "_fetch_json", return_value=payload):
            first = nuvio_sports.resolve("nuvio_sport_dlv_event_1")
            second = nuvio_sports.resolve("nuvio_sport_dlv_event_1")
            third = nuvio_sports.resolve("nuvio_sport_dlv_event_1")
            fourth = nuvio_sports.resolve("nuvio_sport_dlv_event_1")
        self.assertEqual(first["url"], "https://cdn.example/es-high.m3u8")
        self.assertEqual(second["url"], "https://cdn.example/es-low.m3u8")
        self.assertEqual(third["url"], "https://cdn.example/en.m3u8")
        self.assertEqual(fourth["url"], "https://cdn.example/es-high.m3u8")
        self.assertNotIn("headers", first)

    def test_resolve_returns_headers_from_proxy_hints_and_accepts_prefix(self):
        payload = {"streams": [{
            "url": "https://cdn.example/live.m3u8",
            "language": "Spanish",
            "score": 80,
            "behaviorHints": {"proxyHeaders": {"request": {
                "Referer": "https://nuviosports.xyz/",
                "Origin": "https://nuviosports.xyz",
                "User-Agent": "NuvioTest/1.0",
                "X-Otros": "no-copiar",
            }}},
        }]}
        with patch.object(nuvio_sports, "_fetch_json", return_value=payload):
            resolved = nuvio_sports.resolve("ns-nuvio_sport_cdn_ch_1")
        self.assertEqual(resolved["url"], "https://cdn.example/live.m3u8")
        self.assertEqual(resolved["ref"], "https://nuviosports.xyz/")
        self.assertEqual(resolved["headers"], {
            "Referer": "https://nuviosports.xyz/",
            "Origin": "https://nuviosports.xyz",
            "User-Agent": "NuvioTest/1.0",
        })

    def test_resolve_skips_copy_that_fails_manifest_check(self):
        payload = {"streams": [
            {"url": "https://cdn.example/roto.m3u8", "language": "Spanish", "score": 90},
            {"url": "https://cdn.example/bueno.m3u8", "language": "Spanish", "score": 70},
        ]}
        with (
            patch.object(nuvio_sports, "_stream_playable", side_effect=[False, True]),
            patch.object(nuvio_sports, "_fetch_json", return_value=payload),
        ):
            resolved = nuvio_sports.resolve("nuvio_sport_roto")
        self.assertEqual(resolved["url"], "https://cdn.example/bueno.m3u8")
        self.assertIn("https://cdn.example/roto.m3u8", str(nuvio_sports._tries["nuvio_sport_roto"]["bad"]))

    def test_resolve_rejects_bad_refs_and_handles_errors(self):
        self.assertIsNone(nuvio_sports.resolve("otro"))
        self.assertIsNone(nuvio_sports.resolve("nuvio_sport_con espacio"))
        with patch.object(nuvio_sports, "_fetch_json", return_value={"streams": []}):
            self.assertIsNone(nuvio_sports.resolve("nuvio_sport_a"))
        with patch.object(nuvio_sports, "_fetch_json", side_effect=OSError("sin red")):
            self.assertIsNone(nuvio_sports.resolve("nuvio_sport_a"))

    def test_server_catalog_exposes_nuvio_as_playable_without_leaking_slug(self):
        cats = (("live", "nuvio_sports_live", "En vivo ahora", None),)
        with (
            patch.dict("os.environ", {"KINORA_NUVIO_SPORTS_ENABLED": "1"}),
            patch.object(nuvio_sports, "_CATEGORIES", cats),
            patch.object(nuvio_sports, "_fetch_json", return_value={
                "metas": [meta("nuvio_sport_dlv_event_1", "🔴 LIVE: Boca vs River")],
            }),
        ):
            cats_server = server._tv_catalog("nuvio")
            rows = [channel for cat in cats_server for channel in cat["channels"]]
            found = next(channel for channel in rows if channel["id"] == "ns-nuvio_sport_dlv_event_1")
            self.assertEqual(found["nuvio_slug"], "nuvio_sport_dlv_event_1")
            self.assertEqual(server._tv_find("ns-nuvio_sport_dlv_event_1")["id"], "ns-nuvio_sport_dlv_event_1")
            public = server._public_tv_catalog("es")
            row = next(
                channel for cat in public["categories"] for channel in cat["channels"]
                if channel["id"] == "ns-nuvio_sport_dlv_event_1"
            )
        self.assertTrue(row["playable"])
        self.assertNotIn("nuvio_slug", row)


if __name__ == "__main__":
    unittest.main()
