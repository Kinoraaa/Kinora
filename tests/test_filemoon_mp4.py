"""FileMoon: variante MP4 del manifiesto (`/hls2/` → `/download/`)."""
from unittest import TestCase
from unittest.mock import patch

from streams.providers import hosters

HLS = (
    "https://edge1-frankfurt-sprintcdn.example.com/hls2/10/12047/abc_x/master.m3u8"
    "?t=TOKEN&s=1&e=10800&f=602"
)


class FilemoonMp4Tests(TestCase):
    def test_conversion_keeps_the_token(self):
        mp4 = hosters.filemoon_mp4(HLS)
        self.assertTrue(mp4.startswith("https://edge1-frankfurt-sprintcdn.example.com/download/"))
        self.assertTrue(mp4.split("?")[0].endswith("/master.mp4"))
        self.assertIn("?t=TOKEN&s=1&e=10800&f=602", mp4)

    def test_only_manifests_of_that_family_convert(self):
        self.assertEqual(hosters.filemoon_mp4("https://cdn.example.com/a/master.m3u8"), "")
        self.assertEqual(hosters.filemoon_mp4("https://cdn.example.com/hls2/a/b.mp4"), "")

    def test_mp4_is_added_last_when_the_cdn_serves_it(self):
        with patch.object(hosters, "_filemoon_api", return_value=[HLS]), \
                patch.object(hosters, "_filemoon_mp4_ok", return_value=True):
            streams = hosters.resolve_filemoon("https://filemoon.sx/e/abc123")
        self.assertEqual(streams[0], HLS)
        self.assertEqual(len(streams), 2)
        self.assertTrue(streams[1].split("?")[0].endswith("master.mp4"))

    def test_mp4_is_skipped_when_the_cdn_says_403(self):
        # SprintCDN rechaza /download/ (dic-2026): el manifiesto queda solo.
        with patch.object(hosters, "_filemoon_api", return_value=[HLS]), \
                patch.object(hosters, "_filemoon_mp4_ok", return_value=False):
            streams = hosters.resolve_filemoon("https://filemoon.sx/e/abc123")
        self.assertEqual(streams, [HLS])
