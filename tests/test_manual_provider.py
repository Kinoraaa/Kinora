"""Provider manual: subidas propias de VOE/Filemoon mapeadas por TMDB id."""
from unittest import TestCase
from unittest.mock import patch

from streams import cancel
from streams.providers import manual


class ManualProviderTests(TestCase):
    def setUp(self):
        with manual._CACHE_LOCK:
            manual._CACHE.clear()

    def _resolve(self, lang, content_id="1003596"):
        token = cancel.audio_language.set(lang)
        try:
            return manual.ManualUploadsProvider().resolve_movie(content_id)
        finally:
            cancel.audio_language.reset(token)

    def test_spanish_resolves_one_of_the_two_uploads(self):
        def fake_resolve(url, referer="https://embed69.org/"):
            if "filemoon.org/es/Y2xm0BJazRO1" in url:
                return ["https://cdn.example/filemoon-es.m3u8"]
            if "voe.sx/2defdfkas6ir" in url:
                return ["https://cdn.example/voe-es.m3u8"]
            return []

        with patch.object(manual, "resolve_hoster_url", side_effect=fake_resolve):
            for lang in ("es-MX", "es-ES", "es"):
                result = self._resolve(lang)
                self.assertIsNone(result["error"])
                self.assertEqual(result["stream_type"], "hls")
                self.assertIn(result["stream_url"], (
                    "https://cdn.example/filemoon-es.m3u8",
                    "https://cdn.example/voe-es.m3u8",
                ))
                if result["stream_url"].endswith("filemoon-es.m3u8"):
                    self.assertEqual(result["ref_url"], "https://filemoon.org/es/Y2xm0BJazRO1/embed")
                else:
                    self.assertEqual(result["ref_url"], "https://voe.sx/2defdfkas6ir")

    def test_spanish_falls_back_to_voe_when_filemoon_fails(self):
        def fake_resolve(url, referer="https://embed69.org/"):
            if "voe.sx/2defdfkas6ir" in url:
                return ["https://cdn.example/voe-es.m3u8"]
            return []

        with patch.object(manual, "resolve_hoster_url", side_effect=fake_resolve):
            result = self._resolve("es-MX")
        self.assertEqual(result["stream_url"], "https://cdn.example/voe-es.m3u8")
        self.assertEqual(result["candidates"], ["https://cdn.example/voe-es.m3u8"])
        self.assertEqual(result["ref_url"], "https://voe.sx/2defdfkas6ir")

    def test_english_uses_english_uploads(self):
        def fake_resolve(url, referer="https://embed69.org/"):
            if "filemoon.org/en/E9Qz9M8VzOL2" in url:
                return ["https://cdn.example/filemoon-en.m3u8"]
            if "voe.sx/fmlm0ivxiqqx" in url:
                return ["https://cdn.example/voe-en.m3u8"]
            return []

        with patch.object(manual, "resolve_hoster_url", side_effect=fake_resolve):
            result = self._resolve("en")
        self.assertIn(result["stream_url"], (
            "https://cdn.example/filemoon-en.m3u8",
            "https://cdn.example/voe-en.m3u8",
        ))

    def test_unmapped_title_returns_not_in_catalog(self):
        result = self._resolve("en", "999999999")
        self.assertIsNone(result["stream_url"])
        self.assertEqual(result["error"], "not_in_catalog")

    def test_tv_and_other_languages_are_not_served(self):
        self.assertEqual(self._resolve("fr")["error"], "manual_unsupported_lang")
        self.assertEqual(manual.ManualUploadsProvider().resolve_tv("1003596")["error"], "not_in_catalog")
