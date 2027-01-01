"""Byse (byseraguci, byse*, filemoon): atestación, proof of work y playback."""
import base64
import hashlib
import json
import os
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streams import host_headers, hoster_gate
from streams.providers import hosters

SOURCE = "https://edge.example.test/hls2/01/11700/demo_x/master.m3u8?t=tok&s=1&e=10800"
EMBED = "https://byseraguci.com/e/abc12345/demo.mp4"
FRAME = "https://frame.example.test/x/abc12345"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_b64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _playback(url: str = SOURCE) -> dict:
    key = bytes(range(32))
    iv = bytes(range(12))
    body = {"sources": [{"quality": "x", "label": "1080p", "url": url}]}
    ciphertext = AESGCM(key).encrypt(iv, json.dumps(body).encode(), None)
    return {
        "algorithm": "AES-256-GCM",
        "iv": _b64url(iv),
        "payload": _b64url(ciphertext),
        "key_parts": [_b64url(key)],
        "version": 0,
    }


class _Response:
    def __init__(self, status_code=200, data=None, text=""):
        self.status_code = status_code
        self._data = data
        self.text = text if text else (json.dumps(data) if data is not None else "")

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


class ByseChallengesTests(unittest.TestCase):
    def test_pow_matches_the_scalar_reference(self):
        self.assertEqual(hoster_gate.byse_pow("abc", 6), "85")
        self.assertGreaterEqual(hoster_gate.byse_leading_zeros(hoster_gate.byse_hash_words("abc:85")), 6)
        self.assertLess(hoster_gate.byse_leading_zeros(hoster_gate.byse_hash_words("abc:84")), 6)

    def test_pow_zero_difficulty_is_immediate(self):
        self.assertEqual(hoster_gate.byse_pow("abc", 0), "0")

    def test_fingerprint_token_signs_the_body(self):
        fingerprint = hoster_gate.byse_fingerprint()
        body, signature = fingerprint["token"].split(".")
        self.assertEqual(signature, _b64url(hashlib.sha256(body.encode("ascii")).digest()))
        data = json.loads(_decode_b64url(body))
        self.assertEqual(data["viewer_id"], fingerprint["viewer_id"])
        self.assertEqual(data["device_id"], fingerprint["device_id"])
        self.assertNotIn("iat", fingerprint)
        self.assertNotIn("exp", fingerprint)

    def test_attest_signs_the_nonce_with_p256(self):
        payload = hoster_gate.byse_attest({"challenge_id": "cid", "nonce": "nonce-1"})
        self.assertEqual(payload["challenge_id"], "cid")
        self.assertEqual(payload["nonce"], "nonce-1")
        self.assertEqual(payload["client"]["user_agent"], hoster_gate.BYSE_UA)
        public = payload["public_key"]
        self.assertEqual((public["crv"], public["kty"]), ("P-256", "EC"))
        x = int.from_bytes(_decode_b64url(public["x"]), "big")
        y = int.from_bytes(_decode_b64url(public["y"]), "big")
        key = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
        signature = _decode_b64url(payload["signature"])
        self.assertEqual(len(signature), 64)
        der = encode_dss_signature(
            int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
        )
        key.verify(der, b"nonce-1", ec.ECDSA(hashes.SHA256()))


