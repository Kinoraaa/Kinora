import unittest

from streams import registry
from streams.providers import doramasyt, henaojara
from streams.providers.season_slugs import pick_slug
from streams.title_match import TitleVariants

OPM = TitleVariants(["One Punch Man", "One-Punch Man"], 2015, "")
HENAO_SLUGS = [
    "one-punch-man-3", "one-punch-man-2-especiales", "one-punch-man-especiales", "one-punch-man-latino",
    "one-punch-man-2nd-season", "one-punch-man-specials", "one-punch-man-road-to-hero", "one-punch-man",
]


def henao(season, lang, slugs=HENAO_SLUGS, titles=OPM):
    return pick_slug(titles, slugs, season=season, lang_of=henaojara.lang_of, lang=lang, year=titles.year)


class SeasonSlugTests(unittest.TestCase):
    def test_picks_the_season_and_audio_requested(self):
        self.assertEqual(henao(1, "sub"), "one-punch-man")
        self.assertEqual(henao(2, "sub"), "one-punch-man-2nd-season")
        self.assertEqual(henao(3, "sub"), "one-punch-man-3")
        self.assertEqual(henao(1, "es-MX"), "one-punch-man-latino")
        self.assertIsNone(henao(2, "es-MX"))  # no hay segunda temporada en latino

    def test_season_two_slug_is_never_served_as_season_one(self):
        spy = TitleVariants(["SPY x FAMILY"], 2022, "")
        self.assertIsNone(henao(1, "sub", ["spy-x-family-season-2"], spy))
        self.assertEqual(henao(1, "sub", ["spy-x-family-season-2", "spy-x-family"], spy), "spy-x-family")
        self.assertEqual(henao(2, "sub", ["spy-x-family-season-2", "spy-x-family"], spy), "spy-x-family-season-2")

    def test_a_number_that_belongs_to_the_title_is_not_a_season(self):
        kaiju = TitleVariants(["Kaiju No. 8"], 2024, "")
        self.assertEqual(henao(1, "sub", ["kaiju-no-8"], kaiju), "kaiju-no-8")

    def test_strict_matching_still_rejects_other_shows(self):
        friends = TitleVariants(["Friends"], 1994, "")
        self.assertIsNone(henao(1, "sub", ["thomas-and-friends"], friends))


class HenaoJaraPageTests(unittest.TestCase):
    def test_episode_path_uses_the_suffix_from_eps(self):
        eps = [["2", "1", ""], ["1", "1", "final"]]
        self.assertEqual(henaojara.episode_path("x", eps, 2), "/ver/x-2")
        self.assertEqual(henaojara.episode_path("x", eps, 1), "/ver/x-1-final")
        self.assertIsNone(henaojara.episode_path("x", eps, 3))

    def test_server_urls_are_decoded_from_hex(self):
        url = "https://streamwish.to/e/abc"
        html = f'<li encrypt="{url.encode().hex()}" title="Opción streamwish"></li><li encrypt="6a756e6b"></li>'
        self.assertEqual(henaojara.decode_options(html), [url])


class DoramasYtTests(unittest.TestCase):
    def test_audio_comes_from_the_slug(self):
        self.assertEqual(doramasyt.lang_of("kim-latino-sub-espanol"), ("es-MX", "kim"))
        self.assertEqual(doramasyt.lang_of("kim-sub-espanol"), ("sub", "kim"))
        self.assertIsNone(doramasyt.lang_of("kim"))

    def test_direct_slugs_and_year_guard(self):
        titles = TitleVariants(["What's Wrong with Secretary Kim", "Qué le ocurre a la secretaria Kim"], 2018, "")
        self.assertEqual(doramasyt.direct_slugs(titles, 1, "es-MX")[0], "whats-wrong-with-secretary-kim-latino-sub-espanol")
        self.assertIn("que-le-ocurre-a-la-secretaria-kim-sub-espanol", doramasyt.direct_slugs(titles, 1, "sub"))
        self.assertIn("whats-wrong-with-secretary-kim-2-latino-sub-espanol", doramasyt.direct_slugs(titles, 2, "es-MX"))
        self.assertTrue(doramasyt.same_year('"startDate": "2018-06-06"', 2018))
        self.assertFalse(doramasyt.same_year('"startDate": "2024-10-28"', 2018))

    def test_servers_skip_unplayable_hosts_and_episode_url_follows_the_pattern(self):
        page = (
            '<button data-player="A" data-usa-api="1">mega</button>'
            '<button data-player="B" data-usa-api="1">voe</button>'
            '<button data-player="C" data-usa-api="1">mxdrop</button>'
        )
        self.assertEqual([name for name, *_ in doramasyt.servers(page)], ["mxdrop", "voe"])
        ficha = '<a href="https://www.doramasyt.com/ver/kim-latino-episodio-1">1</a>'
        self.assertEqual(doramasyt.episode_url(ficha, 7), "https://www.doramasyt.com/ver/kim-latino-episodio-7")


class ChainTests(unittest.TestCase):
    def test_registered_in_latino_and_anime_chains(self):
        self.assertIn("doramasyt", registry.chain_for_lang("es-MX"))
        self.assertIn("henaojara", registry.chain_for_lang("es-MX", is_anime=True))
        self.assertNotIn("henaojara", registry.chain_for_lang("en", is_anime=True))
        self.assertNotIn("doramasyt", registry.chain_for_lang("en"))


if __name__ == "__main__":
    unittest.main()
