"""Arma la app de escritorio: un solo archivo, `desktop/build/Kinora.exe`.

    python desktop/build.py            # la app
    python desktop/build.py --prueba   # además KinoraPrueba.exe (KINORA_URL, depuración)

La ventana (app/*.cs) se compila con el C# que ya trae Windows y muestra la web con
WebView2, el navegador del propio Windows: por eso no pesa como un navegador entero.
Dentro del .exe va también el motor, con una copia recortada del Python instalado para
que nadie tenga que instalar nada, y solo con los módulos de `streams/` que usa: ni panel,
ni chat, ni datos. La app lo descomprime una vez por versión (app/Parts.cs).
"""
from __future__ import annotations

import ast
import hashlib
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "build"
LIBRARIES = ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll")
DATA_FILES = ("title_aliases.json", "manual_streams.json")
PACKAGES = ("requests", "urllib3", "certifi", "idna", "charset-normalizer", "curl_cffi", "cffi",
            "cryptography", "PySocks")
# Partes de Python que un motor sin ventanas no usa.
SKIP_LIB = {"site-packages", "test", "tkinter", "idlelib", "turtledemo", "ensurepip", "venv",
            "lib2to3", "pydoc_data", "__pycache__", "__phello__"}
SKIP_DLL = re.compile(r"(_test|_tkinter|tcl|tk|xxlimited|_ctypes_test|winsound|_msi|_remote_debugging)", re.I)
CSC = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def tracked(folder: str) -> set:
    """Solo lo que está en Git: así no se cuela ninguna sesión ni clave local."""
    out = subprocess.run(["git", "ls-files", "-z", folder], cwd=ROOT, capture_output=True, check=True).stdout
    return {name for name in out.decode().split("\0") if name}


def module_file(name: str, files: set):
    base = name.replace(".", "/")
    return next((f for f in (f"{base}.py", f"{base}/__init__.py") if f in files), None)


def engine_modules() -> list:
    """Módulos de `streams` que alcanza el motor, siguiendo sus imports (también los diferidos)."""
    files = tracked("streams")
    pending, seen = [("engine.kinora_engine", ROOT / "engine/kinora_engine.py", False)], {}
    while pending:
        name, path, is_package = pending.pop()
        found = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = name.split(".")
                    parts = parts[: len(parts) - node.level + is_package]
                    base = ".".join([*parts, *([node.module] if node.module else [])])
                found.update([base, *(f"{base}.{alias.name}" for alias in node.names)])
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                # El registro nombra cada proveedor como "streams.providers.x:Clase".
                if re.fullmatch(r"streams(\.\w+)+(:\w+)?", node.value):
                    found.add(node.value.split(":")[0])
        for item in found:
            parts = item.split(".")
            for size in range(1, len(parts) + 1):
                module = ".".join(parts[:size])
                file = module_file(module, files)
                if file and file not in seen:
                    seen[file] = module
                    pending.append((module, ROOT / file, file.endswith("__init__.py")))
    return sorted(seen)


