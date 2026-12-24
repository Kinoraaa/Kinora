import hashlib
import threading
import time
import unittest

from streams import tv_remote

KEY, SECRET = "a" * 64, "b" * 32
ROOM = hashlib.sha256(KEY.encode()).hexdigest()[:32]


def tv(**extra):
    return {"key": KEY, "secret_hash": hashlib.sha256(SECRET.encode()).hexdigest(), "after": 0, "wait": False, **extra}


def phone(*keys, **extra):
    return {"id": ROOM, "secret": SECRET, "keys": [{"key": key} for key in keys], **extra}


class TvRemoteTests(unittest.TestCase):
    def setUp(self):
        tv_remote._ROOMS.clear()

    def test_a_key_reaches_the_waiting_tv_at_once(self):
        tv_remote.poll(tv())
        got = []
        waiting = threading.Thread(target=lambda: got.append(tv_remote.poll(tv(wait=True, title="Dune", playing=True), hold=5)))
        waiting.start()
        time.sleep(0.1)
        begin = time.monotonic()
        code, answer = tv_remote.send(phone("up", "ok"))
        waiting.join(5)
        self.assertLess(time.monotonic() - begin, 1)
        self.assertEqual((code, answer["title"], answer["playing"]), (200, "Dune", True))
        self.assertEqual([item["key"] for item in got[0][1]["keys"]], ["up", "ok"])
        # Ya entregadas: no se repiten.
        self.assertEqual(tv_remote.poll(tv(after=got[0][1]["after"]))[1]["keys"], [])

    def test_the_tv_knows_at_once_that_a_phone_arrived(self):
        tv_remote.poll(tv())
        got = []
        waiting = threading.Thread(target=lambda: got.append(tv_remote.poll(tv(wait=True), hold=5)))
        waiting.start()
        time.sleep(0.1)
        begin = time.monotonic()
        tv_remote.send(phone())
        waiting.join(5)
        self.assertLess(time.monotonic() - begin, 1)
        self.assertEqual((got[0][1]["keys"], got[0][1]["phone"]), ([], 0))

    def test_only_the_paired_phone_can_control(self):
        self.assertEqual(tv_remote.send(phone("ok"))[0], 404)
        tv_remote.poll(tv())
        self.assertEqual(tv_remote.send(phone("ok", secret="c" * 32))[0], 403)
        self.assertEqual(tv_remote.send(phone("ok"))[0], 200)
        # Al desvincular la TV cambia el secreto y se olvida lo pendiente.
        other = hashlib.sha256(b"d" * 32).hexdigest()
        self.assertEqual(tv_remote.poll(tv(secret_hash=other))[1]["keys"], [])
        self.assertEqual(tv_remote.send(phone("ok"))[0], 403)

    def test_only_known_keys_and_short_text(self):
        tv_remote.poll(tv())
        for bad in ([{"key": "eval"}], [{"key": "text"}], ["ok"], [{"key": ["ok"]}], [{"key": "ok"}] * 11, "ok"):
            self.assertEqual(tv_remote.send({"id": ROOM, "secret": SECRET, "keys": bad})[0], 400)
        tv_remote.send({"id": ROOM, "secret": SECRET, "keys": [{"key": "text", "text": "du\nne " + "x" * 500}]})
        text = tv_remote.poll(tv())[1]["keys"][0]["text"]
        self.assertTrue(text.startswith("dune x"))
        self.assertLessEqual(len(text), tv_remote.MAX_TEXT)

    def test_survives_a_server_restart(self):
        tv_remote.poll(tv())
        tv_remote.send(phone("up"))
        after = tv_remote.poll(tv())[1]["after"]
        tv_remote._ROOMS.clear()
        tv_remote.poll(tv(after=after))
        tv_remote.send(phone("down"))
        self.assertEqual([k["key"] for k in tv_remote.poll(tv(after=after))[1]["keys"]], ["down"])

    def test_old_keys_and_replaced_requests_are_dropped(self):
        tv_remote.poll(tv())
        tv_remote.send(phone("ok"))
        room = tv_remote._ROOMS[ROOM]
        room.queue = [(seq, at - 60, key) for seq, at, key in room.queue]
        self.assertEqual(tv_remote.poll(tv())[1]["keys"], [])
        got = []
        waiting = threading.Thread(target=lambda: got.append(tv_remote.poll(tv(after=1, wait=True), hold=5)))
        waiting.start()
        time.sleep(0.1)
        tv_remote.poll(tv(after=1))
        waiting.join(2)
        self.assertTrue(got[0][1]["replaced"])
        self.assertEqual(tv_remote._held, 0)

    def test_bad_requests(self):
        for bad in ({}, tv(key="x"), tv(after="1"), tv(after=-1), tv(after=True), tv(secret_hash=1)):
            self.assertEqual(tv_remote.poll(bad)[0], 400)


if __name__ == "__main__":
    unittest.main()
