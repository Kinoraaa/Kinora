import gzip
import io
import json
import threading
import time
import unittest
from email.message import Message
from unittest.mock import patch

import server
from web.shared_json import SharedJson


def body_of(page):
    return json.loads(gzip.decompress(page[1]))


class SharedJsonTests(unittest.TestCase):
    def test_visits_share_one_build(self):
        built = []

        def build(key):
            built.append(key)
            time.sleep(0.05)
            return {"n": len(built)}

        shared = SharedJson(build)
        pages = []
        visits = [threading.Thread(target=lambda: pages.append(shared.get("es"))) for _ in range(6)]
        for visit in visits:
            visit.start()
        for visit in visits:
            visit.join()
        self.assertEqual(built, ["es"])
        self.assertEqual({page[0] for page in pages}, {pages[0][0]})
        self.assertEqual(body_of(pages[0]), {"n": 1})

    def test_an_old_copy_is_served_while_it_is_renewed(self):
        go = threading.Event()
        built = []

        def build(key):
            if built:
                go.wait(5)
            built.append(key)
            return {"n": len(built)}

        shared = SharedJson(build, ttl=0)
        self.assertEqual(body_of(shared.get("es")), {"n": 1})
        self.assertEqual(body_of(shared.get("es")), {"n": 1})
        go.set()
        deadline = time.monotonic() + 5
        while len(built) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        while shared._renewing and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(body_of((None, shared._pages["es"][2])), {"n": 2})

    def test_a_failed_renewal_keeps_the_copy(self):
        answers = iter([{"n": 1}])
        shared = SharedJson(lambda key: next(answers), ttl=0)
        shared.get("es")
        with patch("builtins.print"):
            self.assertEqual(body_of(shared.get("es")), {"n": 1})
            deadline = time.monotonic() + 5
            while shared._renewing and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(body_of((None, shared._pages["es"][2])), {"n": 1})

    def test_an_empty_answer_is_not_kept(self):
        shared = SharedJson(lambda key: {"categories": []}, keep=lambda data: data["categories"])
        shared.get("es")
        self.assertEqual(shared._pages, {})


class CatalogResponseTests(unittest.TestCase):
    def answer(self, **headers):
        handler = object.__new__(server.Handler)
        handler.headers = Message()
        for name, value in headers.items():
            handler.headers[name.replace("_", "-")] = value
        handler.path = "/api/tv/catalog?language=es"
        handler.command = "GET"
        handler.request_version = "HTTP/1.1"
        handler.requestline = "GET /api/tv/catalog HTTP/1.1"
        handler.wfile = io.BytesIO()
        handler.log_request = lambda *args: None
        page = SharedJson(lambda key: {"categories": [{"id": "ñ"}]}).get("es")
        handler.send_shared_json(*page)
        head, _, body = handler.wfile.getvalue().partition(b"\r\n\r\n")
        return head.decode("latin-1"), body, page

    def test_gzip_plain_and_unchanged(self):
        head, body, page = self.answer(Accept_Encoding="gzip, br")
        self.assertIn(" 200 ", head)
        self.assertIn("Content-Encoding: gzip", head)
        self.assertIn("Cache-Control: private", head)
        self.assertEqual(body, page[1])

        head, body, _ = self.answer()
        self.assertNotIn("Content-Encoding", head)
        self.assertEqual(json.loads(body), {"categories": [{"id": "ñ"}]})

        head, body, _ = self.answer(If_None_Match=f"W/{page[0]}", Accept_Encoding="gzip")
        self.assertIn(" 304 ", head)
        self.assertEqual(body, b"")


if __name__ == "__main__":
    unittest.main()
