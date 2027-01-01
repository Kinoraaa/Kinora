#!/usr/bin/env python3
"""Genera el .ipk de Kinora para televisores LG (webOS) a partir del paquete oficial de WebOS-Chromium.

  python webos/build.py                     # descarga (una vez) el paquete fijado en chromium.json y genera webos/dist/
  python webos/build.py --ipk RUTA          # usa un paquete ya descargado
  python webos/build.py --unpacked CARPETA  # además deja la extensión suelta, para probarla en un Chrome de escritorio

Solo usa la biblioteca estándar. Cada cambio sobre el original comprueba que encuentra lo que espera: si una versión
nueva de WebOS-Chromium lo cambia, la compilación falla aquí y no en el televisor.
"""
import argparse
import base64
import gzip
import hashlib
import io
import json
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_ID = "co.com.kinora.tv"
PUBLIC_KEY = HERE.parent / "desktop/clave-publica.xml"  # la misma con la que se firman las otras apps
TITLE = "Kinora"
MTIME = 1760000000
EXT = "ext/tvtools/"  # el navegador y run.sh llevan fijos esta carpeta y el id de la extensión

# Interfaz de TV Tools: en Kinora no hay botones del navegador desde los que abrirla.
UNUSED = ["home.html", "home.js", "popup.html", "popup.js", "options.html", "options.js", "ui.js", "style.css",
          "browser.png", "icons/16.png", "icons/32.png", "icons/48.png", "icons/128.png"]

# Textos de Chromium que se pueden llegar a ver en pantalla completa.
STRINGS = {
    "To exit full screen, press |$1|": "Pulsa |Atrás| para salir de pantalla completa",
    "$1 – To exit full screen, press |$2|": "Pulsa |Atrás| para salir de pantalla completa",
    "To exit full screen, press and hold |$1|": "Pulsa |Atrás| para salir de pantalla completa",
    "$1 – To exit full screen, press and hold |$2|": "Pulsa |Atrás| para salir de pantalla completa",
    "Aw, Snap!": "Kinora se ha quedado sin memoria",
    "Something went wrong while displaying this webpage.": "Pulsa OK para volver a cargarla.",
    "Reload": "Recargar",
}


def fail(text):
    raise SystemExit("ERROR: " + text)


def own(path):
    """Un archivo de texto propio, siempre con finales LF aunque Git los haya convertido en Windows."""
    return (HERE / path).read_bytes().replace(b"\r\n", b"\n")


def replace_once(text, old, new, where):
    if text.count(old) != 1:
        fail(f"{where}: se esperaba una vez y aparece {text.count(old)}: {old[:80]!r}")
    return text.replace(old, new)


# ── Paquete original ─────────────────────────────────────────────────────────

def original(pin, given):
    path = Path(given) if given else HERE / ".cache" / pin["url"].rsplit("/", 1)[1]
    if not path.is_file():
        if given:
            fail(f"no existe {path}")
        path.parent.mkdir(exist_ok=True)
        part = path.with_suffix(".part")
        print(f"Descargando {pin['url']} ...", flush=True)
        with urllib.request.urlopen(pin["url"], timeout=60) as source, open(part, "wb") as out:
            shutil.copyfileobj(source, out, 1 << 20)
        part.replace(path)
    data = path.read_bytes()
    found = hashlib.sha256(data).hexdigest()
    if found != pin["sha256"]:
        fail(f"{path} no es el paquete fijado en chromium.json (sha256 {found}). Bórralo y vuelve a compilar.")
    return data


def ar_members(data):
    if data[:8] != b"!<arch>\n":
        fail("el paquete no es un archivo ar")
    members, pos = {}, 8
    while pos < len(data):
        size = int(data[pos + 48:pos + 58])
        members[data[pos:pos + 16].decode().strip()] = data[pos + 60:pos + 60 + size]
        pos += 60 + size + size % 2
    return members


def read_app(ipk, app_id):
    """{ruta dentro de la app: (contenido, permisos)}"""
    prefix, files = f"usr/palm/applications/{app_id}/", {}
    with tarfile.open(fileobj=io.BytesIO(ar_members(ipk)["data.tar.gz"]), mode="r:gz") as tar:
        for item in tar:
            if item.isfile() and item.name.startswith(prefix):
                files[item.name[len(prefix):]] = (tar.extractfile(item).read(), item.mode)
            elif not item.isfile() and not item.isdir():
                fail(f"entrada inesperada en el paquete: {item.name}")
    return files


