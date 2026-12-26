from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import server
from streams import app_downloads, comments


class AppDownloadsTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(folder) / "kinora.sqlite"), _READY=False))

    def save(self, **fields):
        return app_downloads.save_download({
            "platform": "desktop", "revision": 0, "enabled": True,
            "url": "https://downloads.example/kinora-v2.exe", **fields,
        })

    def test_only_the_existing_windows_installer_starts_enabled(self):
        public = app_downloads.list_downloads()["platforms"]
        self.assertEqual(public["desktop"], {"enabled": True, "url": app_downloads.WINDOWS_URL})
        for key in ("tv", "android"):
            self.assertEqual(public[key], {"enabled": False, "url": ""})

    def test_publish_retry_and_restore_are_consistent(self):
        message = "Kinora 2.0 disponible"
        status, published = self.save(message=message)
        self.assertEqual(status, 200)
        self.assertTrue(published["announced"])
        self.assertEqual(published["entry"]["previous"]["url"], app_downloads.WINDOWS_URL)
        self.assertEqual(self.save(message=message)[0], 409)

        status, restored = self.save(restore=True, revision=1)
        self.assertEqual(status, 200)
        self.assertFalse(restored["announced"])
        self.assertEqual(app_downloads.list_downloads()["platforms"]["desktop"]["url"], app_downloads.WINDOWS_URL)
        self.assertEqual([item["snippet"] for item in comments.notifications("alice")["items"]], [message])

    def test_downloads_can_be_enabled_and_disabled_independently(self):
        url = "https://downloads.example/kinora.apk"
        self.assertEqual(self.save(platform="android", url=url, enabled=False)[0], 200)
        self.assertEqual(app_downloads.list_downloads()["platforms"]["android"], {"enabled": False, "url": ""})
        self.assertEqual(app_downloads.list_downloads(admin=True)["platforms"]["android"]["url"], url)
        self.assertEqual(self.save(platform="android", url=url, revision=1)[0], 200)
        self.assertEqual(app_downloads.list_downloads()["platforms"]["android"], {"enabled": True, "url": url})
        self.assertFalse(app_downloads.list_downloads()["platforms"]["tv"]["enabled"])
        self.assertEqual(comments.notifications("alice")["unread"], 0)

    def test_rejects_invalid_links_and_notices_for_disabled_downloads(self):
        for url in ("", "http://downloads.example/kinora.exe", "javascript:alert(1)",
                    "https://name:secret@downloads.example/kinora.exe", "https://invalid:NaN/"):
            with self.subTest(url=url):
                self.assertEqual(self.save(url=url)[1]["error"], "invalid_url")
        self.assertEqual(self.save(enabled=False, message="Una versión")[1]["error"], "notice_requires_enabled")
        self.assertEqual(self.save(message="x" * (app_downloads.MESSAGE_LIMIT + 1))[1]["error"], "message_too_long")
        self.assertEqual(app_downloads.list_downloads()["platforms"]["desktop"]["url"], app_downloads.WINDOWS_URL)

    def test_tv_code_is_shown_only_with_its_download(self):
        tv = {"platform": "tv", "url": "https://downloads.example/kinora-tv.apk"}
        for code in ("abc1234", "123", "12345678901", 5039956):
            with self.subTest(code=code):
                self.assertEqual(self.save(**tv, code=code)[1]["error"], "invalid_code")
        self.assertEqual(self.save(**tv, code=" 503 9956 ")[1]["entry"]["code"], "5039956")
        self.assertEqual(app_downloads.list_downloads()["platforms"]["tv"]["code"], "5039956")

        # Cambiar solo el código no toca el enlace anterior, y restaurar el enlace no toca el código.
        changed = self.save(**tv, code="1234567", revision=1)[1]["entry"]
        self.assertEqual((changed["revision"], changed["previous"]["url"]), (2, ""))
        self.assertEqual(self.save(**tv, revision=2)[1]["entry"]["code"], "1234567")
        self.assertEqual(self.save(platform="tv", restore=True, revision=2)[1]["entry"]["code"], "1234567")
        self.assertNotIn("code", app_downloads.list_downloads()["platforms"]["tv"])
        self.assertNotIn("code", self.save(code="1234567") and app_downloads.list_downloads()["platforms"]["desktop"])

    def test_code_column_is_added_to_existing_databases(self):
        self.save()
        with closing(comments._connect()) as conn, conn:
            conn.execute("ALTER TABLE app_downloads DROP COLUMN code")
        with patch.object(comments, "_READY", False):
            self.assertEqual(app_downloads.list_downloads(admin=True)["platforms"]["desktop"]["code"], "")

    def test_shared_link_describes_the_downloads(self):
        self.assertIn("Descargar Kinora", server._seo_for_path("/descarga")["title"])
        self.assertIn("Download Kinora", server._seo_for_path("/download")["title"])
        self.assertEqual(server._seo_for_path("/download")["canonical"], f"{server.SITE_URL}/descarga")

    def test_public_downloads_hide_links_that_fail_validation_even_if_already_stored(self):
        self.assertEqual(self.save()[0], 200)
        old_url = "data:text/plain,invalid-installer"
        with closing(comments._connect()) as conn, conn:
            conn.execute("UPDATE app_downloads SET url = ? WHERE platform = 'desktop'", (old_url,))

        self.assertEqual(app_downloads.list_downloads()["platforms"]["desktop"], {"url": "", "enabled": False})
        self.assertEqual(app_downloads.list_downloads(admin=True)["platforms"]["desktop"]["url"], old_url)

    def test_global_release_counts_coexist_with_personal_notifications(self):
        self.save(message="Nueva versión")
        conn = comments._connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO notifications (user_id, comment_id, actor_id, created_at) VALUES (?, 0, ?, 1)",
                    ("alice", "bob"),
                )
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM app_download_notices").fetchone()[0], 1)
        finally:
            conn.close()

        alice = comments.notifications("alice")
        release, personal = alice["items"]
        self.assertEqual((release["kind"], release["platform"], alice["unread"]), ("app_release", "desktop", 2))
        self.assertTrue(release["id"] < 0 < personal["id"])
        self.assertEqual(comments.mark_notifications_read("alice", [release["id"]])["unread"], 1)
        self.assertEqual(comments.notifications("bob")["unread"], 1)
        self.assertEqual(comments.notifications("alice", unread_only=True)["items"], [personal])
        self.assertEqual(comments.mark_notifications_read("alice")["unread"], 0)
        self.assertEqual(comments.mark_notifications_read("bob")["unread"], 0)

    def test_admin_routes_require_permission_for_reads_and_writes(self):
        handler = Mock(path="/api/admin/app-downloads")
        handler._ip_ban_reject.return_value = False
        handler._scrape_reject.return_value = False
        handler._admin_user.return_value = None
        handler._read_body.return_value = b"{}"
        server.Handler.do_GET(handler)
        handler.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
        handler.send_json.reset_mock()
        server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
