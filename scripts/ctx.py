#!/usr/bin/env python3
"""Selector de contexto: dada una tarea, lista los archivos, símbolos y rangos de líneas
más relevantes para leer SOLO eso (Read con offset/limit) en vez de abrir archivos enteros.

  python scripts/ctx.py "alinear temporadas y anuncio en la ficha"   # por palabras clave
  python scripts/ctx.py --sym tmdb_titles                            # dónde está un símbolo
  python scripts/ctx.py --changed [REF]                              # qué cambió (Git), REF=HEAD~1
  opciones: -n N (archivos a mostrar, 8)

Sin dependencias. El índice se construye al vuelo (<1 s) y no se guarda, así que nunca
queda desactualizado. Limitaciones: es una heurística de texto (no entiende el código);
los rangos de funciones en JS/CSS son aproximados (hasta el siguiente símbolo); el
código está en inglés, así que se traducen algunas palabras comunes del español (SYN),
pero conviene usar nombres de símbolos o términos del código.
"""
import argparse
import ast
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = {".py", ".js", ".jsx", ".css", ".html", ".md"}
SKIP = ("node_modules/", "dist/", "build/", ".ai/")

STOP = set(
    "el la los las un una unos unas de del al en y o u a con por para que se su sus lo le les "
    "es son esta este esto estos estas como mas muy sin sobre entre desde hasta cuando donde "
    "the and for with that this from into onto are was not but you your all any can has have "
    "arregla arreglar revisa revisar cambia cambiar agrega agregar quita quitar haz hacer "
    "panel archivo archivos codigo error problema bug".split()
)
# Español → términos que aparecen en el código.
SYN = {
    "temporada": ["season"], "temporadas": ["season"], "sinopsis": ["overview", "synopsis"],
    "anuncio": ["ad", "ads"], "anuncios": ["ad", "ads"],
    "pelicula": ["movie"], "peliculas": ["movie"], "serie": ["tv", "series"], "series": ["tv", "series"],
    "titulo": ["title"], "titulos": ["title"], "busqueda": ["search"], "buscar": ["search"],
    "comentario": ["comment"], "comentarios": ["comment"], "reproductor": ["player"],
    "subtitulo": ["subtitle", "subs"], "subtitulos": ["subtitle", "subs"], "canal": ["channel"],
    "canales": ["channel"], "perfil": ["profile"], "notificacion": ["notification"],
    "notificaciones": ["notification"], "ajustes": ["settings"], "idioma": ["lang", "locale"],
    "sala": ["room"], "salas": ["room"], "episodio": ["episode"], "episodios": ["episode"],
    "proveedor": ["provider"], "proveedores": ["provider"], "inicio": ["home"],
    "cuenta": ["auth", "account"], "sesion": ["session", "auth"], "usuario": ["user"],
    # "ficha" = la pantalla de detalle de un título (TitleView). En CSS la clase es
    # "titleview__x" (una palabra) y en JSX "TitleView" (se separa en "title view").
    "ficha": ["titleview", "title view"], "fichas": ["titleview", "title view"],
}

JS_SYMS = [
    re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"),
    re.compile(r"^(?:export\s+)?(?:const|let)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?"
               r"(?:\(|[A-Za-z_$][\w$]*\s*=>|function|React\.|memo\(|forwardRef\()"),
    re.compile(r"^(?:export\s+)?class\s+([A-Za-z_$][\w$]*)"),
]
CSS_SYM = re.compile(r"^([.#@\w\[:*][^{};]*)\{\s*$")


CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_RX = {}


def norm(s):
    """Minúsculas, sin tildes y con camelCase separado (AdPanel → "ad panel").
    Conserva los saltos de línea, así los índices de línea no cambian."""
    return unicodedata.normalize("NFD", CAMEL.sub(r"\1 \2", s)).lower().encode("ascii", "ignore").decode()


def has(text, k):
    """¿Aparece la palabra k en text (ya normalizado)? Casa por palabra, no por subcadena:
    las de 4+ letras como prefijo (season → seasons); las cortas, exactas (ad ≠ head)."""
    rx = _RX.get(k)
    if rx is None:
        tail = "" if len(k) >= 4 else r"(?![a-z0-9])"
        rx = _RX[k] = re.compile(r"(?<![a-z0-9])" + re.escape(k) + tail)
    return rx.search(text) is not None


def git(*args):
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return p.returncode, p.stdout


def list_files():
    code, out = git("ls-files")
    names = out.splitlines() if code == 0 else [
        str(p.relative_to(ROOT)).replace("\\", "/") for p in ROOT.rglob("*") if p.is_file()
    ]
    res = []
    for n in names:
        if Path(n).suffix not in EXT or any(s in n for s in SKIP):
            continue
        res.append(n)
    return sorted(res)


def py_symbols(src):
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((node.name, node.lineno, node.end_lineno))
        elif isinstance(node, ast.ClassDef):
            out.append((node.name, node.lineno, node.end_lineno))
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append((f"{node.name}.{sub.name}", sub.lineno, sub.end_lineno))
    return out


