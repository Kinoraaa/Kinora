import io
import os
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import server


class TmdbCacheTests(unittest.TestCase):
    def setUp(self):
        server._TMDB_CACHE.clear()
        self.addCleanup(server._TMDB_CACHE.clear)
        env = patch.dict(os.environ, {"TMDB_API_KEY": "x", "TMDB_CACHE_TTL": "600"})
        env.start()
        self.addCleanup(env.stop)

    def expire(self):
        for key, (_, raw) in list(server._TMDB_CACHE.items()):
            server._TMDB_CACHE[key] = (0, raw)

    def test_life_depends_on_what_changes(self):
        ttl = server._tmdb_ttl_for
        self.assertEqual(ttl("search/multi", 600), 600)
        self.assertEqual(ttl("genre/movie/list", 600), 86400)
        self.assertEqual(ttl("movie/603", 600), 6 * 3600)
        self.assertEqual(ttl("tv/1396/season/1", 600), 3600)
        self.assertEqual(ttl("movie/popular", 600), 3600)
        self.assertEqual(ttl("movie/603", 0), 0)

    def test_repeated_and_expired(self):
        with patch.object(server, "_tmdb_fetch", side_effect=[{"n": "ñ"}, {"n": 2}]) as fetch:
            self.assertEqual(server.tmdb("movie/603", language="es"), {"n": "ñ"})
            self.assertEqual(server.tmdb("movie/603", language="es"), {"n": "ñ"})
            self.assertEqual(fetch.call_count, 1)
            self.expire()
            self.assertEqual(server.tmdb("movie/603", language="es"), {"n": 2})

    def test_old_copy_when_tmdb_fails_but_not_when_it_is_gone(self):
        gone = HTTPError("u", 404, "x", None, None)
        with patch.object(server, "_tmdb_fetch", side_effect=[{"n": 1}, URLError("x"), gone]), patch("builtins.print"):
            server.tmdb("movie/1")
            self.expire()
            self.assertEqual(server.tmdb("movie/1"), {"n": 1})
            with self.assertRaises(HTTPError):
                server.tmdb("movie/1")

    def test_without_a_copy_the_error_goes_through(self):
        with patch.object(server, "_tmdb_fetch", side_effect=URLError("x")):
            with self.assertRaises(URLError):
                server.tmdb("movie/2")


class SharedShelvesTests(unittest.TestCase):
    def shelves(self, **options):
        rows = {"results": [{"id": n, "title": f"T{n}", "poster_path": "/p.jpg"} for n in range(1, 41)]}
        with patch.object(server, "tmdb", return_value=rows):
            return {row["key"]: row["items"] for row in server.title_shelves("movie", "all", **options)}

    def test_without_a_title_each_row_has_one_to_spare(self):
        shared, own = self.shelves(), self.shelves(exclude_id=3)
        self.assertEqual((len(shared["top10"]), len(shared["gems"])), (11, 21))
        self.assertEqual((len(own["top10"]), len(own["gems"])), (10, 20))
        for key, items in own.items():
            left = [item["id"] for item in shared[key] if item["id"] != 3][:len(items)]
            self.assertEqual(left, [item["id"] for item in items], key)


class AssetHeaderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "assets").mkdir()
        for name in ("main-YW12BHO4.js", "kinora-logo.png"):
            (self.root / "assets" / name).write_bytes(b"x")

    def head(self, path, accepts=""):
        handler = object.__new__(server.Handler)
        handler.headers = Message()
        if accepts:
            handler.headers["Accept-Encoding"] = accepts
        handler.path = path
        handler.command = "GET"
        handler.request_version = "HTTP/1.1"
        handler.requestline = f"GET {path} HTTP/1.1"
        handler.close_connection = False
        handler.directory = str(self.root)
        handler.wfile = io.BytesIO()
        handler.log_message = lambda *args: None
        sent = handler.send_head()
        if sent:
            sent.close()
        return handler.wfile.getvalue().decode("latin-1")

    def test_only_fingerprinted_files_last_a_year(self):
        self.assertIn("max-age=31536000, immutable", self.head("/assets/main-YW12BHO4.js"))
        logo = self.head("/assets/kinora-logo.png")
        self.assertIn("max-age=86400", logo)
        self.assertNotIn("immutable", logo)

    def test_the_brotli_copy_goes_only_to_who_takes_it(self):
        path = "/assets/main-YW12BHO4.js"
        (self.root / "assets" / "main-YW12BHO4.js.br").write_bytes(b"packed")
        for accepts in ("gzip, deflate, br, zstd", "br", "gzip, br;q=0.8"):
            head = self.head(path, accepts)
            self.assertIn("Content-Encoding: br", head, accepts)
            self.assertIn("Content-Length: 6", head)
            self.assertIn("javascript", head)
            self.assertIn("immutable", head)
            self.assertIn("Vary: Accept-Encoding", head)
        for accepts in ("", "gzip", "gzip, br;q=0", "br;q=0.0, gzip", "brotli"):
            head = self.head(path, accepts)
            self.assertNotIn("Content-Encoding", head, accepts)
            self.assertIn("Content-Length: 1\r", head)
            self.assertIn("Vary: Accept-Encoding", head)
        self.assertIn(" 404 ", self.head(path + ".br", "br"))

    def test_without_a_brotli_copy_the_file_goes_as_is(self):
        head = self.head("/assets/main-YW12BHO4.js", "br")
        self.assertIn(" 200 ", head)
        self.assertNotIn("Content-Encoding", head)

    def test_a_missing_file_is_not_kept(self):
        head = self.head("/assets/main-AAAAAAAA.js")
        self.assertIn(" 404 ", head)
        self.assertNotIn("max-age", head)


if __name__ == "__main__":
    unittest.main()