def compare_with_clone(files, pin, repo):
    """El clon local no trae binarios; sirve para comprobar que los scripts del paquete son los de su código fuente."""
    if not (repo / ".git").exists():
        print(f"- Sin clon de WebOS-Chromium en {repo}: no se compara con su código")
        return
    tag = "v" + pin["version"]
    names = ["bin/run.sh", "fonts.conf"] + [n for n in files if n.startswith("ext/")]
    for name in names:
        source = "source/package/" + ("run.sh" if name == "bin/run.sh" else name)
        got = subprocess.run(["git", "-C", str(repo), "show", f"{tag}:{source}"], capture_output=True)
        if got.returncode:
            print(f"- El clon de WebOS-Chromium no tiene {tag} ({source}); `git fetch --tags` para comparar")
            return
        if got.stdout != files[name][0]:
            fail(f"{name} del paquete no coincide con {tag}:{source}")
    print(f"- {len(names)} archivos del paquete iguales a los del clon local en {tag}")


# ── Adaptación ───────────────────────────────────────────────────────────────

def adapt_run_sh(text):
    def swap(old, new):
        nonlocal text
        text = replace_once(text, old, new, "run.sh")

    # Siempre abre la pantalla de arranque de Kinora, que lleva a la web. Un enlace recibido solo vale si es de Kinora.
    swap('case "$URL" in http://*|https://*) ;; *) URL= ;; esac', 'case "$URL" in https://kinora.com.co/*) ;; *) URL= ;; esac')
    swap('[ -n "$URL" ] || URL=$MOVED_URL', 'URL="chrome-extension://$TVT/kinora/start.html${URL:+#$URL}"')
    # Perfil nuevo: sin guardar contraseñas ni autocompletar, que abren ventanas del navegador sobre la página.
    swap('{"bookmark_bar":{"show_on_all_tabs":true},"extensions":{"pinned_extensions":["\'$TVT\'"]}}',
         '{"bookmark_bar":{"show_on_all_tabs":false},"extensions":{"pinned_extensions":["\'$TVT\'"]},'
         '"credentials_enable_service":false,"autofill":{"profile_enabled":false,"credit_card_enabled":false}}')
    line = '\tCOUNTRY=--search-engine-choice-country=$CC\n'
    swap(line, line + own("app/language.sh").decode())
    line = '\t[ "$L1" = "$NMJ" ] || echo "$NMJ" 2>/dev/null > "$NMH/io.github.sarahahzub.tvtools.json"\n'
    swap(line, line + own("app/update-host.sh").decode())
    return text


def public_key_js():
    """La clave pública de las apps, en el formato que entiende el navegador (JWK)."""
    def number(tag):
        raw = base64.b64decode(re.search(f"<{tag}>([^<]+)</{tag}>", PUBLIC_KEY.read_text(encoding="ascii"))[1])
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    key = {"kty": "RSA", "n": number("Modulus"), "e": number("Exponent")}
    return f"'use strict';\nvar KINORA_KEY = {json.dumps(key)};\n".encode()


def adapt_strings(pak):
    """Paquete de textos de Chromium (data pack v5) con los de STRINGS cambiados."""
    version, encoding, count, aliases = struct.unpack("<IBxxxHH", pak[:12])
    if version != 5 or encoding != 1:
        fail(f"en-US.pak: versión {version}, codificación {encoding}")
    table = [struct.unpack_from("<HI", pak, 12 + 6 * i) for i in range(count + 1)]
    end = 12 + 6 * (count + 1)
    left, out, body = set(STRINGS), [pak[:12]], []
    pos = end + 4 * aliases
    for i, (number, start) in enumerate(table[:-1]):
        data = pak[start:table[i + 1][1]]
        try:
            text = data.decode()
        except UnicodeDecodeError:
            text = None
        if text in STRINGS:
            left.discard(text)
            data = STRINGS[text].encode()
        out.append(struct.pack("<HI", number, pos))
        body.append(data)
        pos += len(data)
    if left:
        fail(f"en-US.pak: no están {sorted(left)}")
    out.append(struct.pack("<HI", 0, pos))
    return b"".join(out + [pak[end:end + 4 * aliases]] + body)