class ByseSwitchedOffTests(unittest.TestCase):
    """Sin `STREAM_BYSE=1` no se le pide nada ni se calcula nada."""

    def test_nothing_of_byse_runs_by_default(self):
        with patch.dict("os.environ"), \
             patch.object(hosters.http_client, "get", return_value=_Response(404)) as get, \
             patch.object(hosters.http_client, "post") as post, \
             patch.object(hoster_gate, "byse_pow") as pow_, patch.object(hoster_gate, "byse_attest") as attest:
            os.environ.pop("STREAM_BYSE", None)
            self.assertEqual(hosters.resolve_byse_source(EMBED), ([], {}))
            get.assert_not_called()
            hosters.resolve_hoster_source(EMBED)
            hosters.resolve_hoster_source("https://bysekoze.com/e/abc12345")
            with patch.object(hosters, "_get", return_value="<title>Byse Frontend</title>"):
                for host in ("filemoon.sx", "filemoon.to", "byselapuix.com", "byse.sx"):
                    hosters.resolve_hoster_source(f"https://{host}/e/abc12345")
            for unused in (post, pow_, attest):
                unused.assert_not_called()

    def test_its_domains_go_back_to_their_previous_route(self):
        with patch.dict("os.environ"):
            os.environ.pop("STREAM_BYSE", None)
            self.assertEqual(hosters._host_family("https://bysekoze.com/e/abc12345"), "filemoon")
            self.assertEqual(hosters._host_family(EMBED), "generic")

    def test_the_switch_also_turns_it_on_for_filemoon(self):
        with patch.dict("os.environ", {"STREAM_BYSE": "1"}):
            for url in (
                "https://filemoon.sx/d/abc12345",
                "https://filemoon.to/e/abc12345",
                "https://byselapuix.com/d/abc12345",
                "https://byse.sx/embed-abc12345.html",
            ):
                self.assertEqual(hosters._host_family(url), "filemoon", url)
                self.assertTrue(hosters._is_byse_host(url), url)
            with patch.object(
                hosters, "resolve_byse_source",
                return_value=([SOURCE], {"User-Agent": hoster_gate.BYSE_UA}),
            ) as source:
                streams, headers = hosters.resolve_hoster_source("https://filemoon.sx/d/abc12345")
            self.assertEqual(streams, [SOURCE])
            self.assertEqual(headers["User-Agent"], hoster_gate.BYSE_UA)
            source.assert_called_once()

    def test_filemoon_stays_off_without_the_switch(self):
        for value in ("", "0"):
            with patch.dict("os.environ", {"STREAM_BYSE": value}):
                self.assertFalse(hosters._is_byse_host("https://filemoon.sx/d/abc12345"))
                self.assertFalse(hosters._is_byse_host("https://byselapuix.com/d/abc12345"))


