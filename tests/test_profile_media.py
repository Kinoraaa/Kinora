import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from streams import comments, profiles


class ProfileMediaTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        database = str(Path(directory) / "kinora.sqlite3")
        self.enterContext(patch.multiple(comments, DB_PATH=database, _READY=False, _RANKS={}, _RANKS_AT=0))
        comments.upsert_user({"id": "member", "name": "Member", "provider": "google", "avatar": "/default.png"})

    def test_cover_frame_preserves_legacy_gif_and_validates_coordinates(self):
        legacy = {"id": "gif123", "x": 18, "y": 67, "z": 1.6}
        self.assertTrue(profiles.update_profile("member", {"banner_gif": legacy})["ok"])
        self.assertEqual(profiles.get_profile(uid="member", viewer_id="member")["profile"]["banner_gif"], legacy)

        frame = {"x": 10.5, "y": 110, "z": 1.75}
        updated = profiles.update_profile("member", {"banner_frame": frame, "banner_gif": ""})
        self.assertTrue(updated["ok"])
        self.assertIsNone(updated["profile"]["banner_gif"])
        self.assertEqual(updated["profile"]["banner_frame"], {"x": 10.5, "y": 100, "z": 1.75})
        invalid = profiles.update_profile("member", {"banner_frame": {"z": "NaN"}})
        self.assertEqual(invalid["error"], "bad_frame")
        public = profiles.get_profile(uid="member", viewer_id="visitor")["profile"]
        self.assertEqual(public["banner_frame"], updated["profile"]["banner_frame"])

    def test_gif_avatar_uses_giphy_and_can_return_to_login_avatar(self):
        invalid = profiles.update_profile("member", {"avatar_gif": "https://example.test/image.gif"})
        self.assertEqual(invalid["error"], "bad_gif")
        saved = profiles.update_profile("member", {"avatar_gif": "Giphy123"})
        expected = "https://media.giphy.com/media/Giphy123/200w.webp"
        self.assertEqual(saved["profile"]["avatar"], expected)
        self.assertEqual(comments.fresh_session_user({"id": "member"})["avatar"], expected)
        restored = profiles.update_profile("member", {"avatar": ""})
        self.assertEqual(restored["profile"]["avatar"], "/default.png")

    def test_avatar_and_cover_reject_gif_file_uploads(self):
        data = "data:image/gif;base64," + base64.b64encode(b"GIF89a").decode("ascii")
        for field in ("avatar", "banner"):
            with self.subTest(field=field):
                self.assertEqual(profiles.update_profile("member", {field: data})["error"], "gif_giphy_only")

    def test_name_color_is_sanitized_and_can_restore_the_default(self):
        saved = profiles.update_profile("member", {"name_color": "#81DFEF"})
        self.assertEqual(saved["profile"]["name_color"], "#81dfef")
        public = profiles.get_profile(uid="member", viewer_id="visitor")["profile"]
        self.assertEqual(public["name_color"], "#81dfef")
        gradient = profiles.update_profile("member", {"name_color": "#81DFEF,#9661AF"})
        self.assertEqual(gradient["profile"]["name_color"], "#81dfef,#9661af")
        invalid = profiles.update_profile("member", {"name_color": "var(--red)"})
        self.assertEqual(invalid["profile"]["name_color"], "")

    def test_hiding_history_only_changes_profile_visibility(self):
        movie = {"id": 125, "media": "movie", "title": "Movie"}
        series = {"id": 125, "media": "tv", "title": "Series"}
        comments.upsert_user({"id": "other", "name": "Other"})
        profiles.add_watched("member", [movie, series])
        profiles.add_watched("other", [movie])
        result = profiles.update_profile("member", {"hide_watched": [movie]})
        self.assertEqual([item["media"] for item in result["profile"]["watched"]], ["tv"])
        profiles.add_watched("member", [movie])
        visitor = profiles.get_profile(uid="member", viewer_id="other")["profile"]
        self.assertEqual([item["media"] for item in visitor["watched"]], ["tv"])
        self.assertEqual(len(profiles.get_profile(uid="other", viewer_id="other")["profile"]["watched"]), 1)
        conn = comments._connect()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM watched WHERE user_id = ?", ("member",)).fetchone()[0], 2)
        finally:
            conn.close()

    def test_private_profile_content_is_visible_to_owner_and_admin(self):
        movie = {"id": 125, "media": "movie", "title": "Movie"}
        hidden = {"id": 126, "media": "tv", "title": "Hidden"}
        profiles.add_watched("member", [movie, hidden])
        profiles.update_profile("member", {
            "bio": "Private bio",
            "favorites": [movie],
            "hide_watched": [hidden],
            "privacy": {"profile": True, "favorites": True, "history": True},
        })
        with patch.dict("os.environ", {"KINORA_ADMINS": "admin"}):
            for viewer in ("", "visitor"):
                profile = profiles.get_profile(uid="member", viewer_id=viewer)["profile"]
                self.assertTrue(profile["private"])
                self.assertNotIn("bio", profile)
                self.assertNotIn("favorites", profile)
                self.assertNotIn("watched", profile)
            admin = profiles.get_profile(uid="member", viewer_id="admin")["profile"]
            owner = profiles.get_profile(uid="member", viewer_id="member")["profile"]
        self.assertFalse(admin["private"])
        self.assertTrue(admin["privacy"]["profile"])
        self.assertFalse(admin["mine"])
        self.assertNotIn("login_avatar", admin)
        self.assertEqual(admin["bio"], owner["bio"])
        self.assertEqual(admin["favorites"], owner["favorites"])
        self.assertEqual([row["id"] for row in admin["watched"]], [125])
