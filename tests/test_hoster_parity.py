"""Paridad con MoonGetter: Hexload, Savefiles, Mixdrop y mirrors nuevos."""
import unittest
from unittest.mock import MagicMock, patch

from streams import host_headers
from streams.providers import hosters
from streams.validate import is_extensionless_mp4


class FamilyTests(unittest.TestCase):
    def test_new_mirrors_are_routed(self):
        for url, family in (
            ("https://strtape.tech/e/abc", "streamtape"),
            ("https://tapewithadblock.org/e/abc", "streamtape"),
            ("https://mxdrop.to/e/abc", "mixdrop"),
            ("https://miixdrop.net/e/abc", "mixdrop"),
            ("https://md3b0j6hj.com/e/abc", "mixdrop"),
            ("https://savefiles.com/e/abc", "savefiles"),
            ("https://streamhls.to/e/abc", "savefiles"),
            ("https://hexload.com/embed-abc", "hexload"),
            ("https://hexupload.net/embed-abc.html", "hexload"),
        ):
            self.assertEqual(hosters._host_family(url), family, url)

    def test_extensionless_mp4_hosts_are_detected(self):
        self.assertTrue(is_extensionless_mp4("https://pv1045gq.cloudatacdn.com/u5kj/abc~def"))
        self.assertTrue(is_extensionless_mp4("https://streamtape.com/get_video?id=abc"))
        self.assertFalse(is_extensionless_mp4("https://cdn.example.test/hls/master.m3u8"))


class MixdropTests(unittest.TestCase):
    def setUp(self):
        host_headers.clear()

    def tearDown(self):
        host_headers.clear()

    def test_uses_mirror_origin_and_remembers_headers(self):
        html = '<script>MDCore.wurl="//gfve4dog1.mxcontent.net/v2/code.mp4?s=1";</script>'
        with patch.object(hosters, "_get", return_value=html) as fetch:
            streams = hosters.resolve_mixdrop("https://mxdrop.to/e/code")
        self.assertEqual(streams, ["https://gfve4dog1.mxcontent.net/v2/code.mp4?s=1"])
        self.assertEqual(fetch.call_args.args[1], "https://mxdrop.to/")
        headers = host_headers.headers_for(streams[0])
        self.assertEqual(headers["Referer"], "https://mxdrop.to/")
        self.assertEqual(headers["Origin"], "https://mxdrop.to")

    def test_parked_mirror_scripts_are_discarded(self):
        html = '<script src="https://assets.abovedomains.com/javascript/forsale.min.js?d=mixdrop.is"></script>'
        with patch.object(hosters, "_get", return_value=html):
            self.assertEqual(hosters.resolve_mixdrop("https://mixdrop.is/e/code"), [])


class HexloadTests(unittest.TestCase):
    def setUp(self):
        host_headers.clear()

    def tearDown(self):
        host_headers.clear()

    def test_posts_embed_data_and_reads_result_url(self):
        page = (
            "<script>x({type: 'POST', url: 'https://hexload.com/download', "
            "data: {op: 'download3', id: \"abc123\", ajax: '1', method_free: '1', dataType: \"json\"}});</script>"
        )
        response = MagicMock(status_code=200, text="")
        response.json.return_value = {
            "msg": "OK",
            "result": {"url": "https://cdn.example.test/d/abc/video.mp4"},
        }
        with patch.object(hosters, "_get", return_value=page), patch.object(
            hosters.http_client, "post", return_value=response
        ) as post:
            streams = hosters.resolve_hexload("https://hexload.com/embed-abc123")
        self.assertEqual(streams, ["https://cdn.example.test/d/abc/video.mp4"])
        self.assertEqual(post.call_args.args[0], "https://hexload.com/download")
        self.assertEqual(post.call_args.kwargs["data"]["op"], "download3")
        self.assertEqual(post.call_args.kwargs["data"]["id"], "abc123")
        self.assertEqual(host_headers.headers_for(streams[0])["Referer"], "https://hexload.com/embed-abc123")


class SavefilesTests(unittest.TestCase):
    def setUp(self):
        host_headers.clear()

    def tearDown(self):
        host_headers.clear()

    def test_post_embed_reads_sources_src(self):
        html = (
            '<script>var player = videojs("vjsplayer",{sources: [{src: '
            '"https://s4.savefiles.com/hls2/01/00575/,abc_n,.urlset/master.m3u8?t=x&amp;s=1", '
            'type: "application/x-mpegURL"}]});</script>'
        )
        response = MagicMock(status_code=200, text=html)
        with patch.object(hosters.http_client, "post", return_value=response) as post:
            streams = hosters.resolve_savefiles("https://savefiles.com/e/5vfkaad8pgzw", "https://latanime.org/")
        self.assertEqual(
            streams, ["https://s4.savefiles.com/hls2/01/00575/,abc_n,.urlset/master.m3u8?t=x&s=1"]
        )
        self.assertEqual(post.call_args.kwargs["headers"]["Referer"], "https://savefiles.com/e/5vfkaad8pgzw")
        self.assertEqual(post.call_args.args[0], "https://savefiles.com/dl")
        self.assertEqual(post.call_args.kwargs["data"]["op"], "embed")
        self.assertEqual(post.call_args.kwargs["data"]["file_code"], "5vfkaad8pgzw")
        self.assertEqual(host_headers.headers_for(streams[0])["Referer"], "https://savefiles.com/dl")

    def test_streamhls_uses_savefiles_dispatch(self):
        with patch.object(hosters, "resolve_savefiles", return_value=["https://cdn.example.test/a.m3u8"]) as resolve:
            streams = hosters.resolve_hoster_url("https://streamhls.to/e/abc123")
        self.assertEqual(streams, ["https://cdn.example.test/a.m3u8"])
        resolve.assert_called_once()
