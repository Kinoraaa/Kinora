import threading
import unittest
from unittest.mock import patch

from streams import cancel, registry
from streams.providers import hdfull

CATALOG = {
    "version": "v1",
    "movies": "1368337:EsAAAAAA,EvBBBBBB,LvCCCCCC,LmDDDDDD,SvEEEEEE\n550:EmFFFFFF",
    "series": "1396:1.2=EmGGGGGG,LvHHHHHH;1.3=EvIIIIII\nmalformed",
}


class HDFullProviderTests(unittest.TestCase):
    def setUp(self):
        hdfull._catalog_state.update(at=0.0, fail_at=0.0, movies=None, series=None)
        hdfull._resolves = threading.BoundedSemaphore(4)
        patcher = patch.dict("os.environ", {"KINORA_HDFULL_VOD_ENABLED": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: hdfull._catalog_state.update(
            at=0.0, fail_at=0.0, movies=None, series=None,
        ))

    def test_parse_catalog_ignores_bad_lines_and_builds_indices(self):
        movies, series = hdfull.parse_catalog(CATALOG)
        self.assertEqual(movies["1368337"], "EsAAAAAA,EvBBBBBB,LvCCCCCC,LmDDDDDD,SvEEEEEE")
        self.assertEqual(movies["550"], "EmFFFFFF")
        self.assertEqual(series["1396"], {"1.2": "EmGGGGGG,LvHHHHHH", "1.3": "EvIIIIII"})

    def test_rank_codes_keeps_only_the_requested_language(self):
        codes = "EsAAAAAA,EvBBBBBB,LvCCCCCC,LmDDDDDD,SvEEEEEE"
        self.assertEqual(hdfull.rank_codes(codes, "L"), [
            "LvCCCCCC", "LmDDDDDD",
        ])
        self.assertEqual(hdfull.rank_codes("EsAAAAAA", "L"), [])
        self.assertEqual(hdfull.rank_codes(codes, "E"), ["EvBBBBBB", "EsAAAAAA"])
        self.assertEqual(hdfull.rank_codes(codes, "S"), ["SvEEEEEE"])
        self.assertEqual(hdfull.rank_codes("Ev123,malo", "L"), [])

    def test_movie_resolves_latino_vidmoly_first(self):
        calls = []
        def fake_play(code):
            calls.append(code)
            return (
                "https://cdn.example/master.m3u8",
                ["https://cdn.example/master.m3u8", "https://cdn.example/backup.mp4"],
                {"Referer": "https://hdfull.org/"}, "https://vidmoly.biz/embed-CCCCCC.html",
            )
        token = cancel.audio_language.set("es-MX")
        self.addCleanup(cancel.audio_language.reset, token)
        with (
            patch.object(hdfull, "_load_catalog", return_value=CATALOG),
            patch.object(hdfull, "_play_slot", side_effect=fake_play),
        ):
            result = hdfull.HDFullProvider().resolve_movie("1368337")
        self.assertEqual(calls, ["LvCCCCCC"])
        self.assertEqual(result["provider"], "hdfull")
        self.assertEqual(result["stream_url"], "https://cdn.example/master.m3u8")
        self.assertEqual(result["stream_type"], "hls")
        self.assertEqual(result["error"], None)
        self.assertEqual(result["stream_headers"], {"Referer": "https://hdfull.org/"})
        self.assertEqual(result["ref_url"], "https://vidmoly.biz/embed-CCCCCC.html")

    def test_series_episode_uses_tmdb_episode_key(self):
        calls = []
        def fake_play(code):
            calls.append(code)
            return ("https://cdn.example/ep.mp4", ["https://cdn.example/ep.mp4"], {}, "https://embed")
        token = cancel.audio_language.set("es-MX")
        self.addCleanup(cancel.audio_language.reset, token)
        with (
            patch.object(hdfull, "_load_catalog", return_value=CATALOG),
            patch.object(hdfull, "_play_slot", side_effect=fake_play),
        ):
            result = hdfull.HDFullProvider().resolve_tv("1396", 1, 2)
            missing = hdfull.HDFullProvider().resolve_tv("1396", 9, 9)
        self.assertEqual(calls, ["LvHHHHHH"])
        self.assertEqual(result["stream_url"], "https://cdn.example/ep.mp4")
        self.assertEqual(result["stream_type"], "mp4")
        self.assertEqual(missing["error"], "hdfull_not_in_catalog")

    def test_flags_missing_titles_and_no_sources(self):
        with patch.dict("os.environ", {"KINORA_HDFULL_VOD_ENABLED": "0"}):
            with patch.object(hdfull, "_load_catalog") as load:
                disabled = hdfull.HDFullProvider().resolve_movie("1368337")
        self.assertEqual(disabled["error"], "hdfull_disabled")
        load.assert_not_called()
        self.assertEqual(hdfull.HDFullProvider().resolve_movie("tt123")["error"], "hdfull_needs_tmdb")
        with (
            patch.object(hdfull, "_load_catalog", return_value=CATALOG),
            patch.object(hdfull, "_play_slot", return_value=None),
        ):
            missing = hdfull.HDFullProvider().resolve_movie("999999")
            no_source = hdfull.HDFullProvider().resolve_movie("1368337")
        self.assertEqual(missing["error"], "hdfull_not_in_catalog")
        self.assertEqual(no_source["error"], "hdfull_no_source")
        token = cancel.audio_language.set("sub")
        self.addCleanup(cancel.audio_language.reset, token)
        with (
            patch.object(hdfull, "_load_catalog", return_value={"movies": "550:EmFFFFFF", "series": ""}),
            patch.object(hdfull, "_play_slot") as play,
        ):
            no_lang = hdfull.HDFullProvider().resolve_movie("550")
        self.assertEqual(no_lang["error"], "hdfull_no_lang")
        play.assert_not_called()

    def test_provider_is_registered_in_spanish_chains(self):
        self.assertIn("hdfull", registry.chain_for_lang("es-MX"))
        self.assertIn("hdfull", registry.chain_for_lang("es-ES"))
        self.assertIn("hdfull", registry.chain_for_lang("sub"))
        self.assertEqual(registry._ids_for_provider("hdfull", "1368337", None), ["1368337"])
        self.assertEqual(registry.get_provider("hdfull").name, "hdfull")


if __name__ == "__main__":
    unittest.main()
