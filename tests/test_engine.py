import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

from engine import kinora_engine
from streams import playback_access, tmdb_metadata

TOKEN = "a" * 48
WEB = "https://kinora.com.co"


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.server = kinora_engine.Server(0, TOKEN)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, **headers):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        headers = {key.replace("_", "-"): value for key, value in headers.items() if value is not None}
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        return response, response.read()

    def test_only_kinora_with_the_secret_may_ask(self):
        good = {"Origin": WEB, "X_Kinora_Engine": TOKEN}
        self.assertEqual(self.call("GET", "/status", **good)[0].status, 200)
        for bad in ({"Origin": "https://malo.example"}, {"Origin": None}, {"X_Kinora_Engine": "b" * 48},
                    {"X_Kinora_Engine": None}, {"Host": "malo.example"}, {"Origin": "http://localhost:8000"}):
            with patch("streams.resolve_stream", side_effect=AssertionError("no debe buscar")):
                self.assertEqual(self.call("GET", "/status", **{**good, **bad})[0].status, 403, bad)
                self.assertEqual(self.call("POST", "/resolve", {"id": "1"}, **{**good, **bad})[0].status, 403, bad)
        self.assertEqual(self.call("OPTIONS", "/resolve", Origin=WEB)[0].getheader("Access-Control-Allow-Origin"), WEB)
        self.assertEqual(self.call("OPTIONS", "/resolve", Origin="https://malo.example")[0].status, 403)

    def test_resolve_uses_the_title_sent_by_the_page_and_hides_the_source(self):
        found = {"ok": True, "provider": "cuevana", "lang": "es-MX", "streams": [
            {"url": "https://cdn.example/a.m3u8", "type": "hls", "ref": "https://sitio.example/"},
            {"url": "http://inseguro.example/b.m3u8", "type": "hls"},
        ]}
        self.addCleanup(tmdb_metadata._CACHE.pop, ("movie", "990001"), None)
        with patch("streams.resolve_stream", return_value=found) as resolve:
            response, body = self.call(
                "POST", "/resolve",
                {"id": 990001, "media": "movie", "exclude": ["lamovie"], "meta": {"title": "Duna"}},
                Origin=WEB, X_Kinora_Engine=TOKEN,
            )
        data = json.loads(body)
        self.assertEqual(response.status, 200)
        self.assertEqual(resolve.call_args.kwargs["exclude"], ["lamovie"])
        self.assertEqual(tmdb_metadata.details("990001", "movie"), {"title": "Duna"})
        self.assertEqual(data["used"], ["lamovie", "cuevana"])
        self.assertEqual(len(data["streams"]), 1)
        self.assertNotIn(b"cdn.example", body)
        link = data["streams"][0]["proxy_url"]
        self.assertTrue(link.startswith(f"http://127.0.0.1:{self.port}/api/cast?p="))

        with patch("streams.hls_local._host_ok", return_value=(True, "ok")), \
                patch("streams.hls_local._request_hls", side_effect=lambda handler, *a, **k: handler._json(200, {"url": a[1]})):
            video, sent = self.call("GET", link.split(str(self.port))[1], Origin=WEB)
        self.assertEqual((video.status, json.loads(sent)["url"]), (200, "https://cdn.example/a.m3u8"))
        self.assertEqual(video.getheader("Access-Control-Allow-Origin"), WEB)
        self.assertEqual(self.call("GET", "/api/cast?p=" + "0" * 32 + "&k=0", Origin=WEB)[0].status, 403)

    def test_rejects_malformed_requests(self):
        for body in ([], {"id": "../x"}, {"id": 1, "lang": "zz_zz"}, {"id": 1, "imdb": "x"},
                     {"id": 1, "exclude": ["a b"]}, {"id": 1, "season": "x"}, {"id": 1, "prefer": "A/B"}):
            response, _ = self.call("POST", "/resolve", body, Origin=WEB, X_Kinora_Engine=TOKEN)
            self.assertEqual(response.status, 400, body)

    def test_no_result_is_not_a_grant(self):
        before = len(playback_access._grants)
        out = kinora_engine.public_result({"ok": True, "streams": []}, "http://127.0.0.1:1", None)
        self.assertEqual((out["ok"], out["streams"], out["error"]), (False, [], "not_found"))
        self.assertEqual(len(playback_access._grants), before)


if __name__ == "__main__":
    unittest.main()
