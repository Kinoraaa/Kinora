import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from streams import comments


class CommentReactionTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(directory) / "kinora.db"), _READY=False, _RANKS={}, _RANKS_AT=0))
        conn = comments._connect()
        try:
            with conn:
                now = int(time.time())
                conn.executemany(
                    "INSERT INTO users (id, name, username, created_at) VALUES (?, ?, ?, ?)",
                    [("ana", "Ana", "ana", now), ("luis", "Luis", "luis", now)],
                )
                self.cid = conn.execute(
                    "INSERT INTO comments (title_key, user_id, body, status, created_at) VALUES ('movie:603', 'ana', 'hola', 'visible', ?)", (now,)
                ).lastrowid
        finally:
            conn.close()

    def test_toggle_and_listing(self):
        self.assertEqual(comments.react_comment("luis", self.cid, "🔥")["reactions"], [{"e": "🔥", "n": 1, "me": True}])
        comments.react_comment("ana", self.cid, "🔥")
        seen = comments.list_comments("movie:603", viewer_id="luis")["items"][0]
        self.assertEqual(seen["reactions"], [{"e": "🔥", "n": 2, "me": True}])
        self.assertEqual(comments.react_comment("luis", self.cid, "🔥")["reactions"], [{"e": "🔥", "n": 1, "me": False}])

    def test_rejects_what_is_not_a_reaction(self):
        self.assertEqual(comments.react_comment("luis", self.cid, "hola")["error"], "bad_emoji")
        self.assertEqual(comments.react_comment("luis", 9999, "🔥")["error"], "not_found")
        self.assertEqual(comments.react_comment("nadie", self.cid, "🔥")["error"], "auth_required")
        for emoji in "😀😁😂🤣😃😄":
            self.assertTrue(comments.react_comment("luis", self.cid, emoji)["ok"])
        self.assertEqual(comments.react_comment("luis", self.cid, "🔥")["error"], "reaction_limit")

    def test_deleted_comment_shows_none(self):
        comments.react_comment("luis", self.cid, "🔥")
        conn = comments._connect()
        try:
            with conn:
                conn.execute("UPDATE comments SET status = 'deleted' WHERE id = ?", (self.cid,))
        finally:
            conn.close()
        self.assertEqual(comments.react_comment("ana", self.cid, "🔥")["error"], "not_found")


if __name__ == "__main__":
    unittest.main()
