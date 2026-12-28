import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from streams import cancel, iframes, registry
from streams.base import BaseProvider, empty_result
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


class ByseEmbedTests(unittest.TestCase):
    URL = "https://bysesukior.com/e/pi1rpfpx8d4y"

    def setUp(self):
        iframes._CHECKED.clear()
        self.addCleanup(iframes._CHECKED.clear)
        # Sin esto, los enlaces «ya comprobados» pasan a las pruebas siguientes.
        self.addCleanup(cancel._contact.set, None)
        self.rules = {}
        self.asked = []

    def _get(self, url, **_):
        self.asked.append(url)
        code = url.split("/videos/")[1].split("/")[0]
        body = self.rules.get(code, {}) if url.endswith("/settings") else {"code": code}
        return SimpleNamespace(status_code=200, text=json.dumps(body))

    def _fallbacks(self, *urls):
        with patch.object(iframes.http_client, "get", side_effect=self._get), \
                patch.dict("os.environ", {"STREAM_IFRAME_FALLBACK": "1"}):
            return iframes.iframe_fallbacks(urls)

    def test_the_owner_rules_decide_what_is_offered(self):
        self.rules = {
            "conanuncios1": {"ads_mode": "2"},
            "sinanuncios1": {"ads_mode": "0", "embed_domain_allowed": ""},
            "otrodominio1": {"ads_mode": "0", "embed_domain_allowed": "otro.example"},
            "solopremium1": {"premium_only": True},
        }
        urls = [f"https://bysesukior.com/e/{code}" for code in self.rules]
        self.assertEqual(self._fallbacks(*urls), [urls[1], urls[0]])

    def test_the_same_video_is_asked_once(self):
        self.assertEqual(self._fallbacks(self.URL), [self.URL])
        asked = len(self.asked)
        self.assertEqual(self._fallbacks(self.URL), [self.URL])
        self.assertEqual((asked, len(self.asked)), (2, 2))

    def test_no_verification_route_is_ever_called(self):
        self._fallbacks(self.URL)
        self.assertTrue(all(url.endswith(("/embed/details", "/embed/settings")) for url in self.asked))

    def test_hosters_note_the_player_without_network(self):
        from streams.providers import hosters

        chain = cancel.Token(embeds=[])
        contact = cancel.watch_contact()
        with patch.dict("os.environ", {"STREAM_BYSE": ""}), \
                patch.object(hosters.http_client, "get") as get, patch.object(hosters.http_client, "post") as post:
            self.assertEqual(hosters.resolve_embeds([self.URL], referer="https://x.example/"), [])
        get.assert_not_called()
        post.assert_not_called()
        self.assertEqual(contact.embeds, [self.URL])
        cancel.set_current(cancel.Token(parent=chain))
        self.addCleanup(cancel.set_current, None)
        cancel.offer_embeds(contact.embeds)
        self.assertEqual(chain.embeds, [self.URL])

    def test_a_page_of_another_title_offers_nothing(self):
        class Provider(BaseProvider):
            name, langs = "x", ("es-MX",)

            def resolve_movie(self, content_id):
                cancel.note_embed(ByseEmbedTests.URL)
                return empty_result("x", error="hoster_empty", ref_url="https://x.example/otra")

        for right, expected in ((True, [self.URL]), (False, [])):
            chain = cancel.Token(embeds=[])
            cancel.set_current(chain)
            self.addCleanup(cancel.set_current, None)
            with patch.object(registry, "get_provider", return_value=Provider()), \
                    patch.object(registry, "_circuit_open", return_value=False), \
                    patch.object(registry, "_title_guard_ok", return_value=right):
                registry._try_one_provider("x", "550", None, False, 1, 1)
            self.assertEqual(chain.embeds, expected)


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

    def test_a_playing_video_keeps_them_only_when_its_audio_is_not_the_wanted_one(self):
        import server

        url = "https://vimeos.net/embed-z0gg359cig75.html"
        for fallback, expected in ((True, [url]), (False, [])):
            payload = server._public_stream_payload({
                "ok": True, "lang_fallback": fallback, "embeds": [url],
                "streams": [{"url": "https://cdn.example.com/a.m3u8", "type": "hls"}],
            }, "")
            self.assertEqual(payload["embeds"], expected)


if __name__ == "__main__":
    unittest.main()
