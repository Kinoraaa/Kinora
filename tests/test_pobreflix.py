"""Pobreflix (portugués): HTML de watchplay, HLS doblado y cadena pt-BR."""
import time
import unittest
from unittest.mock import patch

from streams import registry
from streams.providers import pobreflix

HLS = "https://vid7102402.hclod.qzz.io/st/_s3_/t05/5920/s1e1/playlist.m3u8?md5=abc&expires=1798490000"


def _player_html(url: str = HLS, audio: str = "Dublado", kind: str = "m3u8") -> str:
    escaped = url.replace("/", "\\/").replace("&", "\\u0026")
    return (
        "<html><body><script>window.MyPlayerAudio=\"%s\";"
        "window.MyPlayerPlayers=[\"%s\"];"
        "createMyPlayer({container:'#tv-player',id:\"tvchannel-episode-1\","
        "url:\"%s\",type:'%s',isLive:false});</script></body></html>"
    ) % (audio, audio, escaped, kind)


class _Response:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text


class PobreflixParseTests(unittest.TestCase):
    def test_parse_player_unescapes_url_and_audio(self):
        player = pobreflix._parse_player(_player_html())
        self.assertEqual(player["url"], HLS)
        self.assertEqual(player["type"], "m3u8")
        self.assertEqual(player["audio"], "Dublado")

    def test_parse_player_supports_single_quotes(self):
        html = "window.MyPlayerAudio='Legendado';createMyPlayer({url:'https://cdn.example.test/a.mp4',type:'mp4'});"
        player = pobreflix._parse_player(html)
        self.assertEqual(player["url"], "https://cdn.example.test/a.mp4")
        self.assertEqual(player["type"], "mp4")
        self.assertEqual(player["audio"], "Legendado")

    def test_parse_player_without_data_is_empty(self):
        self.assertEqual(pobreflix._parse_player("<html></html>"), {"url": "", "type": "", "audio": ""})


class PobreflixResolveTests(unittest.TestCase):
    def test_resolve_movie_returns_dubbed_hls_with_watchplay_referer(self):
        with patch.object(pobreflix.requests, "get", return_value=_Response(200, _player_html())) as get:
            out = pobreflix.PobreflixProvider().resolve_movie("550")
        self.assertEqual(get.call_args.args[0], "https://v2.watchplay.shop/movie/550")
        self.assertIsNone(out["error"])
        self.assertEqual(out["stream_url"], HLS)
        self.assertEqual(out["stream_type"], "hls")
        self.assertEqual(out["candidates"], [HLS])
        self.assertEqual(out["ref_url"], "https://v2.watchplay.shop/")
        self.assertEqual(out["audio"], "pt-BR")

    def test_resolve_tv_uses_tvshow_route(self):
        with patch.object(pobreflix.requests, "get", return_value=_Response(200, _player_html())) as get:
            out = pobreflix.PobreflixProvider().resolve_tv("5920", 1, 2)
        self.assertEqual(get.call_args.args[0], "https://v2.watchplay.shop/tvshow/5920/1/2")
        self.assertEqual(out["stream_url"], HLS)

    def test_legendado_is_the_original_with_subtitles_never_a_dub(self):
        html = _player_html(audio="Legendado")
        with patch.object(pobreflix.requests, "get", return_value=_Response(200, html)):
            out = pobreflix.PobreflixProvider().resolve_movie("550")
        self.assertEqual((out["audio"], out["audio_by_url"]), ("vo", {HLS: "vo"}))
        self.assertEqual((out["subs_lang"], out["lang_fallback"]), ("pt-BR", True))
        self.assertTrue(registry.subtitled_track(out))
        # Espera al doblaje de los demás antes de ofrecerse.
        self.assertGreaterEqual(registry._unverified_hold_seconds("pt-BR"), 8)

    def test_a_later_dub_wins_over_the_faster_legendado(self):
        def run(token, name, *args, **kwargs):
            if name == "dub":
                time.sleep(0.2)
                return {"stream_url": "https://cdn.example/dub.m3u8", "audio": "pt-BR", "error": None, "provider": name}
            return {"stream_url": HLS, "audio": "vo", "error": None, "provider": name}

        with patch.object(registry, "chain_for_lang", return_value=["leg", "dub"]), \
                patch.object(registry, "_lang_mismatch", return_value=False), \
                patch.object(registry, "_ranked_chain", side_effect=lambda chain: chain), \
                patch.object(registry, "_run_provider", side_effect=run):
            out = registry.resolve_with_chain(lang="pt-BR", content_type="movie", content_id="1")
        self.assertEqual(out["provider"], "dub")

    def test_its_cdn_goes_through_the_proxy(self):
        from streams.service import direct_delivery_allowed

        self.assertFalse(direct_delivery_allowed(HLS))

    def test_unknown_audio_is_rejected_for_pt_br(self):
        html = _player_html(audio="English")
        with patch.object(pobreflix.requests, "get", return_value=_Response(200, html)):
            out = pobreflix.PobreflixProvider().resolve_movie("550")
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "pobreflix_no_dub")

    def test_404_maps_to_not_found(self):
        with patch.object(pobreflix.requests, "get", return_value=_Response(404, "not found")):
            out = pobreflix.PobreflixProvider().resolve_movie("9999999")
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "pobreflix_not_found")

    def test_page_without_player_returns_no_stream(self):
        with patch.object(pobreflix.requests, "get", return_value=_Response(200, "<html>sem player</html>")):
            out = pobreflix.PobreflixProvider().resolve_movie("550")
        self.assertEqual(out["error"], "pobreflix_no_stream")

    def test_non_numeric_id_needs_tmdb(self):
        out = pobreflix.PobreflixProvider().resolve_movie("tt0133093")
        self.assertEqual(out["error"], "pobreflix_needs_tmdb")

    def test_mp4_type_is_kept(self):
        html = _player_html(url="https://cdn.example.test/video.mp4", kind="mp4")
        with patch.object(pobreflix.requests, "get", return_value=_Response(200, html)):
            out = pobreflix.PobreflixProvider().resolve_movie("550")
        self.assertEqual(out["stream_type"], "mp4")


class PobreflixRegistryTests(unittest.TestCase):
    def test_provider_is_registered_in_the_portuguese_chain(self):
        from streams import registry

        self.assertEqual(pobreflix.PobreflixProvider.langs, ("pt-BR",))
        self.assertEqual(registry.get_provider("pobreflix").name, "pobreflix")
        chain = registry.chain_for_lang("pt-BR")
        self.assertIn("pobreflix", chain)
        self.assertLess(chain.index("brflix"), chain.index("pobreflix"))
        self.assertEqual(registry.normalize_source("pobreflixz.live"), "pobreflix")
        self.assertEqual(registry.normalize_source("watchplay.shop"), "pobreflix")


if __name__ == "__main__":
    unittest.main()
