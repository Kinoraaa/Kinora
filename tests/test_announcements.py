from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import server
from streams import announcements, app_downloads, comments


class InternalLinkTests(TestCase):
    def test_accepts_kinora_paths_and_site_urls(self):
        for raw, expected in (
            ("", ""), ("  ", ""), ("/sagas", "/sagas"), ("/series/dune?x=1", "/series/dune?x=1"),
            ("/series/dune#frag", "/series/dune"), ("https://kinora.com.co/tv", "/tv"),
            ("https://www.kinora.com.co/buscar?q=dune", "/buscar?q=dune"),
            ("https://kinora.com.co", "/"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(announcements.internal_link(raw), expected)

    def test_rejects_anything_that_leaves_the_app(self):
        for raw in (
            "javascript:alert(1)", "JAVASCRIPT:alert(1)", "data:text/html,x", "//evil.com", "///evil.com",
            "/\\evil.com", "\\\\evil.com", "https://evil.com/", "http://kinora.com.co/", "https://kinora.com.co.evil.com/",
            "https://user@kinora.com.co/", "https://kinora.com.co:8443/", "sagas", "/api/admin/users", "/API",
            "/sagas\n/x", "/sa gas", "/x\x00", "/" + "a" * 400, None, 5, ["/sagas"],
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(announcements.internal_link(raw))


class AnnouncementTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(folder) / "kinora.sqlite"), _READY=False))

    def publish(self, **fields):
        return announcements.publish({"kind": "general", "title": "", "message": "Hola", "link": "", **fields})

    def test_published_announcements_reach_every_bell_with_their_actions(self):
        status, result = self.publish(kind="changelog", title="Kinora 2.4", message="- Arreglos\n- Mejoras")
        self.assertEqual(status, 200)
        self.publish(message="Mira las sagas", link="/sagas")

        items = comments.notifications("alice")["items"]
        self.assertEqual([item["kind"] for item in items], ["announcement", "announcement"])
        general, changelog = items
        self.assertEqual((general["announcement"], general["link"]), ("general", "/sagas"))
        self.assertEqual((changelog["announcement"], changelog["title"]), ("changelog", "Kinora 2.4"))
        self.assertEqual(changelog["id"], -result["item"]["id"])
        self.assertEqual(comments.notifications("bob")["unread"], 2)
        self.assertEqual(comments.mark_notifications_read("alice", [changelog["id"]])["unread"], 1)

    def test_long_messages_fit_and_limits_are_enforced(self):
        self.assertEqual(self.publish(message="x" * announcements.MESSAGE_LIMIT)[0], 200)
        cases = (
            ({"message": "x" * (announcements.MESSAGE_LIMIT + 1)}, "message_too_long"),
            ({"title": "t" * (announcements.TITLE_LIMIT + 1)}, "title_too_long"),
            ({"message": "   "}, "message_required"),
            ({"kind": "release"}, "invalid_request"),
            ({"kind": "admin"}, "invalid_request"),
            ({"message": {"$gt": ""}}, "invalid_request"),
            ({"link": "javascript:alert(1)"}, "invalid_link"),
            ({"link": "https://evil.com"}, "invalid_link"),
        )
        for fields, error in cases:
            with self.subTest(error=error, fields=str(fields)[:40]):
                self.assertEqual(self.publish(**fields)[1]["error"], error)

    def test_double_submit_is_not_published_twice(self):
        self.assertEqual(self.publish(message="Una vez")[0], 200)
        self.assertEqual(self.publish(message="Una vez")[1]["error"], "duplicate")
        self.assertEqual(comments.notifications("alice")["unread"], 1)

    def test_delete_removes_the_announcement_and_its_read_marks(self):
        item = self.publish()[1]["item"]
        comments.mark_notifications_read("alice")
        self.assertEqual(announcements.delete({"id": item["id"]})[0], 200)
        self.assertEqual(comments.notifications("alice")["items"], [])
        self.assertEqual(announcements.delete({"id": item["id"]})[0], 404)
        for bad in ("1", 0, -1, True, None, 2**63):
            with self.subTest(bad=bad):
                self.assertEqual(announcements.delete({"id": bad})[0], 400)

    def test_stored_links_are_revalidated_on_the_way_out(self):
        item = self.publish(link="/sagas")[1]["item"]
        conn = comments._connect()
        try:
            with conn:
                conn.execute("UPDATE app_download_notices SET link = 'javascript:alert(1)' WHERE id = ?", (item["id"],))
        finally:
            conn.close()
        self.assertEqual(comments.notifications("alice")["items"][0]["link"], "")
        self.assertEqual(announcements.list_recent()["items"][0]["link"], "")

    POSTER = "https://image.tmdb.org/t/p/w500/qJ2tW6WMUDux911r6m7haRef0WH.jpg"

    def test_premiere_carries_poster_and_title_link_to_every_bell(self):
        status, result = self.publish(kind="premiere", title="Dune: Parte Dos", message="Ya disponible",
                                      link="/peliculas/dune-parte-dos?id=693134", image=self.POSTER)
        self.assertEqual(status, 200)
        self.assertEqual(result["item"]["image"], self.POSTER)
        item = comments.notifications("alice")["items"][0]
        self.assertEqual((item["announcement"], item["image"], item["link"]),
                         ("premiere", self.POSTER, "/peliculas/dune-parte-dos?id=693134"))
        self.assertEqual(comments.public_notices()["items"][0]["image"], self.POSTER)

    def test_premiere_requires_a_tmdb_poster_and_a_link(self):
        cases = (
            ({"link": "/peliculas/x?id=1"}, "premiere_image_required"),
            ({"image": self.POSTER}, "premiere_link_required"),
            ({"link": "/peliculas/x", "image": "https://evil.com/p.jpg"}, "invalid_image"),
            ({"link": "/peliculas/x", "image": "javascript:alert(1)"}, "invalid_image"),
            ({"link": "/peliculas/x", "image": "https://image.tmdb.org/t/p/w500/../x.jpg"}, "invalid_image"),
            ({"link": "/peliculas/x", "image": 5}, "invalid_request"),
        )
        for fields, error in cases:
            with self.subTest(error=error, fields=str(fields)[:50]):
                self.assertEqual(self.publish(kind="premiere", **fields)[1]["error"], error)

    def test_general_announcements_drop_any_image(self):
        item = self.publish(image=self.POSTER, message="Sin portada")[1]["item"]
        self.assertEqual(item["image"], "")

    def test_release_notices_keep_their_own_kind(self):
        app_downloads.save_download({
            "platform": "desktop", "revision": 0, "enabled": True,
            "url": "https://downloads.example/kinora.exe", "message": "v" * app_downloads.MESSAGE_LIMIT,
        })
        self.publish(kind="changelog")
        kinds = {item["kind"] for item in comments.notifications("alice")["items"]}
        self.assertEqual(kinds, {"app_release", "announcement"})
        self.assertEqual({item["kind"] for item in announcements.list_recent()["items"]}, {"release", "changelog"})


