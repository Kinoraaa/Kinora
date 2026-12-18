from unittest import TestCase
from unittest.mock import patch

import server


class ParentalAllowTests(TestCase):
    def test_bible_titles_are_never_hidden(self):
        with patch.object(server, "tmdb", side_effect=AssertionError("no debe consultar TMDB")):
            self.assertFalse(server.title_restricted(615, "movie"))  # La pasión de Cristo
            self.assertTrue(server._rating_ok(85077, "tv"))  # The Chosen
        self.assertFalse(server._parental_blocked({"id": 615, "media": "movie", "adult": True}))

    def test_other_titles_keep_the_filter(self):
        self.assertFalse(server.parental_allowed(615, "tv"))
        self.assertTrue(server._parental_blocked({"id": 694, "media": "movie", "genre_ids": [27]}))
