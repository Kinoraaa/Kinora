"""Cinemaos (inglés/francés): firma, descifrado, filtros de audio, resolve y registro."""
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from streams import hls_local, registry
from streams.cancel import audio_language
from streams.providers import cinemaos
from streams.title_match import TitleVariants

PAGE_HTML = (
    '<script>self.__next_f.push([1,"{\\"data\\":{\\"imdb_id\\":\\"tt0137523\\",'
    '\\"original_language\\":\\"en\\"},\\"scrapeToken\\":\\"1798684115.db72c2930\\"}"])</script>'
)
TV_PAGE_HTML = PAGE_HTML.replace("tt0137523", "tt36622444").replace(
    "1798684115.db72c2930", "1798684525.fff22aa11"
)

MP4_EN = "https://bcdnt.hakunaymatata.com/resource/movie_en.mp4?sign=1&t=1"
MP4_EN_480 = "https://bcdnt.hakunaymatata.com/resource/movie_en_480.mp4?sign=1"
MP4_HI = "https://bcdnt.hakunaymatata.com/resource/movie_hi.mp4?sign=1"
HSC_1080 = "https://img1.hscow.com/hls/1/1080/index.m3u8?Expires=1"
HSC_720 = "https://img1.hscow.com/hls/1/720/index.m3u8?Expires=1"
CASTLE_EN = "https://holly.cinemaos.in/p/h/castle.m3u8"
PURE_MULTI = "https://holly.cinemaos.in/p/h/pure.m3u8"
WATCH_MULTI = "https://holly.cinemaos.in/p/h/watch.m3u8"
OST_HLS = "https://holly.cinemaos.in/p/h/ost.m3u8"
FR_DASH = "https://holly.cinemaos.in/p/h/french.mpd"

MB2 = {
    "name": "MovieBoxMP4",
    "sources": {
        "Alpha - English": {
            "language": "English", "langCode": "en", "type": "mp4", "quality": "720p",
            "url": MP4_EN,
            "qualities": {
                "720": {"type": "mp4", "url": MP4_EN},
                "480": {"type": "mp4", "url": MP4_EN_480},
            },
        },
        "Beta - Hindi": {
            "language": "Hindi", "langCode": "hi", "type": "mp4", "quality": "1080p",
            "url": MP4_HI, "qualities": {},
        },
    },
}
F8 = {
    "name": "Bolt",
    "sources": {
        "Bolt English": {
            "language": "English", "langCode": "eng", "type": "hls", "quality": "1080p",
            "url": HSC_1080,
            "qualities": {"720": {"type": "hls", "url": HSC_720}},
        },
    },
}
NX = {
    "name": "Nxsha",
    "sources": {
        "Neo Castle · English · 1080p": {
            "language": "English", "langCode": "en", "type": "hls", "quality": "1080p",
            "url": CASTLE_EN, "qualities": {},
        },
        "Neo Ultra · French Dub · 1080p": {
            "language": "French", "langCode": "fr", "type": "dash", "quality": "1080p",
            "url": FR_DASH, "qualities": {},
        },
        "Neo Pure · HLS · 1080p": {
            "language": "Multi", "langCode": None, "type": "hls", "quality": "Auto",
            "url": PURE_MULTI, "qualities": {},
        },
        "Neo Watch · HLS · Auto": {
            "language": "Multi", "langCode": None, "type": "hls", "quality": "Auto",
            "url": WATCH_MULTI, "qualities": {},
        },
        "Neo Castle · OST · 1080p": {
            "language": "OST", "langCode": None, "type": "hls", "quality": "1080p",
            "url": OST_HLS, "qualities": {},
        },
    },
}
MASTER_PURE = (
    '#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Français",LANGUAGE="fr"\n'
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="English",LANGUAGE="en"\n'
    "#EXT-X-STREAM-INF:BANDWIDTH=1\nv.m3u8\n"
)
MASTER_NO_TRACKS = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nv.m3u8\n"


class _Response:
    def __init__(self, status_code=200, text="", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data
        self.headers = {}

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


def _encrypted(plain):
    import os
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    salt = os.urandom(16)
    iv = os.urandom(12)
    key = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000
    ).derive(cinemaos._CONTENT_KEY)
    body = AESGCM(key).encrypt(iv, json.dumps(plain).encode("utf-8"), None)
    return {
        "data": {
            "encrypted": body[:-16].hex(),
            "cin": iv.hex(),
            "mao": body[-16:].hex(),
            "salt": salt.hex(),
            "version": 1,
        },
        "fromCache": False,
    }


