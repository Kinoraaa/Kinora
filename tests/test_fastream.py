"""fastream.to: nombres de archivo, idioma y búsqueda del episodio pedido."""
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from streams import cancel
from streams.providers import fastream
from streams.title_match import TitleVariants as fastream_titles

TITLES = ["Hora de Aventura", "Adventure Time"]


class NameParsingTests(TestCase):
    def test_season_episode_formats(self):
        self.assertEqual(fastream.parse_episode("Hora de Aventura S07E38 720p Lat"), (7, 38))
        self.assertEqual(fastream.parse_episode("Hora de Aventura Misiones 1x08 Lat"), (1, 8))
        self.assertEqual(
            fastream.parse_episode("Malcolm el de Enmedio Temporada 1 Cápitulo 5 lat"), (1, 5)
        )
        self.assertEqual(
            fastream.parse_episode("Malcolm el de Enmedio temptada 1 Cápitulo 3 lat"), (1, 3)
        )
        self.assertIsNone(fastream.parse_episode("Malcolm el de Enmedio Temporada 1"))

    def test_language_tag(self):
        self.assertEqual(fastream.parse_lang("Hora Aventura S01E01 720p Lat"), "lat")
        self.assertEqual(fastream.parse_lang("Hora Aventura S01E01 1080p Esp"), "esp")
        self.assertEqual(fastream.parse_lang("Hora Aventura S01E01 Sub"), "sub")
        self.assertEqual(fastream.parse_lang("Hora Aventura S01E01"), "")

    def test_related_names_do_not_match(self):
        self.assertTrue(fastream.name_matches(TITLES, "Hora de Aventura S01E01 720p Lat"))
        self.assertTrue(fastream.name_matches(TITLES, "Hora de Aventura 1x01 Lat"))
        # Spin-off con temporada/episodio propios.
        self.assertFalse(
            fastream.name_matches(TITLES, "Hora de Aventura Misiones Secundarias 1x01 Lat")
        )
        # El título aparece al final del nombre de otro programa.
        self.assertFalse(
            fastream.name_matches(
                ["Malcolm in the Middle"], "Will Trent S04E05 Encantado de conocer Malcolm"
            )
        )
        self.assertFalse(fastream.name_matches(["Friends"], "Thomas and Friends S01E01 Lat"))
        # El título dentro de otra palabra no cuenta; al final del nombre sí.
        self.assertFalse(fastream.name_matches(["Elif"], "ReLIFE sub 720p S01 E01"))
        self.assertTrue(fastream.name_matches(["Elif"], "S01E001 Lat 1080p - Elif"))
        self.assertEqual(fastream.parse_episode("S01E001 Lat 1080p - Elif"), (1, 1))

    def test_movie_names(self):
        self.assertTrue(fastream.movie_matches(["Shrek"], "Shrek LAT"))
        self.assertTrue(fastream.movie_matches(["Shrek"], "Shrek Latino 1080p", 2001))
        self.assertTrue(fastream.movie_matches(
            ["Bob Esponja: La película"], "Bob Esponja pelcula 2004 720p Latino", 2004))
        # Otra entrega, otro año o un episodio no son la película.
        self.assertFalse(fastream.movie_matches(["Shrek"], "Shrek Tercero CAST"))
        self.assertFalse(fastream.movie_matches(["Shrek"], "Shrek 2010 Latino", 2001))
        self.assertFalse(fastream.movie_matches(["Shrek"], "Shrek S01E01 Lat"))


