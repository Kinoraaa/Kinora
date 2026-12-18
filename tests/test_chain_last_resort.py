from unittest import TestCase
from unittest.mock import patch

from streams import registry


class LastResortChainTests(TestCase):
    def test_vm_blocked_providers_stay_last_even_when_ranked_healthy(self):
        rank = {"vixsrc": [50.0, 0.0, 0.0], "vidsrc": [0.0, 0.0, 0.0]}
        with (
            patch.object(registry, "_load_rank"),
            patch.object(registry, "_rank_decay"),
            patch.object(registry, "_RANK", rank),
        ):
            ordered = registry._ranked_chain(["manual", "vixsrc", "vidzee", "playlatinsrc", "vidsrc"])
        self.assertEqual(ordered[0], "manual")
        self.assertEqual(ordered[-2:], ["playlatinsrc", "vixsrc"])

    def test_chains_include_the_vm_blocked_providers_and_embed69_sub(self):
        self.assertIn("vixsrc", registry.CHAINS["en"])
        for lang in ("es-MX", "es-ES", "pt-BR"):
            self.assertIn("playlatinsrc", registry.CHAINS[lang], lang)
        self.assertIn("embed69", registry.CHAINS["sub"])
