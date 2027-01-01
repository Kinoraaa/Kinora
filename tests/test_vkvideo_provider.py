"""VK Video: resultados de búsqueda, calidades del master, idioma y cadenas."""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from streams import cancel, registry
from streams.providers import vkvideo


ROWS = [
    [-233519874, 456239808, "thumb", "Гран-при - Grand Prix (1966) - Перевод дубляж СССР", 150, 0, 0, 0, 0,
     0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 10558, "2:55:58"],
    [422198122, 456258812, "thumb", "Grand Prix *1966*", 150, 0, 0, 0, 0,
     0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 10557, "2:55:57"],
    "fila rara",
    [-1, "no-numero", "t", "x"],
    [-212442096, 456239666, "thumb", "Grand Prix 1966", 150, 0, 0, 0, 0,
     0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 10500, "2:55:00"],
]
SEARCH = {"payload": [0, [0, "x", {"count": 2, "list": ROWS}]]}

MASTER = (
    "#EXTM3U\n"
    "#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=600000,RESOLUTION=640x288\n"
    "https://vd123.okcdn.ru/expires/1/sig/a/video/low/index.m3u8?1\n"
    "#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=300000,RESOLUTION=426x192\n"
    "https://vd123.okcdn.ru/expires/1/sig/b/video/lowest/index.m3u8?2\n"
    "#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH=200000,RESOLUTION=256x116\n"
    "https://vd123.okcdn.ru/expires/1/sig/c/video/mobile/index.m3u8?3\n"
)


class ParsingTests(unittest.TestCase):
    def test_search_rows_become_owner_id_titles_and_seconds(self):
        rows = vkvideo.parse_results(SEARCH)
        self.assertEqual([key for key, _title, _s in rows],
                         ["-233519874_456239808", "422198122_456258812", "-212442096_456239666"])
        self.assertEqual(rows[1], ("422198122_456258812", "Grand Prix *1966*", 10557))

    def test_master_keeps_each_quality_with_its_step_and_no_duplicates(self):
        variants = vkvideo.parse_master(MASTER, "https://vd123.okcdn.ru/master.m3u8")
        self.assertEqual([height for _url, height in variants], [360, 240])
        self.assertTrue(variants[0][0].endswith("/low/index.m3u8?1"))
        # entre dos variantes del mismo escalón (240p) queda la de más bits
        self.assertTrue(variants[1][0].endswith("/lowest/index.m3u8?2"))
        self.assertNotIn("mobile", " ".join(url for url, _h in variants))

    def test_title_match_is_strict_and_duration_decides(self):
        titles = ["Grand Prix", "Grand Prix (1966)"]
        results = [
            ("clip", "Grand Prix - tráiler", 180),
            ("extended", "Grand Prix 1966", 14000),
            ("ok", "Grand Prix *1966*", 10557),
        ]
        ranked = vkvideo.rank(results, titles, 1966, 176)
        self.assertEqual([key for key, _t, _s in ranked], ["ok"])


