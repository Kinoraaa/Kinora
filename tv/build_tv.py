"""Arma la app para televisores con Android (Google TV, Android TV, TV Box y Fire TV con Android).

    python tv/build_tv.py                       # tv/build/Kinora-TV.apk, sin firmar
    python tv/build_tv.py --prueba              # para el televisor virtual: web en localhost:8000 y x86
    python desktop/publicar.py --tv 1.0.0 "…"   # la versión firmada que va a R2

La app muestra la misma web y lleva el mismo motor de la de Windows: comparte con ella
`desktop/app/bridge.js`, la clave pública y los proveedores firmados. Java, el SDK de Android y lo
que se compila viven en KINORA_TOOLS (Z:/Kinora-herramientas), fuera del repositorio.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "desktop"))
import build as desktop  # noqa: E402


def version() -> str:
    return (HERE / "version.txt").read_text(encoding="utf-8").strip()


def prepare(folder: Path, public_key: Path):
    """Lo que va dentro de la app además del código: casi todo es lo mismo de la de Windows."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copy(ROOT / "desktop/app/bridge.js", folder)
    shutil.copy(HERE / "app/tv.js", folder)
    shutil.copy(public_key, folder / "clave-publica.xml")
    (folder / "proveedores.id").write_text(f"{desktop.stamp()} {desktop.TV_TAG}", encoding="ascii")
    desktop.build_tv_pack(folder / "proveedores.zip")


def build(number: str, *, testing=False, public_key: Path = desktop.HERE / "clave-publica.xml") -> Path:
    tools = desktop.tools()
    if not desktop.tv_python():
        sys.exit(f"Faltan las herramientas de Android en {tools} (cámbialas de sitio con KINORA_TOOLS).")
    work = tools / "compilacion"
    prepare(work / "recursos", public_key)
    major, minor, patch = map(int, number.split("."))
    options = {"numero": number, "codigo": major * 10000 + minor * 100 + patch, "salida": work,
               "recursos": work / "recursos", "python": desktop.tv_python()}
    if testing:
        options.update(prueba=1, web="http://localhost:8000")
    env = {**os.environ, "JAVA_HOME": str(tools / "jdk17"), "ANDROID_HOME": str(tools / "android-sdk"),
           "ANDROID_USER_HOME": str(tools / "android-usuario"), "GRADLE_USER_HOME": str(tools / "gradle-usuario"),
           "PIP_CACHE_DIR": str(tools / "pip-cache")}
    kind = "debug" if testing else "release"
    done = subprocess.run([tools / "gradle/bin/gradle.bat", "-p", HERE, "--project-cache-dir", work / "cache",
                           "--console=plain", "-q", f"assemble{kind.capitalize()}",
                           *(f"-P{name}={value}" for name, value in options.items())], env=env)
    if done.returncode:
        sys.exit("No se pudo compilar la app de TV.")
    made = next((work / f"app/outputs/apk/{kind}").glob("*.apk"))
    apk = HERE / "build" / ("Kinora-TV-prueba.apk" if testing else "Kinora-TV.apk")
    apk.parent.mkdir(exist_ok=True)
    shutil.copyfile(made, apk)
    print(f"{apk} · versión {number} · {apk.stat().st_size / 1e6:.0f} MB")
    return apk


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    # Para probar las actualizaciones sin tocar la clave de verdad.
    key = os.environ.get("KINORA_CLAVE_PRUEBA")
    testing = "--prueba" in sys.argv
    build(version(), testing=testing, **({"public_key": Path(key)} if testing and key else {}))


if __name__ == "__main__":
    main()