def adapt_manifest(text, version, worker):
    data = json.loads(text)
    for key in ("action", "options_page", "chrome_url_overrides", "icons"):
        if data.pop(key, None) is None:
            fail(f"manifest.json: falta {key}")
    data.update(name=TITLE, short_name=TITLE, version=version,
                description="Kinora en el televisor: arranque, mando y límites de vídeo (basada en TV Tools).")
    data["background"] = {"service_worker": worker}
    data["permissions"] = [p for p in data["permissions"] if p not in ("search", "topSites", "favicon")] + ["webNavigation"]
    here = {"matches": ["https://kinora.com.co/*"], "run_at": "document_start"}
    data["content_scripts"] += [
        {**here, "js": ["kinora/page.js"], "world": "MAIN"},
        {**here, "js": ["kinora/bridge.js"]},
        {"matches": ["<all_urls>"], "js": ["kinora/frames.js"], "run_at": "document_start", "world": "MAIN",
         "all_frames": True, "match_about_blank": True, "exclude_matches": ["*://challenges.cloudflare.com/*"]},
    ]
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def adapt(files, version, pin):
    def edit(name, change):
        if name not in files:
            fail(f"el paquete original no tiene {name}")
        data, mode = files[name]
        files[name] = (change(data), mode)

    def text(change):
        return lambda data: change(data.decode()).encode()

    if pin["chromium"].encode() not in files["browser/chrome"][0]:
        fail(f"el navegador del paquete no es Chromium {pin['chromium']}")

    edit("bin/run.sh", text(adapt_run_sh))
    edit("browser/locales/en-US.pak", adapt_strings)
    files["browser.flags"] = (own("app/browser.flags"), 0o644)

    for name in UNUSED:
        if files.pop(EXT + name, None) is None:
            fail(f"la extensión original no tiene {name}")
    # Otro nombre en cada versión: con el mismo, Chromium puede seguir con el service worker anterior tras actualizar.
    old_worker = json.loads(files[EXT + "manifest.json"][0])["background"]["service_worker"]
    worker = f"worker-kinora-{version.replace('.', '-')}.js"
    source = files.pop(EXT + old_worker)[0].decode()
    line = 'importScripts("bg.js");'
    files[EXT + worker] = (replace_once(source, line, line + '\nimportScripts("kinora/background.js");', old_worker).encode(), 0o644)
    edit(EXT + "manifest.json", text(lambda t: adapt_manifest(t, version, worker)))
    # Kinora reconoce su app de TV por « KinoraTV/» (src/lib/tvDevice.js): modo TV fijo e inicio de sesión con QR.
    edit(EXT + "settings.js", text(lambda t: replace_once(
        t, '"Safari/537.36 WebAppManager"', f'"Safari/537.36 WebAppManager KinoraTV/{version} (webOS)"', "settings.js")))
    major = pin["chromium"].split(".")[0]
    if f"Chrome/{major}.0.0.0".encode() not in files[EXT + "settings.js"][0]:
        fail("settings.js: el User-Agent no lleva la versión de Chromium")
    for path in sorted((HERE / "app/kinora").iterdir()):
        files[EXT + "kinora/" + path.name] = (own(path.relative_to(HERE)), 0o644)
    files[EXT + "kinora/key.js"] = (public_key_js(), 0o644)
    files["bin/kinora-update"] = (own("app/update.sh"), 0o755)

    for name in ("icon.png", "largeIcon.png", "splash.png"):
        files[name] = ((HERE / "assets" / name).read_bytes(), 0o644)
    files[EXT + "kinora/splash.png"] = files["splash.png"]

    info = json.loads(files["appinfo.json"][0])
    info.update(id=APP_ID, version=version, vendor="Kinora", title=TITLE, iconColor="#030818")
    files["appinfo.json"] = (json.dumps(info, indent=1, ensure_ascii=False).encode() + b"\n", 0o644)

    # Lo que el lanzador lee por adelantado: sin los archivos que ya no están.
    edit("bin/readahead.list", text(lambda t: "".join(
        row for row in t.splitlines(True) if len(row.split()) < 3 or row.split()[2] in files)))
    return files