class ByseSourceTests(unittest.TestCase):
    def setUp(self):
        switch = patch.dict("os.environ", {"STREAM_BYSE": "1"})
        switch.start()
        self.addCleanup(switch.stop)
        host_headers.clear()

    def test_stream_cdn_passes_the_proxy_allowlist(self):
        from streams import hls_local

        self.assertTrue(hls_local._host_allowed("edge.q2f77zys.com"))

    def test_extracts_codes_from_byse_routes(self):
        self.assertEqual(hosters._byse_code(EMBED), "abc12345")
        self.assertEqual(hosters._byse_code("https://bysekoze.com/e/abc12345"), "abc12345")
        self.assertEqual(hosters._byse_code("https://filemoon.to/d/abc12345?x=1"), "abc12345")
        self.assertEqual(hosters._byse_code("https://byse.sx/embed-abc12345.html"), "abc12345")
        self.assertIsNone(hosters._byse_code("https://byseraguci.com/e/" + "a" * 40))

    def test_byse_hosts_are_filemoon_family(self):
        for url in ("https://byseraguci.com/e/abc12345",
                    "https://bysekoze.com/e/abc12345",
                    "https://bysewihe.com/e/abc12345",
                    "https://streamlyplayero.online/e/abc12345"):
            self.assertEqual(hosters._host_family(url), "filemoon", url)

    def test_full_flow_attests_solves_and_decrypts_playback(self):
        calls = []

        def get(url, **kwargs):
            calls.append(("GET", url, kwargs))
            if url == "https://byseraguci.com/api/videos/abc12345/details":
                return _Response(data={"embed_frame_url": FRAME})
            if url == "https://frame.example.test/api/videos/abc12345/embed/settings":
                return _Response(data={"captcha_required": True})
            return _Response(404, text="not found")

        def post(url, **kwargs):
            calls.append(("POST", url, kwargs))
            headers = kwargs.get("headers") or {}
            body = json.loads((kwargs.get("data") or b"{}").decode())
            if url.endswith("/api/videos/access/challenge"):
                return _Response(data={"challenge_id": "cid", "nonce": "nonce-1"})
            if url.endswith("/api/videos/access/attest"):
                self.assertEqual(body["nonce"], "nonce-1")
                return _Response(data={
                    "token": "attest-token", "viewer_id": "v1", "device_id": "d1", "confidence": 0.9,
                })
            if url.endswith("/embed/captcha"):
                self.assertEqual(body["fingerprint"]["token"], "attest-token")
                return _Response(data={"pow_nonce": "abc", "pow_difficulty": 6, "pow_token": "pow-token"})
            if url.endswith("/embed/captcha/verify"):
                self.assertEqual(body["solution"], "85")
                self.assertEqual(body["fingerprint"]["viewer_id"], "v1")
                return _Response(data={"status": "ok", "token": "captcha-token"})
            if url.endswith("/embed/playback"):
                self.assertEqual(headers.get("X-Captcha-Token"), "captcha-token")
                self.assertEqual(headers.get("Origin"), "https://frame.example.test")
                self.assertEqual(headers.get("Referer"), "https://frame.example.test/")
                self.assertEqual(headers.get("X-Embed-Parent"), EMBED)
                self.assertEqual(body["fingerprint"]["device_id"], "d1")
                return _Response(data={"playback": _playback()})
            return _Response(403, text="forbidden")

        with patch.object(hosters.http_client, "get", side_effect=get), \
                patch.object(hosters.http_client, "post", side_effect=post):
            streams, headers = hosters.resolve_byse_source(EMBED)

        self.assertEqual(streams, [SOURCE])
        self.assertEqual(headers["User-Agent"], hoster_gate.BYSE_UA)
        self.assertEqual(headers["Referer"], "https://frame.example.test/")
        self.assertEqual(host_headers.headers_for(SOURCE)["User-Agent"], hoster_gate.BYSE_UA)
        self.assertTrue(any(url.endswith("/embed/playback") for kind, url, _ in calls if kind == "POST"))

    def test_plain_sources_are_accepted_without_captcha(self):
        seen = {}

        def get(url, **kwargs):
            if url.endswith("/details"):
                return _Response(data={})
            if url.endswith("/embed/settings"):
                return _Response(data={"captcha_required": False})
            return _Response(404, text="")

        def post(url, **kwargs):
            seen[url] = kwargs
            return _Response(data={"sources": [{"url": "/stream/demo.m3u8"}, {"url": SOURCE}]})

        with patch.object(hosters.http_client, "get", side_effect=get), \
                patch.object(hosters.http_client, "post", side_effect=post):
            streams, _headers = hosters.resolve_byse_source(EMBED)

        self.assertEqual(streams, ["https://byseraguci.com/stream/demo.m3u8", SOURCE])
        playback_call = next(value for url, value in seen.items() if url.endswith("/playback"))
        self.assertIn("token", json.loads(playback_call["data"].decode())["fingerprint"])

    def test_failed_attestation_returns_no_streams(self):
        with patch.object(hosters.http_client, "get", return_value=_Response(404, text="")), \
                patch.object(hosters.http_client, "post", return_value=_Response(403, text="denied")):
            self.assertEqual(hosters.resolve_byse_source(EMBED)[0], [])


class HostHeadersTests(unittest.TestCase):
    def setUp(self):
        host_headers.clear()

    def test_remembers_headers_per_host_and_expires(self):
        host_headers.remember(SOURCE, {"User-Agent": "Mobile UA"}, ttl=30)
        self.assertEqual(host_headers.headers_for(SOURCE), {"User-Agent": "Mobile UA"})
        self.assertEqual(host_headers.headers_for("https://other.example.test/x.m3u8"), {})
        self.assertEqual(host_headers.headers_for(SOURCE, now=time.monotonic() + 120), {})


if __name__ == "__main__":
    unittest.main()
