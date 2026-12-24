"""Prepara una versión nueva de la app para subirla a R2.

    python desktop/publicar.py 2.1.1 "Arreglamos el buscador"
    python desktop/publicar.py --crear-clave        # solo la primera vez

Deja en `desktop/build/subir/` los dos archivos que van a R2 (app.kinora.com.co): primero
el .exe y al final kinora-windows.json, que es el que hace que las apps se actualicen.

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
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import build

KEY = Path.home() / ".kinora" / "clave-actualizaciones.pem"
PUBLIC = build.HERE / "clave-publica.xml"
UPLOAD = build.OUT / "subir"
MANIFEST = "kinora-windows.json"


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
    data = json.dumps({
        "version": version, "archivo": exe.name, "bytes": str(exe.stat().st_size),
        "sha256": hashlib.sha256(exe.read_bytes()).hexdigest(), "notas": notes,
    }, ensure_ascii=False)
    signature = key.sign(data.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return json.dumps({"datos": data, "firma": base64.b64encode(signature).decode()}, ensure_ascii=False, indent=1)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--crear-clave"]:
        return create_key()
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
    print(f"\nSube a R2 en este orden:\n  1. {exe}\n  2. {UPLOAD / MANIFEST}")


if __name__ == "__main__":
    main()
