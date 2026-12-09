import json
import sqlite3
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import server
from streams import admin, comments, profiles


class AchievementTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "kinora.db"
        self.enterContext(patch.multiple(comments, DB_PATH=str(self.path), _READY=False, _RANKS={}, _RANKS_AT=0))

    def seed_users(self):
        conn = comments._connect()
        try:
            with conn:
                now = int(time.time())
                conn.executemany("INSERT INTO users (id, created_at) VALUES (?, ?)", [("member", now), ("guest", now + 1)])
        finally:
            conn.close()

    def without_founder_rewards(self):
        # Sin insignia fundadora: los efectos dependen solo del permiso concedido.
        self.enterContext(patch.object(profiles.db, "badge_of", return_value={}))

    def badges(self, viewer="member"):
        profile = profiles.get_profile(uid="member", viewer_id=viewer)["profile"]
        return {badge["id"] for badge in profile["achievements"]}

    def notices(self):
        return [item["achievement"] for item in comments.notifications("member")["items"] if item["kind"] == "achievement"]

    def test_profile_effect_persists_and_rejects_unknown_effects(self):
        self.seed_users()
        self.assertEqual(profiles.get_profile(uid="member", viewer_id="member")["profile"]["profile_effect"], "hologram")
        profiles.update_profile("member", {"profile_effect": "none"})
        self.assertEqual(profiles.get_profile(uid="member", viewer_id="guest")["profile"]["profile_effect"], "none")
        profiles.update_profile("member", {"profile_effect": "unknown"})
        self.assertEqual(profiles.get_profile(uid="member", viewer_id="member")["profile"]["profile_effect"], "hologram")

    def test_flame_wrap_requires_admin_to_save_and_view(self):
        self.seed_users()
        self.without_founder_rewards()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            denied = profiles.update_profile("guest", {"profile_effect": "flame-wrap", "admin": True})
            self.assertEqual(denied, {"ok": False, "error": "forbidden"})
            denied_color = profiles.update_profile("guest", {"flame_color": "#ff6200", "admin": True})
            self.assertEqual(denied_color, {"ok": False, "error": "forbidden"})
            saved = profiles.update_profile("member", {"profile_effect": "flame-wrap", "flame_color": "#FF6200"})
            self.assertEqual(saved["profile"]["profile_effect"], "flame-wrap")
            self.assertEqual(saved["profile"]["flame_color"], "#ff6200")
            guest_profile = profiles.get_profile(uid="member", viewer_id="guest")["profile"]
            self.assertEqual(guest_profile["profile_effect"], "none")
            self.assertEqual(guest_profile["flame_color"], "")
            profiles.update_profile("member", {"profile_effect": "none"})
            disabled = profiles.get_profile(uid="member", viewer_id="member")["profile"]
            self.assertEqual(disabled["flame_color"], "#ff6200")
            reset = profiles.update_profile("member", {"profile_effect": "flame-wrap", "flame_color": ""})
            self.assertEqual(reset["profile"]["flame_color"], "")
            profiles.update_profile("member", {"flame_color": "#ff6200"})
        with patch.dict("os.environ", {"KINORA_ADMINS": ""}):
            revoked = profiles.get_profile(uid="member", viewer_id="member")["profile"]
            self.assertEqual(revoked["profile_effect"], "none")
            self.assertEqual(revoked["flame_color"], "")

    def test_founder_badges_unlock_their_reward_effects(self):
        self.seed_users()
        tiers = {"member": "pioneer", "guest": "mythic"}
        fake_badge = lambda uid, conn=None: {"id": tiers[uid], "rank": 1} if uid in tiers else {}
        with patch.object(profiles.db, "badge_of", side_effect=fake_badge), patch.dict("os.environ", {"KINORA_ADMINS": ""}):
            mine = profiles.get_profile(uid="member", viewer_id="member")["profile"]
            self.assertEqual(mine["effects"], ["flame-wrap", "decrypt", "thermal"])
            denied = profiles.update_profile("member", {"profile_effect": "thermal", "wave_palette": "ocean"})
            self.assertEqual(denied, {"ok": False, "error": "forbidden"})
            saved = profiles.update_profile("member", {"profile_effect": "thermal", "thermal_palette": "solar"})["profile"]
            self.assertEqual((saved["profile_effect"], saved["thermal_palette"]), ("thermal", "solar"))
            # Cualquiera ve el efecto de recompensa, aunque no tenga acceso a efectos.
            seen = profiles.get_profile(uid="member", viewer_id="guest")["profile"]
            self.assertEqual((seen["profile_effect"], seen["thermal_palette"]), ("thermal", "solar"))
            self.assertEqual(profiles.update_profile("guest", {"profile_effect": "decrypt"})["error"], "forbidden")
            flame = profiles.update_profile("guest", {"profile_effect": "flame-wrap", "flame_color": "#ff6200"})["profile"]
            self.assertEqual((flame["profile_effect"], flame["flame_color"]), ("flame-wrap", "#ff6200"))
            tiers["member"] = "veteran"
            downgraded = profiles.get_profile(uid="member", viewer_id="guest")["profile"]
            self.assertEqual(downgraded["profile_effect"], "none")

    def test_waves_palette_is_validated_and_admin_only(self):
        self.seed_users()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            for patch_body in ({"profile_effect": "waves"}, {"wave_palette": "ocean"}):
                denied = profiles.update_profile("guest", {**patch_body, "admin": True})
                self.assertEqual(denied, {"ok": False, "error": "forbidden"})
            saved = profiles.update_profile("member", {"profile_effect": "waves", "wave_palette": "ocean"})
            self.assertEqual(saved["profile"]["profile_effect"], "waves")
            self.assertEqual(saved["profile"]["wave_palette"], "ocean")
            guest_profile = profiles.get_profile(uid="member", viewer_id="guest")["profile"]
            self.assertEqual(guest_profile["profile_effect"], "none")
            self.assertEqual(guest_profile["wave_palette"], "aurora")
            disabled = profiles.update_profile("member", {"profile_effect": "none"})
            self.assertEqual(disabled["profile"]["wave_palette"], "ocean")
            invalid = profiles.update_profile("member", {"wave_palette": ["sunset"]})
            self.assertEqual(invalid["profile"]["wave_palette"], "aurora")

    def test_bloom_presets_follow_the_effects_permission(self):
        self.seed_users()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            denied = profiles.update_profile("guest", {"profile_effect": "bloom", "bloom_palette": "mint"})
            self.assertEqual(denied, {"ok": False, "error": "forbidden"})
            saved = profiles.update_profile("member", {"profile_effect": "bloom", "bloom_palette": "raspberry"})["profile"]
            self.assertEqual(saved["profile_effect"], "bloom")
            self.assertEqual(saved["bloom_palette"], "raspberry")
            hidden = profiles.get_profile(uid="member", viewer_id="guest")["profile"]
            self.assertEqual((hidden["profile_effect"], hidden["bloom_palette"]), ("none", "rose"))
            self.assertEqual(admin.set_profile_effects_access("guest", True)[0], 200)
            saved = profiles.update_profile("guest", {"profile_effect": "bloom", "bloom_palette": "gold"})["profile"]
            self.assertEqual((saved["profile_effect"], saved["bloom_palette"]), ("bloom", "gold"))
            reset = profiles.update_profile("guest", {"bloom_palette": ["unknown"]})["profile"]
            self.assertEqual(reset["bloom_palette"], "rose")

    def test_thermal_presets_persist_for_accounts_with_effects_access(self):
        self.seed_users()
        self.without_founder_rewards()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            denied = profiles.update_profile("guest", {"thermal_palette": "glacier"})
            self.assertEqual(denied, {"ok": False, "error": "forbidden"})
            self.assertEqual(admin.set_profile_effects_access("guest", True)[0], 200)
            for palette in ("infrared", "glacier", "solar"):
                profiles.update_profile("guest", {"profile_effect": "thermal", "thermal_palette": palette})
                profile = profiles.get_profile(uid="guest", viewer_id="member")["profile"]
                self.assertEqual((profile["profile_effect"], profile["thermal_palette"]), ("thermal", palette))
            hidden = profiles.get_profile(uid="guest")["profile"]
            self.assertEqual((hidden["profile_effect"], hidden["thermal_palette"]), ("none", "infrared"))
            reset = profiles.update_profile("guest", {"thermal_palette": ["unknown"]})["profile"]
            self.assertEqual(reset["thermal_palette"], "infrared")

    def test_horizon_effect_follows_the_existing_permission(self):
        self.seed_users()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            self.assertEqual(profiles.update_profile("guest", {"profile_effect": "horizon"})["error"], "forbidden")
            self.assertEqual(admin.set_profile_effects_access("guest", True)[0], 200)
            saved = profiles.update_profile("guest", {"profile_effect": "horizon"})["profile"]
            self.assertEqual(saved["profile_effect"], "horizon")
            self.assertEqual(profiles.get_profile(uid="guest")["profile"]["profile_effect"], "none")

    def test_holographic_finish_is_persisted_with_effects_access(self):
        self.seed_users()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            denied = profiles.update_profile("guest", {"profile_effect": "holographic", "holographic_finish": "gold"})
            self.assertEqual(denied, {"ok": False, "error": "forbidden"})
            self.assertEqual(admin.set_profile_effects_access("guest", True)[0], 200)
            saved = profiles.update_profile("guest", {"profile_effect": "holographic", "holographic_finish": "vstar"})
            profile = profiles.get_profile(uid="guest", viewer_id="member")["profile"]
            self.assertTrue(saved["ok"])
            self.assertEqual((profile["profile_effect"], profile["holographic_finish"]), ("holographic", "vstar"))
            hidden = profiles.get_profile(uid="guest")["profile"]
            self.assertEqual((hidden["profile_effect"], hidden["holographic_finish"]), ("none", "radiant"))
            reset = profiles.update_profile("guest", {"holographic_finish": ["unknown"]})["profile"]
            self.assertEqual(reset["holographic_finish"], "radiant")

    def test_decrypt_colors_are_validated_and_admin_only(self):
        self.seed_users()
        self.without_founder_rewards()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            colors = {"decrypt_ascii_color": "#e06fff", "decrypt_glow_color": "#009dff"}
            for patch_body in ({"profile_effect": "decrypt"}, colors):
                denied = profiles.update_profile("guest", {**patch_body, "admin": True})
                self.assertEqual(denied, {"ok": False, "error": "forbidden"})
            saved = profiles.update_profile("member", {"profile_effect": "decrypt", **colors})["profile"]
            self.assertEqual(saved["profile_effect"], "decrypt")
            self.assertEqual({key: saved[key] for key in colors}, colors)
            guest_profile = profiles.get_profile(uid="member", viewer_id="guest")["profile"]
            self.assertEqual(guest_profile["profile_effect"], "none")
            self.assertEqual({key: guest_profile[key] for key in colors}, dict.fromkeys(colors, ""))
            reset = profiles.update_profile("member", {"decrypt_ascii_color": "", "decrypt_glow_color": "#000"})["profile"]
            self.assertEqual({key: reset[key] for key in colors}, dict.fromkeys(colors, ""))

    def test_moderation_grants_and_revokes_profile_effects_without_admin_role(self):
        self.seed_users()
        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}), patch.multiple(
            admin, DB_PATH=str(self.path), _READY=False
        ):
            handler = Mock(path="/api/admin/users")
            handler._ip_ban_reject.return_value = False
            handler._scrape_reject.return_value = False
            handler._admin_ok.return_value = False
            handler._admin_user.side_effect = lambda: server.Handler._admin_user(handler)

            def change_access(actor, uid, enabled):
                handler.send_json.reset_mock()
                handler._session_user.return_value = {"id": actor}
                handler._read_body.return_value = json.dumps({
                    "action": "set_profile_effects_access", "uid": uid, "enabled": enabled
                }).encode()
                server.Handler.do_POST(handler)
                return handler.send_json.call_args.args

            self.assertEqual(change_access("guest", "guest", True)[0], 403)
            self.assertEqual(change_access("member", "guest", "false")[0], 400)
            self.assertEqual(change_access("member", "unknown", True)[0], 404)
            self.assertEqual(change_access("member", "member", False)[0], 409)
            self.assertEqual(change_access("member", "guest", True)[0], 200)
            row = admin.list_users("guest")["users"][0]
            self.assertTrue(row["profile_effects_access"])
            self.assertFalse(row["admin"])
            self.assertEqual(change_access("guest", "guest", False)[0], 403)

            saved = profiles.update_profile("guest", {"profile_effect": "waves", "wave_palette": "ocean"})["profile"]
            self.assertTrue(saved["can_use_effects"])
            self.assertEqual(saved["profile_effect"], "waves")
            self.assertEqual(profiles.get_profile(uid="guest", viewer_id="member")["profile"]["wave_palette"], "ocean")
            self.assertEqual(profiles.get_profile(uid="guest")["profile"]["profile_effect"], "none")

            profiles.update_profile("member", {"profile_effect": "decrypt"})
            self.assertEqual(profiles.get_profile(uid="member", viewer_id="guest")["profile"]["profile_effect"], "decrypt")
            self.assertEqual(change_access("member", "guest", False)[0], 200)
            guest_profile = profiles.get_profile(uid="guest", viewer_id="guest")["profile"]
            self.assertFalse(guest_profile["can_use_effects"])
            self.assertEqual(guest_profile["profile_effect"], "none")
            self.assertEqual(profiles.update_profile("guest", {"profile_effect": "waves"})["error"], "forbidden")
            self.assertTrue(profiles.update_profile("guest", {"bio": "Hola"})["ok"])
            self.assertEqual(change_access("member", "guest", True)[0], 200)
            self.assertEqual(profiles.get_profile(uid="guest", viewer_id="guest")["profile"]["wave_palette"], "ocean")

    def test_secret_milestones_and_private_activity(self):
        self.seed_users()
        self.assertEqual(self.badges(), {"pioneer"})
        entries = [{"id": n} for n in range(1, 101)]
        profiles.add_watched("member", entries[:80])
        profiles.add_watched("member", entries[80:])
        profiles.add_watched("member", entries[80:])
        profiles.add_watched("member", [], clear=True)
        profiles.update_profile("member", {"favorites": entries[:99] + entries[:1]})
        self.assertNotIn("favorites100", self.badges())
        profiles.update_profile("member", {"favorites": entries})
        self.assertEqual(self.badges(), {"pioneer", "marathon100", "favorites100"})
        self.assertCountEqual(self.notices(), ["marathon100", "favorites100"])
        profiles.update_profile("member", {"privacy": {"history": True, "favorites": True}})
        self.assertEqual(self.badges("guest"), {"pioneer"})
        self.assertIn("favorites100", self.badges())
        self.assertEqual(comments.notifications("guest")["items"], [])

    def test_only_visible_comments_count_and_approval_notifies_once(self):
        self.seed_users()
        conn = comments._connect()
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO comments (title_key, user_id, body, status, created_at) "
                    "VALUES ('movie:1', 'member', 'comentario', ?, 1)",
                    [("visible",)] * 98 + [("pending",)],
                )
                pending = conn.execute("SELECT id FROM comments WHERE status = 'pending'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(self.badges(), {"pioneer"})
        self.assertTrue(comments.add_comment({"id": "member"}, "movie:1", "Me gustó el final.")["ok"])
        self.assertEqual(self.notices(), [])
        self.assertTrue(comments.moderate(pending, "approve")["ok"])
        self.assertTrue(comments.moderate(pending, "approve")["ok"])
        self.assertEqual(self.notices(), ["comments100"])
        profiles.update_profile("member", {"privacy": {"comments": True}})
        guest_view = profiles.get_profile(uid="member", viewer_id="guest")["profile"]
        self.assertEqual((guest_view["recent"], guest_view["comments_hidden"]), ([], True))
        self.assertNotIn("comments100", self.badges("guest"))
        self.assertTrue(profiles.get_profile(uid="member", viewer_id="member")["profile"]["recent"])

    def test_likes_grant_admin_wink_cult_comment_and_ovation(self):
        self.seed_users()
        conn = comments._connect()
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO users (id, created_at) VALUES (?, ?)", [(f"fan{n}", int(time.time()) + 10 + n) for n in range(30)]
                )
                cid = conn.execute(
                    "INSERT INTO comments (title_key, user_id, body, status, created_at) "
                    "VALUES ('movie:1', 'member', 'del admin', 'visible', 1)"
                ).lastrowid
        finally:
            conn.close()

        def guest_badges():
            return {b["id"] for b in profiles.get_profile(uid="guest", viewer_id="guest")["profile"]["achievements"]}

        with patch.dict("os.environ", {"KINORA_ADMINS": "member"}):
            self.assertTrue(comments.vote("member", cid, 1)["ok"])  # el propio autor no cuenta
            self.assertNotIn("admin_like", self.badges())
            comments.vote("guest", cid, 1)
            comments.vote("guest", cid, 0)
            comments.vote("guest", cid, 1)
            self.assertIn("admin_like", guest_badges())
            self.assertEqual(
                [n["achievement"] for n in comments.notifications("guest")["items"] if n["kind"] == "achievement"],
                ["admin_like"],
            )
            for n in range(23):
                comments.vote(f"fan{n}", cid, 1)
            self.assertNotIn("cult_comment", self.badges())
            comments.vote("fan23", cid, 1)
            self.assertIn("cult_comment", self.badges())

    def test_full_room_tv_hours_streak_and_feedback(self):
        from streams import achievements, rooms

        self.seed_users()
        conn = comments._connect()
        try:
            with conn:
                start = 1_800_000_000
                achievements.tv_pulse(conn, "member", start)
                total = 0
                for minute in range(1, 77 * 60 + 1):
                    total = achievements.tv_pulse(conn, "member", start + minute * 60)
                self.assertEqual(total, 77 * 3600)
                # Tras una pausa larga el hueco no se acredita.
                self.assertEqual(achievements.tv_pulse(conn, "member", start + 10**6), total)
                for day in range(1, 7):
                    achievements.touch_streak(conn, "guest", start + day * 86400)
                self.assertNotIn("streak7", achievements.earned(conn, "guest"))
                achievements.touch_streak(conn, "guest", start + 7 * 86400)
                self.assertIn("streak7", achievements.earned(conn, "guest"))
        finally:
            conn.close()
        self.assertIn("tv77", self.badges())
        comments.unlock_achievements("member", "feedback")
        comments.unlock_achievements("member", "not-a-badge")
        self.assertIn("feedback", self.badges())

        room = rooms.create_room(tmdb_id="1")
        kwargs = {"room_id": room["room_id"], "token": room["token"]}
        result = rooms.heartbeat(**kwargs, session_id=room["session_id"], action="join", user_id="member")
        self.assertEqual(result["full_house"], [])
        for n in range(1, 7):
            rooms.heartbeat(**kwargs, session_id=f"s{n}", action="join", user_id=f"user{n}" if n < 6 else "")
        result = rooms.heartbeat(**kwargs, session_id="s7", action="join", user_id="guest")
        self.assertCountEqual(result["full_house"], ["member", "guest", "user1", "user2", "user3", "user4", "user5"])

    def test_legacy_history_unlocks_survive_migration_without_repeat_notice(self):
        schema = comments.SCHEMA.replace("    achievement TEXT NOT NULL DEFAULT '',\n", "")
        start = schema.index("CREATE TABLE IF NOT EXISTS profile_achievements")
        end = schema.index("CREATE TABLE IF NOT EXISTS profile_images", start)
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                conn.executescript(schema[:start] + schema[end:])
                conn.executemany(
                    "INSERT INTO watched_achievements VALUES ('member', ?)", [("titles100",), ("movies25",)]
                )
        finally:
            conn.close()
        self.seed_users()
        # «titles100» sigue vivo como «marathon100»; los logros retirados ya no se muestran.
        self.assertEqual(self.badges(), {"pioneer", "marathon100"})
        self.assertEqual(self.notices(), [])

    def test_unlock_banner_shows_existing_achievements_once(self):
        self.seed_users()
        conn = comments._connect()
        try:
            with conn:
                conn.execute("INSERT INTO profile_achievements VALUES ('member', 'tv77')")
        finally:
            conn.close()
        pending = comments.notifications("member")["celebrate"]
        self.assertEqual(pending, [{"id": "pioneer", "rank": 1}, {"id": "tv77"}])
        # Ids desconocidos se ignoran y no se puede marcar en nombre de otra cuenta.
        self.assertEqual(comments.celebrate_achievements("member", ["pioneer", "x", "tv77"])["saved"], 2)
        self.assertEqual(comments.notifications("member")["celebrate"], [])
        self.assertEqual(comments.notifications("guest")["celebrate"], [{"id": "pioneer", "rank": 2}])
        self.assertEqual(comments.celebrate_achievements("member", "pioneer")["saved"], 0)
