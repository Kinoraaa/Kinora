import unittest
from unittest.mock import patch

from streams import registry
from streams.providers import hosters, retrotve
from streams.title_match import TitleVariants

SEARCH = """
<li><article><a href="https://retrotve.com/serie/daria/">Daría</a></article></li>
<li><article><a href="https://retrotve.com/serie/otra/">Otra</a></article></li>
"""
SERIES = """
<table><tr><td><a href="https://retrotve.com/seriestv/daria-1x1/">Cuidado con la Autoestima</a></td></tr>
<tr><td><a href="https://retrotve.com/seriestv/daria-1x2/">La Invitación</a></td></tr></table>
"""
EPISODE = """
<ul class="TPlayerNv"><li>Sendvid</li><li>Yourupload</li><li>MEGA</li></ul>
<div class="TPlayerTb Current"><iframe src="https://retrotve.com/?trembed=0&#038;trid=7397&trtype=2"></iframe></div>
<div class="TPlayerTb">&lt;iframe src=&quot;https://retrotve.com/?trembed=1&amp;#038;trid=7397&amp;trtype=2&quot;&gt;&lt;/iframe&gt;</div>
"""
TREMBED_SENDVID = """
<div class="Video"><iframe width="560" height="315" src="//sendvid.com/embed/fmvxfd3o" frameborder="0"></iframe></div>
"""
TREMBED_YOURUPLOAD = """
<div class="Video"><iframe src="https://www.yourupload.com/embed/8ifpgM8UbAGq"></iframe></div>
"""
SENDVID_HTML = """
<meta property="og:video" content="https://videos2.sendvid.com/63/5c/fmvxfd3o.mp4?validfrom=1&validto=2&hash=x">
<video><source src="https://videos2.sendvid.com/63/5c/fmvxfd3o.mp4?validfrom=1&validto=2&hash=x" type="video/mp4"></video>
"""
YOURUPLOAD_HTML = """
<meta property="og:video" content="https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4">
<script>var jwplayerOptions = {file: 'https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4'};</script>
"""


class RetroTVEProviderTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict("os.environ", {"KINORA_RETROTVE_VOD_ENABLED": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_daria_1997_episode_uses_series_path_and_sendvid(self):
        pages = {
            "https://retrotve.com/?s=Daria": SEARCH,
            "https://retrotve.com/serie/daria/": SERIES,
            "https://retrotve.com/seriestv/daria-1x1/": EPISODE,
            "https://retrotve.com/?trembed=0&trid=7397&trtype=2": TREMBED_SENDVID,
            "https://retrotve.com/?trembed=1&trid=7397&trtype=2": TREMBED_YOURUPLOAD,
        }
        calls = []

        def fake_fetch(url, ref=""):
            calls.append(url)
            return pages.get(url, "")

        def fake_hoster(url, referer="https://embed69.org/"):
            if "sendvid.com" in url:
                return ["https://videos2.sendvid.com/63/5c/fmvxfd3o.mp4?validfrom=1&validto=2&hash=x"]
            return []

        def fake_validate(url, *, stream_type="hls", ref="", timeout=6, **kwargs):
            return True, None

        with (
            patch.object(retrotve, "titles_for", return_value=["Daria"]) as titles,
            patch.object(retrotve, "_fetch", side_effect=fake_fetch),
            patch.object(retrotve, "resolve_hoster_url", side_effect=fake_hoster),
            patch.object(retrotve, "_sendvid_placeholder", return_value=False),
            patch.object(retrotve, "validate_stream", side_effect=fake_validate),
        ):
            result = retrotve.RetroTVEProvider().resolve_tv("2131", 1, 1)

        titles.assert_called_with("2131", is_tv=True)
        self.assertEqual(result["error"], None)
        self.assertEqual(result["provider"], "retrotve")
        self.assertEqual(result["stream_url"], "https://videos2.sendvid.com/63/5c/fmvxfd3o.mp4?validfrom=1&validto=2&hash=x")
        self.assertEqual(result["stream_type"], "mp4")
        self.assertEqual(result["ref_url"], "https://sendvid.com/embed/fmvxfd3o")
        self.assertIn("https://retrotve.com/seriestv/daria-1x1/", calls)
        self.assertIn("https://retrotve.com/?trembed=1&trid=7397&trtype=2", calls)

    def test_falls_back_to_yourupload_when_sendvid_fails_validation(self):
        pages = {
            "https://retrotve.com/?s=Daria": SEARCH,
            "https://retrotve.com/serie/daria/": SERIES,
            "https://retrotve.com/seriestv/daria-1x1/": EPISODE,
            "https://retrotve.com/?trembed=0&trid=7397&trtype=2": TREMBED_SENDVID,
            "https://retrotve.com/?trembed=1&trid=7397&trtype=2": TREMBED_YOURUPLOAD,
        }

        def fake_hoster(url, referer="https://embed69.org/"):
            if "sendvid.com" in url:
                return ["https://videos2.sendvid.com/63/5c/fmvxfd3o.mp4?validfrom=1&validto=2&hash=x"]
            if "yourupload.com" in url:
                return ["https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4"]
            return []

        def fake_validate(url, *, stream_type="hls", ref="", timeout=6, **kwargs):
            if "vidcache" in url:
                return (ref == "https://www.yourupload.com/embed/8ifpgM8UbAGq"), None
            return False, "ProviderDown"

        with (
            patch.object(retrotve, "titles_for", return_value=["Daria"]),
            patch.object(retrotve, "_fetch", side_effect=lambda url, ref="": pages.get(url, "")),
            patch.object(retrotve, "resolve_hoster_url", side_effect=fake_hoster),
            patch.object(retrotve, "_sendvid_placeholder", return_value=False),
            patch.object(retrotve, "validate_stream", side_effect=fake_validate),
        ):
            result = retrotve.RetroTVEProvider().resolve_tv("2131", 1, 1)

        self.assertEqual(result["stream_url"], "https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4")
        self.assertEqual(result["ref_url"], "https://www.yourupload.com/embed/8ifpgM8UbAGq")

    def test_skips_sendvid_placeholder_and_falls_back_to_yourupload(self):
        pages = {
            "https://retrotve.com/?s=Daria": SEARCH,
            "https://retrotve.com/serie/daria/": SERIES,
            "https://retrotve.com/seriestv/daria-1x1/": EPISODE,
            "https://retrotve.com/?trembed=0&trid=7397&trtype=2": TREMBED_SENDVID,
            "https://retrotve.com/?trembed=1&trid=7397&trtype=2": TREMBED_YOURUPLOAD,
        }

        def fake_hoster(url, referer="https://embed69.org/"):
            if "sendvid.com" in url:
                return ["https://videos2.sendvid.com/05/06/1717rrke.mp4?validfrom=1&validto=2&rate=200k&hash=x"]
            if "yourupload.com" in url:
                return ["https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4"]
            return []

        with (
            patch.object(retrotve, "titles_for", return_value=["Daria"]),
            patch.object(retrotve, "_fetch", side_effect=lambda url, ref="": pages.get(url, "")),
            patch.object(retrotve, "resolve_hoster_url", side_effect=fake_hoster),
            patch.object(retrotve, "_sendvid_placeholder", side_effect=lambda url, embed: "sendvid.com" in url),
            patch.object(retrotve, "validate_stream", return_value=(True, None)),
        ):
            result = retrotve.RetroTVEProvider().resolve_tv("2131", 1, 1)

        self.assertEqual(result["error"], None)
        self.assertEqual(result["stream_url"], "https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4")
        self.assertEqual(result["ref_url"], "https://www.yourupload.com/embed/8ifpgM8UbAGq")

    def test_sendvid_placeholder_probe_detects_small_mp4(self):
        class FakeResponse:
            status_code = 206
            headers = {"Content-Range": "bytes 0-1023/36789"}

            def close(self):
                pass

        with patch("curl_cffi.requests.get", return_value=FakeResponse()) as get:
            placeholder = retrotve._sendvid_placeholder(
                "https://videos2.sendvid.com/05/06/1717rrke.mp4?hash=x",
                "https://sendvid.com/embed/1717rrke",
            )
        self.assertTrue(placeholder)
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=0-1023")

        class FullResponse(FakeResponse):
            headers = {"Content-Range": "bytes 0-1023/95637101"}

        with patch("curl_cffi.requests.get", return_value=FullResponse()):
            self.assertFalse(
                retrotve._sendvid_placeholder(
                    "https://videos2.sendvid.com/05/06/1717rrke.mp4?hash=x",
                    "https://sendvid.com/embed/1717rrke",
                )
            )

    def test_rejects_another_version_of_the_same_title(self):
        search = '<a href="https://retrotve.com/pelicula/dracula/">Drácula</a>'
        page = '<span class="Date AAIco-date_range">1974</span>'
        with patch.object(retrotve, "_fetch", side_effect=lambda url, ref="": search if "?s=" in url else page):
            for year, found in ((1974, True), (1973, True), (1992, False), (None, True)):
                got = retrotve._search_page(TitleVariants(["Dracula"], year=year), is_tv=False)
                self.assertEqual(got, ("https://retrotve.com/pelicula/dracula/", page) if found else None, year)

    def test_episode_links_written_with_season_and_episode_words(self):
        base = "https://retrotve.com/seriestv/inuyasha-temporada"
        html = "".join(f'<a href="{base}{s}-episodio{e}/">x</a>' for s, e in ((11, 1), (1, 12), (1, 1), (1, 2)))
        with patch.object(retrotve, "_fetch", return_value=""):
            for episode in (1, 2, 12):
                self.assertEqual(
                    retrotve._episode_url("https://retrotve.com/serie/inuyasha/", html, 1, episode),
                    f"{base}1-episodio{episode}/",
                )
            self.assertIsNone(retrotve._episode_url("https://retrotve.com/serie/inuyasha/", html, 2, 1))

    def test_disabled_and_missing_title(self):
        with patch.dict("os.environ", {"KINORA_RETROTVE_VOD_ENABLED": "0"}):
            disabled = retrotve.RetroTVEProvider().resolve_tv("2131", 1, 1)
        self.assertEqual(disabled["error"], "retrotve_disabled")
        with patch.object(retrotve, "titles_for", return_value=[]):
            missing = retrotve.RetroTVEProvider().resolve_movie("2131")
        self.assertEqual(missing["error"], "retrotve_needs_title")

    def test_provider_is_registered_for_latino_chain(self):
        self.assertIn("retrotve", registry.chain_for_lang("es-MX"))
        self.assertEqual(registry._ids_for_provider("retrotve", "2131", None), ["2131"])
        self.assertEqual(registry.get_provider("retrotve").name, "retrotve")


class RetroTVEHosterTests(unittest.TestCase):
    def test_sendvid_extracts_signed_mp4(self):
        with patch.object(hosters, "_get", return_value=SENDVID_HTML):
            streams = hosters.resolve_hoster_url(
                "https://sendvid.com/embed/fmvxfd3o", referer="https://retrotve.com/"
            )
        self.assertEqual(
            streams,
            ["https://videos2.sendvid.com/63/5c/fmvxfd3o.mp4?validfrom=1&validto=2&hash=x"],
        )

    def test_yourupload_ignores_novideo_placeholder(self):
        html = YOURUPLOAD_HTML.replace(
            "https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4",
            "/embed/novideo.mp4",
        )
        with patch.object(hosters, "_get", return_value=html):
            streams = hosters.resolve_hoster_url(
                "https://www.yourupload.com/embed/c6A22e0VdPy8", referer="https://retrotve.com/"
            )
        self.assertEqual(streams, [])

    def test_yourupload_extracts_og_video_and_file(self):
        with patch.object(hosters, "_get", return_value=YOURUPLOAD_HTML):
            streams = hosters.resolve_hoster_url(
                "https://www.yourupload.com/embed/8ifpgM8UbAGq", referer="https://retrotve.com/"
            )
        self.assertEqual(streams, ["https://vidcache.net:8161/a202612238HRDBBdLjGL/video.mp4"])
        self.assertEqual(hosters._host_family("https://www.yourupload.com/embed/x"), "yourupload")
        self.assertEqual(hosters._host_family("https://sendvid.com/embed/x"), "sendvid")
        from streams import hls_local

        self.assertTrue(hls_local._host_allowed("videos2.sendvid.com"))
        self.assertTrue(hls_local._host_allowed("s207.vidcache.net"))


if __name__ == "__main__":
    unittest.main()
