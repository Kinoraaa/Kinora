import sqlite3
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from streams import comments, play_stats


def at(day, hour=12):
    return datetime.strptime(f"{day} {hour:02d}", "%Y-%m-%d %H").replace(tzinfo=play_stats.TZ).timestamp()


class PlayStatsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "kinora.db"
        self.enterContext(patch.multiple(comments, DB_PATH=str(self.path), _READY=False, _RANKS={}, _RANKS_AT=0))
        self.enterContext(patch.multiple(play_stats, _READY=False, _SEEN=set(), _SEEN_DAY="", _PRUNED_DAY=""))
        self.enterContext(patch.dict("os.environ", {"STREAM_SIGN_KEY": "test-key"}))

    def test_counts_each_person_once_per_day_split_by_login(self):
        now = at("2026-12-09")
        for _ in range(3):
            play_stats.record("google:ana", "browser-a", now=now)
        play_stats.record("", "browser-b", now=now)
        play_stats.record("", "browser-c", now=now)
        play_stats.record("", "", now=now)

        today = play_stats.snapshot(days=1, now=now)["today"]
        self.assertEqual(today, {"day": "2026-12-09", "user": 1, "guest": 2, "total": 3})

    def test_month_counts_unique_people_across_days(self):
        for day in ("2026-12-01", "2026-12-05", "2026-12-09"):
            play_stats.record("google:ana", "x", now=at(day))
        play_stats.record("", "guest-1", now=at("2026-12-05"))
        play_stats.record("google:luis", "y", now=at("2026-11-30"))

        data = play_stats.snapshot(days=10, months=2, now=at("2026-12-09"))
        self.assertEqual(data["monthly"][0], {"month": "2026-12", "user": 1, "guest": 1, "total": 2})
        self.assertEqual(data["monthly"][1], {"month": "2026-11", "user": 1, "guest": 0, "total": 1})
        self.assertEqual(len(data["daily"]), 10)

    def test_day_cuts_at_colombian_midnight(self):
        play_stats.record("google:ana", "x", now=at("2026-12-09", 23))
        self.assertEqual(play_stats.snapshot(days=1, now=at("2026-12-09", 23))["today"]["user"], 1)

    def test_never_stores_account_ids_or_browsers(self):
        play_stats.record("google:ana", "browser-a", now=at("2026-12-09"))
        play_stats.record("", "browser-b", now=at("2026-12-09"))
        conn = sqlite3.connect(self.path)
        try:
            raw = repr(conn.execute("SELECT * FROM play_daily").fetchall())
        finally:
            conn.close()
        self.assertNotIn("ana", raw)
        self.assertNotIn("browser", raw)

    def test_old_rows_are_pruned(self):
        play_stats.record("google:ana", "x", now=at("2025-01-01"))
        play_stats.record("google:luis", "y", now=at("2026-12-09"))
        conn = sqlite3.connect(self.path)
        try:
            days = [row[0] for row in conn.execute("SELECT day FROM play_daily")]
        finally:
            conn.close()
        self.assertEqual(days, ["2026-12-09"])


if __name__ == "__main__":
    unittest.main()
