import sqlite3
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from streams import comments, profiles, social


class SocialTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "kinora.db"
        self.enterContext(patch.multiple(comments, DB_PATH=str(self.path), _READY=False, _RANKS={}, _RANKS_AT=0))
        self.enterContext(patch.multiple(social, _KEY=None, _READY_FOR=""))
        self.enterContext(patch.dict("os.environ", {"SOCIAL_CHAT_KEY": "", "KINORA_ADMINS": "mod"}))
        social._FLOOD.clear()
        conn = comments._connect()
        try:
            with conn:
                now = int(time.time())
                conn.executemany(
                    "INSERT INTO users (id, name, username, created_at) VALUES (?, ?, ?, ?)",
                    [("ana", "Ana", "ana", now), ("luis", "Luis", "luis", now + 1),
                     ("sofi", "Sofi", "sofi", now + 2), ("mod", "Mod", "mod", now + 3)],
                )
        finally:
            conn.close()

    def befriend(self, a="ana", b="luis"):
        sent = social.send_request(a, b)
        self.assertEqual(sent["status"], "sent")
        result = social.respond(b, sent["request"], True)
        self.assertEqual(result["key"], social.friend_key(a))
        return social.friend_key(b)

    def test_request_notifies_and_accept_creates_friendship(self):
        sent = social.send_request("ana", "@Luis")
        self.assertEqual(sent["status"], "sent")
        bell = comments.notifications("luis")["items"]
        self.assertEqual(bell[0]["kind"], "friend_request")
        self.assertEqual(bell[0]["request"], sent["request"])
        self.assertEqual(bell[0]["actor"]["name"], "Ana")
        self.assertEqual(bell[0]["username"], "ana")
        self.assertEqual(bell[0]["snippet"], "")
        self.assertEqual(social.state("luis")["incoming"][0]["username"], "ana")

        social.respond("luis", sent["request"], True)
        self.assertEqual([f["username"] for f in social.state("ana")["friends"]], ["luis"])
        kinds = [item["kind"] for item in comments.notifications("luis")["items"]]
        self.assertNotIn("friend_request", kinds)
        self.assertEqual(comments.notifications("ana")["items"][0]["kind"], "friend_accept")

    def test_reject_and_errors(self):
        self.assertEqual(social.send_request("ana", "ana")["error"], "self")
        self.assertEqual(social.send_request("ana", "nadie")["error"], "not_found")
        sent = social.send_request("ana", "luis")
        self.assertEqual(social.respond("ana", sent["request"], True)["error"], "not_found")
        social.respond("luis", sent["request"], False)
        self.assertEqual(social.state("ana")["friends"], [])
        self.assertEqual(social.relation("ana", "luis")["status"], "none")

    def test_crossed_requests_become_friends(self):
        social.send_request("ana", "luis")
        self.assertEqual(social.send_request("luis", "ana")["status"], "friends")
        self.assertEqual(social.relation("ana", "luis")["status"], "friends")

    def test_profile_reports_relation(self):
        social.send_request("ana", "luis")
        profile = profiles.get_profile(username="luis", viewer_id="ana")["profile"]
        self.assertEqual(profile["friend"]["status"], "sent")
        profile = profiles.get_profile(username="ana", viewer_id="luis")["profile"]
        self.assertEqual(profile["friend"]["status"], "received")
        self.assertNotIn("friend", profiles.get_profile(username="ana", viewer_id="ana")["profile"])

    def test_dm_is_encrypted_at_rest_and_only_for_friends(self):
        self.assertEqual(social.send("ana", "0" * 20, "hola")["error"], "not_friends")
        key = self.befriend()
        self.assertTrue(social.send("ana", key, "secreto 🍿")["ok"])
        conn = sqlite3.connect(self.path)
        try:
            raw = conn.execute("SELECT body, conv FROM social_messages").fetchone()
        finally:
            conn.close()
        self.assertNotIn("secreto", raw[0])
        self.assertTrue(raw[0].startswith("v1:"))
        ana_key = social.friend_key("ana")
        items = social.messages("luis", ana_key)["items"]
        self.assertEqual(items[0]["text"], "secreto 🍿")
        self.assertFalse(items[0]["mine"])
        self.assertEqual(social.state("luis")["friends"][0]["unread"], 1)
        # Una tercera persona no puede leer ni reaccionar.
        self.assertEqual(social.messages("sofi", ana_key)["error"], "not_friends")
        self.assertEqual(social.react("sofi", items[0]["id"], "🔥")["error"], "not_found")
        # Mover el texto cifrado a otra conversación no lo descifra.
        self.assertEqual(social._open("global", raw[0]), "")

    def test_reply_reactions_and_read(self):
        key = self.befriend()
        first = social.send("ana", key, "¿vemos algo?")["id"]
        ana_key = social.friend_key("ana")
        social.send("luis", ana_key, "sí", reply_to=first)
        social.react("luis", first, "❤️")
        social.react("ana", first, "❤️")
        self.assertEqual(social.react("ana", first, "hola")["error"], "bad_emoji")
        items = social.messages("ana", key)["items"]
        self.assertEqual(items[1]["reply"]["text"], "¿vemos algo?")
        self.assertEqual(items[0]["reactions"], [{"e": "❤️", "n": 2, "me": True}])
        social.react("ana", first, "❤️")
        self.assertEqual(social.messages("ana", key)["items"][0]["reactions"][0]["n"], 1)
        social.mark_read("ana", key, items[-1]["id"])
        self.assertEqual(social.state("ana")["friends"][0]["unread"], 0)

    def test_global_automod_and_mute(self):
        self.assertTrue(social.send("ana", "global", "hola a todos")["ok"])
        social._FLOOD.clear()
        blocked = social.send("ana", "global", "entra a https://spam.example")
        self.assertEqual((blocked["error"], blocked["reason"]), ("automod", "links"))
        for text in ("eres un idiota", "VISITEN MI CANAL AHORA YA"):
            social._FLOOD.clear()
            result = social.send("ana", "global", text)
        self.assertIn("until", result)
        social._FLOOD.clear()
        self.assertEqual(social.send("ana", "global", "ya me porto bien")["error"], "muted")
        # Los privados no se automoderan ni se ven afectados por el silencio.
        key = self.befriend()
        self.assertTrue(social.send("ana", key, "visita www.kinora.com.co")["ok"])

    def test_global_flood_and_reports(self):
        first = social.send("ana", "global", "uno")["id"]
        self.assertEqual(social.send("ana", "global", "dos")["error"], "slow_down")
        for reporter in ("luis", "sofi"):
            self.assertFalse(social.report(reporter, first)["hidden"])
        self.assertEqual(social.report("ana", first)["error"], "own_message")
        self.assertTrue(social.report("mod", first)["hidden"])
        self.assertEqual(social.messages("luis", "global")["items"], [])

    def test_admin_delete_and_mute(self):
        mid = social.send("ana", "global", "mensaje")["id"]
        items = social.messages("mod", "global")["items"]
        self.assertTrue(items[0]["can_delete"] and items[0]["can_mute"])
        self.assertFalse(social.messages("luis", "global")["items"][0]["can_delete"])
        self.assertEqual(social.delete("luis", mid)["error"], "forbidden")
        self.assertEqual(social.mute("luis", mid, 10)["error"], "forbidden")
        self.assertTrue(social.mute("mod", mid, 10)["until"] > time.time())
        self.assertTrue(social.delete("mod", mid)["ok"])
        self.assertEqual(social.messages("luis", "global")["items"], [])

    def test_state_never_exposes_account_ids(self):
        self.befriend()
        social.send_request("sofi", "ana")
        text = repr(social.state("ana"))
        for uid in ("'luis'", "'sofi'"):
            self.assertNotIn(f"'id': {uid}", text)
        self.assertNotIn("dm:", text)

    def test_wait_wakes_on_new_message(self):
        key = self.befriend()
        since = social.current_seq()
        result = {}
        thread = threading.Thread(target=lambda: result.update(social.wait("luis", since, timeout=5)))
        thread.start()
        time.sleep(0.1)
        social.send("ana", key, "ping")
        thread.join(3)
        self.assertTrue(result.get("changed"))
        self.assertFalse(social.wait("sofi", social.current_seq(), timeout=1)["changed"])


if __name__ == "__main__":
    unittest.main()
