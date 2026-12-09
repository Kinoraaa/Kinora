import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import server
from streams import comments, feedback


class FeedbackTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(folder) / "kinora.sqlite"), _READY=False))
        self.enterContext(patch.object(server._RL, "allow", return_value=True))
        self.user = {"id": "discord:101", "name": "Lucía", "provider": "discord"}
        comments.upsert_user(self.user)

    def handler(self, path, body=None, *, user=None, moderator=False, same_origin=True):
        handler = Mock(path=path)
        handler._session_user.return_value = user
        handler._read_body.return_value = json.dumps(body or {}).encode()
        handler._media_origin.return_value = server.SITE_URL if same_origin else ""
        handler._scrape_reject.return_value = False
        handler._mod_ok.return_value = moderator
        return handler

    def test_guest_and_cross_origin_submissions_are_rejected(self):
        guest = self.handler("/api/feedback", {"category": "bug", "message": "Mensaje"})
        server.Handler.do_POST(guest)
        guest.send_json.assert_called_once_with(401, {"ok": False, "error": "auth_required"})

        cross_origin = self.handler("/api/feedback", user=self.user, same_origin=False)
        server.Handler.do_POST(cross_origin)
        cross_origin.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
        self.assertEqual(feedback.list_recent("", "", None)["items"], [])

    def test_submission_uses_the_account_and_catalog_values_from_the_server(self):
        handler = self.handler("/api/feedback", {
            "category": "content", "message": "<b>Texto guardado</b>", "audio": "es-ES", "ui_lang": "es",
            "user_id": "discord:202", "title": "Texto proporcionado por el cliente",
            "selection": {"media": "movie", "id": 500, "title": "Otro título"}
        }, user=self.user)
        with patch.object(server, "tmdb", return_value={
            "id": 500, "title": "Título de TMDB", "release_date": "2001-03-15"
        }) as catalog:
            server.Handler.do_POST(handler)
        catalog.assert_called_once_with("movie/500", language="es-MX")
        handler.send_json.assert_called_once_with(201, {"ok": True})
        item = feedback.list_recent("content", "pending", None)["items"][0]
        self.assertEqual(
            [item[key] for key in ("user_id", "author", "title", "tmdb_id", "year", "audio", "message")],
            ["discord:101", "Lucía", "Título de TMDB", 500, "2001", "es-ES", "<b>Texto guardado</b>"],
        )

    def test_moderation_requires_permission_and_can_review_or_reopen_an_item(self):
        feedback.submit(self.user, {"category": "bug", "message": "Una descripción"}, lookup=Mock())
        item = feedback.list_recent("", "pending", None)["items"][0]
        reader = self.handler("/api/mod/feedback?status=pending", user=self.user)
        writer = self.handler("/api/mod/feedback", {"id": item["id"], "reviewed": True}, user=self.user)
        server.Handler.do_GET(reader)
        server.Handler.do_POST(writer)
        for handler in (reader, writer):
            handler.send_json.assert_called_once_with(404, {"ok": False, "error": "not_found"})

        moderator = self.handler("/api/mod/feedback", {"id": item["id"], "reviewed": True}, moderator=True)
        server.Handler.do_POST(moderator)
        self.assertEqual(moderator.send_json.call_args.args[0], 200)
        self.assertEqual(feedback.list_recent("bug", "pending", None)["items"], [])
        restored = feedback.review(item["id"], False)
        self.assertEqual(restored, (200, {"ok": True, "reviewed_at": 0}))
        self.assertEqual(feedback.list_recent("bug", "pending", None)["items"][0]["id"], item["id"])

    def test_content_requires_valid_audio_and_keeps_manual_requests(self):
        body = {"category": "content", "title": "Película sin ficha TMDB", "audio": "invalid"}
        lookup = Mock()
        self.assertEqual(feedback.submit(self.user, body, lookup=lookup)[1]["error"], "invalid_audio")
        body["audio"] = "en"
        self.assertEqual(feedback.submit(self.user, body, lookup=lookup)[0], 201)
        item = feedback.list_recent("content", "pending", None)["items"][0]
        self.assertEqual(item["title"], body["title"])
        self.assertIsNone(item["tmdb_id"])
        lookup.assert_not_called()
