"""Familias de hosters portadas del resolver de Kino (vidoza, streamvid, …)."""
import base64
from unittest import TestCase
from unittest.mock import patch

from streams import hls_local
from streams.providers import hosters


class PortedHosterFamilyTests(TestCase):
    def test_vidoza_reads_sourcescode_best_quality_first(self):
        html = (
            "<script>sourcesCode : ["
            '{src: "https://cdn.vidoza.net/stream/360/video.mp4", type: "video/mp4", label: "360p"},'
            '{src: "https://cdn.vidoza.net/stream/1080/video.mp4", type: "video/mp4", label: "1080p"}'
            "];</script>"
        )
        with patch.object(hosters, "_get", return_value=html) as fetch:
            streams = hosters.resolve_hoster_url("https://vidoza.net/embed-demo.html")
        self.assertEqual(
            streams,
            [
                "https://cdn.vidoza.net/stream/1080/video.mp4",
                "https://cdn.vidoza.net/stream/360/video.mp4",
            ],
        )
        self.assertEqual(fetch.call_args[0][1], "https://vidoza.net/")

    def test_vidoza_deleted_file_gives_no_streams(self):
        with patch.object(hosters, "_get", return_value="<p>File was deleted</p>"):
            self.assertEqual(hosters.resolve_hoster_url("https://videzz.net/embed-gone.html"), [])

    def test_streamvid_reads_src_inside_the_player(self):
        html = '<script>player.setup({src:"https://cdn.streamvid.net/hls/demo/master.m3u8"});</script>'
        with patch.object(hosters, "_get", return_value=html):
            self.assertEqual(
                hosters.resolve_hoster_url("https://streamvid.net/embed-demo"),
                ["https://cdn.streamvid.net/hls/demo/master.m3u8"],
            )

    def test_streamhide_normalizes_dead_mirrors_and_reads_file(self):
        html = 'sources: [{file:"https://cdn.streamhide.to/hls/demo/master.m3u8", label:"HD"}]'
        # movhide.pro redirige a streamhide.to (el mirror original está muerto)
        with patch.object(hosters, "_get", return_value=html) as fetch:
            streams = hosters.resolve_hoster_url("https://movhide.pro/e/demo")
        self.assertEqual(streams, ["https://cdn.streamhide.to/hls/demo/master.m3u8"])
        self.assertTrue(fetch.call_args[0][0].startswith("https://streamhide.to/"))

    def test_goodstream_reads_file_m3u8_and_keeps_the_pipe_referer(self):
        html = "<script>const player = {file: \"https://cdn.goodstream.one/hls/demo/master.m3u8\"};</script>"
        with patch.object(hosters, "_get", return_value=html) as fetch:
            streams = hosters.resolve_hoster_url("https://goodstream.one/e/demo|https://site.example/watch")
        self.assertEqual(streams, ["https://cdn.goodstream.one/hls/demo/master.m3u8"])
        self.assertEqual(fetch.call_args[0][1], "https://site.example/watch")

    def test_nupload_builds_the_signed_path_from_the_base64_array(self):
        path = "/media/demo.mp4"
        offset = 100
        encoded = [base64.b64encode(str(ord(char) + offset).encode()).decode() for char in path]
        html = (
            'var arr=["' + '","'.join(encoded) + '"];var sesz = "sestoken";'
            "arr.forEach(function add(value){atob(value)});"
            "arr.forEach(function skip(value){out- " + str(offset) + "});"
        )
        with patch.object(hosters, "_get", return_value=html):
            self.assertEqual(
                hosters.resolve_hoster_url("https://nupload.me/e/demo"),
                ["https://nupload.me/media/demo.mp4?s=sestoken"],
            )

    def test_wolfstream_reads_the_file_object(self):
        html = 'var cfg = {file:"https://cdn.wolfstream.tv/hls/demo/master.m3u8"};'
        with patch.object(hosters, "_get", return_value=html):
            self.assertEqual(
                hosters.resolve_hoster_url("https://wolfstream.tv/e/demo"),
                ["https://cdn.wolfstream.tv/hls/demo/master.m3u8"],
            )

    def test_gamovideo_reads_file_with_its_own_referer(self):
        html = '<script>sources: [{file: "https://cdn.gamovideo.com/videos/demo/master.mp4"}];</script>'
        with patch.object(hosters, "_get", return_value=html) as fetch:
            self.assertEqual(
                hosters.resolve_hoster_url("https://gamovideo.com/embed-demo.html"),
                ["https://cdn.gamovideo.com/videos/demo/master.mp4"],
            )
        self.assertEqual(fetch.call_args[0][1], "https://gamovideo.com/")

    def test_vidhide_dead_filelions_mirror_falls_back_to_morencius(self):
        html = 'var cfg = {"hls4": "https://cdn.example/hls4/master.m3u8", "hls2": "https://cdn.example/hls2/master.m3u8"};' + " " * 600
        seen = []

        def fetch(url, referer=""):
            seen.append(url)
            if "morencius.com" in url:
                return html
            return ""

        with patch.object(hosters, "_get", side_effect=fetch):
            streams = hosters.resolve_hoster_url("https://filelions.top/v/y5vpqsraddgm")
        self.assertIn("https://cdn.example/hls4/master.m3u8", streams)
        self.assertTrue(any("morencius.com/embed/y5vpqsraddgm" in url for url in seen))

    def test_hydrax_decodes_base64_player_payload(self):
        payload = base64.b64encode(
            b'{"domain":"cdn.abyss.test","id":"abc123","sources":["sd","hd","fullHd"]}'
        ).decode()
        html = '<script>PLAYER(atob("%s"));</script>' % payload
        with patch.object(hosters, "_get", return_value=html):
            streams = hosters.resolve_hoster_url("https://hydrax.net/e/demo")
        self.assertEqual(
            streams,
            [
                "https://cdn.abyss.test/whwabc123",
                "https://cdn.abyss.test/wwwabc123",
                "https://cdn.abyss.test/abc123",
            ],
        )

    def test_dooodster_is_a_dood_mirror(self):
        self.assertEqual(hosters._host_family("https://dooodster.com/e/hlz96er8ljfl"), "dood")

    def test_vidmoly_reads_sources_and_registers_family(self):
        html = (
            '<script>sources: [{file: "https://prx-1.vmpx.online/hls2/03/01904/demo_n/master.m3u8"}];</script>'
            + " " * 600
        )
        self.assertEqual(hosters._host_family("https://vidmoly.biz/embed-demo.html"), "vidmoly")
        self.assertEqual(hosters._host_family("https://vidmoly.to/e/demo"), "vidmoly")
        with patch.object(hosters, "_get", return_value=html) as fetch:
            streams = hosters.resolve_hoster_url(
                "https://vidmoly.biz/embed-demo.html", "https://embed69.org/"
            )
        self.assertEqual(
            streams,
            ["https://prx-1.vmpx.online/hls2/03/01904/demo_n/master.m3u8"],
        )
        self.assertEqual(fetch.call_args[0][1], "https://embed69.org/")
        self.assertTrue(hls_local._host_allowed("prx-1.vmpx.online"))

    def test_vidmoly_dead_mirror_falls_back_to_biz_embed(self):
        html = '<script>sources: [{file: "https://prx-1.vmpx.online/hls2/demo/master.m3u8"}];</script>' + " " * 600
        seen = []

        def fetch(url, referer=""):
            seen.append(url)
            return html if "vidmoly.biz" in url else ""

        with patch.object(hosters, "_get", side_effect=fetch):
            streams = hosters.resolve_hoster_url("https://vidmoly.to/embed-demo.html")
        self.assertEqual(streams, ["https://prx-1.vmpx.online/hls2/demo/master.m3u8"])
        self.assertTrue(any("vidmoly.biz/embed-demo.html" in url for url in seen))

    def test_ported_hosts_pass_the_proxy_allowlist(self):
        for url in (
            "https://cdn.vidoza.net/stream/1080/video.mp4",
            "https://cdn.streamvid.net/hls/demo/master.m3u8",
            "https://cdn.streamhide.to/hls/demo/master.m3u8",
            "https://cdn.goodstream.one/hls/demo/master.m3u8",
            "https://nupload.me/media/demo.mp4",
            "https://cdn.wolfstream.tv/hls/demo/master.m3u8",
            "https://cdn.gamovideo.com/videos/demo/master.mp4",
        ):
            host = url.split("/")[2]
            self.assertTrue(hls_local._host_allowed(host), host)