class AnnouncementRouteTests(TestCase):
    def handler(self, *, admin, origin="https://kinora.com.co", body=b'{"action":"publish"}'):
        handler = Mock(path="/api/admin/announcements")
        handler._ip_ban_reject.return_value = False
        handler._scrape_reject.return_value = False
        handler._admin_user.return_value = {"id": "google:1"} if admin else None
        handler._admin_ok.return_value = False
        handler._media_origin.return_value = origin
        handler._read_body.return_value = body
        handler.headers.get_content_type.return_value = "application/json"
        return handler

    def test_non_admins_cannot_read_or_publish(self):
        handler = self.handler(admin=False)
        server.Handler.do_GET(handler)
        handler.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
        handler.send_json.reset_mock()
        with patch.object(announcements, "publish") as publish:
            server.Handler.do_POST(handler)
        publish.assert_not_called()
        handler.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})

    def test_admin_requests_from_another_site_are_rejected(self):
        handler = self.handler(admin=True, origin="")
        with patch.object(announcements, "publish") as publish:
            server.Handler.do_POST(handler)
        publish.assert_not_called()
        handler.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})

    def test_unknown_actions_are_rejected(self):
        handler = self.handler(admin=True, body=b'{"action":"drop_table"}')
        with patch.object(server, "_RL") as limiter:
            limiter.allow.return_value = True
            server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(400, {"ok": False, "error": "invalid_request"})
