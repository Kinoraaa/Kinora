from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from streams.providers import embed69


def _session(pages):
    sess = MagicMock()
    sess.cookies.copy.return_value = {}
    sess.get.side_effect = lambda url, **_: pages(url)
    return sess


class Embed69MirrorTests(TestCase):
    def test_episode_paths_for_each_mirror(self):
        self.assertEqual(embed69._page_path("tt1305826", 3, 1),
                         "https://embed69.org/f/tt1305826-3x01")
        self.assertEqual(embed69._page_path("tt1305826", 3, 1, embed69._MIRRORS[1]),
                         "https://pelismart.mov/vidurl/tt1305826-3x01/")
        self.assertEqual(embed69._page_path("tt0111161", None, None, embed69._MIRRORS[1]),
                         "https://pelismart.mov/vidurl/tt0111161/")

    def test_blocked_origin_falls_back_to_the_mirror_and_its_referer(self):
        def pages(url):
            if url.startswith("https://embed69.org"):
                return SimpleNamespace(status_code=403, text="error code: 1005")
            return SimpleNamespace(status_code=200, text="<html>dataLink</html>")

        hoster = MagicMock(return_value=["https://cdn.example/master.m3u8"])
        with patch.object(embed69, "_session", return_value=_session(pages)), \
             patch.object(embed69, "_decrypt_embeds", return_value=[("vidhide", "https://morencius.com/embed/x")]), \
             patch.object(embed69, "_resolve_hoster", hoster):
            result = embed69._resolve("tt1305826", 3, 1)
        self.assertEqual(result["stream_url"], "https://cdn.example/master.m3u8")
        self.assertEqual(hoster.call_args.args[-1], "https://pelismart.mov")

    def test_mirror_goes_first_so_the_blocked_origin_is_not_requested(self):
        requested = []

        def pages(url):
            requested.append(url)
            return SimpleNamespace(status_code=200, text="<html>dataLink</html>")

        hoster = MagicMock(return_value=["https://cdn.example/master.m3u8"])
        with patch.object(embed69, "_session", return_value=_session(pages)),              patch.object(embed69, "_decrypt_embeds", return_value=[("vidhide", "https://morencius.com/embed/x")]),              patch.object(embed69, "_resolve_hoster", hoster):
            embed69._resolve("tt1305826", 3, 1)
        self.assertTrue(requested[0].startswith("https://pelismart.mov/"))
        self.assertFalse(any(url.startswith("https://embed69.org") for url in requested))

    def test_missing_everywhere_is_not_found_and_a_block_is_not_hidden(self):
        not_found = SimpleNamespace(status_code=404, text="")
        with patch.object(embed69, "_session", return_value=_session(lambda url: not_found)):
            self.assertEqual(embed69._resolve("tt1", 1, 1)["error"], "embed69_not_found")

        def pages(url):
            if url.startswith("https://embed69.org"):
                return SimpleNamespace(status_code=403, text="")
            return SimpleNamespace(status_code=200, text="<html>sin enlaces</html>")

        with patch.object(embed69, "_session", return_value=_session(pages)):
            self.assertEqual(embed69._resolve("tt1", 1, 1)["error"], "embed69_no_links")
