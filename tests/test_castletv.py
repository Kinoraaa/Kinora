import base64
import json
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from streams import registry
from streams.providers import castletv
from streams.title_match import TitleVariants

KEY = base64.b64encode(b"0123456789").decode()


def encrypt(payload: str) -> str:
    key = (base64.b64decode(KEY) + b"T!BgJB")[:16]
    padder = padding.PKCS7(128).padder()
    data = padder.update(payload.encode()) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key)).encryptor()
    return base64.b64encode(encryptor.update(data) + encryptor.finalize()).decode()


def ts_packet(pid: int, section: bytes) -> bytes:
    body = bytes([0x47, 0x40 | (pid >> 8), pid & 0xFF, 0x10, 0x00]) + section
    return body + b"\xff" * (188 - len(body))


def ts_segment(streams) -> bytes:
    """PAT + PMT con video H.264 y las pistas de audio dadas (tipo, idioma o None)."""
    pat = bytes([0x00, 0xB0, 13, 0, 1, 0xC1, 0, 0, 0, 1, 0xF0, 0x00]) + b"\0" * 4
    loop = bytes([0x1B, 0xE1, 0x00, 0xF0, 0x00])
    for n, (stream_type, lang) in enumerate(streams):
        desc = bytes([0x0A, 4]) + lang.encode() + b"\0" if lang else b""
        loop += bytes([stream_type, 0xE1, 0x01 + n, 0xF0, len(desc)]) + desc
    head = bytes([0, 1, 0xC1, 0, 0, 0xE1, 0x00, 0xF0, 0x00])
    length = len(head) + len(loop) + 4
    pmt = bytes([0x02, 0xB0 | (length >> 8), length & 0xFF]) + head + loop + b"\0" * 4
    return ts_packet(0, pat) + ts_packet(0x1000, pmt)


ROWS = [
    {"id": "1", "title": "El Camino: A Breaking Bad Movie", "movieType": 2, "publishTime": 1570788000000},
    {"id": "2", "title": "The Bad Guys: Breaking In", "movieType": 1, "publishTime": 1762423200000},
    {"id": "3", "title": "Breaking Bad", "movieType": 1, "publishTime": 1342346400000},
    {"id": "4", "title": "Oppenheimer", "movieType": 2, "publishTime": 1689811200000},
    {"id": "5", "title": "Oppenheimer", "movieType": 2, "publishTime": 1167609600000},
]


class CastleTvTests(unittest.TestCase):
    def test_decrypt_keeps_long_ids_as_text(self):
        cipher = encrypt('{"data": {"id": 6150388343775232123, "title": "Breaking Bad"}}')
        self.assertEqual(castletv.decrypt(cipher, KEY)["data"]["id"], "6150388343775232123")

    def test_pick_row_checks_type_title_and_movie_year(self):
        series = castletv.pick_row(ROWS, TitleVariants(["Breaking Bad"], year=2008), is_tv=True)
        self.assertEqual(series["id"], "3")  # la serie, no El Camino ni The Bad Guys
        movie = castletv.pick_row(ROWS, TitleVariants(["Oppenheimer"], year=2023), is_tv=False)
        self.assertEqual(movie["id"], "4")  # el de 2023, no el homónimo de 2007
        self.assertIsNone(castletv.pick_row(ROWS, TitleVariants(["Breaking"], year=2022), is_tv=False))

    def test_only_the_english_track_is_served(self):
        self.assertEqual(castletv._english_track({"tracks": [
            {"languageId": 1018, "abbreviate": "hi"}, {"languageId": 1003, "abbreviate": "en"},
        ]})["languageId"], 1003)
        self.assertIsNone(castletv._english_track({"tracks": [{"languageId": 1018, "abbreviate": "hi"}]}))

    def test_reads_audio_languages_from_the_ts_pmt(self):
        self.assertEqual(castletv.ts_audio_languages(ts_segment([(0x0F, "hin"), (0x0F, "eng")])), ["hin", "eng"])
        self.assertEqual(castletv.ts_audio_languages(ts_segment([(0x0F, None)])), ["und"])
        self.assertIsNone(castletv.ts_audio_languages(b"#EXTM3U\n"))

    def test_first_audio_must_be_english(self):
        self.assertTrue(castletv.english_audio(["eng"], individual=False))
        self.assertFalse(castletv.english_audio(["hin", "eng"], individual=True))  # Breaking Bad: suena hindi
        self.assertTrue(castletv.english_audio(["und"], individual=True))
        self.assertFalse(castletv.english_audio(["und"], individual=False))
        self.assertFalse(castletv.english_audio(None, individual=True))

    def test_resolve_movie_end_to_end(self):
        def get(path, key, **params):
            if path.endswith("searchByKeyword"):
                return {"rows": ROWS}
            return {"episodes": [{"id": "77", "number": 1, "tracks": [{"languageId": 1003, "abbreviate": "en"}]}]}

        video = {"videos": [{"url": "https://img1.example.com/a/1080.m3u8"}], "videoUrl": "http://insecure/x.m3u8"}
        with (
            patch.object(castletv.BaseProvider, "titles", return_value=TitleVariants(["Oppenheimer"], year=2023)),
            patch.object(castletv, "_security_key", return_value=KEY),
            patch.object(castletv, "_get", side_effect=get),
            patch.object(castletv, "_video", return_value=video) as fetch,
            patch.object(castletv, "_first_audio", return_value=["eng"]),
        ):
            result = castletv.CastleTvProvider().resolve_movie("872585")
            self.assertEqual(result["stream_url"], "https://img1.example.com/a/1080.m3u8")
            self.assertEqual(result["candidates"], ["https://img1.example.com/a/1080.m3u8"])  # solo https
            self.assertEqual(fetch.call_args.args[1:4], ("4", "77", "1003"))
            with patch.object(castletv, "_first_audio", return_value=["hin", "eng"]):
                result = castletv.CastleTvProvider().resolve_movie("872585")
        self.assertEqual(result["error"], "castletv_audio_not_english")

    def test_registered_in_the_english_chain(self):
        self.assertIn("castletv", registry._builtin())
        self.assertIn("castletv", registry._en_chain())
        self.assertNotIn("castletv", registry.CHAINS["es-MX"])
        self.assertEqual(registry._ids_for_provider("castletv", "872585", "tt15398776"), ["872585"])


if __name__ == "__main__":
    unittest.main()
