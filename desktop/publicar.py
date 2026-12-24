"""Prepara una versión nueva de la app para subirla a R2.

    python desktop/publicar.py 2.1.1 "Arreglamos el buscador"
    python desktop/publicar.py --proveedores        # después de cambiar streams/ o engine/
    python desktop/publicar.py --crear-clave        # solo la primera vez

Deja en `desktop/build/subir/` los dos archivos que van a R2 (app.kinora.com.co): primero
el .exe y al final kinora-windows.json, que es el que hace que las apps se actualicen.

Los proveedores no van a R2: `--proveedores` los deja firmados en `public/motor/`, salen con el
mismo commit y despliegue de la web, y las apps los bajan solas sin cambiar el .exe.

La clave privada que firma vive fuera del repositorio, en `~/.kinora/`. Quien la tenga puede
mandar programas a todos los que usan la app, y sin ella no se puede volver a actualizar a
nadie: hay que guardar una copia en un sitio seguro y no compartirla nunca.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import build

KEY = Path.home() / ".kinora" / "clave-actualizaciones.pem"
PUBLIC = build.HERE / "clave-publica.xml"
UPLOAD = build.OUT / "subir"
MANIFEST = "kinora-windows.json"
PROVIDERS = build.ROOT / "public/motor"
PYTHON = build.HERE / "python.txt"  # el Python que llevan las apps publicadas


def b64(number: int) -> str:
    return base64.b64encode(number.to_bytes((number.bit_length() + 7) // 8, "big")).decode()


def public_xml(key) -> str:
    numbers = key.public_key().public_numbers()
    return f"<RSAKeyValue><Modulus>{b64(numbers.n)}</Modulus><Exponent>{b64(numbers.e)}</Exponent></RSAKeyValue>\n"


def create_key():
    if KEY.exists() or PUBLIC.exists():
        sys.exit("Ya hay una clave. Cambiarla dejaría sin actualizaciones a quienes ya tienen la app.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    KEY.parent.mkdir(parents=True, exist_ok=True)
    with open(KEY, "xb") as file:
        file.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    PUBLIC.write_text(public_xml(key), encoding="ascii")
    print(f"Clave creada en {KEY}. Guarda una copia en un sitio seguro y no la compartas.")


def load_key():
    if not KEY.exists():
        sys.exit(f"Falta la clave privada: {KEY}")
    key = serialization.load_pem_private_key(KEY.read_bytes(), None)
    if public_xml(key).strip() != PUBLIC.read_text(encoding="ascii").strip():
        sys.exit("La clave privada no es la pareja de desktop/clave-publica.xml: las apps rechazarían la versión.")
    return key


def manifest(key, exe: Path, version: str, notes: str) -> str:
    return sign(key, exe, {"version": version, "notas": notes})


def sign(key, file: Path, about: dict) -> str:
    data = json.dumps({**about, "archivo": file.name, "bytes": str(file.stat().st_size),
                       "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}, ensure_ascii=False)
    signature = key.sign(data.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return json.dumps({"datos": data, "firma": base64.b64encode(signature).decode()}, ensure_ascii=False, indent=1)


def providers_manifest(key, pack: Path, number: str, sources: str) -> str:
    # `tipo` y `numero` en vez de `version`: así un paquete nunca pasa por programa, ni al revés.
    return sign(key, pack, {"tipo": "proveedores", "numero": number, "python": build.python_tag(), "fuentes": sources})


def published_sources() -> str:
    """Huella de los últimos proveedores publicados (scripts/check.py avisa si se quedaron atrás)."""
    try:
        return json.loads(json.loads((PROVIDERS / "proveedores.json").read_text(encoding="utf-8"))["datos"])["fuentes"]
    except (OSError, ValueError, KeyError):
        return ""


def publish_providers():
    if PYTHON.read_text(encoding="ascii").strip() != build.python_tag():
        sys.exit(f"Las apps publicadas llevan Python {PYTHON.read_text().strip()} y este es {build.python_tag()}: "
                 "publica antes una versión nueva del .exe.")
    key, sources = load_key(), build.engine_sources()
    if sources == published_sources():
        return print("La app ya tiene estos proveedores: no hay nada que publicar.")
    with tempfile.TemporaryDirectory() as temp:
        folder, number = Path(temp) / "motor", build.stamp()
        modules = build.build_engine(folder)
        # Con el mismo Python que llevan las apps: si aquí no carga, allá tampoco.
        test = subprocess.run([folder / "python/python.exe", "-I", "-X", "utf8", folder / "engine/kinora_engine.pyc", "--probar"],
                              cwd=folder, capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        if test.returncode:
            sys.exit("No se publicó nada, hay proveedores que no cargan (¿falta `git add` del archivo nuevo?):\n"
                     + "\n".join((test.stdout + test.stderr).strip().splitlines()[-5:]))
        shutil.rmtree(folder / "python")
        pack = Path(temp) / f"proveedores-{number}.zip"
        build.pack(folder, pack)
        shutil.rmtree(PROVIDERS, ignore_errors=True)
        PROVIDERS.mkdir(parents=True)
        shutil.copyfile(pack, PROVIDERS / pack.name)
        (PROVIDERS / "proveedores.json").write_text(providers_manifest(key, pack, number, sources), encoding="utf-8")
    print(f"Proveedores {number} · {len(modules)} módulos · {(PROVIDERS / pack.name).stat().st_size / 1e3:.0f} KB\n"
          "Haz commit de public/motor y despliega: las apps los bajan solas.")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--crear-clave"]:
        return create_key()
    if sys.argv[1:] == ["--proveedores"]:
        return publish_providers()
    if not 2 <= len(sys.argv) <= 3 or not re.fullmatch(r"\d+\.\d+\.\d+", sys.argv[1]):
        sys.exit(__doc__)
    version, notes = sys.argv[1], (sys.argv[2:] or [""])[0].strip()
    if len(notes) > 160:
        sys.exit("El texto de novedades es muy largo: máximo 160 letras.")
    number = lambda text: tuple(map(int, text.split(".")))  # noqa: E731
    if number(version) < number(build.version()):
        sys.exit(f"La versión actual es {build.version()}: la nueva tiene que ser mayor.")
    key = load_key()
    shutil.rmtree(UPLOAD, ignore_errors=True)
    exe = UPLOAD / f"Kinora-{version}.exe"
    build.build([(exe, version, False)])
    (UPLOAD / MANIFEST).write_text(manifest(key, exe, version, notes), encoding="utf-8")
    (build.HERE / "version.txt").write_text(version + "\n", encoding="utf-8")
    PYTHON.write_text(build.python_tag() + "\n", encoding="ascii")
    print(f"\nSube a R2 en este orden:\n  1. {exe}\n  2. {UPLOAD / MANIFEST}")


if __name__ == "__main__":
    main()
