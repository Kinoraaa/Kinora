"""Tests offline de la búsqueda por título (streams/title_match.py y providers).

Sin red: TMDB y los catálogos se simulan. Caso de referencia: "Las trillizas de Belleville",
que cuevana indexa como "bienvenidos-a-belleville" (año 2004 en la ficha, 2003 en TMDB).
Ejecutar: python scripts/check.py
"""
import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("STREAM_SIGN_KEY", "test-key")

from streams import content_guard, title_match as tm, tmdb_metadata  # noqa: E402

FAKE_TMDB = {
    "es-MX": {
        "title": "Las trillizas de Belleville",
        "original_title": "Les Triplettes de Belleville",
        "release_date": "2003-06-11",
        "runtime": 80,
        "imdb_id": "tt0286244",
        "alternative_titles": {"titles": [
            {"iso_3166_1": "US", "title": "The Triplets of Belleville"},
            {"iso_3166_1": "GB", "title": "Belleville Rendez-vous"},
            {"iso_3166_1": "RU", "title": "Трио из Бельвиля"},
        ]},
        "translations": {"translations": [
            {"iso_639_1": "es", "iso_3166_1": "ES", "data": {"title": "Bienvenidos a Belleville"}},
            {"iso_639_1": "es", "iso_3166_1": "MX", "data": {"title": "ベルヴィル・ランデブー"}},
            {"iso_639_1": "ja", "iso_3166_1": "JP", "data": {"title": "Japonés ignorado"}},
        ]},
    },
}
BELLEVILLE_URLS = [
    "https://cuevana.example/peliculas/bienvenidos-a-belleville",
    "https://cuevana.example/peliculas/belleville-baby-2013",
]


