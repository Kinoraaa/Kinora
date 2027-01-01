"""App de celular: «Reproducir» solo da enlaces a servicios oficiales."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from web.where_to_watch import where_to_watch  # noqa: E402


class WhereToWatch(unittest.TestCase):
    def ask(self, data, country="CO"):
        calls = []

        def tmdb(path, **params):
            calls.append((path, params))
            return data
        return where_to_watch(tmdb, "movie", 603, country, "Matrix"), calls

    def test_groups_and_cast(self):
        row = {"provider_id": 8, "provider_name": "Netflix", "logo_path": "/n.jpg"}
        answer, calls = self.ask({"watch/providers": {"results": {"CO": {"link": "https://www.themoviedb.org/x", "flatrate": [row], "rent": [row]}}},
                                  "credits": {"cast": [{"name": "Keanu Reeves", "character": "Neo", "profile_path": "/k.jpg"}, {"name": ""}]}})
        self.assertEqual(len(calls), 1)
        self.assertEqual(answer["groups"][0]["key"], "suscripcion")
        self.assertTrue(all(s["url"].startswith("https://") for g in answer["groups"] for s in g["services"]))
        self.assertEqual([p["name"] for p in answer["cast"]], ["Keanu Reeves"])

    def test_country_without_services(self):
        answer, _ = self.ask({"watch/providers": {"results": {}}}, "PE")
        self.assertEqual((answer["groups"], answer["cast"]), ([], []))


if __name__ == "__main__":
    unittest.main()
