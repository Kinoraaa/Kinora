import unittest
from unittest.mock import patch

from streams import iframes, registry
from streams.providers import cinecalidad


class EmbedUrlTests(unittest.TestCase):
    def test_only_reviewed_hosters_are_embeddable(self):
        self.assertEqual(iframes.embed_url("https://vimeos.net/embed-z0gg359cig75.html"),
                         "https://vimeos.net/embed-z0gg359cig75.html")
        self.assertEqual(iframes.embed_url("https://bysesukior.com/e/pi1rpfpx8d4y?x=1"),
                         "https://bysesukior.com/e/pi1rpfpx8d4y")
        self.assertEqual(iframes.embed_url("https://filemoon.sx/e/z13fn0d4hsn8"),
                         "https://filemoon.sx/e/z13fn0d4hsn8")
        # dood: anuncios engañosos; http y hosts arbitrarios: nunca.
        self.assertIsNone(iframes.embed_url("https://dooodster.com/e/qfb8pf0co1q3"))
        self.assertIsNone(iframes.embed_url("http://vimeos.net/embed-z0gg359cig75.html"))
        self.assertIsNone(iframes.embed_url("https://evil.example/e/abcdef"))
        self.assertIsNone(iframes.embed_url("https://vimeos.net/embed-<script>.html"))

    def test_alive_signals(self):
        byse = "https://bysesukior.com/e/pi1rpfpx8d4y"
        vimeos = "https://vimeos.net/embed-z0gg359cig75.html"
        self.assertTrue(iframes.is_alive(byse, 200, '{"id":1,"code":"pi1rpfpx8d4y"}'))
        self.assertFalse(iframes.is_alive(byse, 404, '{"error":"video not found"}'))
        self.assertTrue(iframes.is_alive(vimeos, 200, '<input name="file_code" value="z0gg359cig75">'))
        self.assertFalse(iframes.is_alive(vimeos, 200, "<b>File was deleted</b>"))

    def test_fallbacks_rank_vimeos_first_and_drop_dead_videos(self):
        embeds = [
            "https://bysesukior.com/e/pi1rpfpx8d4y",
            "https://dooodster.com/e/qfb8pf0co1q3",
            "https://vimeos.net/embed-z0gg359cig75.html",
            "https://bysesukior.com/e/deadvideo1234",
        ]
        alive = {"https://bysesukior.com/e/pi1rpfpx8d4y", "https://vimeos.net/embed-z0gg359cig75.html"}
        with patch.object(iframes, "_check", side_effect=lambda url, ref: url in alive), \
                patch.dict("os.environ", {"STREAM_IFRAME_FALLBACK": "1"}):
            self.assertEqual(iframes.iframe_fallbacks(embeds), [
                "https://vimeos.net/embed-z0gg359cig75.html",
                "https://bysesukior.com/e/pi1rpfpx8d4y",
            ])

    def test_fallback_is_off_by_default(self):
        with patch.object(iframes, "_check", return_value=True) as check, \
                patch.dict("os.environ", {"STREAM_IFRAME_FALLBACK": ""}):
            self.assertEqual(iframes.iframe_fallbacks(["https://vimeos.net/embed-z0gg359cig75.html"]), [])
        check.assert_not_called()


class ChainTests(unittest.TestCase):
    def test_iframes_are_collected_in_chain_order(self):
        results = {
            "b": {"error": "hoster_empty", "iframes": ["https://vimeos.net/embed-bbbbbbbbbbbb.html"]},
            "a": {"error": "hoster_empty", "iframes": ["https://bysesukior.com/e/aaaaaaaaaaaa"]},
            "c": {"error": "not_in_catalog"},
        }
        urls, first = registry.collect_iframes(["a", "b", "c"], results)
        self.assertEqual(urls, ["https://bysesukior.com/e/aaaaaaaaaaaa", "https://vimeos.net/embed-bbbbbbbbbbbb.html"])
        self.assertEqual(first, "a")

    def test_an_iframe_only_provider_does_not_win_over_a_direct_stream(self):
        direct = {"stream_url": "https://cdn.example/master.m3u8", "candidates": [], "error": None,
                  "provider": "fast", "validated": True}
        iframe_only = {"stream_url": None, "error": "hoster_empty", "provider": "slow",
                       "iframes": ["https://vimeos.net/embed-z0gg359cig75.html"]}

        def run(token, name, *args, **kwargs):
            return dict(iframe_only if name == "slow" else direct)

        with patch.object(registry, "chain_for_lang", return_value=["slow", "fast"]), \
                patch.object(registry, "_ranked_chain", side_effect=lambda chain: chain), \
                patch.object(registry, "_run_provider", side_effect=run):
            out = registry.resolve_with_chain(lang="es-MX", content_type="movie", content_id="1")
        self.assertEqual(out["provider"], "fast")
        self.assertNotIn("iframes", out)

    def test_iframe_is_returned_when_nobody_has_a_direct_stream(self):
        iframe_only = {"stream_url": None, "error": "hoster_empty", "provider": "slow",
                       "iframes": ["https://vimeos.net/embed-z0gg359cig75.html"]}
        with patch.object(registry, "chain_for_lang", return_value=["slow", "none"]), \
                patch.object(registry, "_ranked_chain", side_effect=lambda chain: chain), \
                patch.object(registry, "_run_provider",
                             side_effect=lambda token, name, *a, **k: dict(iframe_only) if name == "slow"
                             else {"stream_url": None, "error": "not_in_catalog", "provider": name}):
            out = registry.resolve_with_chain(lang="es-MX", content_type="movie", content_id="1")
        self.assertEqual(out["iframes"], ["https://vimeos.net/embed-z0gg359cig75.html"])
        self.assertTrue(out["error"])


class CineCalidadTvTests(unittest.TestCase):
    def test_episode_url_comes_from_the_series_page(self):
        page = (
            '<a href="https://www.cinecalidad.am/ver-el-episodio/futurama-1x1/">1</a>'
            '<a href="https://www.cinecalidad.am/ver-el-episodio/futurama-2x12/">12</a>'
            '<a href="https://www.cinecalidad.am/ver-el-episodio/futurama-2x1/">1</a>'
        )
        self.assertEqual(cinecalidad.episode_url(page, 2, 1),
                         "https://www.cinecalidad.am/ver-el-episodio/futurama-2x1/")
        self.assertIsNone(cinecalidad.episode_url(page, 3, 1))

    def test_series_are_no_longer_skipped(self):
        self.assertNotIn("cinecalidad", registry._MOVIE_ONLY_PROVIDERS)


class PublicPayloadTests(unittest.TestCase):
    def test_only_canonical_embeds_reach_the_browser(self):
        import server

        payload = server._public_stream_payload({
            "ok": False, "error": "no_stream", "streams": [],
            "embeds": ["https://vimeos.net/embed-z0gg359cig75.html", "https://evil.example/e/abcdef"],
        }, "")
        self.assertEqual(payload["embeds"], ["https://vimeos.net/embed-z0gg359cig75.html"])


if __name__ == "__main__":
    unittest.main()