def _routes(*, page=PAGE_HTML, scrapers=None, page_status=200):
    scrapers = scrapers if scrapers is not None else {"mb2": MB2, "f8": F8, "nx": NX}
    calls = []

    def fake_get(url, headers=None, timeout=None, **kwargs):
        calls.append({"url": url, "headers": headers or {}})
        if "/watch/" in url:
            return _Response(page_status, page)
        if "/api/relay/scrape" in url:
            sid = parse_qs(urlparse(url).query)["scraper"][0]
            if sid not in scrapers:
                return _Response(502, "<html>bad gateway</html>")
            value = scrapers[sid]
            if isinstance(value, _Response):
                return value
            return _Response(200, json_data=_encrypted(value))
        if url == PURE_MULTI:
            return _Response(200, MASTER_PURE)
        if url in (WATCH_MULTI, CASTLE_EN, OST_HLS):
            return _Response(200, MASTER_NO_TRACKS)
        return _Response(404, "")

    return fake_get, calls


class CinemaosCryptoAndPageTests(unittest.TestCase):
    def test_secret_matches_web_vector(self):
        self.assertEqual(
            cinemaos._secret("550", "tt0137523"),
            "310473c52944e0768a389eb2c851423a24b7eb1cf34d25c0b3d9bda87357bbfb",
        )

    def test_secret_tv_includes_season_and_episode(self):
        self.assertEqual(
            cinemaos._secret("256726", "tt36622444", "1", "2"),
            "936daeaf04a99408a4d660962fc43517170da2980193ee3c91d48c8a61da1482",
        )

    def test_parse_page_reads_escaped_token_and_imdb(self):
        self.assertEqual(
            cinemaos._parse_page(PAGE_HTML), ("1798684115.db72c2930", "tt0137523")
        )
        self.assertEqual(cinemaos._parse_page("<html>sin datos</html>"), ("", ""))

    def test_decrypt_roundtrip_and_bad_payload(self):
        plain = {"name": "Bolt", "sources": {"a": {"url": "https://x.test/a.m3u8"}}}
        body = _encrypted(plain)
        self.assertEqual(cinemaos._decrypt_payload(body["data"]), plain)
        self.assertIsNone(cinemaos._decrypt_payload({"encrypted": "00"}))
        self.assertIsNone(cinemaos._decrypt_payload(F8))


class CinemaosSourceFilterTests(unittest.TestCase):
    def test_english_keeps_labeled_and_multiaudio_only(self):
        scraped = {"mb2": MB2, "f8": F8, "nx": NX}
        fake_get, _ = _routes()
        with patch.object(cinemaos.http_client, "get", side_effect=fake_get):
            selected = cinemaos._collect(scraped, "en", "550", False)
        urls = [entry["url"] for entry in selected]
        self.assertIn(MP4_EN, urls)
        self.assertIn(HSC_1080, urls)
        self.assertIn(CASTLE_EN, urls)
        self.assertIn(PURE_MULTI, urls)  # master declara pista en inglés
        self.assertNotIn(MP4_HI, urls)
        self.assertNotIn(FR_DASH, urls)
        self.assertNotIn(WATCH_MULTI, urls)
        self.assertNotIn(OST_HLS, urls)

    def test_french_uses_multiaudio_and_original_when_movie_is_french(self):
        scraped = {"mb2": MB2, "f8": F8, "nx": NX}
        fake_get, _ = _routes()
        with patch.object(cinemaos.http_client, "get", side_effect=fake_get), \
                patch.object(cinemaos, "original_language", return_value="fr"):
            selected = cinemaos._collect(scraped, "fr", "77338", False)
        urls = [entry["url"] for entry in selected]
        self.assertIn(PURE_MULTI, urls)
        self.assertIn(OST_HLS, urls)
        self.assertNotIn(CASTLE_EN, urls)
        self.assertNotIn(MP4_EN, urls)
        self.assertNotIn(HSC_1080, urls)
        self.assertNotIn(FR_DASH, urls)  # DASH no se ofrece
        self.assertNotIn(WATCH_MULTI, urls)

    def test_french_ost_requires_french_original_language(self):
        fake_get, _ = _routes()
        with patch.object(cinemaos.http_client, "get", side_effect=fake_get), \
                patch.object(cinemaos, "original_language", return_value="en"):
            selected = cinemaos._collect({"nx": NX}, "fr", "550", False)
        urls = [entry["url"] for entry in selected]
        self.assertIn(PURE_MULTI, urls)
        self.assertNotIn(OST_HLS, urls)

    def test_candidates_sort_by_quality_and_include_mp4_variants(self):
        scraped = {"mb2": MB2, "f8": F8, "nx": NX}
        fake_get, _ = _routes()
        with patch.object(cinemaos.http_client, "get", side_effect=fake_get):
            selected = cinemaos._collect(scraped, "en", "550", False)
        rows = cinemaos._candidates(selected)
        urls = [row["url"] for row in rows]
        self.assertEqual(urls[:2], [HSC_1080, CASTLE_EN])
        self.assertIn(MP4_EN, urls)
        self.assertIn(MP4_EN_480, urls)
        self.assertIn(HSC_720, urls)
        self.assertLess(urls.index(MP4_EN), urls.index(MP4_EN_480))
        self.assertEqual(len(urls), len(set(urls)))
        self.assertLessEqual(len(urls), cinemaos._MAX_CANDIDATES)


