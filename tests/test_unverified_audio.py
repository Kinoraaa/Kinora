"""Un proveedor que no verifica el idioma no debe ganarle al doblaje verificado."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from streams import registry


class HoldUnverifiedTests(TestCase):
    def test_unverified_is_held_while_a_verified_provider_still_runs(self):
        futs = {"pp": "pelisplus", "e69": "embed69"}
        ready, held, seen = registry._hold_unverified(["pp"], [], {"e69"}, futs, 3, False, now=10)
        self.assertEqual((ready, seen), ([], False))
        self.assertEqual(held, [(10, "pp")])
        # Llega el verificado: sale primero y el retenido queda de reserva.
        ready, held, seen = registry._hold_unverified(["e69"], held, set(), futs, 3, seen, now=11)
        self.assertEqual((ready, held, seen), (["e69", "pp"], [], True))

    def test_held_candidate_is_released_after_the_wait_or_when_nothing_verified_runs(self):
        futs = {"pp": "pelisplus", "e69": "embed69"}
        _, held, _ = registry._hold_unverified(["pp"], [], {"e69"}, futs, 3, False, now=10)
        self.assertEqual(registry._hold_unverified([], held, {"e69"}, futs, 3, False, now=12)[0], [])
        self.assertEqual(registry._hold_unverified([], held, {"e69"}, futs, 3, False, now=13)[0], ["pp"])
        self.assertEqual(registry._hold_unverified([], held, set(), futs, 3, False, now=11)[0], ["pp"])

    def test_hold_is_off_for_subtitled_and_english_chains(self):
        self.assertEqual(registry._unverified_hold_seconds("sub"), 0)
        self.assertEqual(registry._unverified_hold_seconds("en"), 0)
        with patch.dict("os.environ", {"STREAM_UNVERIFIED_HOLD_SEC": "2.5"}):
            self.assertEqual(registry._unverified_hold_seconds("es-MX"), 2.5)

    def test_race_serves_the_verified_dub_first_even_if_it_finishes_later(self):
        pelisplus_done = Event()
        offered = []

        def resolve(token, name, *args):
            if name == "embed69":
                self.assertTrue(pelisplus_done.wait(1))
                pelisplus_done.wait(.3)  # termina después que Pelisplus
            else:
                pelisplus_done.set()
            return {"provider": name, "stream_url": f"https://{name}.example/ep"}

        def candidate(raw):
            offered.append(raw["provider"])
            return len(offered) >= 2

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch.object(registry, "_PROVIDER_POOL", pool),
            patch.object(registry, "_PROVIDER_WORKERS", 2),
            patch.object(registry, "chain_for_lang", return_value=["embed69", "pelisplus"]),
            patch.object(registry, "_ranked_chain", side_effect=lambda chain: chain),
            patch.object(registry, "_run_provider", side_effect=resolve),
            patch.object(registry, "_record_outcome"),
            patch.object(registry, "_save_rank"),
            patch.dict("os.environ", {"STREAM_FIRST_WAVE": "2", "STREAM_PROVIDER_PER_LOOKUP": "2"}),
        ):
            registry.resolve_with_chain(
                lang="es-MX", content_type="tv", content_id="1416", season=23, episode=1,
                on_candidate=candidate, stopped=lambda: False,
            )
        self.assertEqual(offered, ["embed69", "pelisplus"])