class LanguageTests(unittest.TestCase):
    def test_spanish_needs_its_mark(self):
        self.assertTrue(vkvideo.speaks("Clasicos en Color-Castellano-Javier Luis", "es-ES"))
        self.assertFalse(vkvideo.speaks("Clasicos en Color-Castellano-Javier Luis", "es-MX"))
        self.assertTrue(vkvideo.speaks("Grand Prix 1966 LATINO", "es-MX"))
        self.assertFalse(vkvideo.speaks("Grand Prix 1966 LATINO", "es-ES"))
        self.assertFalse(vkvideo.speaks("Grand Prix 1966", "es-ES"))

    def test_russian_dub_is_rejected_for_every_other_language(self):
        text = "Гран-при - Grand Prix (1966) - Перевод дубляж СССР"
        for lang in ("es-ES", "es-MX", "en", "de"):
            self.assertFalse(vkvideo.speaks(text, lang, "en"), lang)

    def test_english_accepts_english_mark_or_original_without_other_dub(self):
        self.assertTrue(vkvideo.speaks("Grand Prix 1966 (English)", "en", "en"))
        self.assertFalse(vkvideo.speaks("Grand Prix 1966 (English Subtitled)", "en", "en"))
        self.assertTrue(vkvideo.speaks("Grand Prix 1966", "en", "en"))
        self.assertFalse(vkvideo.speaks("Grand Prix 1966 Castellano", "en", "en"))

    def test_the_plot_does_not_declare_the_audio(self):
        for lang, title, notes in (
            ("es-ES", "Ocho apellidos vascos (2014)", "Comedia rodada en España"),
            ("es-MX", "Scarface 1983", "Un inmigrante latino en Miami"),
            ("es-MX", "Evita 1996", "La actriz más famosa de América Latina"),
        ):
            self.assertFalse(vkvideo.speaks(title, lang, "en", notes), title)
        self.assertTrue(vkvideo.speaks("Scarface 1983", "es-MX", "en", "Calidad HD. Audio: Español Latino"))
        self.assertTrue(vkvideo.speaks("Scarface 1983", "es-ES", "en", "Doblada al castellano"))

    def test_subtitles_or_both_marks_are_not_a_dub(self):
        self.assertFalse(vkvideo.speaks("Matrix 1999 VOSE castellano", "es-ES", "en"))
        self.assertFalse(vkvideo.speaks("Matrix subtitulos en español latino", "es-MX", "en"))
        self.assertTrue(vkvideo.speaks("El Padrino Audio Latino subtitulos castellano", "es-MX", "en"))
        for lang in ("es-MX", "es-ES"):
            self.assertFalse(vkvideo.speaks("Matrix 1999 castellano y latino", lang, "en"))

    def test_original_audio_rejects_dubs_without_an_explicit_language(self):
        self.assertFalse(vkvideo.speaks("Gladiator 2000 MVO", "en", "en"))
        self.assertFalse(vkvideo.speaks("Gladiator 2000", "en", "en", "Гладиатор, боевик"))
        self.assertFalse(vkvideo.speaks("Psycho 1960", "en", "en", "Reparto: Anthony Perkins. Sinopsis: una secretaria"))
        self.assertFalse(vkvideo.speaks("Сияние / The Shining, 1980", "en", "en", "Озвучка: rus, eng"))
        self.assertTrue(vkvideo.speaks("Casablanca / Касабланка - English HD", "en", "en"))
        self.assertFalse(vkvideo.speaks("The Godfather 1972 مترجم", "en", "en"))
        names = ["The English Patient"]
        self.assertFalse(vkvideo.speaks("Английский пациент / The English Patient", "en", "en", titles=names))

    def test_a_spanish_name_is_not_the_english_version(self):
        godfather = {"original_title": "The Godfather", "translations": [("es-ES", "El padrino"), ("en-US", "The Godfather")]}
        names = vkvideo.own_names(godfather, ["El Padrino", "The Godfather"], "en")
        self.assertEqual(names, ["The Godfather"])
        self.assertEqual(vkvideo.rank([("x", "El Padrino (1972)", 10500)], names, 1972, 175), [])
        self.assertTrue(vkvideo.foreign_name("Psicosis (Psycho. 1960)", ["Psycho"], ["Psicosis", "Psycho"]))
        self.assertFalse(vkvideo.foreign_name("The Matrix (1999)", ["The Matrix"], ["Matrix", "The Matrix"]))

    def test_pick_uses_title_duration_and_language(self):
        rows = vkvideo.parse_results(SEARCH)
        titles = ["Grand Prix", "Grand Prix (1966)"]
        hints = {"422198122_456258812": "Clasicos en Color-Castellano-Javier Luis"}
        self.assertEqual(vkvideo.pick(rows, titles, 1966, 176, "es-ES", "en", hints),
                         "422198122_456258812")
        self.assertIsNone(vkvideo.pick(rows, titles, 1966, 176, "es-MX", "en", hints))
        self.assertEqual(vkvideo.pick(rows, titles, 1966, 176, "en", "en", hints),
                         "-212442096_456239666")


