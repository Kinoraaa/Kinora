import unittest
from datetime import date
from unittest.mock import patch

from streams import hls_local, registry
from streams.providers import animeyt, anipm


def ficha(cid, title, year, kind="TV", slug="x-ab1cd"):
    return {"id": cid, "title": title, "year": year, "type": kind, "slug": slug, "anilistId": "7", "dubCount": 12}


class AniPMTests(unittest.TestCase):
    def test_season_is_chosen_by_premiere_date(self):
        items = [ficha(1, "Solo Leveling", 2024), ficha(2, "Solo Leveling Season 2: Arise from the Shadow", 2025)]
        aired = {1: "2024-01-07", 2: "2025-01-05"}
        load = lambda cid: {"episodes": [{"number": 1, "aired": aired[cid]}]}
        self.assertEqual(anipm.season_entry(["Solo Leveling"], items, date(2025, 1, 4), load)["id"], 2)
        self.assertEqual(anipm.season_entry(["Solo Leveling"], items, date(2024, 1, 7), load)["id"], 1)
        self.assertIsNone(anipm.season_entry(["Solo Leveling"], items, date(2025, 6, 1), load))
        self.assertIsNone(anipm.season_entry(["Solo Leveling"], items, None, load))
        self.assertIsNone(anipm.season_entry(["Thomas"], items, date(2024, 1, 7), load))

    def test_movie_needs_name_and_year(self):
        items = [ficha(1, "Your Name", 2016, "Movie"), ficha(2, "Your Name", 2016)]
        self.assertEqual(anipm.movie_entry(["Your Name"], items, 2016)["id"], 1)
        self.assertIsNone(anipm.movie_entry(["Your Name"], items, 2001))

    def test_master_url_drops_the_slug_code(self):
        self.assertEqual(
            anipm.master_urls(ficha(1, "Your Name", 2016, slug="your-name-mwvi0"), 1)[0],
            "https://vod.settlar.io/v/7-your-name-v2/E0001/master.m3u8",
        )


class AnimeYTTests(unittest.TestCase):
    def test_episode_number_is_exact(self):
        page = "".join(f'<a href="https://animeyt.cc/{n}/anime/x-capitulo-{n}/">' for n in (12, 2, 1))
        self.assertEqual(animeyt.episode_url(page, 2), "https://animeyt.cc/2/anime/x-capitulo-2/")
        self.assertIsNone(animeyt.episode_url(page, 3))

    def test_romaji_goes_first_without_later_seasons(self):
        names = ["Shingeki no Kyojin", "SNK", "Shingeki no Kyojin The Final Season", "進撃の巨人"]
        data = {"alternative_titles": {"results": [{"iso_3166_1": "JP", "title": name} for name in names]}}
        self.assertEqual(
            list(animeyt.with_romaji(["Attack on Titan"], data)), ["Shingeki no Kyojin", "Attack on Titan"]
        )

    def resolve(self, titles, slugs, pages, dates, season=1):
        """Dirección del capítulo que se serviría, o el error."""
        pages = {f"https://animeyt.cc/tv/{slug}/": f"<b>Estreno</b><i>{day}</i>" for slug, day in pages.items()}
        with patch.object(animeyt.AnimeYTProvider, "titles", return_value=titles), \
                patch.object(animeyt, "details", return_value={"season_dates": dates}), \
                patch.object(animeyt, "_search", return_value=[f"https://animeyt.cc/tv/{s}/" for s in slugs]), \
                patch.object(animeyt, "_get", side_effect=lambda url, ref="": pages.get(url, "")), \
                patch.object(animeyt, "episode_url", side_effect=lambda page, ep: page and page + str(ep)), \
                patch.object(animeyt.AnimeYTProvider, "_serve", side_effect=lambda url, page: {"url": url}):
            result = animeyt.AnimeYTProvider().resolve_tv("1", season, 3)
        return result.get("url") or result["error"]

    def test_spin_off_with_another_premiere_is_rejected(self):
        self.assertEqual(
            self.resolve(["One Piece"], ["one-piece-heroines"], {"one-piece-heroines": "Jul 05, 2026"},
                         [[1, "1999-10-20"]]),
            "not_in_catalog",
        )

    def test_named_arc_is_found_by_its_premiere(self):
        slugs = {"kimetsu-no-yaiba-hashira-geiko-hen": "May 12, 2024", "kimetsu-no-yaiba-yuukaku-hen": "Dic 05, 2021"}
        found = self.resolve(["Kimetsu no Yaiba"], list(slugs), slugs, [[3, "2021-12-05"]], season=3)
        self.assertIn("Dic 05, 2021", found)

    def test_container_lists_its_servers(self):
        page = '<iframe src="https://mytsumi.com/container.php?id=a-B_1&amp;only=SUB"></iframe>'
        tabs = "".join(f'<button data-player-url="{url}">' for url in (
            "https://mega.nz/embed/x", "https://ok.ru/videoembed/5", "https://archive.org/download/a/b.mp4"))
        with patch.object(animeyt, "_get", return_value=tabs):
            self.assertEqual(
                animeyt.players(page), ["https://archive.org/download/a/b.mp4", "https://ok.ru/videoembed/5"]
            )

    def test_players_in_page_skip_mega(self):
        page = '<iframe src="https://mega.nz/embed/a"></iframe><iframe src="https://www.yourupload.com/embed/b"></iframe>'
        self.assertEqual(animeyt.players(page), ["https://www.yourupload.com/embed/b"])

    def test_dubbed_entries_are_not_subtitled(self):
        self.assertIsNone(animeyt.lang_of("naruto-latino"))
        self.assertEqual(animeyt.lang_of("naruto"), ("sub", "naruto"))


class ChainTests(unittest.TestCase):
    def test_proxy_accepts_their_hosts(self):
        for host in ("ia803106.us.archive.org", "vod.settlar.io", "v3.infinix.st", "q.vidgold.vip"):
            self.assertTrue(hls_local._host_allowed(host), host)

    def test_each_provider_only_in_its_chain(self):
        for lang in ("es-MX", "es-ES", "en", "sub", "fr", "pt-BR", registry.ORIGINAL):
            chain = registry.chain_for_lang(lang, is_anime=True)
            self.assertEqual("anipm" in chain, lang == "en", lang)
            self.assertEqual("animeyt" in chain, lang == "sub", lang)
            plain = registry.chain_for_lang(lang)
            self.assertFalse({"anipm", "animeyt"} & set(plain), lang)


if __name__ == "__main__":
    unittest.main()