def regex_symbols(lines, ext):
    found = []
    for i, line in enumerate(lines, 1):
        if ext in (".js", ".jsx"):
            for rx in JS_SYMS:
                m = rx.match(line)
                if m:
                    found.append((m.group(1), i))
                    break
        elif ext == ".css":
            m = CSS_SYM.match(line)
            if m:
                found.append((" ".join(m.group(1).split())[:70], i))
    return [(name, start, (found[k + 1][1] - 1 if k + 1 < len(found) else len(lines)))
            for k, (name, start) in enumerate(found)]


def build_index():
    index = {}
    for rel in list_files():
        try:
            text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lines = text.split("\n")
        ext = Path(rel).suffix
        syms = py_symbols(text) if ext == ".py" else regex_symbols(lines, ext)
        ntext = norm(text)
        index[rel] = {"lines": lines, "ntext": ntext, "norm": ntext.split("\n"), "syms": syms}
    return index


def keywords(task):
    out = []
    for tok in re.findall(r"[a-z0-9_]+", norm(task)):
        if len(tok) < 3 or tok in STOP:
            continue
        for t in [tok] + SYN.get(tok, []):
            if t not in out:
                out.append(t)
    return out[:12]


def search(index, task, top):
    kws = keywords(task)
    if not kws:
        print("Sin palabras clave útiles; usa términos del código o --sym NOMBRE.")
        return
    scored = []
    for rel, f in index.items():
        p = sum(1 for k in kws if has(norm(rel), k))
        present = [k for k in kws if has(f["ntext"], k)]
        if not p and not present:
            continue
        # Símbolos y líneas ordenados por cuántas palabras distintas casan.
        sym_hits = []
        for n, s, e in f["syms"]:
            hit = [k for k in present if has(norm(n), k)]
            if hit:
                sym_hits.append((len(hit), s, n, e))
        hit_lines = []
        for i, line in enumerate(f["norm"]):
            c = sum(1 for k in present if has(line, k))
            if c:
                hit_lines.append((c, i))
        sym_kw = {k for _, _, n, _ in sym_hits for k in present if has(norm(n), k)}
        score = 4 * p + 3 * len(sym_kw) + 2 * len(present) + min(len(hit_lines), 10) * 0.2
        sym_hits.sort(key=lambda x: (-x[0], x[1]))
        hit_lines.sort(key=lambda x: (-x[0], x[1]))
        scored.append((score, rel, sym_hits, hit_lines))
    scored.sort(key=lambda x: -x[0])
    print(f"palabras: {', '.join(kws)}")
    for score, rel, sym_hits, hit_lines in scored[:top]:
        f = index[rel]
        print(f"\n{rel}  ({len(f['lines'])} líneas)")
        for _, s, n, e in sym_hits[:4]:
            print(f"  sym {n}  L{s}-{e}")
        shown = 0
        for _, i in hit_lines:
            if shown == 3:
                break
            snippet = f["lines"][i].strip()[:90]
            if snippet:
                print(f"  L{i + 1}: {snippet}")
                shown += 1
    print("\nLee con Read offset/limit sobre esos rangos; no abras los archivos enteros.")


def find_symbol(index, name):
    n = name.lower()
    exact = [(rel, s, e, nm) for rel, f in index.items() for nm, s, e in f["syms"]
             if nm.lower() == n or nm.lower().endswith("." + n)]
    hits = exact or [(rel, s, e, nm) for rel, f in index.items() for nm, s, e in f["syms"]
                     if n in nm.lower()]
    if not hits:
        print(f"Sin símbolo '{name}'. Prueba ctx.py \"{name}\" (búsqueda por texto).")
        return
    for rel, s, e, nm in hits[:15]:
        print(f"{rel}:{s}-{e}  {nm}")


def changed(index, ref):
    base = ref or "HEAD~1"
    code, out = git("diff", "--name-only", base)
    if code != 0:
        print(f"No se pudo comparar con {base} (¿clon superficial?). Estado actual:")
        print(git("status", "--short")[1] or "(sin cambios)")
        return
    files = [f for f in out.split() if f in index]
    new = [f for f in git("ls-files", "--others", "--exclude-standard")[1].split() if f in index]
    for rel in files:
        _, diff = git("diff", "-U0", base, "--", rel)
        spans = [(int(m.group(1)), int(m.group(1)) + max(int(m.group(2) or 1), 1) - 1)
                 for m in re.finditer(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff, re.M)]
        syms = [n for n, s, e in index[rel]["syms"] if any(a <= e and b >= s for a, b in spans)]
        print(f"{rel}: {', '.join(syms[:6]) or 'cambios fuera de funciones/reglas'}")
    for rel in new:
        print(f"{rel}: (nuevo, sin commit)")
    if not files and not new:
        print(f"Sin cambios respecto a {base}.")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("task", nargs="*", help="descripción de la tarea o palabras clave")
    ap.add_argument("--sym", help="ubica un símbolo (función, clase, componente, selector CSS)")
    ap.add_argument("--changed", nargs="?", const="", metavar="REF", help="archivos y símbolos cambiados")
    ap.add_argument("-n", type=int, default=8, help="archivos a mostrar (8)")
    args = ap.parse_args()

    index = build_index()
    if args.sym:
        find_symbol(index, args.sym)
    elif args.changed is not None:
        changed(index, args.changed)
    elif args.task:
        search(index, " ".join(args.task), args.n)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
