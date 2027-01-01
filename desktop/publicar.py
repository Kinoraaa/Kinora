"""Prepara una versión nueva de la app para subirla a R2.

    python desktop/publicar.py 2.1.1 "Arreglamos el buscador"
    python desktop/publicar.py --proveedores        # después de cambiar streams/ o engine/
    python desktop/publicar.py --tv 1.0.0 "Primera versión"      # la app de TV (tv/)
    python desktop/publicar.py --webos 1.0.0 "Primera versión"   # la app de LG (webos/)
    python desktop/publicar.py --crear-clave        # solo la primera vez

Deja en `desktop/build/subir/` los dos archivos que van a R2 (app.kinora.com.co): primero
el programa y al final su ficha (kinora-windows.json o kinora-tv.json o kinora-webos.json), que es la que hace que
las apps se actualicen. La de TV lleva la misma clave y los mismos proveedores que la de Windows.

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
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import build

KEY = Path.home() / ".kinora" / "clave-actualizaciones.pem"
PUBLIC = build.HERE / "clave-publica.xml"
UPLOAD = build.OUT / "subir"
MANIFEST = "kinora-windows.json"
TV = build.ROOT / "tv"
TV_MANIFEST = "kinora-tv.json"
WEBOS = build.ROOT / "webos"
WEBOS_MANIFEST = "kinora-webos.json"
TV_CERTIFICATE = TV / "certificado.pem"  # público: Android exige que todas las versiones lleven el mismo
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


def providers_manifest(key, pack: Path, number: str, sources: str, *, kind="proveedores", python="") -> str:
    # `tipo` y `numero` en vez de `version`: así un paquete nunca pasa por programa, ni al revés.
    return sign(key, pack, {"tipo": kind, "numero": number, "python": python or build.python_tag(), "fuentes": sources})


def published_sources(kind="proveedores") -> str:
    """Huella de los últimos proveedores publicados (scripts/check.py avisa si se quedaron atrás)."""
    try:
        return json.loads(json.loads((PROVIDERS / f"{kind}.json").read_text(encoding="utf-8"))["datos"])["fuentes"]
    except (OSError, ValueError, KeyError):
        return ""


def publish_providers():
    if PYTHON.read_text(encoding="ascii").strip() != build.python_tag():
        sys.exit(f"Las apps publicadas llevan Python {PYTHON.read_text().strip()} y este es {build.python_tag()}: "
                 "publica antes una versión nueva del .exe.")
    key, sources = load_key(), build.engine_sources()
    old = [kind for kind in ("proveedores", "proveedores-tv") if published_sources(kind) != sources]
    if "proveedores-tv" in old and not build.tv_python():
        old.remove("proveedores-tv")
        print(f"! La app de TV se queda con los proveedores de antes: falta Python {build.TV_TAG} en {build.tools()}.")
    if not old:
        return print("Las apps ya tienen estos proveedores: no hay nada que publicar.")
    number = build.stamp()
    with tempfile.TemporaryDirectory() as temp:
        # Se arman y se prueban todos antes de tocar los publicados.
        ready = []
        for kind in old:
            pack = Path(temp) / f"{kind}-{number}.zip"
            if kind == "proveedores":
                folder, python = Path(temp) / "motor", build.python_tag()
                build.build_engine(folder)
                build.test_engine(folder / "python/python.exe", folder)
                shutil.rmtree(folder / "python")
                build.pack(folder, pack)
            else:
                python = build.TV_TAG
                build.build_tv_pack(pack)
            ready.append((kind, pack, python))
        PROVIDERS.mkdir(parents=True, exist_ok=True)
        for kind, pack, python in ready:
            for before in PROVIDERS.glob(f"{kind}-[0-9]*.zip"):
                before.unlink()
            shutil.copyfile(pack, PROVIDERS / pack.name)
            (PROVIDERS / f"{kind}.json").write_text(
                providers_manifest(key, pack, number, sources, kind=kind, python=python), encoding="utf-8")
            print(f"{pack.name} · {pack.stat().st_size / 1e3:.0f} KB")
    print("Haz commit de public/motor y despliega: las apps los bajan solas.")


def certificate(key) -> bytes:
    """Certificado público con el que Android reconoce que cada versión es de Kinora."""
    from cryptography import x509
    from cryptography.x509.oid import NameOID

    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kinora")])
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(start).not_valid_after(start + timedelta(days=365 * 50))
            .sign(key, hashes.SHA256()))
    return made.public_bytes(serialization.Encoding.PEM)


def sign_apk(key, source: Path, target: Path):
    """Firma el APK con la misma clave de las actualizaciones."""
    if not TV_CERTIFICATE.exists():
        TV_CERTIFICATE.write_bytes(certificate(key))
        print(f"Certificado creado en {TV_CERTIFICATE}: guárdalo en Git, Android lo pedirá igual en cada versión.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        private = Path(temp) / "clave.pk8"  # la herramienta de Android la pide así; se borra al terminar
        private.write_bytes(key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        done = subprocess.run([build.tools() / "jdk17/bin/java.exe", "-jar",
                               build.tools() / "android-sdk/build-tools/35.0.0/lib/apksigner.jar", "sign",
                               "--key", private, "--cert", TV_CERTIFICATE, "--v4-signing-enabled", "false",
                               "--out", target, source], capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode:
        sys.exit("No se pudo firmar el APK: " + done.stderr.strip()[-300:])


def tv_manifest(key, apk: Path, version: str, notes: str) -> str:
    return sign(key, apk, {"tipo": "tv", "version": version, "notas": notes})


def publish_tv(version: str, notes: str):
    sys.path.insert(0, str(TV))
    import build_tv

    if as_number(version) < as_number(build_tv.version()):
        sys.exit(f"La versión actual es {build_tv.version()}: la nueva tiene que ser mayor.")
    key = load_key()
    apk = UPLOAD / f"Kinora-TV-{version}.apk"
    sign_apk(key, build_tv.build(version), apk)
    (UPLOAD / TV_MANIFEST).write_text(tv_manifest(key, apk, version, notes), encoding="utf-8")
    (TV / "version.txt").write_text(version + "\n", encoding="utf-8")
    print(f"\nSube a R2 en este orden:\n  1. {apk}\n  2. {UPLOAD / TV_MANIFEST}")


def publish_webos(version: str, notes: str):
    current = (WEBOS / "version.txt").read_text(encoding="utf-8").strip()
    if as_number(version) < as_number(current):
        sys.exit(f"La versión actual es {current}: la nueva tiene que ser mayor.")
    key = load_key()
    UPLOAD.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(WEBOS / "build.py"), "--version", version, "--out", str(WEBOS / "dist")], check=True)
    ipk = UPLOAD / f"Kinora-LG-{version}.ipk"
    shutil.copy(WEBOS / "dist" / f"co.com.kinora.tv_{version}_arm.ipk", ipk)
    (UPLOAD / WEBOS_MANIFEST).write_text(sign(key, ipk, {"tipo": "webos", "version": version, "notas": notes}), encoding="utf-8")
    (WEBOS / "version.txt").write_text(version + "\n", encoding="utf-8")
    print(f"\nSube a R2 en este orden:\n  1. {ipk}\n  2. {UPLOAD / WEBOS_MANIFEST}")


def as_number(text: str) -> tuple:
    return tuple(map(int, text.split(".")))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--crear-clave"]:
        return create_key()
    if sys.argv[1:] == ["--proveedores"]:
        return publish_providers()
    tv, webos = "--tv" in sys.argv, "--webos" in sys.argv
    given = [arg for arg in sys.argv[1:] if arg not in ("--tv", "--webos")]
    if not 1 <= len(given) <= 2 or not re.fullmatch(r"\d{1,3}\.\d{1,2}\.\d{1,2}", given[0]):
        sys.exit(__doc__)
    version, notes = given[0], (given[1:] or [""])[0].strip()
    if len(notes) > 160:
        sys.exit("El texto de novedades es muy largo: máximo 160 letras.")
    if tv:
        return publish_tv(version, notes)
    if webos:
        return publish_webos(version, notes)
    if as_number(version) < as_number(build.version()):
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
