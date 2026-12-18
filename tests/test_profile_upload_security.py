"""Subidas de foto/portada: solo píxeles; scripts, polyglots y bombas fuera."""
import base64
import io
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from streams import comments, profiles

try:
    from PIL import Image, PngImagePlugin

    HAVE_PIL = profiles._pillow_ready()
except Exception:  # noqa: BLE001
    HAVE_PIL = False

PHP = b"<?php system($_GET['c']); ?>"
SCRIPT = b"<script>alert(document.cookie)</script>"


def _image(fmt, size=(64, 48), **save):
    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 90)).save(out, fmt, **save)
    return out.getvalue()


def _data_url(raw, mime="image/png"):
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


@skipUnless(HAVE_PIL, "Pillow con WebP no disponible")
class ProfileUploadSecurityTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        database = str(Path(directory) / "kinora.sqlite3")
        self.enterContext(patch.multiple(comments, DB_PATH=database, _READY=False, _RANKS={}, _RANKS_AT=0))
        comments.upsert_user({"id": "member", "name": "Member", "provider": "google", "avatar": "/default.png"})

    def _stored(self, result):
        self.assertTrue(result["ok"], result)
        digest = result["profile"]["avatar"].rsplit("/", 1)[-1].split(".")[0]
        data = profiles.get_image(digest)
        self.assertIsNotNone(data)
        return data

    def test_payload_appended_to_a_real_jpeg_does_not_survive(self):
        raw = _image("JPEG") + PHP + SCRIPT
        data = self._stored(profiles.update_profile("member", {"avatar": _data_url(raw, "image/jpeg")}))
        self.assertTrue(data.startswith(b"RIFF") and data[8:12] == b"WEBP")
        self.assertNotIn(b"<?php", data)
        self.assertNotIn(b"<script", data)

    def test_png_text_chunks_and_exif_comments_are_dropped(self):
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", (PHP + SCRIPT).decode())
        raw = _image("PNG", pnginfo=info)
        self.assertIn(b"<?php", raw)
        data = self._stored(profiles.update_profile("member", {"avatar": _data_url(raw)}))
        self.assertNotIn(b"<?php", data)
        self.assertNotIn(b"<script", data)

    def test_script_disguised_as_image_is_rejected(self):
        for raw in (
            PHP + _image("PNG"),                        # «imagen.php.png»: empieza por código
            PHP,                                        # solo el script
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
            b"GIF89a" + PHP,                            # GIF con payload: solo vía Giphy
        ):
            result = profiles.update_profile("member", {"avatar": _data_url(raw)})
            self.assertFalse(result["ok"], raw[:20])

    def test_data_url_must_declare_an_accepted_image_type(self):
        png = _image("PNG")
        for mime in ("image/svg+xml", "text/html", "application/x-php", "image/php"):
            self.assertEqual(profiles.update_profile("member", {"avatar": _data_url(png, mime)})["error"], "bad_image")
        self.assertTrue(profiles.update_profile("member", {"avatar": _data_url(png, "image/png")})["ok"])

    def test_format_and_signature_must_agree(self):
        # Un PNG con la firma de JPEG delante no es ni lo uno ni lo otro.
        self.assertIsNone(profiles._encode(b"\xff\xd8\xff" + _image("PNG"), "avatar"))

    def test_decompression_bomb_is_rejected_from_the_header(self):
        # PNG mínimo que declara 20000×20000 (400 Mpx) con datos casi vacíos.
        def chunk(kind, body):
            return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")

        header = (20000).to_bytes(4, "big") * 2 + bytes([8, 2, 0, 0, 0])
        bomb = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00" * 64)) + chunk(b"IEND", b"")
        self.assertIsNone(profiles._encode(bomb, "avatar"))

    def test_non_text_payloads_are_ignored(self):
        self.assertIsNone(profiles._decode_upload({"file": "x"}))
        self.assertIsNone(profiles._decode_upload(b"\x89PNG"))
