#!/usr/bin/env python3
"""Validaciones locales rápidas, sin dependencias: sintaxis Python + tests (+ build).

  python scripts/check.py            # sintaxis + tests (segundos)
  python scripts/check.py --build    # además `npm run build`
  python scripts/check.py --force    # ignora la caché de "sin cambios"

Pensado para detectar errores simples ANTES de pedirle ayuda a un modelo: la salida es
corta (archivo:línea: mensaje) y, si el código no cambió desde el último OK, se salta.
Código de salida 1 si algo falla.
"""
import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".ai" / ".check-cache.json"
SKIP_DIRS = {".git", "node_modules", "dist", "build", "__pycache__", "_harness", ".claude"}
BUILD_EXTRA = (
    "index.html",
    "embed.html",
    "terms.html",
    "privacy.html",
    "data/tv-channels.json",
    "data/tv-channels-en.json",
    "vite.config.js",
    "package.json",
    "package-lock.json",
)
TAIL = 30  # líneas de salida que se muestran al fallar


def py_files():
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        out += [Path(dirpath) / f for f in filenames if f.endswith(".py")]
    return sorted(out)


def build_files():
    out = [ROOT / f for f in BUILD_EXTRA if (ROOT / f).exists()]
    for source_dir in ("src", "public"):
        for dirpath, dirnames, filenames in os.walk(ROOT / source_dir):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            out += [Path(dirpath) / f for f in filenames]
    return sorted(out)


def fingerprint(paths):
    h = hashlib.sha1()
    for p in paths:
        h.update(str(p.relative_to(ROOT)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def load_cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_cache(data):
    try:
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def tail(text):
    lines = [l for l in text.strip().splitlines() if l.strip()]
    return "\n".join(lines[-TAIL:])


def check_syntax(files):
    errors = []
    for p in files:
        try:
            ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        except SyntaxError as exc:
            errors.append(f"{p.relative_to(ROOT)}:{exc.lineno}: {exc.msg}")
        except (UnicodeDecodeError, OSError) as exc:
            errors.append(f"{p.relative_to(ROOT)}: {exc}")
    return errors


def run_tests():
    proc = subprocess.run(
        # -b: oculta lo que imprimen los tests que pasan (los providers hacen print).
        # tests/_compat.py se carga antes para que los tests corran también en Python 3.10.
        [sys.executable, "-c",
         "import sys, unittest; sys.path.insert(0, 'tests'); import _compat; "
         "unittest.main(module=None, argv=['unittest', 'discover', '-s', 'tests', '-q', '-b'])"],
        cwd=ROOT, capture_output=True, text=True,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    ran = re.search(r"Ran (\d+) tests?", out)
    skipped = re.search(r"skipped=(\d+)", out)
    summary = f"{ran.group(1) if ran else '?'} tests" + (f", {skipped.group(1)} omitidos" if skipped else "")
    return proc.returncode == 0, summary, out


def run_js_tests():
    """Tests con el runner nativo de Node (< 1 s). Los de `api/` solo donde está esa carpeta: la VM no la tiene."""
    files = sorted(str(p.relative_to(ROOT)) for d in ("tests", "api/dev") for p in (ROOT / d).glob("*.test.mjs"))
    node = shutil.which("node")
    if not files:
        return None, "sin tests .mjs", ""
    if not node:
        return None, "node no encontrado", ""
    proc = subprocess.run([node, "--test", *files], cwd=ROOT, capture_output=True, text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    passed = re.search(r"\bpass (\d+)", out)
    return proc.returncode == 0, f"{passed.group(1) if passed else '?'} tests JS", out


def run_build():
    npm = shutil.which("npm")
    if not npm:
        return None, "npm no encontrado", ""
    proc = subprocess.run([npm, "run", "build", "--silent"], cwd=ROOT, capture_output=True, text=True)
    return proc.returncode == 0, "build", (proc.stdout or "") + (proc.stderr or "")


def providers_outdated():
    """¿Cambió algo del motor desde el último paquete de proveedores? Solo avisa, no falla."""
    try:
        sys.path.insert(0, str(ROOT / "desktop"))
        import build
        import publicar

        sources = build.engine_sources()
        return any(publicar.published_sources(kind) != sources for kind in ("proveedores", "proveedores-tv"))
    except Exception:  # noqa: BLE001 - sin git o sin cryptography no hay nada que avisar
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--build", action="store_true", help="ejecuta también npm run build")
    ap.add_argument("--force", action="store_true", help="ignora la caché de 'sin cambios'")
    ap.add_argument("--app", action="store_true", help="solo avisa si la app tiene proveedores viejos (lo usa deploy.sh)")
    args = ap.parse_args()
    if args.app:
        print("AVISO: las apps de PC o TV siguen con proveedores viejos; en tu PC: python desktop/publicar.py --proveedores, commit y despliega"
              if providers_outdated() else "apps de PC y TV: proveedores al día")
        return 0

    cache = load_cache()
    failed = False

    files = py_files()
    py_fp = fingerprint(files)
    if not args.force and cache.get("py") == py_fp:
        print(f"= sintaxis y tests: sin cambios desde el último OK ({len(files)} archivos .py)")
    else:
        errors = check_syntax(files)
        if errors:
            failed = True
            print(f"FALLO sintaxis ({len(errors)}):")
            print("\n".join("  " + e for e in errors[:TAIL]))
        else:
            print(f"OK sintaxis ({len(files)} archivos .py)")
            ok, summary, out = run_tests()
            if ok:
                print(f"OK {summary}")
                cache["py"] = py_fp
            else:
                failed = True
                print(f"FALLO {summary}")
                print(tail(out))

    ok, summary, out = run_js_tests()
    if ok is None:
        print(f"- JS omitido: {summary}")
    elif ok:
        print(f"OK {summary}")
    else:
        failed = True
        print(f"FALLO {summary}")
        print(tail(out))

    if args.build:
        bfp = fingerprint(build_files())
        if not args.force and cache.get("build") == bfp:
            print("= build: sin cambios desde el último OK")
        else:
            ok, summary, out = run_build()
            if ok is None:
                print(f"- build omitido: {summary}")
            elif ok:
                print("OK build")
                cache["build"] = bfp
            else:
                failed = True
                print("FALLO build")
                print(tail(out))

    if providers_outdated():
        print("! Las apps de PC o TV tienen proveedores viejos: python desktop/publicar.py --proveedores")

    save_cache(cache)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