class CinemaosResolveTests(unittest.TestCase):
    def _titles(self):
        return TitleVariants(["Fight Club"], 1999, "Fight Club")

    def test_resolve_movie_english_contract_and_signature(self):
        fake_get, calls = _routes()
        token = audio_language.set("en")
        try:
            with patch.object(cinemaos, "titles_for", return_value=self._titles()), \
                    patch.object(cinemaos.http_client, "get", side_effect=fake_get):
                result = cinemaos._resolve("550")
        finally:
            audio_language.reset(token)
        self.assertIsNone(result["error"])
        self.assertEqual(result["provider"], "cinemaos")
        self.assertEqual(result["audio"], "en")
        self.assertEqual(result["audio_by_url"], dict.fromkeys(result["candidates"], "en"))
        self.assertEqual(result["ref_url"], "")
        self.assertEqual(result["stream_url"], HSC_1080)
        self.assertEqual(result["stream_type"], "hls")
        self.assertNotIn(MP4_HI, result["candidates"])
        self.assertNotIn(FR_DASH, result["candidates"])
        api = [c for c in calls if "/api/relay/scrape" in c["url"]]
        self.assertEqual(
            sorted(parse_qs(urlparse(c["url"]).query)["scraper"][0] for c in api),
            ["f8", "mb2", "nx"],
        )
        for call in api:
            query = parse_qs(urlparse(call["url"]).query)
            self.assertEqual(query["secret"], [cinemaos._secret("550", "tt0137523")])
            self.assertEqual(query["_st"], ["1798684115.db72c2930"])
            self.assertEqual(query["type"], ["movie"])
            self.assertEqual(query["t"], ["Fight Club"])
            self.assertEqual(query["ry"], ["1999"])
            self.assertNotIn("seasonId", query)
            self.assertEqual(call["headers"].get("Origin"), "https://cinemaos.in")
        page = [c for c in calls if "/watch/" in c["url"]][0]
        self.assertEqual(page["url"], "https://cinemaos.in/watch/movie/550")
        self.assertNotIn("Referer", page["headers"])

    def test_resolve_tv_uses_season_episode_in_signature(self):
        fake_get, calls = _routes(
            page=TV_PAGE_HTML,
            scrapers={"mb2": MB2, "f8": F8, "nx": NX},
        )
        token = audio_language.set("en")
        try:
            with patch.object(cinemaos, "titles_for", return_value=TitleVariants(["Tantara"], 2025, "Tantara")), \
                    patch.object(cinemaos.http_client, "get", side_effect=fake_get):
                result = cinemaos._resolve("256726", is_tv=True, season=1, episode=2)
        finally:
            audio_language.reset(token)
        self.assertIsNone(result["error"])
        page = [c for c in calls if "/watch/" in c["url"]][0]
        self.assertEqual(
            page["url"], "https://cinemaos.in/watch/tv/256726?season=1&episode=2"
        )
        api = [c for c in calls if "/api/relay/scrape" in c["url"]]
        for call in api:
            query = parse_qs(urlparse(call["url"]).query)
            self.assertEqual(query["type"], ["tv"])
            self.assertEqual(query["seasonId"], ["1"])
            self.assertEqual(query["episodeId"], ["2"])
            self.assertEqual(
                query["secret"],
                [cinemaos._secret("256726", "tt36622444", "1", "2")],
            )

    def test_resolve_french_only_returns_french_candidates(self):
        fake_get, _ = _routes()
        token = audio_language.set("fr")
        try:
            with patch.object(cinemaos, "titles_for", return_value=TitleVariants(["Fight Club"], 1999, "Fight Club")), \
                    patch.object(cinemaos, "original_language", return_value="en"), \
                    patch.object(cinemaos.http_client, "get", side_effect=fake_get):
                result = cinemaos._resolve("550")
        finally:
            audio_language.reset(token)
        self.assertIsNone(result["error"])
        self.assertEqual(result["audio"], "fr")
        self.assertEqual(result["candidates"], [PURE_MULTI])
        self.assertEqual(result["audio_by_url"], {PURE_MULTI: "fr"})

    def test_resolve_error_paths(self):
        cases = [
            ("no_tmdb", "tt0137523", {}, "cinemaos_needs_tmdb"),
            ("no_title", "550", {"titles_for": TitleVariants([])}, "cinemaos_needs_title"),
            ("page_403", "550", {"page_status": 403}, "cinemaos_http_403"),
            ("no_token", "550", {"page": "<html>nada</html>"}, "cinemaos_no_token"),
            ("all_502", "550", {"scrapers": {}}, "cinemaos_no_stream"),
            (
                "no_candidates", "550",
                {"scrapers": {"mb2": {"sources": {"Beta - Hindi": MB2["sources"]["Beta - Hindi"]}}}},
                "cinemaos_no_stream",
            ),
        ]
        for name, cid, options, expected in cases:
            with self.subTest(name):
                titles = options["titles_for"] if "titles_for" in options else TitleVariants(["Fight Club"], 1999, "Fight Club")
                fake_get, _ = _routes(
                    page=options.get("page", PAGE_HTML),
                    scrapers=options.get("scrapers"),
                    page_status=options.get("page_status", 200),
                )
                token = audio_language.set("en")
                try:
                    with patch.object(cinemaos, "titles_for", return_value=titles), \
                            patch.object(cinemaos.http_client, "get", side_effect=fake_get):
                        result = cinemaos._resolve(cid)
                finally:
                    audio_language.reset(token)
                self.assertEqual(result["error"], expected)
                self.assertIsNone(result["stream_url"])

    def test_registry_wires_cinemaos_into_english_and_french(self):
        self.assertIn("cinemaos", registry.CHAINS["en"])
        self.assertIn("cinemaos", registry.CHAINS["fr"])
        self.assertEqual(cinemaos.CinemaosProvider.langs, ("en", "fr"))
        self.assertEqual(registry.normalize_source("cinemaos.tech"), "cinemaos")
        self.assertEqual(registry.normalize_source("cinemaos.in"), "cinemaos")
        self.assertIn("cinemaos", registry._ID_BASED_PROVIDERS)
        self.assertEqual(
            registry._ids_for_provider("cinemaos", "550", "tt0137523"), ["550"]
        )


class HlsLocalNoRefererTests(unittest.TestCase):
    def test_moviebox_host_gets_no_referer_but_other_hosts_keep_it(self):
        self.assertEqual(hls_local._referer_for("bcdnt.hakunaymatata.com"), "")
        self.assertTrue(hls_local._no_referer("bcdn.hakunaymatata.com"))
        self.assertEqual(
            hls_local._referer_for("holly.cinemaos.in"), "https://holly.cinemaos.in/"
        )

    def test_accel_is_not_used_for_no_referer_host(self):
        class _Handler:
            headers = {"X-Kinora-Accel": "1"}

        self.assertFalse(
            hls_local._accel_wanted(
                _Handler(), "https://bcdnt.hakunaymatata.com/a.mp4",
                "bcdnt.hakunaymatata.com", catalog=False, root_request=False,
            )
        )


if __name__ == "__main__":
    unittest.main()