class ResolveTests(TestCase):
    def setUp(self):
        cancel.audio_language.set("es-MX")

    def test_picks_latino_copy_of_the_requested_episode(self):
        listing = (
            '<a class="link-body-emphasis" href="https://fastream.to/aaaaaaaaaaaa">\n'
            "  Hora de Aventura S01E02 1080p Esp\n</a>\n"
            '<a class="link-body-emphasis" href="https://fastream.to/bbbbbbbbbbbb">\n'
            "  Hora de Aventura S01E02 720p Lat\n</a>\n"
            '<a class="link-body-emphasis" href="https://fastream.to/cccccccccccc">\n'
            "  Hora de Aventura S01E03 720p Lat\n</a>\n"
        )
        embed = "<script>eval(function(p,a,c,k,e,d){}</script>"
        packed = (
            'jwplayer("v").setup({sources:[{file:"'
            "https://s40.fastream.to/hls2/25/00008/bbbbbbbbbbbb_l/master.m3u8?t=X-1&s=2&e=43200"
            '"}]})'
        )
        with patch.object(fastream, "titles_for", create=True, return_value=TITLES), \
                patch.object(fastream.FastreamProvider, "titles", return_value=TITLES), \
                patch.object(fastream, "search_codes", return_value=fastream.parse_items(listing)), \
                patch.object(fastream, "_get", return_value=embed), \
                patch.object(fastream, "unpack_packer", return_value=packed):
            result = fastream.FastreamProvider().resolve_tv("15260", season=1, episode=2)

        self.assertIsNone(result["error"])
        self.assertEqual(result["stream_type"], "hls")
        self.assertTrue(result["stream_url"].startswith("https://s40.fastream.to/"))
        self.assertIn("bbbbbbbbbbbb", result["ref_url"])

    def test_deleted_file_is_reported(self):
        with patch.object(fastream.FastreamProvider, "titles", return_value=TITLES), \
                patch.object(fastream, "search_codes", return_value=[]):
            result = fastream.FastreamProvider().resolve_tv("15260", season=1, episode=2)
        self.assertEqual(result["error"], "fastream_not_in_catalog")

    def test_movie_picks_the_exact_title_in_the_requested_language(self):
        listing = (
            '<a class="link-body-emphasis" href="https://fastream.to/aaaaaaaaaaaa">\n'
            "  Shrek Tercero CAST\n</a>\n"
            '<a class="link-body-emphasis" href="https://fastream.to/bbbbbbbbbbbb">\n'
            "  Shrek Subtitulada 1080p\n</a>\n"
            '<a class="link-body-emphasis" href="https://fastream.to/cccccccccccc">\n'
            "  Shrek Latino 1080p\n</a>\n"
        )
        titles = fastream_titles(["Shrek"], year=2001)
        with patch.object(fastream.FastreamProvider, "titles", return_value=titles), \
                patch.object(fastream, "search_codes", return_value=fastream.parse_items(listing)), \
                patch.object(fastream, "embed_stream", side_effect=lambda code: f"https://s40.fastream.to/{code}/master.m3u8"):
            result = fastream.FastreamProvider().resolve_movie("808")
        self.assertIsNone(result["error"])
        self.assertIn("cccccccccccc", result["stream_url"])
        self.assertIn("cccccccccccc", result["ref_url"])
        self.assertEqual(result["candidates"], ["https://s40.fastream.to/cccccccccccc/master.m3u8"])

    def test_no_fallback_between_audio_languages(self):
        listing = (
            '<a class="link-body-emphasis" href="https://fastream.to/aaaaaaaaaaaa">\n'
            "  Shrek Latino 1080p\n</a>\n"
            '<a class="link-body-emphasis" href="https://fastream.to/bbbbbbbbbbbb">\n'
            "  Shrek Subtitulada 1080p\n</a>\n"
        )
        cancel.audio_language.set("es-ES")
        with patch.object(fastream.FastreamProvider, "titles", return_value=fastream_titles(["Shrek"])), \
                patch.object(fastream, "search_codes", return_value=fastream.parse_items(listing)), \
                patch.object(fastream, "embed_stream") as embed:
            result = fastream.FastreamProvider().resolve_movie("808")
        self.assertEqual(result["error"], "fastream_not_in_catalog")
        embed.assert_not_called()

    def test_embed_page_is_fetched_with_the_proxy_language(self):
        # El token del CDN va ligado al Accept-Language: un valor propio aquí
        # hacía que validador y proxy recibieran 403 en el manifiesto.
        self.assertNotIn("Accept-Language", fastream._HEADERS)

    def test_search_url_uses_the_site_search(self):
        with patch.object(fastream, "_get", return_value="") as fetch:
            fastream.search_codes("hora de aventura")
        self.assertEqual(
            parse_qs(urlparse(fetch.call_args[0][0]).query)["k"], ["hora de aventura"]
        )
