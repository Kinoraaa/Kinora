from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import URLError
from urllib.parse import urlencode

import server
from streams import catalog_misses, comments


class CatalogMissesTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(directory) / "kinora.db"), _READY=False))
        self.enterContext(patch.object(server._RL, "allow", return_value=True))
        self.enterContext(patch("streams.playback_access.browser_id", return_value="fixture"))
        self.enterContext(patch("streams.playback_access.browser_request", return_value=True))
        self.enterContext(patch("streams.playback_access.consume_challenge", return_value=True))

    def request(self, path, moderator=False, safe=False):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler.headers = {}
        handler._ip_ban_reject = lambda: False
        handler._scrape_reject = lambda: False
        handler._client_ip = lambda: "127.0.0.1"
        handler._media_origin = lambda: server.SITE_URL
        handler._local_preview = lambda: True
        handler._mod_ok = lambda: moderator
        handler._parental_enabled = lambda: safe
        handler._session_user = lambda: None
        handler.send_json = Mock()
        handler.send_error_json = Mock()
        handler.do_GET()
        return handler

    def search(self, title, **params):
        query = urlencode({"q": title, "type": "movie", **params})
        return self.request("/api/search?" + query)

    def test_records_titles_by_language_and_moderation_is_private(self):
        with patch.object(server, "tmdb", return_value={"results": [], "total_pages": 0}):
            self.search("La Estación de Papel", ui_lang="es-ES")
            self.search("la estacion de papel", ui_lang="es-ES")
            self.search("La Estación de Papel", ui_lang="fr")
        self.request("/api/mod/catalog-misses").send_json.assert_called_once_with(
            404, {"ok": False, "error": "not_found"}
        )
        response = self.request("/api/mod/catalog-misses", moderator=True).send_json.call_args
        self.assertEqual(response.args[0], 200)
        self.assertEqual(response.kwargs["headers"], {"Cache-Control": "no-store"})
        items = response.args[1]["items"]
        self.assertEqual(
            [(entry["title"], entry["language"]) for entry in items],
            [("La Estación de Papel", "fr-FR"), ("La Estación de Papel", "es-ES")],
        )

    def test_excludes_discovery_pagination_links_and_network_errors(self):
        empty = {"results": [], "total_pages": 0}
        with patch.object(server, "tmdb", return_value=empty):
            self.search("películas recientes", ui_lang="es")
            self.search("Título hipotético", page=2)
            self.search("Título hipotético", mode="title")
        with patch.object(server, "tmdb", side_effect=URLError("fallo")):
            self.search("Título hipotético").send_error_json.assert_called_once()
        with patch.object(server, "tmdb", side_effect=[empty, URLError("sondeo fallido"), empty]):
            self.search("Título hipotético").send_json.assert_called_once()
        self.assertEqual(catalog_misses.list_recent()["items"], [])

    def test_excludes_typo_recovery_and_parental_filtering(self):
        matching = {"results": [{"id": 1, "title": "Spider-Man", "poster_path": "/p.png"}]}
        with patch.object(server, "tmdb", side_effect=[{"results": []}, matching]):
            self.search("Spidr man")
        with patch.object(server, "tmdb", return_value=matching), patch.object(
            server, "_parental_rating_prune", return_value=[]
        ):
            query = urlencode({"q": "Spider-Man", "type": "movie", "batch": "1"})
            response = self.request("/api/search?" + query, safe=True).send_json.call_args.args
            self.assertEqual(response, (200, {"results": [], "next_cursor": None, "parental_filtered": True}))
        self.assertEqual(catalog_misses.list_recent()["items"], [])

    def test_limits_history_and_paginates_without_shifting_on_new_entries(self):
        with patch.multiple(catalog_misses, MAX_ENTRIES=4, PAGE_SIZE=2):
            for number in range(5):
                catalog_misses.record(f"Título {number}", "es-MX")
            page = catalog_misses.list_recent()
            catalog_misses.record("Otro título", "es-MX")
            older = catalog_misses.list_recent(str(page["next"]))
        self.assertEqual([item["title"] for item in page["items"]], ["Título 4", "Título 3"])
        self.assertEqual([item["title"] for item in older["items"]], ["Título 2"])
        self.assertIsNone(older["next"])

    def test_records_playback_misses_once_per_episode_and_audio_language(self):
        missing = {"ok": False, "error": "no_stream", "tried": [{"error_class": "NoSource", "error": "no_stream"}]}
        url = "/api/stream?id=42&media=tv&report_missing=1&lang=latino&season=3"
        metadata = {"name": "Serie de prueba", "first_air_date": "2023-01-01"}
        with patch("streams.resolve_stream", return_value=missing), patch.object(server, "tmdb", return_value=metadata) as tmdb:
            self.request(url + "&episode=1")
            self.request(url + "&episode=1")
            self.request(url + "&episode=2")
            self.request(url.replace("latino", "en") + "&episode=2")
        tmdb.assert_called_once_with("tv/42", language="es-MX")
        path = "/api/mod/catalog-misses?kind=playback"
        self.request(path).send_json.assert_called_once_with(404, {"ok": False, "error": "not_found"})
        payload = self.request(path, moderator=True).send_json.call_args.args[1]
        self.assertEqual(
            [(row["language"], row["media"], row["season"], row["episode"]) for row in payload["items"]],
            [("en", "tv", 3, 2), ("es-MX", "tv", 3, 2), ("es-MX", "tv", 3, 1)],
        )
        self.assertEqual(catalog_misses.list_recent()["items"], [])

    def test_counts_each_person_once_and_sorts_by_demand(self):
        def miss(number, *people):
            for who in people:
                catalog_misses.record_playback("movie", str(number), "en", lambda: {"title": f"P{number}"}, who=who)

        with patch.multiple(catalog_misses, MAX_ENTRIES=3, PAGE_SIZE=2):
            miss(1, "ana", "ana", "luis", "eva")
            miss(2, "ana")
            miss(3, "ana", "luis")
            miss(4, "eva")
            page = catalog_misses.list_playback()
            older = catalog_misses.list_playback(page["next"])
        self.assertEqual([(row["title"], row["people"]) for row in page["items"]], [("P1", 3), ("P3", 2)])
        # Lleno, se va lo que menos gente buscó (el más viejo de ellos), no lo más pedido.
        self.assertEqual([(row["title"], row["people"]) for row in older["items"]], [("P4", 1)])
        self.assertIsNone(older["next"])

    def test_the_route_tells_people_apart(self):
        missing = {"ok": False, "error": "no_stream", "tried": [{"error_class": "NoSource", "error": "no_stream"}]}
        with patch("streams.resolve_stream", return_value=missing), \
             patch.object(server, "tmdb", return_value={"title": "Peli"}):
            for browser in ("uno", "uno", "dos"):
                with patch("streams.playback_access.browser_id", return_value=browser):
                    self.request("/api/stream?id=42&report_missing=1&lang=en")
        self.assertEqual([row["people"] for row in catalog_misses.list_playback()["items"]], [2])

    def test_movies_ignore_episode_params_and_old_databases_are_migrated(self):
        catalog_misses.record_playback("movie", "7", "en", lambda: {"title": "Peli", "release_date": "2020"},
                                       season=2, episode=5)
        self.assertEqual(
            [(r["season"], r["episode"]) for r in catalog_misses.list_playback()["items"]], [(0, 0)]
        )
        # Base creada con la tabla antigua (sin temporada ni episodio).
        import sqlite3
        conn = sqlite3.connect(comments.DB_PATH)
        with conn:
            conn.executescript(
                "DROP TABLE playback_misses;"
                "CREATE TABLE playback_misses (id INTEGER PRIMARY KEY AUTOINCREMENT, media TEXT NOT NULL,"
                " tmdb_id TEXT NOT NULL, language TEXT NOT NULL, title TEXT NOT NULL, year TEXT NOT NULL,"
                " UNIQUE (media, tmdb_id, language));"
                "INSERT INTO playback_misses (media, tmdb_id, language, title, year) VALUES ('tv','9','en','Vieja','2019');"
            )
        conn.close()
        with patch.object(comments, "_READY", False):
            catalog_misses.record_playback("tv", "9", "en", lambda: {}, season=1, episode=4)
        rows = catalog_misses.list_playback()["items"]
        self.assertEqual([(r["title"], r["season"], r["episode"]) for r in rows],
                         [("Vieja", 1, 4), ("Vieja", 0, 0)])
        self.assertEqual([r["people"] for r in rows], [1, 1])

    def test_excludes_background_attempts_alternates_and_provider_outages(self):
        url = "/api/stream?id=42&lang=en"
        missing = {"ok": False, "error": "no_stream", "tried": [{"error_class": "NoSource", "error": "no_stream"}]}
        with patch.object(server, "tmdb") as tmdb:
            with patch("streams.resolve_stream", return_value=missing):
                self.request(url)
                self.request(url + "&report_missing=1&provider=demo")
            for result in (
                {**missing, "error": "provider_timeout"},
                {"ok": False, "error": "unavailable", "tried": [{"error_class": "ProviderDown"}]},
                {"ok": True, "streams": []},
            ):
                with patch("streams.resolve_stream", return_value=result):
                    self.request(url + "&report_missing=1")
            tmdb.assert_not_called()
        self.assertEqual(catalog_misses.list_playback()["items"], [])
