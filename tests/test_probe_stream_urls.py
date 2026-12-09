import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tools.stream_scraper import probe_stream_urls as probe

TS = bytes([0x47] + [0] * 187) * 4
PNG_TS = b"\x89PNG\r\n\x1a\n" + b"\0" * 40 + TS

FILES = {
    "/master.m3u8": b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nlow.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=2000000\nhigh.m3u8\n",
    "/high.m3u8": b"#EXTM3U\n" + b"".join(b"#EXTINF:6.0,\nseg%d.ts\n" % i for i in range(300)),
    "/seg0.ts": TS,
    "/decoy.m3u8": b"#EXTM3U\n#EXTINF:4.0,\nseg0.ts\n#EXT-X-ENDLIST\n",
    "/drm.m3u8": b'#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,KEYFORMAT="com.widevine"\n#EXTINF:6,\nseg0.ts\n',
    "/fake.m3u8": b"#EXTM3U\n" + b"".join(b"#EXTINF:6.0,\nimg%d.png\n" % i for i in range(50)),
    "/img0.png": PNG_TS,
    "/ref.m3u8": b"#EXTM3U\n" + b"".join(b"#EXTINF:6.0,\nseg%d.ts\n" % i for i in range(50)),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = FILES.get(self.path)
        if self.path == "/ref.m3u8" and self.headers.get("Referer") != "https://player.example/":
            body = None
        if body is None:
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ProbeStreamUrlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def run_probe(self, path, referer=""):
        return probe.probe({"url": self.base + path, "type": "hls", "referer": referer})

    def test_sniff_media_kinds(self):
        self.assertEqual(probe.sniff_media(TS), "ts")
        self.assertEqual(probe.sniff_media(b"\0\0\0\x18ftypisom"), "fmp4")
        self.assertEqual(probe.sniff_media(PNG_TS), "ts_disfrazado")
        self.assertEqual(probe.sniff_media(b"<html>no</html>"), "html")

    def test_master_follows_best_variant_and_checks_segment(self):
        r = self.run_probe("/master.m3u8")
        self.assertTrue(r["ok"], r)
        self.assertIn("segmento ts", r["why"])
        self.assertIn("30 min", r["why"])

    def test_rejects_decoy_drm_and_disguised_segments(self):
        self.assertEqual(self.run_probe("/decoy.m3u8")["why"], "playlist señuelo")
        self.assertEqual(self.run_probe("/drm.m3u8")["why"], "DRM")
        fake = self.run_probe("/fake.m3u8")
        self.assertFalse(fake["ok"])
        self.assertIn("ts_disfrazado", fake["why"])

    def test_referer_is_sent_when_given(self):
        self.assertFalse(self.run_probe("/ref.m3u8")["ok"])
        self.assertTrue(self.run_probe("/ref.m3u8", "https://player.example/")["ok"])


if __name__ == "__main__":
    unittest.main()