class FakeTmdbCase(unittest.TestCase):
    """TMDB simulado, sin caché previa y sin leer data/title_aliases.json."""

    def setUp(self):
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.json.return_value = FAKE_TMDB["es-MX"]
        self.fetch = mock.Mock(return_value=response)

        for patcher in (
            mock.patch.dict(os.environ, {"TMDB_API_KEY": "x"}),
            mock.patch.object(tmdb_metadata.guarded_requests, "get", self.fetch),
            mock.patch.object(tmdb_metadata, "_CACHE", {}),
            mock.patch.object(tm, "_ALIASES_PATH", Path(tempfile.gettempdir()) / "no-existe-aliases.json"),
            mock.patch.object(tm, "_ALIASES_CACHE", (-1.0, {})),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class TmdbTitlesTests(FakeTmdbCase):
    def test_incluye_todas_las_formas_de_llamar_al_titulo(self):
        t = tm.tmdb_titles("9020", False)
        for esperado in ("Las trillizas de Belleville", "Bienvenidos a Belleville",
                         "Les Triplettes de Belleville", "The Triplets of Belleville",
                         "Belleville Rendez-vous"):
            self.assertIn(esperado, list(t))
        self.assertEqual(t.year, 2003)

    def test_descarta_otros_alfabetos_e_idiomas_sin_uso(self):
        t = " ".join(tm.tmdb_titles("9020", False))
        self.assertNotIn("Трио", t)
        self.assertNotIn("ベル", t)
        self.assertNotIn("Japonés", t)

    def test_sin_duplicados(self):
        t = list(tm.tmdb_titles("9020", False))
        self.assertEqual(len(t), len({tm._title_key(x) for x in t}))

    def test_una_sola_ronda_de_peticiones_y_luego_cache(self):
        tm.tmdb_titles("9020", False)
        tm.tmdb_titles("9020", False)
        self.assertEqual(content_guard.tmdb_runtime("9020"), 4800)
        self.assertEqual(content_guard.tmdb_imdb("9020"), "tt0286244")
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.kwargs["params"]["append_to_response"], "translations,alternative_titles")

    def test_sin_api_key_no_devuelve_nada(self):
        with mock.patch.dict(os.environ, {"TMDB_API_KEY": "", "TMDB_KEY": ""}):
            self.assertEqual(list(tm.tmdb_titles("9020", False)), [])

    def test_alias_manuales(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "aliases.json"
            p.write_text(json.dumps({"movie:9020": ["Rendez-vous a Belleville ES"], "_ayuda": "x",
                                     "77": ["otra serie"]}), encoding="utf-8")
            with mock.patch.object(tm, "_ALIASES_PATH", p), mock.patch.object(tm, "_ALIASES_CACHE", (-1.0, {})):
                self.assertEqual(tm.manual_aliases("9020", False), ["Rendez-vous a Belleville ES"])
                self.assertEqual(tm.manual_aliases("9020", True), [])
                self.assertEqual(tm.manual_aliases("77", True), ["otra serie"])
                self.assertIn("Rendez-vous a Belleville ES", list(tm.tmdb_titles("9020", False)))

    def test_consultas_de_busqueda(self):
        qs = tm.search_queries(tm.tmdb_titles("9020", False))
        self.assertLessEqual(len(qs), 4)
        self.assertIn("belleville", [q.lower() for q in qs])  # palabra compartida por las variantes


class MatchingTests(FakeTmdbCase):
    def test_con_variantes_encuentra_la_ficha_con_otro_nombre(self):
        self.assertIsNone(tm.pick_search_result(["Las trillizas de Belleville"], BELLEVILLE_URLS))
        self.assertEqual(tm.pick_search_result(tm.tmdb_titles("9020", False), BELLEVILLE_URLS),
                         BELLEVILLE_URLS[0])

    def test_tolerancia_de_anio(self):
        t = tm.tmdb_titles("9020", False)
        ok = "https://x.example/peliculas/bienvenidos-a-belleville-2004"
        lejos = "https://x.example/peliculas/bienvenidos-a-belleville-2010"
        self.assertEqual(tm.pick_search_result(t, [ok]), ok)
        self.assertIsNone(tm.pick_search_result(t, [lejos]))
        self.assertGreaterEqual(tm.score_query_against_slug("Amelie", "amelie-2004", year=2003), 1)
        self.assertEqual(tm.score_query_against_slug("Amelie", "amelie-2005", year=2003), 0)
        self.assertEqual(tm.score_query_against_slug("Amelie", "amelie-2025", year=2001), 0)

    def test_el_filtro_sigue_siendo_estricto(self):
        self.assertEqual(tm.score_query_against_slug("Friends", "thomas-and-friends"), 0)
        self.assertEqual(tm.score_query_against_slug("Naruto 2", "naruto-3"), 0)

    def test_titulo_de_la_pagina(self):
        t = tm.tmdb_titles("9020", False)
        self.assertTrue(tm.page_matches_titles(
            t, "<html><head><title>Ver Bienvenidos a Belleville (2004) Online HD</title></head></html>"))
        self.assertFalse(tm.page_matches_titles(
            t, "<html><head><title>Ver Viva Las Vegas (1964) Online</title></head></html>"))


class ProviderSearchTests(FakeTmdbCase):
    """Los providers buscan con cada variante y validan contra todas (catálogo simulado)."""

    HIT = '<a href="/{kind}/bienvenidos-a-belleville-2004/">x</a>'
    OTHER = '<a href="/{kind}/viva-las-vegas-1964/">x</a><a href="/{kind}/belleville-baby-2013/">y</a>'

    def _catalog(self, kind):
        def fetch(url, ref=""):
            from urllib.parse import unquote
            if "?s=" not in url:
                return ""
            q = unquote(url.split("?s=")[1]).lower()
            html = self.HIT if ("bienvenidos" in q or q.strip() == "belleville") else self.OTHER
            return html.replace("{kind}", kind)
        return fetch

    def _provider(self, name):
        try:
            return importlib.import_module(f"streams.providers.{name}")
        except Exception as exc:  # dependencias del provider no instaladas
            self.skipTest(f"{name} no importa: {exc}")

    def test_pelisplus(self):
        mod = self._provider("pelisplus")
        with mock.patch.object(mod, "_fetch", side_effect=self._catalog("pelicula")):
            url = mod._find_content_url(tm.titles_for("9020", False), is_tv=False)
        self.assertIn("bienvenidos-a-belleville-2004", url or "")

    def test_cinecalidad(self):
        mod = self._provider("cinecalidad")
        with mock.patch.object(mod, "_fetch", side_effect=self._catalog("ver-pelicula")):
            url = mod._search_movie(tm.titles_for("9020", False))
        self.assertIn("bienvenidos-a-belleville-2004", url or "")


if __name__ == "__main__":
    unittest.main()
