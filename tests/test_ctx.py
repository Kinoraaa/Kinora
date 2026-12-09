"""Comprueba que scripts/ctx.py (selector de contexto) funciona sobre este repo."""
import contextlib
import importlib.util
import io
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("kinora_ctx", ROOT / "scripts" / "ctx.py")
ctx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctx)


def capture(fn, *args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args)
    return buf.getvalue()


class CtxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = ctx.build_index()

    def test_excluye_dist_y_node_modules(self):
        for rel in self.index:
            self.assertFalse(rel.startswith(("dist/", "node_modules/")), rel)

    def test_ubica_un_simbolo(self):
        out = capture(ctx.find_symbol, self.index, "tmdb_titles")
        self.assertIn("streams/title_match.py:", out)

    def test_busqueda_en_espanol_llega_al_codigo_en_ingles(self):
        out = capture(ctx.search, self.index, "alinear temporadas y anuncio en la ficha", 5)
        self.assertIn("src/components/TitleView.css", out)

    def test_palabras_vacias_no_cuentan(self):
        self.assertEqual(ctx.keywords("el la de los"), [])


if __name__ == "__main__":
    unittest.main()
