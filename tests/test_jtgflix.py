"""JtgFlix (inglés): backends Cinezo/Punkflix y VidBolt, filtros de audio y registro."""
import unittest
from urllib.parse import parse_qs, urlparse
from unittest.mock import Mock, patch

from streams import hls_local, referers, registry
from streams.providers import jtgflix

PUNK_HLS = "https://media.punkflix.net/s/abc/index.m3u8?t=1&s=2"
PUNK_MASTER = (
    '#EXTM3U\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="English",LANGUAGE="en",DEFAULT=YES,URI="en.m3u8"\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Hindi",LANGUAGE="hi",DEFAULT=NO,URI="hi.m3u8"\n'
    '#EXT-X-STREAM-INF:BANDWIDTH=1,video.m3u8\n'
    "v.m3u8\n"
)
PUNK_MASTER_OTHER = (
    '#EXTM3U\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="French",LANGUAGE="fr",DEFAULT=YES,URI="fr.m3u8"\n'
    '#EXT-X-STREAM-INF:BANDWIDTH=1\n'
    "v.m3u8\n"
)
PUNK_MASTER_UND = (
    '#EXTM3U\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Original",LANGUAGE="und",DEFAULT=YES,URI="und.m3u8"\n'
    '#EXT-X-STREAM-INF:BANDWIDTH=1\n'
    "v.m3u8\n"
)
PUNK_JSON = {
    "title": "Bad Day",
    "quality": {"resolution": "1920x960"},
    "stream": {"hls": PUNK_HLS, "original": PUNK_HLS, "remux": None},
    "audio": [
        {"language": "eng", "default": True, "title": "English"},
        {"language": "hin", "default": False, "title": "Hindi"},
    ],
}
PUNK_JSON_TV_UND = {
    "title": "Winter Is Coming",
    "quality": {"resolution": "1920x1080"},
    "stream": {"hls": PUNK_HLS},
    "audio": [{"language": "und", "default": True}],
}
VB_PAGE = '<script>window.__vbTok="1798643703365.tok123";</script>'
VB_HLS_1080 = "https://api.vidbolt.cymru/p/tok/d/04/movies/92/1515392/v/main/master.m3u8"
VB_HLS_720 = "https://api.vidbolt.cymru/p/tok/d/04/movies/92/1515392/v/main/720.m3u8"
VB_4K = "https://api.vidbolt.cymru/p/tok/d/04/movies/92/1515392/v/4k/master.m3u8"
VB_MASTER = (
    '#EXTM3U\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",LANGUAGE="cs",NAME="Czech",DEFAULT=NO,URI="audio/cs-1/index.m3u8"\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",LANGUAGE="en",NAME="English",DEFAULT=YES,URI="audio/en-1/index.m3u8"\n'
    '#EXT-X-STREAM-INF:BANDWIDTH=1\n'
    "video/1080p/index.m3u8\n"
)
VB_MASTER_OTHER = (
    '#EXTM3U\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",LANGUAGE="es",NAME="Spanish",DEFAULT=YES,URI="audio/es-1/index.m3u8"\n'
    '#EXT-X-STREAM-INF:BANDWIDTH=1\n'
    "video/1080p/index.m3u8\n"
)
VB_RESOLVE = {
    "stream": {
        "server": "orion",
        "sources": [
            {
                "url": VB_HLS_1080,
                "kind": "hls",
                "quality": "Auto",
                "qualities": ["1080p", "720p", "480p"],
                "master": VB_MASTER,
            },
            {
                "url": VB_4K,
                "kind": "hls",
                "quality": "4K",
                "separate": True,
            },
        ],
    }
}


