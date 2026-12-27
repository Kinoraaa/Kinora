import time
import unittest
from unittest.mock import patch

import server


class BrowseListsTest(unittest.TestCase):
    def ask(self, media, category, filters=None, safe=False):
        calls = []

        def fake(path, **params):
            calls.append((path, params))
            return {"results": [], "page": 1, "total_pages": 1}

        with patch.object(server, "tmdb", fake):
            server.browse(media, category, 1, "all", filters or {}, safe=safe)
        self.assertEqual(len(calls), 1)
        return calls[0]

    def test_estrenos_sin_filtros_usa_la_lista_de_tmdb(self):
        self.assertEqual(self.ask("movie", "upcoming")[0], "movie/upcoming")
        self.assertEqual(self.ask("tv", "on_the_air")[0], "tv/on_the_air")

    def test_lo_mas_reciente_no_trae_titulos_del_futuro(self):
        today = time.strftime("%Y-%m-%d")
        for media, key in (("movie", "primary_release_date"), ("tv", "first_air_date")):
            for category, filters in (("popular", {"sort": "newest"}), ("now", {"genre": "35"})):
                path, params = self.ask(media, category, filters)
                self.assertEqual(path, f"discover/{media}")
                self.assertEqual(params["sort_by"], f"{key}.desc")
                self.assertEqual(params[f"{key}.lte"], today)
        self.assertEqual(self.ask("tv", "popular", {"sort": "newest", "year": "1990s"})[1]["first_air_date.lte"], "1999-12-31")

    def test_series_en_emision_sin_telenovelas_ni_noticieros(self):
        path, params = self.ask("tv", "now_playing")
        self.assertEqual(path, "discover/tv")
        self.assertLess(params["air_date.gte"], params["air_date.lte"])
        self.assertIn("10766", params["without_genres"])
        self.assertIn("27", self.ask("tv", "now_playing", safe=True)[1]["without_genres"].split(","))
        self.assertEqual(self.ask("movie", "now_playing")[0], "movie/now_playing")


if __name__ == "__main__":
    unittest.main()
