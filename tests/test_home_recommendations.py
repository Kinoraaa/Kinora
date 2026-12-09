from collections import OrderedDict
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import URLError

import server
from streams import comments, profiles


class HomeRecommendationsTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(directory) / "kinora.db"), _READY=False))
        self.enterContext(patch.object(server, "_RELATED_CACHE", OrderedDict()))
        self.enterContext(patch.object(server._RL, "allow", return_value=True))
        conn = comments._connect()
        try:
            with conn:
                conn.executemany("INSERT INTO users (id, created_at) VALUES (?, 1)", [("member",), ("other",)])
        finally:
            conn.close()

    def view(self, path, user=None, safe=False):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler._ip_ban_reject = lambda: False
        handler._scrape_reject = lambda: False
        handler._web_only_reject = lambda path: ""
        handler._client_ip = lambda: "127.0.0.1"
        handler._session_user = lambda: {"id": user} if user else None
        handler._parental_enabled = lambda: safe
        handler.send_json = Mock()
        handler.do_GET()
        return handler.send_json.call_args.args

    @staticmethod
    def movie(mid, **fields):
        return {"id": mid, "title": f"Película {mid}", "poster_path": "/poster.jpg", **fields}

    @staticmethod
    def watch(user, mid, at, media="movie"):
        profiles.add_watched(user, [{"id": mid, "media": media, "title": f"Título {mid}", "at": at}])

    def test_guests_and_accounts_without_history_do_not_fetch_personal_suggestions(self):
        public = {"hero": [self.movie(8)], "rows": []}
        with patch.object(server, "home", return_value=public) as home, patch.object(server, "tmdb") as tmdb:
            self.assertEqual(self.view("/api/home"), (200, public))
            self.assertEqual(self.view("/api/home/recommendations"), (401, {"ok": False, "error": "auth_required"}))
            self.assertEqual(self.view("/api/home/recommendations", "member"), (200, {"items": []}))
        home.assert_called_once()
        tmdb.assert_not_called()

    def test_recent_account_history_drives_order_without_duplicates_or_already_watched(self):
        now = int(time.time())
        for mid, offset in [(4, 90), (1, 60), (2, 30), (3, 15)]:
            self.watch("member", mid, now - offset)
        self.watch("other", 9, now)
        profiles.update_profile("member", {"hide_watched": [{"media": "movie", "id": 3}]})
        recommendations = {1: [10, 7], 2: [10, 12], 3: [4, 11, 10], 9: [21]}

        def tmdb(path, *, language):
            self.assertEqual(language, "es-MX")
            return {"results": [self.movie(mid) for mid in recommendations[int(path.split("/")[1])]]}

        path = "/api/home/recommendations?ui_lang=es-MX&uid=other"
        with patch.object(server, "tmdb", side_effect=tmdb) as fetch:
            code, data = self.view(path, "member")
            self.assertEqual(code, 200)
            self.assertEqual([item["id"] for item in data["items"]], [10, 11, 12, 7])
            self.assertEqual([call.args[0] for call in fetch.call_args_list],
                             ["movie/3/recommendations", "movie/2/recommendations", "movie/1/recommendations"])
            self.assertEqual(self.view(path, "member"), (200, data))
            self.assertEqual(fetch.call_count, 3)
            self.watch("member", 1, now)
            self.watch("member", 1, now - 200)
            self.assertEqual(profiles.watched_titles("member")[:2], [("movie", 1), ("movie", 3)])
            _, updated = self.view(path, "member")
            self.assertEqual([item["id"] for item in updated["items"]], [10, 7, 11, 12])
            _, other = self.view(path, "other")
            self.assertEqual([item["id"] for item in other["items"]], [21])
            profiles.add_watched("member", [], clear=True)
            self.assertEqual(self.view(path, "member"), (200, {"items": []}))

    def test_failed_seed_uses_other_titles_and_respects_parental_settings(self):
        now = int(time.time())
        self.watch("member", 5, now)
        self.watch("member", 4, now - 60)
        responses = [URLError("offline"), {"results": [
            self.movie(10, adult=True), self.movie(11, genre_ids=[27]), self.movie(12), self.movie(13),
        ]}]
        with patch.object(server, "tmdb", side_effect=responses), patch.object(
            server, "_rating_ok", side_effect=lambda mid, media: mid != 12
        ):
            _, data = self.view("/api/home/recommendations", "member", safe=True)
        self.assertEqual([item["id"] for item in data["items"]], [13])
