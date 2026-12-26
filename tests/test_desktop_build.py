import base64
import hashlib
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import server
from streams import registry

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("desktop_build", ROOT / "desktop/build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
sys.modules["build"] = build
spec = importlib.util.spec_from_file_location("desktop_publish", ROOT / "desktop/publicar.py")
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)
del sys.modules["build"]


class DesktopBuildTests(unittest.TestCase):
    def test_engine_ships_every_provider_and_nothing_from_the_server(self):
        files = set(build.engine_modules())
        for lang in ("es-MX", "es-ES", "en-US", "fr-FR", "ja-JP"):
            for name in registry.chain_for_lang(lang):
                module = type(registry.get_provider(name)).__module__
                self.assertIn(module.replace(".", "/") + ".py", files)
        for private in ("admin", "desktop_auth", "portal", "rooms", "xuper_live"):
            self.assertNotIn(f"streams/{private}.py", files)
        self.assertFalse([f for f in files if f.startswith(("streams/livechat", "streams/legacy"))])

    def test_manifest_signature_covers_everything_the_app_trusts(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / "Kinora-9.9.9.exe"
            exe.write_bytes(b"kinora")
            envelope = json.loads(publish.manifest(key, exe, "9.9.9", "Más rápido"))
        key.public_key().verify(base64.b64decode(envelope["firma"]), envelope["datos"].encode(),
                                padding.PKCS1v15(), hashes.SHA256())
        data = json.loads(envelope["datos"])
        self.assertEqual({"version", "archivo", "bytes", "sha256", "notas"}, set(data))
        self.assertEqual((data["version"], data["archivo"], data["bytes"]), ("9.9.9", "Kinora-9.9.9.exe", "6"))

    def test_providers_can_never_pass_as_a_program(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with tempfile.TemporaryDirectory() as temp:
            pack = Path(temp) / "proveedores-20260102030405.zip"
            pack.write_bytes(b"kinora")
            envelope = json.loads(publish.providers_manifest(key, pack, "20260102030405", "abc"))
        key.public_key().verify(base64.b64decode(envelope["firma"]), envelope["datos"].encode(),
                                padding.PKCS1v15(), hashes.SHA256())
        data = json.loads(envelope["datos"])
        self.assertEqual({"tipo", "numero", "python", "fuentes", "archivo", "bytes", "sha256"}, set(data))
        self.assertEqual(data["tipo"], "proveedores")

    def test_published_providers_match_their_signature(self):
        numbers = {name: int.from_bytes(base64.b64decode(value), "big")
                   for name, value in re.findall(r"<(Modulus|Exponent)>([^<]+)<", publish.PUBLIC.read_text())}
        key = rsa.RSAPublicNumbers(numbers["Exponent"], numbers["Modulus"]).public_key()
        published = set()
        for sheet in publish.PROVIDERS.glob("*.json"):
            envelope = json.loads(sheet.read_text(encoding="utf-8"))
            key.verify(base64.b64decode(envelope["firma"]), envelope["datos"].encode(), padding.PKCS1v15(), hashes.SHA256())
            data = json.loads(envelope["datos"])
            self.assertEqual(sheet.stem, data["tipo"])
            self.assertEqual(data["archivo"], f"{data['tipo']}-{data['numero']}.zip")
            self.assertEqual(data["sha256"], hashlib.sha256((publish.PROVIDERS / data["archivo"]).read_bytes()).hexdigest())
            published |= {sheet.name, data["archivo"]}
        self.assertIn("proveedores.json", published)
        self.assertEqual(published, {f.name for f in publish.PROVIDERS.iterdir()})
        for name in published:
            self.assertTrue(server._is_public_asset(f"/motor/{name}"))
        for path in ("/motor/", "/motor/clave.pem", "/motor/../.env", "/motor/proveedores-1.zip", "/motor/x/proveedores.json"):
            self.assertFalse(server._is_public_asset(path))

    def test_tv_files_are_signed_and_cannot_be_confused_with_the_pc_ones(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "x"
            file.write_bytes(b"kinora")
            app = json.loads(json.loads(publish.tv_manifest(key, file, "1.2.3", ""))["datos"])
            pack = json.loads(json.loads(publish.providers_manifest(
                key, file, "20260102030405", "abc", kind="proveedores-tv", python="3.11"))["datos"])
        self.assertEqual((app["tipo"], app["version"]), ("tv", "1.2.3"))
        self.assertEqual((pack["tipo"], pack["python"]), ("proveedores-tv", "3.11"))
        self.assertIn(b"BEGIN CERTIFICATE", publish.certificate(key))
        gradle = (ROOT / "tv/app/build.gradle").read_text(encoding="utf-8")
        self.assertIn(f"version = '{build.TV_TAG}'", gradle)
        # La de verdad cierra el motor en TV de 32 bits.
        self.assertNotIn("install 'cryptography", gradle)

    def test_private_key_stays_out_of_the_repository(self):
        self.assertFalse(publish.KEY.is_relative_to(ROOT))
        self.assertEqual(set(re.findall(r"<(\w+)>", publish.PUBLIC.read_text())), {"RSAKeyValue", "Modulus", "Exponent"})


if __name__ == "__main__":
    unittest.main()
