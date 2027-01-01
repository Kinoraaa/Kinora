import http.client
import json
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import server
from streams import comments, playback_access, watch_progress


def seen(episode, at, **extra):
    return {"id": 7, "media": "tv", "title": "Serie", "season": 1, "episode": episode, "currentTime": 600.5,
            "duration": 2400, "updatedAt": at, "audioLang": "es-MX",
            "next": {"season": 1, "episode": episode + 1, "name": "Otro"}, **extra}


class WatchProgressTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        database = str(Path(directory) / "kinora.sqlite3")
        self.enterContext(patch.multiple(comments, DB_PATH=database, _READY=False, _RANKS={}, _RANKS_AT=0))
        self.now = int(time.time() * 1000)

    def items(self, uid="ana"):
        return watch_progress.listing(uid)["items"]

    def test_each_episode_keeps_its_latest_minute(self):
        at = self.now - 5000
        self.assertTrue(watch_progress.save("ana", [seen(1, at), seen(2, at + 1), seen(1, at - 1, season=0)]))
        self.assertTrue(watch_progress.save("ana", [seen(1, at - 100, currentTime=5), seen(2, at + 50, currentTime=700, next=None)]))
        items = self.items()
        self.assertEqual([(item["season"], item["episode"], item["currentTime"]) for item in items],
                         [(1, 2, 700), (1, 1, 600.5), (0, 1, 600.5)])
        self.assertIsNone(items[0]["next"])
        self.assertEqual(items[1]["next"], {"season": 1, "episode": 2, "name": "Otro"})
        self.assertEqual((items[1]["id"], items[1]["media"], items[1]["audioLang"]), (7, "tv", "es-MX"))
        self.assertEqual(self.items("luis"), [])

    def test_clearing_reaches_the_other_devices_and_keeps_what_comes_after(self):
        watch_progress.save("ana", [seen(1, self.now - 9000), seen(2, self.now - 1000)])
        self.assertTrue(watch_progress.clear("ana", self.now - 5000))
        self.assertEqual([item["episode"] for item in self.items()], [2])
        # Otro equipo que no se enteró del borrado manda lo viejo.
        watch_progress.save("ana", [seen(1, self.now - 9000)])
        self.assertEqual([item["episode"] for item in self.items()], [2])
        self.assertEqual(watch_progress.listing("ana")["cleared_at"], self.now - 5000)
        self.assertFalse(watch_progress.clear("ana", "todo"))

    def test_rejects_junk_and_limits_each_account(self):
        future = seen(1, self.now + 10 ** 9, poster="javascript:alert(1)", title="  a\n b " + "x" * 500,
                      currentTime=float("nan"), duration="mucho")
        self.assertTrue(watch_progress.save("ana", [future, "x", {"id": "abc"}, seen(3, 0), {**seen(2, self.now), "id": -4}]))
        [item] = self.items()
        self.assertLessEqual(item["updatedAt"], int(time.time() * 1000))
        self.assertEqual((item["poster"], item["currentTime"], item["duration"]), ("", 0, 0))
        self.assertEqual(len(item["title"]), 120)
        self.assertFalse(watch_progress.save("ana", {"id": 1}))
        self.assertFalse(watch_progress.save("ana", [seen(1, 1)] * (watch_progress.MAX_BATCH + 1)))
        with patch.object(watch_progress, "MAX_ENTRIES", 3):
            watch_progress.save("ana", [seen(number, self.now - 100 + number) for number in range(1, 9)])
        self.assertEqual(len(self.items()), 3)

    def test_only_for_a_signed_in_account(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def ask(method, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
            conn.request(method, "/api/progress", json.dumps(body) if body is not None else None,
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            answer = response.status, json.loads(response.read()), response.getheader("Cache-Control")
            conn.close()
            return answer

        with patch.object(server.Handler, "_scrape_reject", return_value=False), \
                patch.object(server.Handler, "log_message"):
            with patch.object(server.Handler, "_session_user", return_value=None):
                self.assertEqual(ask("GET")[0], 401)
                self.assertEqual(ask("POST", {"items": []})[0], 401)
            with patch.object(server.Handler, "_session_user", return_value={"id": "ana"}):
                self.assertEqual(ask("POST", {"items": [seen(1, self.now)]})[0], 200)
                status, data, cache = ask("GET")
                self.assertEqual((status, data["items"][0]["episode"]), (200, 1))
                self.assertIn("no-store", cache)
                self.assertEqual(ask("POST", {"clear": self.now})[0], 200)
                self.assertEqual(ask("GET")[1]["items"], [])
                self.assertEqual(ask("POST", {"items": "x"})[0], 400)


class PausedPlaybackTests(TestCase):
    def test_a_paused_movie_keeps_its_permission_and_a_live_channel_does_not(self):
        def entry(kind, cast=False):
            return type("Entry", (), {"kind": kind, "cast": cast})()

        self.assertGreaterEqual(playback_access._idle_seconds(entry("vod")), 2 * 3600)
        self.assertLess(playback_access._idle_seconds(entry("vod")), playback_access.MAX_AGE_SECONDS)
        self.assertEqual(playback_access._idle_seconds(entry("live")), 15 * 60)
        self.assertEqual(playback_access._idle_seconds(entry("vod", cast=True)), 3600)
