"""Capítulos y fichas equivocados que llegaron a los usuarios: Futurama 1x05 y Doraemon 1x01."""
import unittest
from unittest.mock import patch

from streams import episode_files
from streams.episode_files import other_episode
from streams.providers import monoschinos
from streams.title_match import TitleVariants

VIMEOS = "https://p7.vimeos.zip/hls2/pg/02/00011/{}_,n,h,.urlset/master.m3u8?pg=1"


class OtherEpisode(unittest.TestCase):
    def setUp(self):
        episode_files._used.clear()

    def test_futurama_five_is_not_the_sixth(self):
        url = VIMEOS.format("y4ldob5tmfgb")
        self.assertTrue(other_episode("615", 1, 5, url))
        self.assertFalse(other_episode("615", 1, 6, url))
        self.assertFalse(other_episode("615", 1, 6, url))

    def test_a_file_seen_in_two_episodes_is_served_in_neither(self):
        url = VIMEOS.format("abcdefabcdef")
        self.assertFalse(other_episode("1", 1, 1, url))
        self.assertTrue(other_episode("1", 1, 2, url))
        self.assertTrue(other_episode("1", 1, 1, url))
        self.assertFalse(other_episode("2", 1, 2, url))

    def test_other_hosts_are_left_alone(self):
        for number in (1, 2):
            self.assertFalse(other_episode("1", 1, number, "https://cdn.example/master.m3u8"))


class MonosChinosSearch(unittest.TestCase):
    def find(self, titles, slugs, season=1, is_tv=True):
        html = "".join(f'<a href="https://monoschinos.st/anime/{slug}">' for slug in slugs)
        with patch.object(monoschinos, "_get", return_value=html):
            url = monoschinos._search_anime(None, "https://monoschinos.st", TitleVariants(titles), is_tv, season)
        return url and url.rsplit("/", 1)[1]

    def test_a_movie_is_never_the_series(self):
        slugs = ["doraemon-movie-41-nobita-no-little-star-wars-sub-espanol", "stand-by-me-doraemon-2-sub-espanol"]
        self.assertIsNone(self.find(["Doraemon", "Doraemon: El gato cósmico"], slugs))

    def test_each_season_has_its_own_page(self):
        slugs = ["kusuriya-no-hitorigoto-s3-sub-espanol", "kusuriya-no-hitorigoto-s2-sub-espanol",
                 "kusuriya-no-hitorigoto-sub-espanol", "kusuriya-no-hitorigoto-latino"]
        self.assertEqual(self.find(["Kusuriya no Hitorigoto"], slugs, 1), slugs[2])
        self.assertEqual(self.find(["Kusuriya no Hitorigoto"], slugs, 2), slugs[1])
        self.assertIsNone(self.find(["Kusuriya no Hitorigoto"], slugs, 4))
        self.assertEqual(self.find(["Overlord"], ["overlord-segunda-temporada-sub-espanol"], 2),
                         "overlord-segunda-temporada-sub-espanol")

    def test_movies(self):
        self.assertEqual(self.find(["Kimi no Na wa."], ["kimi-no-na-wa-sub-espanol"], is_tv=False), "kimi-no-na-wa-sub-espanol")


if __name__ == "__main__":
    unittest.main()
