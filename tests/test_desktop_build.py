import base64
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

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

    def test_private_key_stays_out_of_the_repository(self):
        self.assertFalse(publish.KEY.is_relative_to(ROOT))
        self.assertEqual(set(re.findall(r"<(\w+)>", publish.PUBLIC.read_text())), {"RSAKeyValue", "Modulus", "Exponent"})


if __name__ == "__main__":
    unittest.main()
