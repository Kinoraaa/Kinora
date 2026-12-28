"""Pomfy (portugués): API por TMDB, servidor Flyfile y archivos a medio procesar."""
import unittest
from unittest.mock import patch

from streams import registry
from streams.providers import pomfy

BASE = "https://streaming-us-4.flyfile.app/hls/tok/"
MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="English",LANGUAGE="en",DEFAULT=YES,URI="audio_eng_1/index.m3u8"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="PT-BR 5.1",LANGUAGE="pt",DEFAULT=NO,URI="audio_por_0/index.m3u8"
#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="POR",LANGUAGE="pt",URI="subtitles/0/index.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=1,AUDIO="aud"
720p/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2,AUDIO="aud"
1080p/index.m3u8
"""
TRACK = "#EXTM3U\n" + "".join(f"#EXTINF:6,\nsegment/{i}.ts\n" for i in range(100)) + "#EXT-X-ENDLIST"


class _Response:
    def __init__(self, status_code=200, text="", data=None):
        self.status_code, self.text, self._data = status_code, text, data

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data

    def close(self):
        pass


class PomfyTests(unittest.TestCase):
    def setUp(self):
        self.calls = {}
        self.page = 'const available=true; const statusToken="a/b+c";'
        self.servers = {"byseUrl": "https://pomfy-cdn.shop/e/x", "flyfileUrl": "https://flyf.lat/embed/COD"}
        self.name = "Serie T2-E3.mkv"
        self.assign = {"url": "https://streaming-us-4.flyfile.app", "token": "tok"}
        self.master = MASTER
        self.broken = ()
        self.slow = ()
        self.status = {}
        patcher = patch.object(pomfy.requests, "get", side_effect=self._get)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _get(self, url, headers=None, **_):
        self.calls[url] = headers or {}
        for part, code in self.status.items():
            if part in url:
                return _Response(code)
        if "/play-token" in url:
            return _Response(data=self.servers)
        if "/public/file/" in url:
            return _Response(data={"name": self.name})
        if "/streaming/assign/" in url:
            return _Response(data=self.assign)
        if url.endswith("master.m3u8"):
            return _Response(text=self.master)
        if url.endswith("index.m3u8"):
            return _Response(text=TRACK)
        if any(part in url for part in self.slow):
            raise pomfy.requests.exceptions.ReadTimeout()
        if "/segment/" in url:
            return _Response(503 if any(track in url for track in self.broken) else 206)
        return _Response(text=self.page)

    def movie(self):
        return pomfy.PomfyProvider().resolve_movie("550")

    def test_movie_goes_from_tmdb_to_the_flyfile_master(self):
        out = self.movie()
        self.assertIsNone(out["error"])
        self.assertEqual(out["stream_url"], BASE + "master.m3u8")
        self.assertEqual((out["stream_type"], out["audio"]), ("hls", "pt-BR"))
        self.assertIn("https://api.pomfy.stream/filme/550", self.calls)
        self.assertIn("https://api.pomfy.stream/api/play-token?t=a%2Fb%2Bc", self.calls)

    def test_flyfile_api_gets_only_the_player_origin(self):
        self.movie()
        assign = self.calls["https://api.flyfile.app/api/streaming/assign/COD"]
        self.assertEqual(assign["Referer"], "https://flyf.lat/")

    def test_series_asks_for_the_episode(self):
        out = pomfy.PomfyProvider().resolve_tv("1399", 2, 3)
        self.assertIsNone(out["error"])
        self.assertIn("https://api.pomfy.stream/serie/1399/2/3", self.calls)

    def test_file_of_another_episode_is_rejected(self):
        self.assertEqual(pomfy.PomfyProvider().resolve_tv("1399", 2, 4)["error"], "pomfy_wrong_episode")

    def test_file_name_without_episode_is_not_a_mismatch(self):
        for name in ("Serie.mkv", "", "Artes3 1080p"):
            self.assertFalse(pomfy._other_episode(name, 1, 1), name)
        self.assertFalse(pomfy._other_episode("Show.S01E02.1080p", 1, 2))
        self.assertTrue(pomfy._other_episode("Show.S01E02.1080p", 1, 3))

    def test_title_only_on_the_captcha_server_has_no_source(self):
        self.servers.pop("flyfileUrl")
        out = self.movie()
        self.assertEqual(out["error"], "pomfy_no_flyfile")
        self.assertIsNone(out["stream_url"])
        self.assertFalse(any("pomfy-cdn" in url for url in self.calls))
        # Es lo normal en 4 de cada 5 títulos: no puede pausar al proveedor.
        self.assertNotIn(
            registry._classify_error(out["error"]),
            (registry.PROVIDER_DOWN, registry.PROVIDER_BLOCKED, registry.PROVIDER_BUSY),
        )

    def test_unavailable_title(self):
        self.page = 'const available=false; const statusToken="x";'
        self.assertEqual(self.movie()["error"], "pomfy_not_found")

    def test_file_without_portuguese_track_is_rejected(self):
        self.master = MASTER.replace('LANGUAGE="pt",DEFAULT=NO', 'LANGUAGE="es",DEFAULT=NO').replace("PT-BR 5.1", "Espanol")
        self.assertEqual(self.movie()["error"], "pomfy_no_dub")
        self.master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n720p/index.m3u8\n"
        self.assertEqual(self.movie()["error"], "pomfy_no_dub")

    def test_half_processed_file_is_rejected(self):
        # Un bloque perdido en cualquier pista, aunque la mitad del vídeo esté bien.
        for track in ("audio_por_0", "1080p", "720p/segment/69.ts", "audio_por_0/segment/99.ts"):
            self.broken = (track,)
            self.assertEqual(self.movie()["error"], "pomfy_incomplete_file", track)

    def test_slow_segment_is_not_a_missing_one(self):
        self.slow = ("720p/segment/",)
        self.assertIsNone(self.movie()["error"])

    def test_hosts_outside_flyfile_are_not_followed(self):
        self.assign["url"] = "https://flyfile.app.evil.test"
        self.assertEqual(self.movie()["error"], "pomfy_no_stream")
        self.servers["flyfileUrl"] = "http://127.0.0.1/embed/x"
        self.assertEqual(self.movie()["error"], "pomfy_page_error")

    def test_site_errors_have_their_own_class(self):
        for code, cls in ((403, registry.PROVIDER_BLOCKED), (502, registry.PROVIDER_DOWN)):
            self.status = {"/filme/": code}
            self.assertEqual(registry._classify_error(self.movie()["error"]), cls)

    def test_needs_tmdb(self):
        self.assertEqual(pomfy.PomfyProvider().resolve_movie("tt0137523")["error"], "pomfy_needs_tmdb")
        self.assertEqual(self.calls, {})

    def test_registered_only_for_portuguese(self):
        self.assertIn("pomfy", registry.chain_for_lang("pt-BR"))
        self.assertLessEqual({lang for lang, chain in registry.CHAINS.items() if "pomfy" in chain}, {"pt", "pt-BR"})
        self.assertEqual(registry.normalize_source("pomfy.my"), "pomfy")


if __name__ == "__main__":
    unittest.main()
