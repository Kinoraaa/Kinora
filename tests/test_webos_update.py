"""App de LG: el script que pide la instalación y la clave pública que lleva la extensión."""
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHA = "0123456789abcdef" * 4
SH = shutil.which("sh")
spec = importlib.util.spec_from_file_location("webos_build", ROOT / "webos/build.py")
webos_build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(webos_build)


class BuildTests(unittest.TestCase):
    def test_extension_carries_the_public_key_of_the_other_apps(self):
        text = webos_build.public_key_js().decode()
        key = json.loads(text[text.index("{"):text.rindex("}") + 1])
        self.assertEqual(key["kty"], "RSA")
        self.assertGreaterEqual(len(key["n"]), 340)
        self.assertNotIn("=", key["n"])
        self.assertEqual(set(key), {"kty", "n", "e"})


@unittest.skipUnless(SH, "sin sh")
class UpdateScriptTests(unittest.TestCase):
    def ask(self, key, reply):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            (folder / "luna-send-pub").write_bytes(
                f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{folder.as_posix()}/args'\necho '{reply}'\n".encode())
            (folder / "luna-send-pub").chmod(0o755)
            # `sleep 900` mantendría viva la prueba: aquí dura poco
            (folder / "sleep").write_bytes(b'#!/bin/sh\n[ "$1" = 900 ] && exit 0\nexec /bin/sleep 0.2\n')
            (folder / "sleep").chmod(0o755)
            data = json.dumps({"k": key}, separators=(",", ":")).encode()
            code = ('p() { command -v cygpath >/dev/null && cygpath -u "$1" || echo "$1"; }; '
                    'CN_RUN_DIR=$(p "$1"); export CN_RUN_DIR; PATH="$CN_RUN_DIR:/usr/bin:/bin:$PATH"; export PATH; exec sh "$(p "$2")"')
            done = subprocess.run([SH, "-c", code, "sh", str(folder), str(ROOT / "webos/app/update.sh")],
                                  input=struct.pack("<I", len(data)) + data, capture_output=True, timeout=40, env=dict(os.environ))
            self.assertEqual(struct.unpack("<I", done.stdout[:4])[0], len(done.stdout) - 4, done.stderr)
            args = folder / "args"
            return json.loads(done.stdout[4:])["ok"], args.read_text(encoding="utf-8") if args.is_file() else ""

    def test_asks_homebrew_channel_for_that_version(self):
        ok, args = self.ask(SHA + "1.0.12______", '{"statusText":"Downloading"}')
        self.assertEqual(ok, 1)
        self.assertIn("luna://org.webosbrew.hbchannel.service/install", args)
        request = json.loads(args[args.index("{"):])
        self.assertEqual(request["ipkUrl"], "https://app.kinora.com.co/Kinora-LG-1.0.12.ipk")
        self.assertEqual(request["ipkHash"], SHA)

    def test_says_no_without_homebrew_channel(self):
        self.assertEqual(self.ask(SHA + "1.0.1_______", '{"returnValue":false,"errorText":"Service does not exist"}')[0], 0)

    def test_rejects_anything_that_is_not_a_version_and_a_hash(self):
        for key in (SHA + "1.0__________"[:12], SHA + "1.0.1.2_____", SHA + "$(id)_______", "G" * 64 + "1.0.1_______", "1.0.1"):
            self.assertEqual(self.ask(key, '{"statusText":"x"}'), (0, ""), key)


if __name__ == "__main__":
    unittest.main()
