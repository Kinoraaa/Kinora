import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from streams.providers import hosters, vsembed


def _response(status=200, headers=None, text=""):
    return SimpleNamespace(status_code=status, headers=headers or {}, text=text)


class VsembedCryptoTest(unittest.TestCase):
    def test_key_and_iv_follow_player_bundle(self):
        # Puntos de código de los caracteres fijos, recortados a 32 dígitos hex.
        self.assertEqual(vsembed._key(20426).hex(), "1d54a1d53c1d56e1d6811d53c1d6831d")
        # Emojis de sal + "vsembed.com" en hex, recortado a 32 dígitos.
        self.assertEqual(vsembed._iv("vsembed.com").hex(), "1f5101f5dd1f5111f6aa1f6e126a1767")

    def test_round_trip(self):
        blob = vsembed.encrypt('{"stream":{"hls":"https://cdn.example/master.txt"}}', "vsembed.com")
        self.assertEqual(json.loads(vsembed.decrypt(blob, "vsembed.com"))["stream"]["hls"],
                         "https://cdn.example/master.txt")


class ResolveVsembedTest(unittest.TestCase):
    def test_tracking_header_is_decrypted_into_hls(self):
        payload = json.dumps({"stream": {"hls": "https://s2.cdn.example/a/master.txt", "tiktok": "x"}})
        header = vsembed.encrypt(payload, "vsembed.com")
        with patch.object(vsembed.http_client, "get", return_value=_response(204, {"x-tracking": header})) as get:
            self.assertEqual(vsembed.resolve_vsembed("https://vsembed.com/wlmxb"),
                             ["https://s2.cdn.example/a/master.txt"])
        self.assertIn("/api/stream/tracking?c=", get.call_args.args[0])

    def test_missing_header_or_foreign_host_returns_empty(self):
        with patch.object(vsembed.http_client, "get", return_value=_response(204, {})):
            self.assertEqual(vsembed.resolve_vsembed("https://vsembed.com/wlmxb"), [])
        self.assertEqual(vsembed.resolve_vsembed("https://example.com/wlmxb"), [])


class StreamwishRedirectTest(unittest.TestCase):
    def test_datacenter_redirect_goes_through_vsembed(self):
        def fake_get(url, **kwargs):
            if "streamwish.top" in url:
                return _response(302, {"location": "https://vsembed.com/wlmxb"})
            return _response(200, text="<html>Loading</html>")

        with patch.object(hosters.http_client, "get", side_effect=fake_get), \
             patch.object(hosters, "STREAMWISH_MIRRORS", ("streamwish.top", "streamwish.to")), \
             patch("streams.providers.vsembed.resolve_vsembed", return_value=["https://cdn/master.txt"]) as vs:
            self.assertEqual(hosters.resolve_streamwish("https://streamwish.to/e/abc123"),
                             ["https://cdn/master.txt"])
        vs.assert_called_once()
        self.assertEqual(vs.call_args.args[0], "https://vsembed.com/wlmxb")


if __name__ == "__main__":
    unittest.main()
