import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from streams import cancel
from streams.providers import moviedays


class MovieDaysTests(unittest.TestCase):
    def setUp(self):
        token = cancel.audio_language.set("es-MX")
        self.addCleanup(cancel.audio_language.reset, token)

    def ask(self, media, answer):
        session = Mock()
        session.get.return_value.json.return_value = answer
        with (
            patch.object(moviedays, "_session", return_value=session),
            patch.object(moviedays, "_embed_tokens", return_value=("1", "aa")),
            patch.object(moviedays, "_resolve_servers", return_value=(["https://cdn.example/a.m3u8"], {})),
            redirect_stdout(io.StringIO()),
        ):
            result = moviedays._resolve("278", media, 2, 3)
        return result, session.get.call_args.kwargs["params"]

    def test_series_are_requested_with_the_type_the_site_understands(self):
        result, params = self.ask("tv", {"success": True, "type": "serie", "servers": [{"url": "x"}]})
        self.assertEqual((params["type"], params["se"], params["ep"]), ("serie", 2, 3))
        self.assertTrue(result["stream_url"])

    def test_a_movie_is_never_served_as_a_series(self):
        # La serie 278 devolvía la película 278 ("Cadena perpetua").
        result, _ = self.ask("tv", {"success": True, "type": "movie", "servers": [{"url": "x"}]})
        self.assertEqual(result["error"], "moviedays_wrong_type")

    def test_movies_keep_working(self):
        result, params = self.ask("movie", {"success": True, "type": "movie", "servers": [{"url": "x"}]})
        self.assertEqual(params["type"], "movie")
        self.assertNotIn("se", params)
        self.assertTrue(result["stream_url"])


if __name__ == "__main__":
    unittest.main()