# ── Paquete nuevo ────────────────────────────────────────────────────────────

def tgz(entries):
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=MTIME, compresslevel=9) as out, \
            tarfile.open(fileobj=out, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for path, data, mode in entries:
            item = tarfile.TarInfo(path)
            item.mtime, item.mode, item.uname, item.gname = MTIME, mode, "root", "root"
            if data is None:
                item.type = tarfile.DIRTYPE
                tar.addfile(item)
            else:
                item.size = len(data)
                tar.addfile(item, io.BytesIO(data))
    return raw.getvalue()


def ar(members):
    out = [b"!<arch>\n"]
    for name, data in members:
        out += [b"%-16s%-12d%-6d%-6d%-8o%-10d`\n" % (name.encode(), MTIME, 0, 0, 0o100644, len(data)), data, b"\n" * (len(data) % 2)]
    return b"".join(out)


def package(files, version):
    app, pkg = f"usr/palm/applications/{APP_ID}", f"usr/palm/packages/{APP_ID}"
    # data/ es el perfil del navegador: la app corre con su propio usuario y solo puede escribir ahí.
    entries = [(d, None, 0o755) for d in ("usr", "usr/palm", "usr/palm/applications", app)] + [(app + "/data", None, 0o1777)]
    seen = set()
    for name in sorted(files):
        parts = name.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            folder = "/".join(parts[:i])
            if folder not in seen:
                seen.add(folder)
                entries.append((f"{app}/{folder}", None, 0o755))
        entries.append((f"{app}/{name}", *files[name]))
    info = json.dumps({"id": APP_ID, "version": version, "app": APP_ID, "services": []}, indent=2).encode() + b"\n"
    entries += [("usr/palm/packages", None, 0o755), (pkg, None, 0o755), (pkg + "/packageinfo.json", info, 0o644)]
    size = sum(len(data) for data, _ in files.values()) // 1024 + 1
    control = (f"Package: {APP_ID}\nVersion: {version}\nSection: misc\nPriority: optional\nArchitecture: arm\n"
               f"Installed-Size: {size}\nMaintainer: Kinora\nDescription: {TITLE}\n"
               "webOS-Package-Format-Version: 2\nwebOS-Packager-Version: x.y.x\n")
    return ar([("debian-binary", b"2.0\n"), ("control.tar.gz", tgz([("control", control.encode(), 0o644)])),
               ("data.tar.gz", tgz(entries))]), size


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--ipk", help="paquete original ya descargado (mismo sha256 que chromium.json)")
    ap.add_argument("--chromium-repo", type=Path, default=HERE.parent.parent / "WebOS-Chromium", help="clon de WebOS-Chromium")
    ap.add_argument("--out", type=Path, default=HERE / "dist")
    ap.add_argument("--unpacked", type=Path, help="carpeta nueva donde dejar la extensión suelta")
    ap.add_argument("--version", help="número de esta compilación (por defecto, el de version.txt)")
    args = ap.parse_args()

    version = args.version or own("version.txt").decode().strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        fail("la versión debe ser x.y.z")
    pin = json.loads(own("chromium.json"))
    files = read_app(original(pin, args.ipk), pin["app_id"])
    compare_with_clone(files, pin, args.chromium_repo)
    files = adapt(files, version, pin)

    if args.unpacked:
        if args.unpacked.exists():
            fail(f"{args.unpacked} ya existe")
        for name, (data, _) in files.items():
            if name.startswith(EXT):
                target = args.unpacked / name[len(EXT):]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        print(f"- Extensión suelta en {args.unpacked}")

    print("- Comprimiendo (un minuto)...", flush=True)
    data, size = package(files, version)
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / f"{APP_ID}_{version}_arm.ipk"
    out.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    Path(f"{out}.sha256").write_bytes(f"{digest}  {out.name}\n".encode())
    print(f"OK {out}\n   {len(data) / 1e6:.1f} MB, instalado {size / 1024:.0f} MB, Chromium {pin['chromium']}, sha256 {digest}")


if __name__ == "__main__":
    main()
