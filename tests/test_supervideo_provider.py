"""SuperVideo / SuperPlayer: resolvedor dedicado para supervideo.cc y superplayer.ws."""
import unittest
from unittest.mock import Mock, patch

from streams import hls_local
from streams.providers import hosters, supervideo
from streams.providers.playlatinsrc_core import stream_resolver as playlatin
from streams.referers import referer_for

MASTER = "https://srv5.supercdn.ws/hls2/02/00054/g6ufji02yune_n/master.m3u8?t=abc123&s=1&e=14400"
LEGACY = "https://r1.dropcdn.io/hls2/01/00016/ub4ebshac3pe_o/master.m3u8?t=legacy&s=2"
PAGE = (
    '<script>jwplayer("vplayer").setup({sources:[{file:"%s"}],'
    'image:"https://img.supercdn.ws/9ea80db77bf8_xt.jpg",'
    'title:"WorldSBK 2026 Season Review"});</script>' % MASTER.replace("&", "&amp;")
)
PACKED = (
    "<script>eval(function(p,a,c,k,e,d){while(c--)if(k[c])p=p.replace(new RegExp('\\\\b'+c.toString(a)+'\\\\b','g'),k[c]);return p}"
    "('0(\"1\").2({3:[{4:\"5\"}]});',6,6,'jwplayer|vplayer|setup|sources|file|https://srv5.supercdn.ws/hls2/02/00054/g6ufji02yune_n/master.m3u8?t=packed'.split('|'),0,{}))</script>"
)


class ParseTests(unittest.TestCase):
    def tearDown(self):
        from streams import host_headers

        host_headers.clear()

    def test_reads_master_from_plain_setup_without_the_amp_escape(self):
        streams = supervideo.parse_streams(PAGE, "https://superplayer.ws/e/9ea80db77bf8")
        self.assertEqual(streams, [MASTER])

    def test_reads_master_inside_the_packer(self):
        self.assertEqual(
            supervideo.parse_streams(PACKED, "https://superplayer.ws/e/9ea80db77bf8"),
            [MASTER.replace("t=abc123&s=1&e=14400", "t=packed")],
        )

    def test_old_dropcdn_and_other_cdns(self):
        html = '<script>sources:[{file:"%s"}];</script>' % LEGACY
        self.assertEqual(supervideo.parse_streams(html, "https://superplayer.ws/e/x"), [LEGACY])
        # publicidad o dominios ajenos no cuentan
        html = '<script>src("https://ads.invalid/promo.m3u8");</script>'
        self.assertEqual(supervideo.parse_streams(html), [])

    def test_deleted_file_gives_nothing(self):
        self.assertEqual(supervideo.parse_streams("<p>File Not Found</p>"), [])

    def test_code_and_host_recognition(self):
        for url, code in (
            ("https://superplayer.ws/e/9ea80db77bf8", "9ea80db77bf8"),
            ("https://supervideo.cc/e/9ea80db77bf8", "9ea80db77bf8"),
            ("https://supervideo.cc/9ea80db77bf8", "9ea80db77bf8"),
            ("https://superplayer.ws/embed-9ea80db77bf8.html", "9ea80db77bf8"),
        ):
            self.assertEqual(supervideo.code_from_url(url), code, url)
        self.assertTrue(supervideo.is_supervideo_url("https://superplayer.ws/e/9ea80db77bf8"))
        self.assertTrue(supervideo.is_supervideo_url("https://supervideo.cc/e/9ea80db77bf8"))
        self.assertFalse(supervideo.is_supervideo_url("https://notsuperplayer.ws/e/9ea80db77bf8"))
        self.assertEqual(hosters._host_family("https://superplayer.ws/e/9ea80db77bf8"), "supervideo")
        self.assertEqual(hosters._host_family("https://supervideo.cc/e/9ea80db77bf8"), "supervideo")
        self.assertEqual(hosters._host_family("https://notsupervideo.cc/e/x"), "generic")


class ResolveTests(unittest.TestCase):
    def tearDown(self):
        from streams import host_headers

        host_headers.clear()

    def test_resolves_the_player_page_and_marks_cdn_referer(self):
        response = Mock(status_code=200, text=PAGE, url="https://superplayer.ws/e/9ea80db77bf8")
        with patch.object(supervideo.http_client, "get", return_value=response) as get:
            streams = hosters.resolve_hoster_url("https://superplayer.ws/e/9ea80db77bf8")
        self.assertEqual(streams, [MASTER])
        self.assertEqual(get.call_args[0][0], "https://superplayer.ws/e/9ea80db77bf8")
        self.assertTrue(hls_local._host_allowed("srv5.supercdn.ws"))
        self.assertEqual(referer_for(MASTER, "https://portal.invalid/"), "https://superplayer.ws/")
        self.assertEqual(hls_local._referer_for("srv5.supercdn.ws"), "https://superplayer.ws/")

    def test_bare_code_opens_the_superplayer_embed(self):
        response = Mock(status_code=200, text=PAGE, url="https://superplayer.ws/e/9ea80db77bf8")
        with patch.object(supervideo.http_client, "get", return_value=response) as get:
            self.assertEqual(supervideo.resolve_supervideo("9ea80db77bf8"), [MASTER])
        self.assertEqual(get.call_args[0][0], "https://superplayer.ws/e/9ea80db77bf8")

    def test_https_error_or_foreign_url_gives_nothing(self):
        response = Mock(status_code=404, text="")
        with patch.object(supervideo.http_client, "get", return_value=response):
            self.assertEqual(supervideo.resolve_supervideo("https://superplayer.ws/e/9ea80db77bf8"), [])
        self.assertEqual(supervideo.resolve_supervideo("https://example.invalid/e/9ea80db77bf8"), [])


class IntegrationTests(unittest.TestCase):
    def tearDown(self):
        from streams import host_headers

        host_headers.clear()

    def test_playlatinsrc_uses_the_supervideo_resolver(self):
        with patch.object(playlatin, "_get_html", return_value=(PAGE, "https://superplayer.ws/e/9ea80db77bf8", 200)), \
             patch.object(playlatin, "_egress_attempts", return_value=[None]):
            got = playlatin._scrape_hoster(
                Mock(), "https://superplayer.ws/e/9ea80db77bf8", "https://playlatinsrc.co/"
            )
        self.assertEqual(got, (MASTER, "hls", "https://superplayer.ws/"))

    def test_devideosrc_accepts_the_new_cdn(self):
        from streams.providers import devideosrc

        self.assertTrue(devideosrc._media_url(MASTER))
        self.assertTrue(devideosrc._media_url(LEGACY))

    def test_the_browser_never_asks_the_cdn_directly(self):
        from streams import service

        self.assertFalse(service.direct_delivery_allowed(MASTER))


if __name__ == "__main__":
    unittest.main()
