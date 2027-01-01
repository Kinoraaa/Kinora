"""Reglas de idioma: se sirve el audio pedido, con las excepciones de `streams/audio.py`."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from streams import audio, cancel, registry, service, subtitles, validate
from streams.providers import animeflv, moviedays, seriesmetro, videovoe

URL = "https://cdn.invalid/master.m3u8"


def requesting(lang):
    """Pone el idioma de la cadena mientras dura la prueba."""
    class Scope:
        def __enter__(self):
            self.token = cancel.audio_language.set(lang)

        def __exit__(self, *_):
            cancel.audio_language.reset(self.token)
    return Scope()


class LabelTests(unittest.TestCase):
    def test_site_labels(self):
        for label, lang in {
            "LATINO": "es-MX", "-Latino": "es-MX", "Español Latino 1080p": "es-MX", "LAT": "es-MX",
            "CASTELLANO": "es-ES", "Español": "es-ES", "ESP": "es-ES", "España": "es-ES",
            "VOSE": "sub", "SUB": "sub", "Subtitulado": "sub", "Español (Sub)": "sub",
            "English": "en", "Japonés": "other", "": "", None: "",
        }.items():
            with self.subTest(label):
                self.assertEqual(audio.label_lang(label), lang)

    def test_only_the_wanted_audio_and_unlabeled_counts_as_latin(self):
        items = ["LATINO", "CASTELLANO", "VOSE", ""]
        for lang, expected in {"es-MX": ["LATINO", ""], "es-ES": ["CASTELLANO"], "sub": ["VOSE"], "en": []}.items():
            with self.subTest(lang), requesting(lang):
                self.assertEqual(audio.only_wanted(items, lambda item: item), expected)

    def test_tracks_declared_by_a_master(self):
        master = (
            '#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="English",LANGUAGE="eng",URI="a.m3u8"\n'
            '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="Español",URI="b.m3u8"\n'
            '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="Audio 1",LANGUAGE="und",URI="c.m3u8"\n'
            '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="s",NAME="Português",LANGUAGE="pt-BR",URI="s.m3u8"\n'
        )
        self.assertEqual(audio.track_langs(master, "AUDIO"), ("en", "es"))
        self.assertEqual(audio.track_langs(master, "SUBTITLES"), ("pt",))


class ProviderFilterTests(unittest.TestCase):
    def test_seriesmetro_uses_the_label_of_each_tab(self):
        page = (
            '<a class="btn on" href="#options-0"> Opcion <span>1</span> <span class="server"> -Latino </span> </a>'
            '<a class="btn" href="#options-1">Opcion <span>2</span> <span class="server">\n-Castellano </span> </a>'
            '<a class="btn" href="#options-2">Opcion <span>3</span> <span class="server"> -VOSE </span> </a>'
        )
        urls = [f"https://site.invalid/?trembed={n}&trid=9&trtype=2" for n in range(3)]
        for index, lang in enumerate(("es-MX", "es-ES", "sub")):
            with self.subTest(lang), requesting(lang):
                self.assertEqual(seriesmetro._wanted_trembeds(page, urls), [urls[index]])

    def test_videovoe_never_offers_the_other_spanish(self):
        rows = [("Latino 720P", "a"), ("Castellano", "b"), ("Subtitulado", "c")]
        self.assertEqual(videovoe._ranked(rows, "esp"), [("Castellano", "b")])
        self.assertEqual(videovoe._ranked(rows[:1], "esp"), [])

    def test_animeflv_subtitled_is_not_a_dub(self):
        embeds = [("SUB", "a", "https://a.invalid/e/1"), ("LAT", "b", "https://b.invalid/e/1")]
        for lang, expected in {"es-MX": ["https://b.invalid/e/1"], "sub": ["https://a.invalid/e/1"], "es-ES": []}.items():
            with self.subTest(lang), requesting(lang), \
                 patch("streams.providers.hosters.resolve_embeds", side_effect=lambda urls, **_: list(urls)):
                self.assertEqual(animeflv._resolve_embeds(embeds, ""), expected)

    def test_moviedays_without_that_audio_does_not_serve_another(self):
        answer = {"success": True, "type": "movie", "servers": [{"lang": "LATINO", "url": "https://a.invalid/1"}]}
        site = Mock()
        site.get.return_value.json.return_value = answer
        with patch.object(moviedays, "_session", return_value=site), requesting("es-ES"), \
             patch.object(moviedays, "_embed_tokens", return_value=("1", "2")), \
             patch.object(moviedays, "_resolve_servers") as resolve:
            result = moviedays._resolve("550")
        resolve.assert_not_called()
        self.assertEqual(result["error"], "moviedays_no_lang")


class ChainTests(unittest.TestCase):
    def test_castilian_excludes_sites_that_do_not_label_the_audio(self):
        chain = registry.chain_for_lang("es-ES")
        for name in ("videoapi", "cinecalidad", "pelisplus", "cinebel", "n1mwq", "unlimplay", "sololatino"):
            self.assertNotIn(name, chain)

    def test_english_excludes_subtitled_sources(self):
        chain = registry.chain_for_lang("en", is_anime=True)
        for name in ("asiaflix", "cuevana2", "cuevana3"):
            self.assertNotIn(name, chain)

    def test_a_provider_of_another_language_is_never_asked(self):
        with patch.object(registry, "chain_for_lang", return_value=["videoapi"]), \
             patch.object(registry, "_run_provider") as run:
            result = registry.resolve_with_chain(lang="es-ES", content_type="movie", content_id="1")
        run.assert_not_called()
        self.assertEqual(result["error"], "no_providers_for_lang")

    def wrong(self, lang, name="vidsrc", spoken=(), original="en", any_audio=False):
        probe = validate.MediaProbe(audio_langs=spoken)
        token = cancel.any_audio.set(any_audio)
        try:
            with requesting(lang), patch.object(registry, "original_language", return_value=original):
                return registry._wrong_audio(name, probe, "1", False)
        finally:
            cancel.any_audio.reset(token)

    def test_english_must_sound_in_english(self):
        self.assertFalse(self.wrong("en"))
        self.assertTrue(self.wrong("en", original="ko"))
        self.assertFalse(self.wrong("en", original="ko", spoken=("ko", "en")))
        self.assertTrue(self.wrong("en", spoken=("hi",)))
        self.assertFalse(self.wrong("en", name="castletv", original="ko"))

    def test_declared_tracks_must_include_the_request(self):
        self.assertTrue(self.wrong("es-MX", spoken=("en",)))
        self.assertFalse(self.wrong("es-MX", spoken=("en", "es")))
        self.assertFalse(self.wrong("es-MX"))
        self.assertFalse(self.wrong("sub", spoken=("ja",)))
        self.assertFalse(self.wrong("en", original="ko", spoken=("ko",), any_audio=True))

    def test_french_subtitled_waits_for_the_dub(self):
        futs = {"sub": "voiranime", "dub": "wiflix"}
        ready, held, _ = registry._hold_unverified(["sub"], [], {"dub"}, futs, 3, False, now=1, subtitled={"sub"})
        self.assertEqual((ready, held), ([], [(1, "sub")]))
        ready, held, _ = registry._hold_unverified(["dub"], held, set(), futs, 3, False, now=2)
        self.assertEqual((ready, held), (["dub", "sub"], []))


class FallbackTests(unittest.TestCase):
    def test_which_reserve_each_language_has(self):
        for lang, original, expected in (
            ("es-MX", "es", "es-ES"), ("es-ES", "es", "es-MX"),
            ("es-MX", "en", "sub"), ("es-ES", "ja", "sub"), ("es-MX", "", "sub"),
            ("pt-BR", "en", "vo"), ("fr", "en", "vo"), ("en", "ko", None), ("en", "en", None), ("sub", "en", None),
        ):
            with self.subTest(lang=lang, original=original):
                self.assertEqual(audio.fallback_for(lang, original), expected)

    def resolve(self, lang, original, answers, subs=()):
        asked = []

        def chain(**kwargs):
            asked.append(kwargs["lang"])
            return dict(answers.get(kwargs["lang"], {"error": "no_stream"}), lang=kwargs["lang"])

        with patch.object(service, "_cache", {}), patch.object(service, "_inflight", {}), \
             patch.object(service, "_PROVIDER_MAP", {}), patch.object(service, "resolve_with_chain", side_effect=chain), \
             patch.object(service, "original_language", return_value=original), \
             patch.object(service, "search_subs", return_value={"ok": True, "subs": list(subs)}), \
             patch.dict("os.environ", {"STREAM_ES_HEDGE_SEC": "0.01"}):
            return service.resolve_stream(media="movie", tmdb_id="1", lang=lang), asked

    FOUND = {"provider": "test", "stream_url": URL, "stream_type": "hls", "validated": True}

    def test_a_dub_never_brings_the_reserve(self):
        result, _ = self.resolve("es-MX", "en", {"es-MX": self.FOUND, "sub": self.FOUND})
        self.assertEqual((result["lang"], result["lang_fallback"], result["subs_lang"]), ("es-MX", False, ""))

    def test_a_foreign_title_never_changes_latin_for_castilian(self):
        result, asked = self.resolve("es-MX", "en", {"es-ES": self.FOUND})
        self.assertFalse(result["ok"])
        self.assertNotIn("es-ES", asked)

    def test_a_spanish_title_accepts_the_other_spanish(self):
        result, _ = self.resolve("es-MX", "es", {"es-ES": self.FOUND})
        self.assertEqual((result["ok"], result["lang"], result["sibling_es"]), (True, "es-ES", True))

    def test_without_a_dub_the_original_with_spanish_subtitles(self):
        result, _ = self.resolve("es-ES", "ja", {"sub": self.FOUND})
        self.assertEqual(
            (result["lang"], result["subs_lang"], result["external_subs"], result["sibling_es"]),
            ("sub", "es-ES", False, False),
        )

    def test_portuguese_needs_subtitles_to_exist(self):
        result, _ = self.resolve("pt-BR", "en", {"vo": self.FOUND}, subs=[{"file_id": 1}])
        self.assertEqual((result["ok"], result["subs_lang"], result["external_subs"]), (True, "pt-BR", True))
        result, _ = self.resolve("pt-BR", "en", {"vo": self.FOUND})
        self.assertFalse(result["ok"])

    def test_a_portuguese_film_needs_no_subtitles(self):
        result, _ = self.resolve("pt-BR", "pt", {"vo": self.FOUND})
        self.assertEqual((result["ok"], result["lang"], result["subs_lang"]), (True, "pt-BR", ""))

    def test_subtitles_inside_the_video_are_enough(self):
        result, _ = self.resolve("pt-BR", "en", {"vo": dict(self.FOUND, sub_langs=("pt",))})
        self.assertEqual((result["subs_lang"], result["external_subs"]), ("pt-BR", False))

    def test_english_has_no_reserve(self):
        result, asked = self.resolve("en", "ko", {"vo": self.FOUND, "sub": self.FOUND})
        self.assertEqual((result["ok"], asked), (False, ["en"]))


class SubtitleQuotaTests(unittest.TestCase):
    SRT = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, value in (("_DISK", Path(folder.name) / "subs"), ("_SUB_CACHE", {}), ("_DL_TIMESTAMPS", []),
                              ("_SEARCH_CACHE", {}), ("_SEEN", {}), ("_token", None),
                              ("_quota_until", 0.0), ("_ensure_login", lambda: None),
                              ("_cfg", lambda: {"key": "k", "ua": "u", "user": "", "password": ""})):
            patcher = patch.object(subtitles, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_downloaded_subtitle_survives_a_restart(self):
        link = Mock(status_code=200)
        link.json.return_value = {"link": "https://dl.invalid/1", "remaining": 3}
        with patch.object(subtitles.requests, "post", return_value=link) as post, \
             patch.object(subtitles.requests, "get", return_value=Mock(status_code=200, content=self.SRT)):
            first = subtitles.download_sub(7)
            subtitles._SUB_CACHE.clear()
            second = subtitles.download_sub(7)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(first["vtt"], second["vtt"])

    def _search(self, **kwargs):
        return subtitles.search_subs(tmdb_id="550", languages="es,en", **kwargs)

    def _found(self, *files, tmdb=550):
        return Mock(status_code=200, **{"json.return_value": {"data": [
            {"id": "1", "attributes": {"language": lang, "download_count": count, "files": [{"file_id": number}],
                                       "feature_details": {"tmdb_id": tmdb}}}
            for number, lang, count in files
        ]}})

    def _use_database(self, folder):
        from streams import comments

        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(folder) / "k.db"), _READY=False))

    def test_saved_subtitles_come_first_and_survive_an_outage(self):
        self._use_database(self.enterContext(tempfile.TemporaryDirectory()))
        link = Mock(status_code=200, **{"json.return_value": {"link": "https://dl.invalid/1"}})
        with patch.object(subtitles.requests, "post", return_value=link), \
             patch.object(subtitles.requests, "get") as get:
            get.return_value = self._found((1, "es", 900), (2, "es", 10))
            self.assertEqual([sub["file_id"] for sub in self._search()["subs"]], [1, 2])
            get.return_value = Mock(status_code=200, content=self.SRT)
            subtitles.download_sub(2)
            again = self._search()["subs"]
            subtitles._SEARCH_CACHE.clear()
            get.return_value = Mock(status_code=503, text="")
            outage = self._search()
            other = subtitles.search_subs(tmdb_id="551", languages="es")
        self.assertEqual([(sub["file_id"], sub.get("saved")) for sub in again], [(2, True), (1, None)])
        self.assertEqual((outage["ok"], [sub["file_id"] for sub in outage["subs"]]), (True, [2]))
        self.assertFalse(other["ok"])

    def test_a_subtitle_is_filed_under_its_own_title_not_the_one_asked(self):
        self._use_database(self.enterContext(tempfile.TemporaryDirectory()))
        subtitles._write_disk(5, "WEBVTT\n\n00:00 --> 00:01\nx\n")
        with patch.object(subtitles.requests, "get", return_value=self._found((5, "es", 1), tmdb=999)):
            self._search()
        self.assertEqual(subtitles._saved_subs(("movie", "550", 0, 0), "es"), [])
        self.assertEqual(len(subtitles._saved_subs(("movie", "999", 0, 0), "es")), 1)

    def test_an_expired_session_is_renewed_before_giving_up(self):
        link = Mock(status_code=200, **{"json.return_value": {"link": "https://dl.invalid/1"}})
        with patch.object(subtitles, "_token", "vieja"), \
             patch.object(subtitles.requests, "post", side_effect=[Mock(status_code=401), link]) as post, \
             patch.object(subtitles.requests, "get", return_value=Mock(status_code=200, content=self.SRT)):
            self.assertTrue(subtitles.download_sub(9)["ok"])
        self.assertEqual(post.call_count, 2)

    def test_an_error_page_is_not_saved_as_a_subtitle(self):
        link = Mock(status_code=200, **{"json.return_value": {"link": "https://dl.invalid/1"}})
        with patch.object(subtitles.requests, "post", return_value=link), \
             patch.object(subtitles.requests, "get", return_value=Mock(status_code=200, content=b"<html>error</html>")):
            self.assertEqual(subtitles.download_sub(9)["error"], "empty_subtitle")
        self.assertIsNone(subtitles._read_disk(9))

    def test_with_the_quota_spent_it_stops_asking(self):
        spent = Mock(status_code=406)
        spent.json.return_value = {"reset_time_utc": "2020-01-01T00:00:00.000Z"}
        with patch.object(subtitles.requests, "post", return_value=spent) as post:
            errors = [subtitles.download_sub(number)["error"] for number in (1, 2)]
        self.assertEqual((errors, post.call_count), (["subs_quota"] * 2, 1))
        self.assertGreater(subtitles._quota_until, time.time() + 3000)


if __name__ == "__main__":
    unittest.main()
