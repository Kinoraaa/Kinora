"""BRFlix (portugués): descifrado AES-256-GCM, URLs directas y cadena pt-BR."""
import base64
import json
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streams.providers import brflix

ECHO_PATH = "/dynamic-proxy/79f7c.9ljp.com/vod/1/2025/09/04/abcd/index5.m3u8?wsSecret=x&wsTime=y"
ECHO = "https://79f7c.9ljp.com/vod/1/2025/09/04/abcd/index5.m3u8?wsSecret=x&wsTime=y"
ECHO_PROXY = "https://brflix.lat" + ECHO_PATH
PULSE = "https://image1.hcwlxn.com/hls/abcd/720/index_27.m3u8?auth_key=k&expire=1"
TITAN = "https://cdn.giripocapia.lat/movie/play/uid/154829.mp4"


def _pack(body: dict) -> str:
    key = bytes.fromhex(brflix._ENC_KEY_HEX)
    iv = bytes(range(12))
    sealed = AESGCM(key).encrypt(iv, json.dumps(body).encode("utf-8"), None)
    cipher, tag = sealed[:-16], sealed[-16:]
    return ":".join(
        (
            base64.b64encode(iv).decode(),
            base64.b64encode(tag).decode(),
            base64.b64encode(cipher).decode(),
        )
    )


class _Response:
    def __init__(self, status_code=200, data=None, cookies=None):
        self.status_code = status_code
        self._data = data
        self.cookies = cookies or {}

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


class BrflixCryptoAndUrlTests(unittest.TestCase):
    def test_decrypts_packed_payload(self):
        expected = {"ok": True, "url": "/dynamic-proxy/79f7c.9ljp.com/v.m3u8"}
        self.assertEqual(brflix._decrypt_payload(_pack(expected)), expected)

    def test_bad_payload_returns_none(self):
        self.assertIsNone(brflix._decrypt_payload("not-a-payload"))
        self.assertIsNone(brflix._decrypt_payload("a:b:c"))

    def test_direct_url_rebuilds_dynamic_proxy(self):
        self.assertEqual(
            brflix._direct_url("/dynamic-proxy/79f7c.9ljp.com/vod/1/x/index5.m3u8?wsSecret=a"),
            "https://79f7c.9ljp.com/vod/1/x/index5.m3u8?wsSecret=a",
        )
        self.assertEqual(
            brflix._direct_url("/dynamic-proxy/http__worker.example.workers.dev/t/u/e1.mp4"),
            "https://worker.example.workers.dev/t/u/e1.mp4",
        )
        self.assertEqual(
            brflix._direct_url("/dynamic-proxy/cdn.giripocapia.lat/movie/play/uid/1.mp4"),
            "https://cdn.giripocapia.lat/movie/play/uid/1.mp4",
        )

    def test_proxy_only_host_falls_back_to_brflix_dynamic_proxy(self):
        url, via_proxy = brflix._entry_url({"rawUrl": ECHO, "url": ECHO_PATH})
        self.assertEqual((url, via_proxy), (ECHO_PROXY, True))

    def test_spark_proxy_and_foreign_urls_are_discarded(self):
        self.assertEqual(brflix._direct_url("/embedplayer-proxy/cdn/hls/abc/master.m3u8"), "")
        self.assertEqual(brflix._direct_url("javascript:alert(1)"), "")
        self.assertEqual(brflix._direct_url(""), "")

    def test_collect_keeps_dubbed_direct_first_and_proxy_last(self):
        data = {
            "candidates": [
                {"provider": "BRFLIX Echo", "rawUrl": "https://79f7c.9ljp.com/x.m3u8", "url": "/dynamic-proxy/79f7c.9ljp.com/x.m3u8", "type": "hls", "quality": 720, "dubbed": True},
                {"provider": "BRFLIX Pulse", "url": "/dynamic-proxy/image1.hcwlxn.com/y.m3u8", "type": "hls", "quality": 720, "dubbed": True},
                {"provider": "BRFLIX Echo #2", "url": "/dynamic-proxy/79f7c.9ljp.com/z.m3u8", "type": "hls", "quality": 720, "dubbed": False},
                {"provider": "BRFLIX Titan", "rawUrl": "http://cdn.giripocapia.lat/movie/play/uid/154829.mp4", "type": "mp4", "quality": 720, "dubbed": True},
                {"provider": "BRFLIX Spark", "url": "/embedplayer-proxy/cdn/hls/abc/master.m3u8", "type": "hls", "dubbed": True},
                {"provider": "BRFLIX Cam", "url": "https://cam.example.test/a.m3u8", "type": "hls", "dubbed": True, "isCam": True},
            ]
        }
        out = brflix._collect_candidates(data)
        self.assertEqual([c["provider"] for c in out], ["BRFLIX Pulse", "BRFLIX Titan", "BRFLIX Echo"])
        self.assertEqual(out[0]["url"], "https://image1.hcwlxn.com/y.m3u8")
        self.assertEqual(out[1]["url"], TITAN)
        self.assertEqual(out[2]["url"], "https://brflix.lat/dynamic-proxy/79f7c.9ljp.com/x.m3u8")
        self.assertNotIn("BRFLIX Spark", [c["provider"] for c in out])


