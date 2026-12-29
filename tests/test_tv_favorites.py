import http.client
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import server
from streams import comments, tv_favorites
from web.shared_json import SharedJson


def channel(key, language="es"):
    return {"id": key, "name": key.upper(), "logo": "", "slug": key, "language": language, "country": "",
            "categoryId": "deportes", "tags": [], "color": "", "url": "https://secreto.example/x.m3u8"}


class TvFavoritesTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        database = str(Path(directory) / "kinora.sqlite3")
        self.enterContext(patch.multiple(comments, DB_PATH=database, _READY=False, _RANKS={}, _RANKS_AT=0))
        catalog = {"es": [channel("uno"), channel("dos")], "en": [channel("en-tres", "en")], "intl": []}
        self.hidden = set()
        self.enterContext(patch("streams.tv_health.hidden", side_effect=lambda: self.hidden))
        self.enterContext(patch.object(server, "_tv_language_catalog", side_effect=lambda language: [
            {"id": "deportes", "label": "Deportes", "channels": catalog[language]}]))
        self.enterContext(patch.object(server, "_TV_PAGE", SharedJson(server._public_tv_catalog, ttl=0, max_stale=0)))
        self.enterContext(patch.object(server, "_TV_LISTED", {}))

    def test_keeps_the_order_and_forgets_the_oldest_over_the_limit(self):
        with patch.object(tv_favorites, "MAX_FAVORITES", 3):
            for key in ("a", "b", "a", "c", "d"):
                tv_favorites.set_favorite("ana", key, True)
        tv_favorites.set_favorite("luis", "z", True)
        self.assertEqual(tv_favorites.channel_ids("ana"), ["b", "c", "d"])
        tv_favorites.set_favorite("ana", "c", False)
        self.assertEqual(tv_favorites.channel_ids("ana"), ["b", "d"])
        self.assertEqual(tv_favorites.channel_ids("luis"), ["z"])

    def test_a_missing_channel_stays_saved_and_comes_back(self):
        for key in ("en-tres", "partido-viejo", "uno"):
            tv_favorites.set_favorite("ana", key, True)
        listed = server._tv_favorites("ana")
        self.assertEqual([item["id"] for item in listed], ["en-tres", "uno"])
        self.assertTrue(listed[0]["playable"])
        self.assertNotIn("url", listed[0])
        self.hidden.add("uno")
        self.assertEqual([item["id"] for item in server._tv_favorites("ana")], ["en-tres"])
        self.hidden.clear()
        self.assertEqual(len(server._tv_favorites("ana")), 2)

    def test_saving_does_not_wait_for_slow_sources(self):
        page = SharedJson(server._public_tv_catalog, ttl=60)
        with patch.object(server, "_TV_PAGE", page):
            self.assertEqual(server._tv_listed("uno")["id"], "uno")
            with patch.object(server, "_tv_language_catalog", side_effect=AssertionError("rehizo la lista")):
                self.assertEqual(server._tv_listed("dos")["id"], "dos")

    def test_only_for_a_signed_in_account(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def ask(method, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
            conn.request(method, "/api/tv/favorites", json.dumps(body) if body is not None else None,
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            answer = response.status, json.loads(response.read()), response.getheader("Cache-Control")
            conn.close()
            return answer

        with patch.object(server.Handler, "_scrape_reject", return_value=False), \
                patch.object(server.Handler, "log_message"):
            with patch.object(server.Handler, "_session_user", return_value=None):
                self.assertEqual(ask("GET")[0], 401)
                self.assertEqual(ask("POST", {"channel": "uno", "on": True})[0], 401)
            with patch.object(server.Handler, "_session_user", return_value={"id": "ana"}):
                self.assertEqual(ask("POST", {"channel": "inventado", "on": True})[0], 404)
                self.assertEqual(ask("POST", {"channel": "uno", "on": "sí"})[0], 400)
                self.assertEqual(ask("POST", {"channel": "uno", "on": True})[0], 200)
                status, data, cache = ask("GET")
                self.assertEqual((status, [item["id"] for item in data["channels"]]), (200, ["uno"]))
                self.assertIn("no-store", cache)
                # Quitar funciona aunque el canal ya no exista.
                self.assertEqual(ask("POST", {"channel": "inventado", "on": False})[0], 200)
                self.assertEqual(ask("POST", {"channel": "uno", "on": False})[0], 200)
                self.assertEqual(ask("GET")[1]["channels"], [])
