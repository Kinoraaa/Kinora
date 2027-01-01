import http.client
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import server
from streams import comments, saved_titles

POSTER = "https://image.tmdb.org/t/p/w500/abc.jpg"


def title(tid, media="movie", **extra):
    return {"id": tid, "media": media, "title": f"Título {tid}", "poster": POSTER, "year": "1999", "rating": 8.24,
            "genre_ids": [28, "x"], **extra}


class SavedTitlesTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(directory) / "kinora.sqlite3"), _READY=False, _RANKS={}, _RANKS_AT=0))

    def ids(self, uid="ana"):
        return [(item["media"], item["id"]) for item in saved_titles.listing(uid)]

    def test_keeps_the_order_and_separates_movies_series_and_accounts(self):
        self.assertTrue(saved_titles.add("ana", [title(3), title("2"), title(1)]))
        self.assertTrue(saved_titles.add("ana", [title(3, "tv"), title(1)]))
        self.assertEqual(self.ids(), [("tv", 3), ("movie", 3), ("movie", 2), ("movie", 1)])
        self.assertEqual(self.ids("luis"), [])
        self.assertTrue(saved_titles.remove("ana", {"media": "movie", "id": 3}))
        self.assertEqual(self.ids(), [("tv", 3), ("movie", 2), ("movie", 1)])
        item = saved_titles.listing("ana")[0]
        self.assertEqual((item["title"], item["poster"], item["year"], item["rating"], item["genre_ids"]),
                         ("Título 3", POSTER, "1999", 8.2, [28]))

    def test_rejects_junk_and_limits_each_account(self):
        self.assertTrue(saved_titles.add("ana", [title(1, poster="javascript:alert(1)", rating=float("nan"), kind=[1]), "x", {"id": -2}]))
        item = saved_titles.listing("ana")[0]
        self.assertEqual((item["poster"], item["rating"], item["kind"]), ("", 0, "movie"))
        for junk in (None, [], ["x"], [title(1)] * (saved_titles.MAX_BATCH + 1)):
            self.assertFalse(saved_titles.add("ana", junk))
        self.assertFalse(saved_titles.remove("ana", "1"))
        with patch.object(saved_titles, "MAX_SAVED", 2):
            for tid in (5, 6, 7):
                saved_titles.add("ana", [title(tid)])
        self.assertEqual(self.ids(), [("movie", 7), ("movie", 6)])

    def test_only_for_a_signed_in_account(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def ask(method, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
            conn.request(method, "/api/saved", json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
            response = conn.getresponse()
            answer = response.status, json.loads(response.read()), response.getheader("Cache-Control")
            conn.close()
            return answer

        with patch.object(server.Handler, "_scrape_reject", return_value=False), patch.object(server.Handler, "log_message"):
            with patch.object(server.Handler, "_session_user", return_value=None):
                self.assertEqual(ask("GET")[0], 401)
                self.assertEqual(ask("POST", {"add": [title(1)]})[0], 401)
            with patch.object(server.Handler, "_session_user", return_value={"id": "ana"}):
                self.assertEqual(ask("POST", {"add": [title(1)]})[0], 200)
                status, data, cache = ask("GET")
                self.assertEqual((status, data["items"][0]["id"]), (200, 1))
                self.assertIn("no-store", cache)
                self.assertEqual(ask("POST", {"remove": {"media": "movie", "id": 1}})[0], 200)
                self.assertEqual(ask("GET")[1]["items"], [])
                self.assertEqual(ask("POST", {})[0], 400)
