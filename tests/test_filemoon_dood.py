import base64
import json
import unittest
from unittest import mock

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streams import hoster_gate
from streams.providers import hosters

SOURCE_URL = "https://edge.test/hls2/10/1/abc_x/master.m3u8?t=x&s=1"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def playback_with_sources(*, version=4, parts=30, key_bytes=None, sources=None):
    """Playback como el de filemoon: clave en dos trozos de `key_parts`."""
    key = key_bytes or bytes(range(32))
    filler = [_b64url(bytes([n]) * 24) for n in range(parts)]
    first, second = version - 1, 30 - version
    filler[first] = _b64url(key[:16])
    filler[second] = _b64url(key[16:])
    iv = bytes(range(12))
    body = {"sources": sources if sources is not None else [
        {"quality": "x", "label": "1080p", "url": SOURCE_URL},
    ]}
    payload = AESGCM(key).encrypt(iv, json.dumps(body).encode(), None)
    return {
        "algorithm": "AES-256-GCM",
        "iv": _b64url(iv),
        "payload": _b64url(payload),
        "key_parts": filler,
        "version": version,
    }


class FilemoonPlaybackTests(unittest.TestCase):
    def test_decrypts_the_sources_with_the_version_pair(self):
        playback = playback_with_sources()
        self.assertEqual(len(hoster_gate.filemoon_key(playback)), 32)
        sources = hoster_gate.decrypt_filemoon(playback)
        self.assertEqual([s["url"] for s in sources], [SOURCE_URL])

    def test_falls_back_to_all_parts_when_version_is_missing(self):
        key = bytes(range(32))
        playback = {
            "algorithm": "AES-256-GCM",
            "iv": _b64url(bytes(12)),
            "payload": _b64url(AESGCM(key).encrypt(
                bytes(12), json.dumps({"sources": [{"url": SOURCE_URL}]}).encode(), None,
            )),
            "key_parts": [_b64url(key[:16]), _b64url(key[16:])],
        }
        self.assertEqual(hoster_gate.decrypt_filemoon(playback)[0]["url"], SOURCE_URL)

    def test_returns_nothing_for_a_broken_payload(self):
        self.assertEqual(hoster_gate.decrypt_filemoon({}), [])
        self.assertEqual(hoster_gate.decrypt_filemoon({"payload": "x", "iv": "y", "key_parts": []}), [])
        broken = playback_with_sources()
        broken["payload"] = _b64url(b"not really a ciphertext")
        self.assertEqual(hoster_gate.decrypt_filemoon(broken), [])


class FilemoonResolverTests(unittest.TestCase):
    def test_reads_the_api_and_decrypts_the_streams(self):
        class Response:
            status_code = 200

            def __init__(self, data):
                self._data = data

            def json(self):
                return self._data

        with mock.patch.object(hosters.http_client, "get", return_value=Response(
            {"playback": playback_with_sources()},
        )):
            streams = hosters.resolve_filemoon("https://kerapoxy.cc/e/z13fn0d4hsn8")
        self.assertEqual(streams, [SOURCE_URL])

    def test_falls_back_to_the_html_player(self):
        class Response:
            status_code = 200
            text = '<script>sources:[{file:"https://cdn.test/stream/aaa/bbb/master.m3u8"}]</script>'

            def json(self):
                raise ValueError("es HTML, no JSON")

        with mock.patch.object(hosters.http_client, "get", return_value=Response()):
            streams = hosters.resolve_filemoon("https://kerapoxy.cc/e/z13fn0d4hsn8")
        self.assertIn("https://cdn.test/stream/aaa/bbb/master.m3u8", streams)


class DoodResolverTests(unittest.TestCase):
    def test_my3cloud_and_download_path_are_dood(self):
        self.assertEqual(hosters._host_family("https://my3cloud.com/d/rk5tmsf5tzfr"), "dood")
        self.assertEqual(hosters._file_code_from_url("https://my3cloud.com/d/rk5tmsf5tzfr"), "rk5tmsf5tzfr")

    def test_download_page_follows_the_e_embed(self):
        seen = []

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Download:
            status_code = 200
            url = "https://playmogo.com/d/rk5tmsf5tzfr"
            text = '<iframe src="/e/rk5tmsf5tzfr"></iframe>' + "x" * 600

        class Embed:
            status_code = 200
            url = "https://playmogo.com/e/rk5tmsf5tzfr"
            text = (
                '<html><script>const t="token=abc123def456"; const p="/pass_md5/hash/extra";</script>'
                + "x" * 600 + "</html>"
            )

        class Prefix:
            status_code = 200
            text = "https://cdn.test/videoprefix"

        def fake_get(url, **kwargs):
            seen.append(url)
            if "/pass_md5/" in url:
                return Prefix()
            if "/d/" in url:
                return Download()
            return Embed()

        with mock.patch.object(hosters.http_client, "session", return_value=Session()), \
                mock.patch.object(hosters.http_client, "get", side_effect=fake_get):
            streams = hosters.resolve_dood("https://my3cloud.com/d/rk5tmsf5tzfr")

        self.assertEqual(seen[0], "https://my3cloud.com/d/rk5tmsf5tzfr")
        self.assertTrue(seen[1].endswith("/e/rk5tmsf5tzfr"))
        self.assertEqual(seen[2], "https://playmogo.com/pass_md5/hash/extra")
        self.assertTrue(streams[0].startswith("https://cdn.test/videoprefix"))

    def test_asks_pass_md5_to_the_redirected_host(self):
        seen = []

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Embed:
            status_code = 200
            url = "https://playmogo.com/e/05rphottezbc"
            text = (
                '<html><script>const t="token=abc123def456"; const p="/pass_md5/hash/extra";</script>'
                + "x" * 600 + "</html>"
            )

        class Prefix:
            status_code = 200
            text = "https://cdn.test/videoprefix"

        def fake_get(url, **kwargs):
            seen.append(url)
            return Embed() if "/e/" in url else Prefix()

        with mock.patch.object(hosters.http_client, "session", return_value=Session()), \
                mock.patch.object(hosters.http_client, "get", side_effect=fake_get):
            streams = hosters.resolve_dood("https://dood.to/e/05rphottezbc")

        self.assertEqual(seen[1], "https://playmogo.com/pass_md5/hash/extra")
        self.assertTrue(streams[0].startswith("https://cdn.test/videoprefix"))
        self.assertIn("token=abc123def456", streams[0])

    def test_returns_nothing_when_pass_md5_answers_html(self):
        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Embed:
            status_code = 200
            url = "https://dood.to/e/abc"
            text = '<script>"/pass_md5/h/e"</script>' + "x" * 600

        class Prefix:
            status_code = 200
            text = "<html>nope</html>"

        def fake_get(url, **kwargs):
            return Embed() if "/e/" in url else Prefix()

        with mock.patch.object(hosters.http_client, "session", return_value=Session()), \
                mock.patch.object(hosters.http_client, "get", side_effect=fake_get):
            self.assertEqual(hosters.resolve_dood("https://dood.to/e/abc"), [])


if __name__ == "__main__":
    unittest.main()
