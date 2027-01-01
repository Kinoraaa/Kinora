import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import server
from streams import comments, feedback, social


class FeedbackTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(folder) / "kinora.sqlite"), _READY=False))
        self.enterContext(patch.multiple(social, _KEY=None, _READY_FOR=""))
        self.enterContext(patch.dict("os.environ", {"SOCIAL_CHAT_KEY": "", "KINORA_ADMINS": "discord:1 discord:2"}))
        social._FLOOD.clear()
        self.enterContext(patch.object(server._RL, "allow", return_value=True))
        self.user = {"id": "discord:101", "name": "Lucía", "provider": "discord"}
        comments.upsert_user(self.user)
        comments.upsert_user({"id": "discord:1", "name": "Moderadora", "provider": "discord"})
        comments.upsert_user({"id": "discord:3", "name": "Curioso", "provider": "discord"})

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
        self.assertEqual(social.inbox("discord:1", "", "")["items"], [])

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
        handler.send_json.assert_called_once_with(201, {"ok": True, "id": 1})
        item = social.inbox("discord:1", "content", "waiting")["items"][0]
        self.assertEqual(
            [item["author"]["name"], *(item[key] for key in ("title", "tmdb_id", "year", "audio", "message"))],
            ["Lucía", "Título de TMDB", 500, "2001", "es-ES", "<b>Texto guardado</b>"],
        )

    def test_moderation_requires_permission_and_can_close_or_reopen_an_item(self):
        feedback.submit(self.user, {"category": "bug", "message": "Una descripción"}, lookup=Mock())
        item = social.inbox("discord:1", "", "waiting")["items"][0]
        reader = self.handler("/api/mod/feedback?status=waiting", user=self.user)
        writer = self.handler("/api/mod/feedback", {"id": item["id"], "status": "resolved"}, user=self.user)
        server.Handler.do_GET(reader)
        server.Handler.do_POST(writer)
        for handler in (reader, writer):
            handler.send_json.assert_called_once_with(404, {"ok": False, "error": "not_found"})

        moderator = self.handler("/api/mod/feedback", {"id": item["id"], "status": "resolved"}, moderator=True)
        server.Handler.do_POST(moderator)
        self.assertEqual(moderator.send_json.call_args.args[0], 200)
        self.assertEqual(social.inbox("discord:1", "bug", "waiting")["items"], [])
        self.assertEqual([row["id"] for row in social.inbox("discord:1", "bug", "resolved")["items"]], [item["id"]])
        self.assertEqual(feedback.set_status(item["id"], "new"), (200, {"ok": True, "status": "new"}))
        self.assertEqual(feedback.set_status(item["id"], "otro")[0], 400)
        self.assertEqual(feedback.set_status(999, "new")[0], 404)
        self.assertEqual(social.inbox("discord:1", "bug", "waiting")["items"][0]["id"], item["id"])

    def test_content_requires_valid_audio_and_keeps_manual_requests(self):
        body = {"category": "content", "title": "Película sin ficha TMDB", "audio": "invalid"}
        lookup = Mock()
        self.assertEqual(feedback.submit(self.user, body, lookup=lookup)[1]["error"], "invalid_audio")
        body["audio"] = "en"
        self.assertEqual(feedback.submit(self.user, body, lookup=lookup)[0], 201)
        item = social.inbox("discord:1", "content", "waiting")["items"][0]
        self.assertEqual(item["title"], body["title"])
        self.assertIsNone(item["tmdb_id"])
        lookup.assert_not_called()

    def ticket(self):
        return feedback.submit(self.user, {"category": "bug", "message": "No carga"}, lookup=Mock())[1]["id"]

    def bell(self, uid):
        return [(item["kind"], item["feedback"], item["status"], item["snippet"], item["actor"]["name"], item["read"])
                for item in comments.notifications(uid)["items"] if item["kind"].startswith("feedback")]

    def test_reply_reaches_the_author_as_kinora_and_moves_the_status(self):
        chat = f"fb:{self.ticket()}"
        self.assertEqual(self.bell("discord:1"), [("feedback_new", 1, "", "No carga", "Lucía", False)])
        self.assertEqual(social.state("discord:1")["feedback_waiting"], 1)
        self.assertEqual(social.state("discord:1")["tickets"], [])

        seq = social.current_seq()
        self.assertTrue(social.send("discord:1", chat, "¿En qué equipo?")["ok"])
        self.assertTrue(social.wait("discord:101", seq, timeout=1)["changed"])
        social._FLOOD.clear()
        self.assertTrue(social.send("discord:1", chat, "¿Y qué versión?")["ok"])
        self.assertEqual(self.bell("discord:101"), [("feedback_reply", 1, "", "No carga", "Kinora", False)])
        state = social.state("discord:101")
        self.assertEqual(state["feedback_waiting"], 0)
        self.assertEqual([(t["key"], t["status"], t["unread"]) for t in state["tickets"]], [(chat, "review", 2)])

        seen = social.messages("discord:101", chat)
        self.assertEqual({item["author"]["name"] for item in seen["items"]}, {"Kinora"})
        self.assertFalse(seen["ticket"]["manage"])
        self.assertNotIn("Moderadora", json.dumps(seen, ensure_ascii=False))
        mod = social.messages("discord:1", chat)["ticket"]
        self.assertTrue(mod["manage"])
        self.assertEqual(mod["author"]["name"], "Lucía")

        social.mark_read("discord:101", chat, seen["items"][-1]["id"])
        self.assertTrue(all(item[-1] for item in self.bell("discord:101")))
        self.assertEqual(social.state("discord:101")["tickets"][0]["unread"], 0)

    def test_author_answer_waits_until_moderation_attends_it(self):
        item_id = self.ticket()
        chat = f"fb:{item_id}"
        feedback.set_status(item_id, "resolved")
        self.assertEqual([row[:3] for row in self.bell("discord:101")], [("feedback_status", 1, "resolved")])
        self.assertTrue(social.send("discord:101", chat, "Sigue igual")["ok"])
        self.assertEqual(self.bell("discord:1")[0][0], "feedback_message")
        self.assertEqual(self.bell("discord:2")[0][0], "feedback_message")
        self.assertEqual(social.inbox("discord:1", "", "waiting")["waiting"], 1)

        feedback.set_status(item_id, "resolved")
        self.assertEqual(social.inbox("discord:1", "", "waiting")["items"], [])
        self.assertEqual(len(self.bell("discord:101")), 1)
        feedback.set_status(item_id, "review")
        self.assertEqual(self.bell("discord:101"), [])

    def test_only_the_author_and_moderators_can_use_the_conversation(self):
        chat = f"fb:{self.ticket()}"
        mid = social.send("discord:101", chat, "Hola")["id"]
        for target in (chat, "fb:999", "fb:x", "fb:"):
            self.assertEqual(social.messages("discord:3", target)["error"], "not_friends")
            self.assertEqual(social.send("discord:3", target, "Hola")["error"], "not_friends")
        self.assertEqual(social.mark_read("discord:3", chat, mid)["error"], "not_friends")
        self.assertEqual(social.react("discord:3", mid, "👍")["error"], "not_found")
        self.assertEqual(social.delete("discord:3", mid)["error"], "not_found")
        self.assertEqual(social.delete("discord:1", mid)["error"], "forbidden")
        self.assertTrue(social.react("discord:1", mid, "👍")["ok"])
        self.assertTrue(social.delete("discord:101", mid)["ok"])

    def test_old_reviewed_rows_become_resolved(self):
        self.ticket()
        conn = comments._connect()
        conn.execute("DROP INDEX idx_feedback_user")
        conn.execute("UPDATE feedback SET reviewed_at = 5")
        conn.execute("ALTER TABLE feedback DROP COLUMN status")
        conn.execute("ALTER TABLE feedback DROP COLUMN follow_up")
        conn.commit()
        conn.close()
        with patch.object(comments, "_READY", False):
            self.assertEqual(social.inbox("discord:1", "", "resolved")["items"][0]["id"], 1)

    def test_old_pending_rows_can_be_answered(self):
        self.ticket()
        conn = comments._connect()
        conn.execute("ALTER TABLE feedback DROP COLUMN status")
        conn.execute("ALTER TABLE feedback DROP COLUMN follow_up")
        conn.commit()
        conn.close()
        with patch.object(comments, "_READY", False):
            self.assertEqual([row["id"] for row in social.inbox("discord:1", "", "waiting")["items"]], [1])
            self.assertTrue(social.send("discord:1", "fb:1", "¡Gracias!")["ok"])
            self.assertEqual(self.bell("discord:101")[0][0], "feedback_reply")
            self.assertEqual(social.state("discord:101")["tickets"][0]["unread"], 1)

    def test_the_inbox_keeps_every_conversation_and_orders_by_activity(self):
        first, second, third = (self.ticket() for _ in range(3))
        feedback.set_status(first, "resolved")
        feedback.set_status(second, "declined")
        self.assertEqual([row["id"] for row in social.inbox("discord:1")["items"]], [third, second, first])
        with patch.object(social.time, "time", return_value=4e9):
            self.assertTrue(social.send("discord:1", f"fb:{first}", "¿Sigue igual?")["ok"])
        box = social.inbox("discord:1")
        self.assertEqual([(row["key"], row["status"], row["waiting"]) for row in box["items"]],
                         [(f"fb:{first}", "resolved", False), (f"fb:{third}", "new", True), (f"fb:{second}", "declined", False)])
        self.assertEqual(box["items"][0]["last"]["text"], "¿Sigue igual?")
        self.assertEqual((box["waiting"], box["more"]), (1, False))
        self.assertEqual(social.inbox("discord:101")["error"], "forbidden")

        with patch.object(social, "INBOX_PAGE", 2):
            box = social.inbox("discord:1")
            self.assertEqual((len(box["items"]), box["more"]), (2, True))
            self.assertEqual(len(social.inbox("discord:1", limit="3")["items"]), 3)