class ResolveTests(unittest.TestCase):
    def provider(self):
        return vkvideo.VkVideoProvider()

    def test_ok_hosted_target_returns_hls_with_qualities_and_language(self):
        provider = self.provider()
        show = {"title": "Grand Prix *1966*", "desc": "Pelicula completa", "duration": 10557,
                "ok_id": "3638704212662", "hls": ""}
        embed = {"hls": "https://vd123.okcdn.ru/expires/1/sig/x/video/master.m3u8",
                 "compilation": "Clasicos en Color-Castellano-Javier Luis", "title": "Grand Prix"}
        response = Mock(status_code=200, text=MASTER)
        with patch.object(provider, "_show", return_value=show), \
             patch.object(provider, "_ok_embed", return_value=embed), \
             patch.object(vkvideo, "trust_host"), \
             patch.object(vkvideo, "quality") as quality, \
             patch.object(vkvideo.VkVideoProvider, "get", return_value=response):
            quality.step.side_effect = lambda w, h: 360 if h >= 288 else 240
            token = cancel.audio_language.set("es-ES")
            try:
                result = provider._deliver("422198122_456258812", show, embed, "es-ES")
            finally:
                cancel.audio_language.reset(token)
        self.assertEqual(result["provider"], "vkvideo")
        self.assertEqual(result["stream_type"], "hls")
        self.assertEqual(result["audio"], "es-ES")
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(result["heights"][result["candidates"][0]], "360p")
        self.assertEqual(result["heights"][result["candidates"][1]], "240p")
        self.assertEqual(set(result["audio_by_url"].values()), {"es-ES"})
        self.assertTrue(result["stream_url"].endswith("/low/index.m3u8?1"))
        self.assertEqual(result["ref_url"], "https://vkvideo.ru/video422198122_456258812")

    def test_direct_seed_is_used_for_grand_prix(self):
        provider = self.provider()
        titles = ["Grand Prix", "Grand Prix (1966)"]
        ok = {"provider": "vkvideo", "stream_url": "https://vd123.okcdn.ru/master.m3u8"}
        with patch.object(provider, "tmdb_id", return_value="20379"), \
             patch.object(provider, "titles", return_value=titles), \
             patch("streams.tmdb_metadata.details",
                   return_value={"runtime": 176, "original_language": "en"}), \
             patch.object(provider, "_attempt", return_value=ok) as attempt, \
             patch.object(provider, "_search") as search:
            token = cancel.audio_language.set("es-ES")
            try:
                result = provider.resolve_movie("20379")
            finally:
                cancel.audio_language.reset(token)
        self.assertEqual(result, ok)
        attempt.assert_called_once()
        self.assertEqual(attempt.call_args[0][0], "422198122_456258812")
        search.assert_not_called()


class RegistryTests(unittest.TestCase):
    def test_chain_order_and_aliases(self):
        for lang in ("es-MX", "es-ES", "en", "de"):
            chain = registry.chain_for_lang(lang)
            self.assertIn("vkvideo", chain, lang)
            self.assertLess(chain.index("vkvideo"), chain.index("okru"), lang)
        self.assertEqual(registry.chain_for_lang("es-ES")[-1], "smartpelis")
        self.assertEqual(registry.chain_for_lang("es-MX")[-1], "okru")
        self.assertEqual(registry.normalize_source("vkvideo.ru"), "vkvideo")
        self.assertEqual(registry.normalize_source("vk.com"), "vkvideo")
        self.assertEqual(registry.normalize_source("vk"), "vkvideo")

    def test_provider_loads_with_its_name(self):
        self.assertEqual(registry.get_provider("vkvideo").name, "vkvideo")


if __name__ == "__main__":
    unittest.main()