class BrflixResolveTests(unittest.TestCase):
    def test_resolve_movie_returns_dubbed_candidates(self):
        payload = {
            "ok": True,
            "candidates": [
                {"provider": "BRFLIX Echo", "rawUrl": ECHO, "url": ECHO_PATH, "type": "hls", "quality": 720, "dubbed": True},
                {"provider": "BRFLIX Pulse", "rawUrl": PULSE, "type": "hls", "quality": 720, "dubbed": True},
                {"provider": "BRFLIX Nova", "rawUrl": "https://prod-gg.example.test/orig.m3u8", "type": "hls", "quality": 1080, "dubbed": False},
            ],
        }
        with patch.object(brflix, "_api", return_value=(payload, None)) as api:
            out = brflix.BrflixProvider().resolve_movie("550")
        self.assertEqual(api.call_args.args[0], {"mediaType": "movie", "tmdbId": "550"})
        self.assertEqual(out["provider"], "brflix")
        self.assertIsNone(out["error"])
        self.assertEqual(out["stream_url"], PULSE)
        self.assertEqual(out["stream_type"], "hls")
        self.assertEqual(out["candidates"], [PULSE, ECHO_PROXY])
        self.assertEqual(out["audio"], "pt-BR")

    def test_resolve_tv_sends_season_and_episode(self):
        payload = {
            "ok": True,
            "candidates": [{"provider": "BRFLIX Pulse", "rawUrl": PULSE, "type": "hls", "quality": 720, "dubbed": True}],
        }
        with patch.object(brflix, "_api", return_value=(payload, None)) as api:
            out = brflix.BrflixProvider().resolve_tv("1399", 2, 3)
        self.assertEqual(api.call_args.args[0], {"mediaType": "tv", "tmdbId": "1399", "season": "2", "episode": "3"})
        self.assertEqual(out["stream_url"], PULSE)

    def test_resolve_without_dub_returns_error(self):
        payload = {
            "ok": True,
            "candidates": [{"provider": "BRFLIX Nova", "rawUrl": "https://prod-gg.example.test/orig.m3u8", "type": "hls", "dubbed": False}],
        }
        with patch.object(brflix, "_api", return_value=(payload, None)):
            out = brflix.BrflixProvider().resolve_movie("550")
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "brflix_no_dub")

    def test_resolve_without_streams_maps_upstream_error(self):
        payload = {"ok": False, "error": "Zeus returned no streams for this title"}
        with patch.object(brflix, "_api", return_value=(payload, None)):
            out = brflix.BrflixProvider().resolve_movie("9999999")
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "brflix_no_source")

    def test_non_numeric_id_needs_tmdb(self):
        out = brflix.BrflixProvider().resolve_movie("tt0133093")
        self.assertEqual(out["error"], "brflix_needs_tmdb")


class BrflixSessionTests(unittest.TestCase):
    def setUp(self):
        brflix._cookie_cache.update(value="", at=0.0)

    def test_api_gets_cookie_decrypts_and_retries_after_403(self):
        calls = []
        payload = {"ok": True, "url": "/dynamic-proxy/79f7c.9ljp.com/x.m3u8"}

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            if url == "https://brflix.lat/":
                return _Response(200, cookies={"brflix_pv": "abc.def"})
            if len([1 for u, _ in calls if u.endswith("/zeus-resolve")]) == 1:
                return _Response(403)
            return _Response(200, data={"ok": True, "enc": True, "payload": _pack(payload)})

        with patch.object(brflix.requests, "get", side_effect=fake_get):
            data, err = brflix._api({"mediaType": "movie", "tmdbId": "550"}, "https://brflix.lat/filme/550")
        self.assertIsNone(err)
        self.assertEqual(data, payload)
        api_calls = [(u, k) for u, k in calls if u.endswith("/zeus-resolve")]
        self.assertEqual(len(api_calls), 2)
        self.assertEqual(api_calls[1][1]["headers"]["Cookie"], "brflix_pv=abc.def")
        self.assertEqual(api_calls[1][1]["headers"]["X-Brflix-Enc"], "1")
        self.assertEqual(api_calls[1][1]["params"], {"mediaType": "movie", "tmdbId": "550"})

    def test_api_without_cookie_returns_session_error(self):
        with patch.object(brflix.requests, "get", return_value=_Response(200, cookies={})):
            data, err = brflix._api({"mediaType": "movie", "tmdbId": "550"}, "https://brflix.lat/")
        self.assertIsNone(data)
        self.assertEqual(err, "brflix_session")


class BrflixRegistryTests(unittest.TestCase):
    def test_provider_is_registered_in_the_portuguese_chain(self):
        from streams import registry

        self.assertEqual(brflix.BrflixProvider.langs, ("pt-BR",))
        self.assertEqual(registry.get_provider("brflix").name, "brflix")
        self.assertEqual(registry.chain_for_lang("pt-BR")[0], "brflix")
        self.assertNotIn("brflix", registry._MOVIE_ONLY_PROVIDERS)
        self.assertEqual(registry.normalize_source("brflix.lat"), "brflix")


if __name__ == "__main__":
    unittest.main()