class _Response:
    def __init__(self, status_code=200, text="", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


class CinezoLookupTests(unittest.TestCase):
    def test_movie_english_returns_hls_and_uses_cinezo_referer(self):
        calls = []

        def fake_get(url, headers=None, timeout=None, **kwargs):
            calls.append((url, headers or {}))
            if url.endswith("/movie/1515392.json"):
                return _Response(200, json_data=PUNK_JSON)
            if url == PUNK_HLS:
                return _Response(200, PUNK_MASTER)
            return _Response(404, "")

        with patch.object(jtgflix.http_client, "get", side_effect=fake_get):
            rows, error = jtgflix._cinezo_lookup("1515392", False)
        self.assertIsNone(error)
        self.assertEqual(rows, [{"url": PUNK_HLS, "height": 960, "backend": "cinezo"}])
        self.assertEqual(calls[0][0], "https://punkflix.net/movie/1515392.json")
        self.assertEqual(calls[0][1]["Referer"], "https://player.cinezo.live/")
        self.assertEqual(calls[1][1]["Referer"], "https://player.cinezo.live/")

    def test_rejects_other_language_master(self):
        def fake_get(url, headers=None, timeout=None, **kwargs):
            if url.endswith(".json"):
                return _Response(200, json_data=PUNK_JSON)
            return _Response(200, PUNK_MASTER_OTHER)

        with patch.object(jtgflix.http_client, "get", side_effect=fake_get):
            rows, error = jtgflix._cinezo_lookup("1515392", False)
        self.assertEqual(rows, [])
        self.assertEqual(error, "cinezo_no_en_audio")

    def test_tv_uses_episode_path_and_original_language_for_und(self):
        urls = []

        def fake_get(url, headers=None, timeout=None, **kwargs):
            urls.append(url)
            if url.endswith("/tv/1399/1/1.json"):
                return _Response(200, json_data=PUNK_JSON_TV_UND)
            return _Response(200, PUNK_MASTER_UND)

        with patch.object(jtgflix.http_client, "get", side_effect=fake_get), \
                patch.object(jtgflix, "original_language", return_value="en"):
            rows, error = jtgflix._cinezo_lookup("1399", True, 1, 1)
        self.assertIsNone(error)
        self.assertEqual(rows[0]["url"], PUNK_HLS)
        self.assertEqual(urls[0], "https://punkflix.net/tv/1399/1/1.json")

        with patch.object(jtgflix.http_client, "get", side_effect=fake_get), \
                patch.object(jtgflix, "original_language", return_value="es"):
            rows, error = jtgflix._cinezo_lookup("1399", True, 1, 1)
        self.assertEqual(rows, [])
        self.assertEqual(error, "cinezo_unknown_audio")

    def test_bad_json_and_http_error(self):
        with patch.object(jtgflix.http_client, "get", return_value=_Response(500, "")):
            rows, error = jtgflix._cinezo_lookup("550", False)
        self.assertEqual((rows, error), ([], "cinezo_http_500"))
        with patch.object(jtgflix.http_client, "get", return_value=_Response(200, "no json")):
            rows, error = jtgflix._cinezo_lookup("550", False)
        self.assertEqual((rows, error), ([], "cinezo_bad_json"))


class VidBoltLookupTests(unittest.TestCase):
    def test_movie_flow_sends_token_and_skips_separate_4k(self):
        calls = []
        session = Mock()

        def fake_get(url, headers=None, timeout=None, **kwargs):
            calls.append((url, headers or {}, kwargs.get("session")))
            if url == "https://vidbolt.xyz/movie/1515392":
                return _Response(200, VB_PAGE)
            if url.startswith("https://vidbolt.xyz/api/resolve?"):
                return _Response(200, json_data=VB_RESOLVE)
            return _Response(404, "")

        with patch.object(jtgflix.http_client, "session", return_value=session), \
                patch.object(jtgflix.http_client, "get", side_effect=fake_get):
            rows, error = jtgflix._vidbolt_lookup("1515392", False)
        self.assertIsNone(error)
        self.assertEqual(rows, [{"url": VB_HLS_1080, "height": 1080, "backend": "vidbolt"}])
        self.assertTrue(all(call[2] is session for call in calls))
        page_call, api_call = calls[0], calls[1]
        self.assertEqual(page_call[1]["Referer"], "https://jtgflix.xyz/")
        self.assertEqual(page_call[1]["Sec-Fetch-Dest"], "iframe")
        self.assertEqual(api_call[1]["x-vb-token"], "1798643703365.tok123")
        self.assertEqual(api_call[1]["Origin"], "https://vidbolt.xyz")
        query = parse_qs(urlparse(api_call[0]).query)
        self.assertEqual(query["type"], ["movie"])
        self.assertEqual(query["id"], ["1515392"])
        self.assertEqual(query["hevc"], ["0"])

    def test_tv_query_and_master_fetched_when_absent(self):
        calls = []
        result = {"stream": {"sources": [{"url": VB_HLS_720, "kind": "hls", "quality": "720p"}]}}

        def fake_get(url, headers=None, timeout=None, **kwargs):
            calls.append((url, headers or {}))
            if url == "https://vidbolt.xyz/tv/1399/2/3":
                return _Response(200, VB_PAGE)
            if url.startswith("https://vidbolt.xyz/api/resolve?"):
                return _Response(200, json_data=result)
            if url == VB_HLS_720:
                return _Response(200, VB_MASTER)
            return _Response(404, "")

        with patch.object(jtgflix.http_client, "session", return_value=Mock()), \
                patch.object(jtgflix.http_client, "get", side_effect=fake_get):
            rows, error = jtgflix._vidbolt_lookup("1399", True, 2, 3)
        self.assertIsNone(error)
        self.assertEqual(rows[0]["url"], VB_HLS_720)
        query = parse_qs(urlparse(calls[1][0]).query)
        self.assertEqual(query["type"], ["tv"])
        self.assertEqual(query["season"], ["2"])
        self.assertEqual(query["episode"], ["3"])
        self.assertEqual(calls[2][1]["Referer"], "https://vidbolt.xyz/")

    def test_rejects_other_language_and_missing_token(self):
        def fake_get(url, headers=None, timeout=None, **kwargs):
            if url.endswith("/movie/550"):
                return _Response(200, VB_PAGE)
            if "/api/resolve" in url:
                payload = {"stream": {"sources": [{
                    "url": VB_HLS_1080, "kind": "hls", "quality": "1080p", "master": VB_MASTER_OTHER,
                }]}}
                return _Response(200, json_data=payload)
            return _Response(404, "")

        with patch.object(jtgflix.http_client, "session", return_value=Mock()), \
                patch.object(jtgflix.http_client, "get", side_effect=fake_get):
            rows, error = jtgflix._vidbolt_lookup("550", False)
        self.assertEqual((rows, error), ([], "vidbolt_no_en_hls"))

        with patch.object(jtgflix.http_client, "session", return_value=Mock()), \
                patch.object(jtgflix.http_client, "get", return_value=_Response(200, "<html>no token</html>")):
            rows, error = jtgflix._vidbolt_lookup("550", False)
        self.assertEqual((rows, error), ([], "vidbolt_no_token"))


class VidGoldTests(unittest.TestCase):
    PLAYLIST = "#EXTM3U\n#EXTINF:4,\nhttps://v3.infinix.st/api?d=x&seg=seg0001.png\n"

    def lookup(self, response, original="en"):
        with patch.object(jtgflix.http_client, "get", return_value=response) as get, \
                patch.object(jtgflix, "original_language", return_value=original):
            return jtgflix._vidgold_lookup("1396", True, 2, 5), get

    def test_unlabelled_audio_needs_an_english_original(self):
        (rows, error), get = self.lookup(_Response(200, self.PLAYLIST))
        self.assertIsNone(error)
        self.assertEqual(rows[0]["url"], "https://q.vidgold.vip/pk/tv/1396/2/5/index.m3u8")
        self.assertEqual(get.call_args.kwargs["headers"]["Referer"], "https://player.cinezo.live/")
        self.assertEqual(self.lookup(_Response(200, self.PLAYLIST), "ko")[0], ([], "vidgold_unknown_audio"))

    def test_missing_or_empty(self):
        self.assertEqual(self.lookup(_Response(404, ""))[0], ([], "vidgold_http_404"))
        self.assertEqual(self.lookup(_Response(200, "#EXTM3U\n#EXT-X-ENDLIST"))[0], ([], "vidgold_empty"))


class ResolveTests(unittest.TestCase):
    def setUp(self):
        fake = patch.object(jtgflix, "_vidgold_lookup", return_value=([], "vidgold_http_404"))
        fake.start()
        self.addCleanup(fake.stop)

    def test_combines_sorts_and_contract(self):
        cinezo_rows = [{"url": PUNK_HLS, "height": 1080, "backend": "cinezo"}]
        vidbolt_rows = [
            {"url": VB_HLS_1080, "height": 1080, "backend": "vidbolt"},
            {"url": VB_HLS_720, "height": 720, "backend": "vidbolt"},
        ]
        with patch.object(jtgflix, "_cinezo_lookup", return_value=(cinezo_rows, None)), \
                patch.object(jtgflix, "_vidbolt_lookup", return_value=(vidbolt_rows, None)):
            result = jtgflix._resolve("1515392")
        self.assertIsNone(result["error"])
        self.assertEqual(result["provider"], "jtgflix")
        self.assertEqual(result["ref_url"], "")
        self.assertEqual(result["audio"], "en")
        self.assertEqual(result["stream_headers"], {"Sec-Fetch-Dest": "empty"})
        self.assertEqual(result["stream_type"], "hls")
        self.assertEqual(result["stream_url"], VB_HLS_1080)
        self.assertEqual(result["candidates"], [VB_HLS_1080, PUNK_HLS, VB_HLS_720])
        self.assertEqual(result["audio_by_url"], dict.fromkeys(result["candidates"], "en"))

    def test_tv_passes_episode_and_caps_candidates(self):
        seen = {}

        def fake_vb(tmdb, is_tv, season=1, episode=1):
            seen["vb"] = (tmdb, is_tv, season, episode)
            return ([{"url": f"https://api.vidbolt.cymru/{i}.m3u8", "height": 100 + i,
                      "backend": "vidbolt"} for i in range(12)], None)

        def fake_cinezo(tmdb, is_tv, season=1, episode=1):
            seen["cz"] = (tmdb, is_tv, season, episode)
            return ([{"url": PUNK_HLS, "height": 1080, "backend": "cinezo"}], None)

        with patch.object(jtgflix, "_vidbolt_lookup", side_effect=fake_vb), \
                patch.object(jtgflix, "_cinezo_lookup", side_effect=fake_cinezo):
            result = jtgflix._resolve("1399", is_tv=True, season=2, episode=5)
        self.assertEqual(seen["vb"], ("1399", True, 2, 5))
        self.assertEqual(seen["cz"], ("1399", True, 2, 5))
        self.assertLessEqual(len(result["candidates"]), jtgflix._MAX_CANDIDATES)
        self.assertEqual(result["stream_url"], PUNK_HLS)

    def test_no_stream_and_needs_tmdb(self):
        with patch.object(jtgflix, "_cinezo_lookup", return_value=([], "cinezo_http_403")), \
                patch.object(jtgflix, "_vidbolt_lookup", return_value=([], "vidbolt_no_token")):
            result = jtgflix._resolve("550")
        self.assertIsNone(result["stream_url"])
        self.assertEqual(result["error"], "jtgflix_no_stream")
        self.assertIn("vidbolt:vidbolt_no_token", result["error_detail"])
        result = jtgflix._resolve("tt0137523")
        self.assertEqual(result["error"], "jtgflix_needs_tmdb")

    def test_provider_contract(self):
        provider = jtgflix.JtgflixProvider()
        self.assertEqual(provider.name, "jtgflix")
        self.assertEqual(provider.langs, ("en",))
        with patch.object(jtgflix, "_resolve", return_value={"ok": True}) as fake:
            self.assertEqual(provider.resolve_tv("1399", 1, 2), {"ok": True})
        fake.assert_called_once_with("1399", is_tv=True, season=1, episode=2)


class WiringTests(unittest.TestCase):
    def test_cdn_referers_and_allowlist(self):
        self.assertEqual(
            hls_local._referer_for("media.punkflix.net"), "https://player.cinezo.live/"
        )
        self.assertEqual(hls_local._referer_for("api.vidbolt.cymru"), "https://vidbolt.xyz/")
        self.assertEqual(hls_local._referer_for("img.vidbolt.cymru"), "https://vidbolt.xyz/")
        self.assertTrue(hls_local._host_allowed("media.punkflix.net"))
        self.assertTrue(hls_local._host_allowed("api.vidbolt.cymru"))
        self.assertTrue(hls_local._host_allowed("img.vidbolt.cymru"))
        self.assertEqual(
            referers.referer_for("https://media.punkflix.net/x.m3u8", "https://portal.invalid/"),
            "https://player.cinezo.live/",
        )
        self.assertEqual(
            referers.referer_for("https://img.vidbolt.cymru/seg.jpg", "https://portal.invalid/"),
            "https://vidbolt.xyz/",
        )

    def test_registry_entry(self):
        self.assertIn("jtgflix", registry._en_chain())
        self.assertEqual(registry.normalize_source("jtgflix.xyz"), "jtgflix")
        self.assertIn("jtgflix", registry._ID_BASED_PROVIDERS)
        self.assertIn("jtgflix", registry._ENGLISH_VERIFIED)
        provider = registry.get_provider("jtgflix")
        self.assertIsNotNone(provider)
        self.assertEqual(provider.name, "jtgflix")


if __name__ == "__main__":
    unittest.main()
