"""lookmovie: búsqueda, storage del player y acceso firmado por capítulo."""
import json
from unittest import TestCase
from unittest.mock import patch

from streams.providers import lookmovie
from streams.title_match import TitleVariants

TITLES = TitleVariants(["Fight Club"], year=1999)

SEARCH = {
    "total": 2,
    "result": [
        {
            "id_movie": 129625,
            "slug": "15561202-fight-club-0",
            "title": "Fight Club",
            "year": 2023,
        },
        {
            "id_movie": 5451,
            "slug": "0137523-fight-club-1999",
            "title": "Fight Club",
            "year": 1999,
        },
    ],
}

SHOW_SEARCH = {
    "total": 1,
    "result": [
        {
            "id_show": 21,
            "slug": "0903747-breaking-bad-2008",
            "title": "Breaking Bad",
            "year": 2008,
        }
    ],
}

MOVIE_PAGE = """<script>
        window['movie_storage'] = {
            id_movie: 5451,
            title: 'Fight Club',
            year: '1999',
            text_tracks: [], hash: "sSxgXIZ9yO6Qcc7T_1Nm9w", expires: 1797052809 };
</script>"""

SHOW_PAGE = """<script>
        window['show_storage'] = {
            id_show: 21,
            slug: '0903747-breaking-bad-2008',
            hash: 'OfDzrNOVMmpohrt8N7vkAA',
            expires: 1797052933,
            seasons: [
                {
                    title: 'Pilot',
                    index: '0',
                    episode: '1',
                    id_episode: 35691,
                    season: '1'
                },
                {
                    title: 'Cat\\'s in the Bag...',
                    index: '1',
                    episode: '2',
                    id_episode: 35692,
                    season: '1'
                },
            ]
        };
</script>"""

ACCESS = {
    "success": True,
    "streams": {
        "720p": None,
        "480p": "https://srv329.example.shop/s4/movies/fight-club/index.m3u8",
        "1080p": "https://srv329.example.shop/s4/movies/fight-club/hd.m3u8",
    },
}


class ParseTests(TestCase):
    def test_search_keeps_ids_slugs_and_imdb_prefix(self):
        rows = lookmovie.parse_search(SEARCH, "movies")
        self.assertEqual([row["id"] for row in rows], ["129625", "5451"])
        self.assertEqual(rows[1]["imdb"], "0137523")
        self.assertEqual(rows[1]["year"], 1999)
        self.assertEqual(lookmovie.parse_search({"status_code": 404}, "movies"), [])

    def test_storage_of_a_movie(self):
        storage = lookmovie.parse_storage(MOVIE_PAGE)
        self.assertEqual(storage["id"], "5451")
        self.assertEqual(storage["hash"], "sSxgXIZ9yO6Qcc7T_1Nm9w")
        self.assertEqual(storage["expires"], "1797052809")

    def test_storage_of_a_show_lists_the_episodes(self):
        storage = lookmovie.parse_storage(SHOW_PAGE)
        self.assertEqual(storage["id"], "21")
        self.assertEqual(storage["episodes"], [(1, 1, 35691), (1, 2, 35692)])
        self.assertEqual(lookmovie.episode_id(storage, 1, 2), "35692")
        self.assertIsNone(lookmovie.episode_id(storage, 2, 1))

    def test_streams_are_ordered_by_quality(self):
        urls = lookmovie.best_streams(ACCESS)
        self.assertEqual(urls[0], "https://srv329.example.shop/s4/movies/fight-club/hd.m3u8")
        self.assertEqual(len(urls), 2)
        self.assertEqual(lookmovie.best_streams({"streams": {}}), [])

    def test_imdb_from_the_slug_wins_over_another_title_with_the_same_name(self):
        rows = lookmovie.parse_search(SEARCH, "movies")
        picked = lookmovie._pick(rows, TITLES, "tt0137523")
        self.assertEqual(picked["id"], "5451")

    def test_without_imdb_the_title_and_year_decide(self):
        rows = lookmovie.parse_search(SEARCH, "movies")
        picked = lookmovie._pick(rows, TITLES, "")
        self.assertEqual(picked["id"], "5451")


class ResolveTests(TestCase):
    def _respond(self, kind_movie="", access=None):
        def fake(url, *, json_body=False):
            if "do-search" in url:
                return SEARCH if "movies" in url else SHOW_SEARCH
            if "movie-access" in url or "episode-access" in url:
                return access or ACCESS
            return MOVIE_PAGE if "movies/play" in url else SHOW_PAGE

        return fake

    def test_movie_returns_the_open_hls(self):
        with patch.object(lookmovie.LookMovieProvider, "titles", return_value=TITLES), \
                patch.object(lookmovie, "_imdb_of", return_value="tt0137523"), \
                patch.object(lookmovie, "_get", side_effect=self._respond()):
            result = lookmovie.LookMovieProvider().resolve_movie("550")
        self.assertIsNone(result["error"])
        self.assertEqual(result["stream_type"], "hls")
        self.assertIn("hd.m3u8", result["stream_url"])
        # Sin ref_url: el CDN tiene CORS abierto y el navegador va directo.
        self.assertEqual(result["ref_url"], "")

    def test_tv_uses_the_id_episode_of_the_requested_chapter(self):
        seen = {}

        def fake(url, *, json_body=False):
            if "episode-access" in url:
                seen["access"] = url
            return self._respond()(url, json_body=json_body)

        titles = TitleVariants(["Breaking Bad"], year=2008)
        with patch.object(lookmovie.LookMovieProvider, "titles", return_value=titles), \
                patch.object(lookmovie, "_imdb_of", return_value=""), \
                patch.object(lookmovie, "_get", side_effect=fake):
            result = lookmovie.LookMovieProvider().resolve_tv("1396", season=1, episode=2)
        self.assertIsNone(result["error"])
        self.assertIn("id_episode=35692", seen["access"])
        self.assertIn("hash=OfDzrNOVMmpohrt8N7vkAA", seen["access"])

    def test_wrong_episode_is_reported(self):
        titles = TitleVariants(["Breaking Bad"], year=2008)
        with patch.object(lookmovie.LookMovieProvider, "titles", return_value=titles), \
                patch.object(lookmovie, "_imdb_of", return_value=""), \
                patch.object(lookmovie, "_get", side_effect=self._respond()):
            result = lookmovie.LookMovieProvider().resolve_tv("1396", season=5, episode=9)
        self.assertEqual(result["error"], "lookmovie_no_episode")

    def test_title_that_is_not_in_the_catalog(self):
        with patch.object(lookmovie.LookMovieProvider, "titles", return_value=TITLES), \
                patch.object(lookmovie, "_imdb_of", return_value=""), \
                patch.object(lookmovie, "_get", return_value={"result": []}):
            result = lookmovie.LookMovieProvider().resolve_movie("550")
        self.assertEqual(result["error"], "lookmovie_not_in_catalog")

    def test_json_helper_survives_a_broken_body(self):
        class Broken:
            status_code = 200
            text = "<html></html>"

            def json(self):
                raise json.JSONDecodeError("bad", "", 0)

        with patch.object(lookmovie, "get", return_value=Broken()):
            self.assertEqual(lookmovie._get("https://www.lookmovie2.to/x", json_body=True), {})
