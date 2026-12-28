"""Las listas y cadenas de `registry` hablan de proveedores que existen y sirven ese idioma."""
import re
import unittest
from pathlib import Path

from streams import audio, registry

NAME_LISTS = (
    "_EXPERIMENTAL_PROVIDERS", "_LEGACY_BACKUPS", "_LAST_RESORT", "_VIDSRC_FAMILY", "_ID_BASED_PROVIDERS",
    "_TV_ONLY_PROVIDERS", "_MOVIE_ONLY_PROVIDERS", "_UNVERIFIED_AUDIO_PROVIDERS", "_UNWATCHED_PROVIDERS",
)


class RegistryCoherenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.loaded = set(registry._builtin())

    def test_every_provider_loads_and_carries_its_name(self):
        self.assertEqual(registry.SKIPPED, [])
        self.assertEqual({name: registry.get_provider(name).name for name in self.loaded},
                         {name: name for name in self.loaded})

    def test_the_special_lists_name_real_providers(self):
        for name in NAME_LISTS:
            with self.subTest(name):
                self.assertEqual(set(getattr(registry, name)) - self.loaded, set())
        self.assertEqual(registry._TV_ONLY_PROVIDERS & registry._MOVIE_ONLY_PROVIDERS, set())

    def test_the_chains_name_real_providers_once(self):
        for lang in registry.CHAINS:
            for is_anime in (False, True):
                chain = registry.chain_for_lang(lang, is_anime=is_anime)
                with self.subTest(lang=lang, is_anime=is_anime):
                    self.assertEqual(set(chain) - self.loaded, set())
                    self.assertEqual(len(chain), len(set(chain)))

    def test_the_web_offers_only_languages_with_providers(self):
        source = (Path(__file__).parent.parent / "src/lib/audioLangs.js").read_text(encoding="utf-8")
        offered = re.findall(r"'([\w-]+)'", re.search(r"STREAM_LANG_CODES = \[(.*?)\]", source)[1])
        self.assertIn("es-MX", offered)
        for lang in offered:
            # Sin proveedores propios, al menos la reserva subtitulada.
            reserve = audio.fallback_for(lang, "en")
            self.assertTrue(registry.CHAINS.get(lang) or registry.CHAINS.get(reserve), lang)
        self.assertEqual(registry.chain_for_lang("pt-BR")[0], "brflix")

    def test_every_provider_serves_exactly_the_language_of_its_chain(self):
        for lang, chain in registry.CHAINS.items():
            with self.subTest(lang):
                mismatched = {name for name in chain if registry._lang_mismatch(name, lang)}
                optional = {name for name in registry._EXPERIMENTAL_PROVIDERS | {"cinepro", "stremio"}}
                self.assertEqual(mismatched - optional, set())


if __name__ == "__main__":
    unittest.main()
