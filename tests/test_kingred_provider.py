import threading
import unittest
from unittest.mock import patch

from streams import cancel, registry
from streams.providers import kingred

MOVIE_DOC = {
    "sources": [
        {"idioma": "Latino Con Calidades", "url": "lion::https://filelions.top/embed/abc"},
        {"idioma": "Latino Descarga", "url": "vida::https://pioqthn.com/e/xyz"},
        {"idioma": "Castellano", "url": "https://ok.ru/video/123"},
        {"idioma": "Subtitulado", "url": "https://cdn.example/sub.mp4"},
    ],
}
SERIES_DOC = {
    "temporadas": [
        {"temporada": "1", "capitulo": "1", "sources": [
            {"idioma": "Latino", "url": "wish::https://hanerix.com/e/uno"},
        ]},
        {"temporada": "1", "capitulo": "2", "sources": [
            {"idioma": "Castellano", "url": "https://pioqthn.com/e/dos"},
        ]},
    ],
}


class KingRedProviderTests(unittest.TestCase):
    def setUp(self):
        kingred._token.update(value="", exp=0.0)
        kingred._resolves = threading.BoundedSemaphore(4)
        patcher = patch.dict("os.environ", {"KINORA_KINGRED_VOD_ENABLED": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: kingred._token.update(value="", exp=0.0))

    def test_clean_embed_splits_known_and_unknown_prefixes(self):
        self.assertEqual(
            kingred.clean_embed("lion::https://filelions.top/embed/x"),
            ("filelions", "https://filelions.top/embed/x"),
        )
        self.assertEqual(
            kingred.clean_embed("wish::https://audinifer.com/e/x"),
            ("streamwish", "https://audinifer.com/e/x"),
        )
        self.assertEqual(
            kingred.clean_embed("https://ok.ru/video/123"),
            ("", "https://ok.ru/video/123"),
        )
        self.assertEqual(
            kingred.clean_embed("raro::https://host.example/e/x"),
            ("raro", "https://host.example/e/x"),
        )

    def test_parse_sources_maps_languages_and_episode(self):
        sources = kingred.parse_sources(MOVIE_DOC, is_tv=False)
        self.assertEqual([s["lang"] for s in sources], ["Latino", "Latino", "Castellano", "Subtitulado"])
        self.assertEqual(sources[0]["server"], "filelions")
        self.assertEqual(sources[1]["url"], "https://pioqthn.com/e/xyz")
        episode = kingred.parse_sources(SERIES_DOC, is_tv=True, season=1, episode=2)
        self.assertEqual(len(episode), 1)
        self.assertEqual(episode[0]["url"], "https://pioqthn.com/e/dos")
        self.assertEqual(episode[0]["lang"], "Castellano")
        self.assertEqual(kingred.parse_sources(SERIES_DOC, is_tv=True, season=2, episode=1), [])

    def test_rank_sources_puts_inline_first_and_keeps_only_the_requested_language(self):
        sources = [
            {"lang": "Latino", "label": "", "url": "https://audinifer.com/e/x", "server": "streamwish"},
            {"lang": "Latino", "label": "", "url": "https://pioqthn.com/e/x", "server": "vidara"},
            {"lang": "Castellano", "label": "", "url": "https://ok.ru/video/1", "server": ""},
        ]
        token = cancel.audio_language.set("es-MX")
        try:
            ranked = kingred.rank_sources(sources)
        finally:
            cancel.audio_language.reset(token)
        self.assertEqual([s["url"] for s in ranked], [
            "https://pioqthn.com/e/x", "https://audinifer.com/e/x",
        ])
        token = cancel.audio_language.set("sub")
        try:
            self.assertEqual(kingred.rank_sources(sources), [])
            with_sub = sources + [{"lang": "Subtitulado", "label": "", "url": "https://cdn.example/s.mp4", "server": ""}]
            self.assertEqual([s["lang"] for s in kingred.rank_sources(with_sub)], ["Subtitulado"])
        finally:
            cancel.audio_language.reset(token)

    def test_resolve_sources_skips_dead_copy_and_prefers_requested_language(self):
        sources = [
            {"lang": "Castellano", "label": "", "url": "https://hanerix.com/e/cast", "server": "streamwish"},
            {"lang": "Latino", "label": "", "url": "https://audinifer.com/e/lat", "server": "streamwish"},
        ]
        token = cancel.audio_language.set("es-MX")
        self.addCleanup(cancel.audio_language.reset, token)
        ranked = kingred.rank_sources(sources)
        def fake_embed(source):
            return [f"https://cdn.example/{source['lang'].lower()}.m3u8"], {}
        def fake_validate(url, **kwargs):
            return ("/latino." in url, None)
        with (
            patch.object(kingred, "_resolve_embed", side_effect=fake_embed),
            patch.object(kingred, "validate_stream", side_effect=fake_validate),
        ):
            found = kingred.resolve_sources(ranked)
        self.assertEqual(found[0]["lang"], "Latino")
        self.assertEqual(found[1][0], "https://cdn.example/latino.m3u8")

    def test_resolve_sources_never_serves_another_language(self):
        sources = [
            {"lang": "Castellano", "label": "", "url": "https://hanerix.com/e/cast", "server": "streamwish"},
            {"lang": "Latino", "label": "", "url": "https://audinifer.com/e/lat", "server": "streamwish"},
        ]
        token = cancel.audio_language.set("es-MX")
        self.addCleanup(cancel.audio_language.reset, token)
        ranked = kingred.rank_sources(sources)
        with (
            patch.object(kingred, "_resolve_embed", side_effect=lambda s: (
                [f"https://cdn.example/{s['lang'].lower()}.m3u8"], {}
            )),
            patch.object(kingred, "validate_stream", side_effect=lambda url, **kw: (
                "/castellano." in url, None
            )),
        ):
            found = kingred.resolve_sources(ranked)
        self.assertIsNone(found)

    def test_movie_resolves_storage_sources(self):
        chosen = {"lang": "Latino", "label": "", "url": "https://pioqthn.com/e/xyz", "server": "vidara"}
        with (
            patch.object(kingred, "storage_json", return_value=MOVIE_DOC) as storage,
            patch.object(kingred, "resolve_sources", return_value=(
                chosen,
                ["https://cdn.example/master.m3u8", "https://cdn.example/backup.mp4"],
                {"Referer": "https://embed.example/"},
            )) as resolve,
        ):
            result = kingred.KingRedProvider().resolve_movie("550")
        storage.assert_called_once_with("SourcesM/550.json")
        self.assertEqual(resolve.call_args.args[0][0]["url"], "https://pioqthn.com/e/xyz")
        self.assertEqual(result["provider"], "kingred")
        self.assertEqual(result["stream_url"], "https://cdn.example/master.m3u8")
        self.assertEqual(result["stream_type"], "hls")
        self.assertEqual(result["stream_headers"], {"Referer": "https://embed.example/"})
        self.assertEqual(result["ref_url"], "https://pioqthn.com/e/xyz")

    def test_tv_uses_series_file_and_episode(self):
        token = cancel.audio_language.set("es-ES")
        self.addCleanup(cancel.audio_language.reset, token)
        chosen = {"lang": "Castellano", "label": "", "url": "https://pioqthn.com/e/dos", "server": ""}
        with (
            patch.object(kingred, "storage_json", return_value=SERIES_DOC) as storage,
            patch.object(kingred, "resolve_sources", return_value=(
                chosen, ["https://cdn.example/ep.mp4"], {},
            )),
        ):
            result = kingred.KingRedProvider().resolve_tv("1396", 1, 2)
        storage.assert_called_once_with("SourcesT/1396.json")
        self.assertEqual(result["stream_url"], "https://cdn.example/ep.mp4")
        self.assertEqual(result["stream_type"], "mp4")

    def test_flags_missing_file_and_no_sources(self):
        with patch.dict("os.environ", {"KINORA_KINGRED_VOD_ENABLED": "0"}):
            with patch.object(kingred, "storage_json") as storage:
                disabled = kingred.KingRedProvider().resolve_movie("550")
        self.assertEqual(disabled["error"], "kingred_disabled")
        storage.assert_not_called()
        self.assertEqual(kingred.KingRedProvider().resolve_movie("tt123")["error"], "kingred_needs_tmdb")
        with patch.object(kingred, "storage_json", return_value=None):
            missing = kingred.KingRedProvider().resolve_movie("550")
        self.assertEqual(missing["error"], "kingred_not_in_catalog")
        with (
            patch.object(kingred, "storage_json", return_value=MOVIE_DOC),
            patch.object(kingred, "resolve_sources", return_value=None),
        ):
            no_source = kingred.KingRedProvider().resolve_movie("550")
        self.assertEqual(no_source["error"], "kingred_no_source")

    def test_firebase_token_is_cached_and_renewed(self):
        with patch.object(kingred, "_signup", return_value=("tok1", 3600.0)) as signup:
            self.assertEqual(kingred.firebase_token(), "tok1")
            self.assertEqual(kingred.firebase_token(), "tok1")
            signup.assert_called_once()
        with patch.object(kingred, "_signup", return_value=("tok2", 3600.0)) as signup:
            self.assertEqual(kingred.firebase_token(force=True), "tok2")
            signup.assert_called_once()

    def test_provider_is_registered_in_spanish_chains(self):
        self.assertIn("kingred", registry.chain_for_lang("es-MX"))
        self.assertIn("kingred", registry.chain_for_lang("es-ES"))
        self.assertIn("kingred", registry.chain_for_lang("sub"))
        self.assertEqual(registry._ids_for_provider("kingred", "550", None), ["550"])
        self.assertEqual(registry.get_provider("kingred").name, "kingred")


if __name__ == "__main__":
    unittest.main()