def copy(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def engine_sources() -> str:
    """Huella de lo que lleva el motor: si cambia, a la app le faltan proveedores nuevos."""
    total = hashlib.sha256()
    for file in ["engine/kinora_engine.py", *engine_modules(), *(f"data/{name}" for name in DATA_FILES)]:
        total.update(file.encode() + b"\0" + (ROOT / file).read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return total.hexdigest()


def stamp() -> str:
    """Número del paquete de proveedores: la fecha, así el más nuevo siempre es mayor."""
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def copy_code(target: Path) -> list:
    """El motor, sus módulos y sus datos: lo mismo para Windows y para TV."""
    copy(ROOT / "engine/kinora_engine.py", target / "engine/kinora_engine.py")
    modules = engine_modules()
    for file in modules:
        copy(ROOT / file, target / file)
    for name in DATA_FILES:
        copy(ROOT / "data" / name, target / "data" / name)
    return modules


def tools() -> Path:
    """Carpeta con lo que hace falta para la app de TV (tv/build_tv.py)."""
    return Path(os.environ.get("KINORA_TOOLS") or "Z:/Kinora-herramientas")


def tv_python():
    """El Python de la app de TV; None en un equipo que no lo tenga."""
    path = tools() / "python311/python.exe"
    return path if path.exists() else None


# Lo que los proveedores usan de `cryptography` tiene que estar en la capa que lleva la TV.
# `byse_attest` no cuenta: solo corre con STREAM_BYSE=1, que las apps no activan.
TV_CRYPTO_CHECK = """
import ast, importlib, pathlib, sys
sys.path.insert(0, sys.argv[2])
missing = []
for file in pathlib.Path(sys.argv[1]).rglob('*.py'):
    tree, names = ast.parse(file.read_text(encoding='utf-8')), {}
    tree.body = [node for node in tree.body if getattr(node, 'name', '') not in ('byse_attest',)]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or '').split('.')[0] == 'cryptography':
            for alias in node.names:
                try:
                    try:
                        found = importlib.import_module(node.module + '.' + alias.name)
                    except ModuleNotFoundError:
                        found = getattr(importlib.import_module(node.module), alias.name)
                    names[alias.asname or alias.name] = found
                except (ImportError, AttributeError):
                    missing.append(f'{file.name}: {node.module}.{alias.name}')
        elif isinstance(node, ast.Import) and any(a.name.split('.')[0] == 'cryptography' for a in node.names):
            missing.append(f'{file.name}: usa «from cryptography… import …»')
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in names:
            if not hasattr(names[node.value.id], node.attr):
                missing.append(f'{file.name}: {node.value.id}.{node.attr}')
sys.exit('; '.join(missing) or 0)
"""


def build_tv_pack(target: Path) -> list:
    """Paquete de proveedores para TV: el mismo código, compilado y probado con el Python de esa app."""
    python = tv_python()
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        modules = copy_code(folder)
        crypto = subprocess.run([python, "-I", "-X", "utf8", "-c", TV_CRYPTO_CHECK, folder, TV_PYTHON_CODE],
                                capture_output=True, encoding="utf-8", errors="replace")
        if crypto.returncode:
            sys.exit(f"A la app de TV le falta cifrado ({TV_PYTHON_CODE / 'cryptography'}): {crypto.stderr.strip()[-400:]}")
        script = ("import pathlib, py_compile, sys\n"
                  "for f in list(pathlib.Path(sys.argv[1]).rglob('*.py')):\n"
                  "    py_compile.compile(str(f), str(f) + 'c', dfile=f.name, doraise=True, optimize=1); f.unlink()\n")
        subprocess.run([python, "-I", "-c", script, folder], check=True)
        test_engine(python, folder, TV_PYTHON_CODE)
        pack(folder, target)
    return modules


def test_engine(python: Path, folder: Path, own: Path = None):
    """Con el mismo Python que lleva la app (y sus módulos propios): si aquí no carga, allá tampoco."""
    start = [folder / "engine/kinora_engine.pyc", "--probar"] if own is None else [
        "-c", "import sys; sys.path[:0] = sys.argv[1:]; from engine import kinora_engine; sys.exit(kinora_engine.probe())",
        folder, own]
    test = subprocess.run([python, "-I", "-X", "utf8", *start],
                          cwd=folder, capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    if test.returncode:
        sys.exit("No se publicó nada, hay proveedores que no cargan (¿falta `git add` del archivo nuevo?):\n"
                 + "\n".join((test.stdout + test.stderr).strip().splitlines()[-5:]))


def build_engine(target: Path):
    modules = copy_code(target)
    base, python = Path(sys.base_prefix), target / "python"
    for file in [*base.glob("python*.dll"), *base.glob("vcruntime*.dll"), base / "python.exe", base / "LICENSE.txt"]:
        copy(file, python / file.name)
    shutil.copytree(base / "DLLs", python / "DLLs",
                    ignore=lambda _dir, names: [n for n in names if SKIP_DLL.search(n) or n.endswith((".ico", ".pdb"))])
    site = python / "Lib/site-packages"
    for package in PACKAGES:
        for file in metadata.distribution(package).files or []:
            if ".." not in file.parts and "__pycache__" not in file.parts and file.suffix not in (".pyi", ".lib", ".h"):
                copy(Path(file.locate()), site / file)
    only_bytecode(target)
    pack_stdlib(base / "Lib", python / f"python{sys.version_info[0]}{sys.version_info[1]}.zip")
    # Rutas fijas: no mira ni el registro ni otro Python que tenga la persona.
    (python / f"python{sys.version_info[0]}{sys.version_info[1]}._pth").write_text(
        f"python{sys.version_info[0]}{sys.version_info[1]}.zip\nDLLs\nLib/site-packages\n", encoding="ascii")
    return modules


def only_bytecode(folder: Path):
    """Deja cada módulo ya compilado y quita su fuente."""
    for source in list(folder.rglob("*.py")):
        py_compile.compile(str(source), str(source) + "c", dfile=source.name, doraise=True, optimize=1)
        source.unlink()


def pack_stdlib(lib: Path, target: Path):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive, \
            tempfile.TemporaryDirectory() as temp:
        for source in lib.rglob("*.py"):
            name = source.relative_to(lib)
            if SKIP_LIB.intersection(name.parts):
                continue
            compiled = Path(temp) / "x.pyc"
            py_compile.compile(str(source), str(compiled), dfile=name.as_posix(), doraise=True, optimize=1)
            archive.write(compiled, name.with_suffix(".pyc").as_posix())


def pack(folder: Path, target: Path) -> str:
    """Comprime la carpeta y devuelve el nombre de esta versión (cambia si cambia algo)."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for file in sorted(f for f in folder.rglob("*") if f.is_file()):
            archive.write(file, file.relative_to(folder).as_posix())
    return hashlib.sha256(target.read_bytes()).hexdigest()[:16]


TV_PYTHON_CODE = ROOT / "tv/app/src/main/python"
TV_TAG = "3.11"  # el último Python que todavía sirve para TV de 32 bits (tv/app/build.gradle)


def python_tag() -> str:
    return f"{sys.version_info[0]}.{sys.version_info[1]}"


def version() -> str:
    return (HERE / "version.txt").read_text(encoding="utf-8").strip()


def compile_app(exe: Path, parts: Path, number: str, *, testing=False):
    public_key = HERE / "clave-publica.xml"
    if not public_key.exists():
        sys.exit("Falta desktop/clave-publica.xml: créala con  python desktop/publicar.py --crear-clave")
    source = parts / "Version.cs"
    source.write_text("using System.Reflection;\n" + "".join(
        f'[assembly: {name}("{number}")]\n'
        for name in ("AssemblyVersion", "AssemblyFileVersion", "AssemblyInformationalVersion")), encoding="utf-8")
    command = [
        CSC, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/unsafe", "/codepage:65001", "/warnaserror+",
        f"/out:{exe}", f"/win32icon:{HERE / 'assets/icon.ico'}", f"/win32manifest:{HERE / 'app/app.manifest'}",
        f"/resource:{HERE / 'assets/icon.png'},logo.png", f"/resource:{HERE / 'app/bridge.js'},bridge.js",
        f"/resource:{parts / 'partes.zip'},partes.zip", f"/resource:{parts / 'partes.id'},partes.id",
        f"/resource:{parts / 'proveedores.id'},proveedores.id",
        f"/resource:{public_key},clave-publica.xml", "/reference:System.Net.Http.dll",
        *[f"/reference:{HERE / 'webview2' / name}" for name in LIBRARIES],
        *[f"/resource:{HERE / 'webview2' / name},{name}" for name in LIBRARIES],
        "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
        "/reference:System.Web.Extensions.dll", *(["/define:PRUEBA"] if testing else []),
        *sorted(map(str, (HERE / "app").glob("*.cs"))), source,
    ]
    done = subprocess.run([str(part) for part in command], capture_output=True)
    if done.returncode:
        sys.exit(done.stdout.decode("cp850", "replace"))


def build(targets):
    """`targets`: (archivo, versión, ¿de prueba?). El motor se arma una vez para todos."""
    with tempfile.TemporaryDirectory() as temp:
        parts = Path(temp)
        folder = parts / "motor"
        # Con qué proveedores sale: la app solo baja los que sean más nuevos y del mismo Python.
        (parts / "proveedores.id").write_text(f"{stamp()} {python_tag()}", encoding="ascii")
        modules = build_engine(folder)
        copy(HERE / "webview2/WebView2Loader.dll", folder / "WebView2Loader.dll")
        copy(HERE / "webview2/LICENSE.txt", folder / "WebView2-LICENSE.txt")
        (parts / "partes.id").write_text(pack(folder, parts / "partes.zip"), encoding="ascii")
        for exe, number, testing in targets:
            exe.parent.mkdir(parents=True, exist_ok=True)
            compile_app(exe, parts, number, testing=testing)
            print(f"{exe} · versión {number} · {len(modules)} módulos · {exe.stat().st_size / 1e6:.0f} MB")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    targets = [(OUT / "Kinora.exe", version(), False)]
    if "--prueba" in sys.argv:
        targets.append((OUT / "KinoraPrueba.exe", version(), True))
    build(targets)


if __name__ == "__main__":
    main()
