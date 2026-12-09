import unittest

from streams import registry
from streams.hls_local import _inherit_query
from streams.providers import okru
from streams.title_match import TitleVariants
from streams.validate import inherit_parent_query

GODZILLA = TitleVariants(["Godzilla vs. Mechagodzilla", "Godzilla contra Mechagodzilla"], 1974, "")


class OkRuParseTests(unittest.TestCase):
    def test_reads_id_title_and_duration_from_search_page(self):
        page = (
            '&quot;movie&quot;:{&quot;href&quot;:&quot;/video/9821318548076&quot;,&quot;id&quot;:&quot;9821318548076&quot;,'
            '&quot;provider&quot;:&quot;UploadedODKL&quot;,&quot;title&quot;:&quot;godzilla vs mechagodzilla espa\\u00f1ol latino&quot;,'
            '&quot;thumbnail&quot;:{},&quot;duration&quot;:5294000}'
        )
        self.assertEqual(okru.parse_results(page), [("9821318548076", "godzilla vs mechagodzilla español latino", 5294)])


class OkRuPickTests(unittest.TestCase):
    def test_picks_the_latino_upload_with_the_right_runtime(self):
        results = [
            ("1", "Godzilla vs Mechagodzilla II (1993) Español Latino", 107 * 60),  # otra película
            ("2", "GODZILLA VS MECHAGODZILLA 1974 Castellano", 84 * 60),            # otro audio
            ("3", "Godzilla vs Mechagodzilla trailer latino", 2 * 60),               # tráiler
            ("4", "godzilla vs mechagodzilla español latino", 88 * 60),
        ]
        self.assertEqual(okru.pick(results, GODZILLA, 1974, 84, "es-MX"), "4")
        self.assertEqual(okru.pick(results, GODZILLA, 1974, 84, "es-ES"), "2")

    def test_english_needs_english_audio_not_subtitles(self):
        results = [
            ("1", "Godzilla vs Mechagodzilla (1974) Eng Sub", 84 * 60),
            ("2", "Godzilla vs Mechagodzilla (1974) Legendado", 84 * 60),
            ("3", "Godzilla vs. Mechagodzilla (1974) พากย์ไทย", 84 * 60),
        ]
        self.assertIsNone(okru.pick(results, GODZILLA, 1974, 84, "en", "ja"))
        results.append(("4", "Godzilla vs Mechagodzilla (1974) English dub", 84 * 60))
        self.assertEqual(okru.pick(results, GODZILLA, 1974, 84, "en", "ja"), "4")

    def test_original_language_accepts_subtitled_upload_but_not_a_dub(self):
        titles = TitleVariants(["Dorian Gray im Spiegel der Boulevardpresse"], 1984, "")
        sub = [("1", "Dorian Gray im Spiegel der Boulevardpresse (1984) ENG SUBS [HD]", 151 * 60)]
        dub = [("2", "Dorian Gray im Spiegel der Boulevardpresse (1984) latino", 151 * 60)]
        self.assertEqual(okru.pick(sub, titles, 1984, 150, "de", "de"), "1")
        self.assertIsNone(okru.pick(dub, titles, 1984, 150, "de", "de"))
        self.assertIsNone(okru.pick(sub, titles, 1984, 150, "en", "de"))


class OkRuPlaylistTests(unittest.TestCase):
    def test_variant_signed_in_path_does_not_inherit_master_query(self):
        master = "https://vd605.okcdn.ru/video.m3u8?cmd=videoPlayerCdn&expires=1&id=2"
        variant = "https://vd605.okcdn.ru/expires/1/srcIp/1.2.3.4/sig/abc/video/"
        self.assertEqual(inherit_parent_query(variant, master), variant)
        self.assertEqual(_inherit_query(variant, master), variant)
        # Los CDN con token en el query lo siguen heredando.
        child = "https://cdn.example/pl/1/abc"
        self.assertEqual(inherit_parent_query(child, "https://cdn.example/master.m3u8?token=x"), child + "?token=x")

    def test_okru_is_the_last_resort_in_latino_castellano_english_and_german(self):
        for lang in ("es-MX", "es-ES", "en", "de"):
            self.assertIn("okru", registry.chain_for_lang(lang))
        chain = [name for name in registry.chain_for_lang("es-MX") if name != "cinepro"]
        self.assertEqual(chain[-1], "okru")


if __name__ == "__main__":
    unittest.main()
