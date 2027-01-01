#!/usr/bin/env python3
"""Revisa el .ipk generado y ejecuta su run.sh con un navegador y un servicio de ajustes de mentira.

  python webos/tests/test_ipk.py [RUTA.ipk]      # hace falta un `sh` (en Windows, el de Git)
"""
import functools
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import build  # noqa: E402

VERSION = (HERE.parent / "version.txt").read_text().strip()
IPK = HERE.parent / "dist" / f"{build.APP_ID}_{VERSION}_arm.ipk"
PIN = json.loads((HERE.parent / "chromium.json").read_text())
BASE = f"usr/palm/applications/{build.APP_ID}"
read_ipk = functools.lru_cache(maxsize=1)(lambda: build.read_app(IPK.read_bytes(), build.APP_ID))  # tarda segundos
SHELL = shutil.which("dash") or shutil.which("sh")


class Ipk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.members = build.ar_members(IPK.read_bytes())
        cls.files = read_ipk()

    def test_members_and_modes(self):
        self.assertEqual(list(self.members), ["debian-binary", "control.tar.gz", "data.tar.gz"])
        with tarfile.open(fileobj=io.BytesIO(self.members["data.tar.gz"])) as tar:
            modes = {m.name: m.mode for m in tar}
        self.assertEqual(modes[BASE + "/data"], 0o1777)
        for name in ("bin/run", "bin/run.sh", "bin/kinora-update", "browser/chrome"):
            self.assertEqual(modes[f"{BASE}/{name}"], 0o755, name)
        self.assertFalse([n for n in modes if PIN["app_id"] in n])

    def test_appinfo(self):
        info = json.loads(self.files["appinfo.json"][0])
        self.assertEqual((info["id"], info["version"], info["main"], info["type"]), (build.APP_ID, VERSION, "bin/run", "native"))
        for key in ("icon", "largeIcon", "splashBackground"):
            self.assertIn(info[key], self.files)

    def test_engine_is_untouched(self):
        cached = HERE.parent / ".cache" / PIN["url"].rsplit("/", 1)[1]
        if not cached.is_file():
            self.skipTest("sin el paquete original en .cache")
        before = build.read_app(cached.read_bytes(), PIN["app_id"])
        changed = {n for n in before if n in self.files and before[n] != self.files[n]}
        self.assertEqual(changed, {
            "appinfo.json", "icon.png", "largeIcon.png", "splash.png", "bin/run.sh", "bin/readahead.list",
            "browser/locales/en-US.pak", "ext/tvtools/manifest.json", "ext/tvtools/settings.js"})

    def test_extension_files_exist(self):
        manifest = json.loads(self.files["ext/tvtools/manifest.json"][0])
        names = [manifest["background"]["service_worker"]] + [js for s in manifest["content_scripts"] for js in s["js"]]
        for name in names:
            self.assertIn("ext/tvtools/" + name, self.files)

    def test_shell_files_have_no_cr(self):
        for name in ("bin/run.sh", "bin/kinora-update", "browser.flags", "fonts.conf"):
            self.assertNotIn(b"\r", self.files[name][0], name)


@unittest.skipUnless(SHELL, "sin sh")
class Start(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.app = self.tmp / build.APP_ID
        for name, (data, _) in read_ipk().items():
            if name.startswith(("bin/", "ext/", "browser.flags", "appinfo.json", "fonts.conf")):
                target = self.app / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        self.script(self.app / "browser/chrome", 'printf "%s\\n" "$@" > "$OUT_ARGS"')
        (self.tmp / "run").mkdir()

    @staticmethod
    def script(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"#!/bin/sh\n{body}\n".encode())
        path.chmod(0o755)

    def start(self, launch="{}", country="ESP", ui="es-ES"):
        country = f'"country":"{country}"' if country else '"x":1'
        ui = f'"localeInfo":{{"locales":{{"UI":"{ui}"}}}}' if ui else '"x":1'
        self.script(self.tmp / "tools/luna-send-pub",
                    f"""case "$*" in *localeInfo*) echo '{{"returnValue":true,"settings":{{{ui}}}}}' ;;
*country*) echo '{{"returnValue":true,"settings":{{{country}}}}}' ;; *) echo '{{"returnValue":false}}' ;; esac""")
        args = self.tmp / "args.txt"
        env = {**os.environ, "CN_RUN_DIR": (self.tmp / "run").as_posix(), "OUT_ARGS": args.as_posix(),
               "TOOLS": (self.tmp / "tools").as_posix()}
        run = (self.app / "bin/run.sh").as_posix()
        # /bin/sh de cygwin no entiende "C:/...": se pasa a su propia forma de ruta
        code = ('p() { command -v cygpath >/dev/null && cygpath -u "$1" || echo "$1"; }; r=$(p "$1"); shift; '
                'export CN_RUN_DIR=$(p "$CN_RUN_DIR") OUT_ARGS=$(p "$OUT_ARGS") PATH="$(p "$TOOLS"):/usr/bin:/bin:$PATH"; exec "$SH_BIN" "$r" "$@"')
        env["SH_BIN"] = Path(SHELL).stem
        sh = shutil.which("sh") or SHELL
        done = subprocess.run([sh, "-c", code, "sh", run, launch], env=env, timeout=50,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.assertTrue(args.is_file(), done.stderr)
        return args.read_text().splitlines()

    def test_first_start(self):
        args = self.start()
        self.assertIn("--kiosk", args)
        self.assertIn("--accept-lang=es,en", args)
        self.assertIn(f"--class={build.APP_ID}", args)
        self.assertEqual(args[-1], "chrome-extension://ikkplgnegbekkbamfelhaeahnaddgnma/kinora/start.html")
        prefs = json.loads((self.app / "data/profile/Default/Preferences").read_text())
        self.assertIs(prefs["credentials_enable_service"], False)

    def test_kinora_link_and_second_start(self):
        self.start()
        args = self.start('{"target": "https://kinora.com.co/peliculas"}', country="", ui="")
        self.assertTrue(args[-1].endswith("/kinora/start.html#https://kinora.com.co/peliculas"))
        self.assertIn("--accept-lang=es,en", args)

    def test_other_links_are_ignored(self):
        self.assertTrue(self.start('{"target": "https://kinora.com.co.example.com/"}')[-1].endswith("/kinora/start.html"))

    def test_language_from_country(self):
        self.assertIn("--accept-lang=pt,en", self.start(country="BRA", ui=""))

    def test_language_unknown(self):
        self.assertIn("--accept-lang=es,en", self.start(country="", ui=""))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].endswith(".ipk"):
        IPK = Path(sys.argv.pop(1))
    unittest.main()
