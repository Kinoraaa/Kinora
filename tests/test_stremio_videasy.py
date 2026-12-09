import unittest
from unittest.mock import MagicMock, patch

from streams import registry
from streams.providers import stremio, videasy


def _response(payload, status=200):
    response = MagicMock(status_code=status, text="")
    response.json.return_value = payload
    return response


class StremioProviderTests(unittest.TestCase):
    ADDON = "https://addon.example"

    def test_picks_the_best_direct_stream_and_keeps_its_referer(self):
        payload = {
            "streams": [
                {"url": "https://cdn.example/mirror.m3u8", "name": "Addon\n720p",
                 "behaviorHints": {"proxyHeaders": {"request": {"Referer": "https://a.example/"}}}},
                {"url": "https://cdn.example/best.m3u8", "name": "Addon\n1080p",
                 "behaviorHints": {"proxyHeaders": {"request": {"Referer": "https://a.example/"}}}},
                {"url": "https://cdn.example/best.m3u8", "name": "duplicado"},
                {"url": "https://cdn.example/low.m3u8", "name": "Addon\n720p",
                 "behaviorHints": {"proxyHeaders": {"request": {"Referer": "https://b.example/"}}}},
            ]
        }
        with patch.dict("os.environ", {"STREMIO_ADDONS": self.ADDON}, clear=False), \
             patch.object(stremio.http_client, "get", return_value=_response(payload)):
            result = stremio.StremioProvider().resolve_movie("tt0137523")

        self.assertEqual(result["stream_url"], "https://cdn.example/best.m3u8")
        self.assertEqual(result["ref_url"], "https://a.example/")
        # Un solo Referer por resultado: los espejos del otro host no se mezclan.
        self.assertEqual(
            result["candidates"],
            ["https://cdn.example/best.m3u8", "https://cdn.example/mirror.m3u8"],
        )

    def test_skips_torrents_and_rescues_embeds_from_the_mediaflow_proxy(self):
        payload = {
            "streams": [
                {"infoHash": "abc", "name": "torrent"},
                {"ytId": "abc", "name": "youtube"},
                {"url": "https://mfp.invalid/extractor/video?d=https%3A%2F%2Fvixsrc.to%2Fmovie%2F550", "name": "proxy"},
                {"url": "https://vixsrc.to/movie/550", "name": "embed"},
            ]
        }
        with patch.dict("os.environ", {"STREMIO_ADDONS": self.ADDON}, clear=False), \
             patch.object(stremio.http_client, "get", return_value=_response(payload)):
            result = stremio.StremioProvider().resolve_movie("tt0137523")

        self.assertFalse(result["stream_url"])
        self.assertEqual(result["error"], "stremio_no_direct")
        iframes = result["iframes"]
        self.assertIn("https://vixsrc.to/movie/550", iframes)
        self.assertTrue(all("mfp.invalid" not in url for url in iframes))

    def test_series_uses_the_imdb_season_episode_id(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            return _response({"streams": [{"url": "https://cdn.example/e.m3u8"}]})

        with patch.dict("os.environ", {"STREMIO_ADDONS": self.ADDON}, clear=False), \
             patch.object(stremio.http_client, "get", side_effect=fake_get):
            result = stremio.StremioProvider().resolve_tv("tt0903747", 1, 1)

        self.assertEqual(result["stream_url"], "https://cdn.example/e.m3u8")
        self.assertEqual(calls, ["https://addon.example/stream/series/tt0903747:1:1.json"])

    def test_numeric_tmdb_resolves_the_imdb_id_first(self):
        with patch.dict("os.environ", {"STREMIO_ADDONS": self.ADDON}, clear=False), \
             patch("streams.tmdb_metadata.details", return_value={"imdb_id": "tt0137523"}) as details, \
             patch.object(stremio.http_client, "get", return_value=_response({"streams": []})) as get:
            stremio.StremioProvider().resolve_movie("550")
        details.assert_called_once_with("550", "movie")
        self.assertTrue(get.call_args_list[0].args[0].endswith("/stream/movie/tt0137523.json"))

    def test_without_addons_the_provider_is_not_in_the_chain(self):
        with patch.dict("os.environ", {"STREMIO_ADDONS": ""}, clear=False):
            self.assertNotIn("stremio", registry._en_chain())
        with patch.dict("os.environ", {"STREMIO_ADDONS": self.ADDON}, clear=False):
            self.assertIn("stremio", registry._en_chain())

    def test_addon_list_accepts_labels_and_manifest_urls(self):
        raw = f"Web={self.ADDON}/manifest.json, https://other.example"
        with patch.dict("os.environ", {"STREMIO_ADDONS": raw}, clear=False):
            self.assertEqual(
                stremio._addons(),
                [("Web", self.ADDON), ("other", "https://other.example")],
            )


class VideasyProviderTests(unittest.TestCase):
    # Vector generado por el descifrador de referencia del player (JS) con
    # seed "s3ed" y tmdb 550 sobre {"sources":[{"url":...,"quality":"1080p"}]}.
    VECTOR = (
        "K39j6dSFqV7UV2qdptb02Wa62zdNBEum1tMG94UtbP2p5F_DZSGAx1XZ0USuxD4glnvO-fIS0h8_"
        "b9EN3GgunaeipwHqF3aPj-C6hpuyS_B4y3gbG8lp5lva"
    )

    def test_decrypts_the_seed_cipher_stream(self):
        got = videasy._decrypt(self.VECTOR, "s3ed", "550")
        self.assertIn("https://cdn.example/master.m3u8", got)

    def test_rejects_a_payload_opened_with_another_seed(self):
        for seed, tmdb in (("otra", "550"), ("s3ed", "551")):
            with self.subTest(seed=seed, tmdb=tmdb), self.assertRaises(ValueError):
                videasy._decrypt(self.VECTOR, seed, tmdb)

    def test_sources_keep_only_playable_urls(self):
        payload = {"sources": [
            {"url": "https://cdn.example/a.m3u8", "quality": "1080p", "type": "hls"},
            {"url": "/relative.m3u8"},
            {"quality": "720p"},
        ]}
        self.assertEqual(
            [item["url"] for item in videasy._sources(payload)],
            ["https://cdn.example/a.m3u8"],
        )

    def test_videasy_and_aether_are_out_of_the_chain(self):
        # Fuera de la cadena aunque se pidan como experimentales: solo gastaban tiempo.
        for value in ("", "videasy,aether"):
            with patch.dict("os.environ", {"STREAM_EXPERIMENTAL_PROVIDERS": value}, clear=False):
                chain = registry._en_chain()
                self.assertNotIn("videasy", chain)
                self.assertNotIn("aether", chain)
        self.assertIn("videasy", registry._builtin())  # siguen registrados
