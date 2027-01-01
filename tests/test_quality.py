"""La calidad manda: 1080p arriba y bajando, sin pasar del tope ni esperar de más."""
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

from streams import content_guard, quality, registry, service
from streams.base import BaseProvider, ok_result


def env(**values):
    return patch.dict("os.environ", {key: str(value) for key, value in values.items()})


class LadderTests(TestCase):
    def test_wide_films_count_as_their_real_step(self):
        for size, expected in {(1920, 800): 1080, (1904, 1072): 1080, (1280, 536): 720, (1600, 900): 720,
                               (854, 480): 480, (3840, 1608): 2160, (0, 0): 0}.items():
            self.assertEqual(quality.step(*size), expected, size)

    def test_order_goes_from_1080_down_with_unknown_after_480_and_4k_last(self):
        found = sorted([360, 2160, 0, 480, 1080, 720], key=quality.rank, reverse=True)
        self.assertEqual(found, [1080, 720, 480, 0, 360, 2160])

    def test_raising_the_cap_is_enough_to_accept_4k(self):
        self.assertEqual(quality.best_height((2160, 1080, 720)), 1080)
        self.assertTrue(quality.is_top(1080))
        with env(STREAM_PROXY_MAX_HEIGHT=2160):
            self.assertEqual(quality.best_height((2160, 1080, 720)), 2160)
            self.assertGreater(quality.rank(2160), quality.rank(1080))
            self.assertFalse(quality.is_top(1080))

    def test_reads_what_each_provider_says(self):
        for said, expected in {"1080p": 1080, "720": 720, 480: 480, "4K": 2160, "auto": 0, None: 0}.items():
            self.assertEqual(quality.declared_height(said), expected, said)
        self.assertEqual(quality.label_height("https://cdn.example/a/1080p/index.m3u8"), 1080)
        self.assertEqual(quality.label_height("https://cdn.example/a1080pz/7201080.ts"), 0)

    def test_mp4_header_gives_the_resolution(self):
        for version, skip in ((0, 76), (1, 88)):
            audio = b"tkhd" + bytes([version]) + bytes(skip - 1) + struct.pack(">II", 0, 0)
            video = b"tkhd" + bytes([version]) + bytes(skip - 1) + struct.pack(">II", 1920 << 16, 804 << 16)
            self.assertEqual(content_guard._tkhd_height(b"moov" + audio + video), 1080)
        self.assertEqual(content_guard._tkhd_height(b"moov" + b"tkhd" + bytes(20)), 0)


class LinkPickTests(TestCase):
    urls = ["https://a.example/480", "https://a.example/1080", "https://a.example/720"]
    heights = dict(zip(urls, ("480p", 1080, "720")))

    def test_waits_for_a_better_link_and_stops_at_the_top(self):
        pick = quality.LinkPick(self.urls, self.heights)
        pick.seen(self.urls[0], True)
        self.assertFalse(pick.done())
        pick.seen(self.urls[1], True)
        self.assertTrue(pick.done())
        self.assertEqual((pick.url, pick.height), (self.urls[1], 1080))

    def test_does_not_wait_when_the_rest_cannot_be_better(self):
        pick = quality.LinkPick(self.urls, self.heights)
        pick.seen(self.urls[1], False)
        pick.seen(self.urls[2], True)
        self.assertTrue(pick.done())

    def test_gives_up_waiting_after_the_grace(self):
        with env(STREAM_QUALITY_LINK_GRACE_SEC=0.05):
            pick = quality.LinkPick(self.urls, self.heights)
            pick.seen(self.urls[0], True)
            self.assertFalse(pick.done())
            time.sleep(0.07)
            self.assertTrue(pick.done())

    def test_offers_the_other_qualities_without_dead_links_or_4k(self):
        extra = "https://a.example/2160"
        pick = quality.LinkPick([*self.urls, extra], {**self.heights, extra: 2160})
        pick.seen(self.urls[0], False)
        pick.seen(self.urls[1], True)
        self.assertEqual(pick.options(), [{"height": 720, "url": self.urls[2]}])

    def test_a_master_with_several_levels_needs_no_extra_links(self):
        pick = quality.LinkPick(self.urls, self.heights)
        pick.seen(self.urls[1], True, (1080, 720))
        self.assertEqual(pick.options(), [])


class ProviderChoiceTests(TestCase):
    """Dentro de un proveedor: antes ganaba el primer enlace que contestaba."""

    class Site(BaseProvider):
        name = "site"
        langs = ("en",)

        def resolve_movie(self, content_id):
            urls = [f"https://cdn.example/{h}.mp4" for h in (480, 1080, 720)]
            return ok_result("site", urls[0], stream_type="mp4", candidates=urls,
                             heights=dict(zip(urls, (480, 1080, 720))))

    def resolve(self, delays):
        def validate(url, **_):
            time.sleep(delays.get(url, 0))
            return url not in self.dead, None
        with (
            patch.object(registry, "get_provider", return_value=self.Site()),
            patch.object(registry, "_ids_for_provider", return_value=["42"]),
            patch.object(registry, "_title_guard_ok", return_value=True),
            patch.object(registry, "_wrong_audio", return_value=False),
            patch("streams.validate.validate_stream", side_effect=validate),
            patch("streams.content_guard.check_stream", return_value=(True, "ok", None)),
        ):
            return registry._try_one_provider("site", "42", None, False, 1, 1)

    dead = frozenset()

    def test_serves_1080_even_if_480_answers_first(self):
        data = self.resolve({"https://cdn.example/1080.mp4": 0.2})
        self.assertEqual((data["stream_url"], data["height"]), ("https://cdn.example/1080.mp4", 1080))
        picture = data["quality_by_url"][data["stream_url"]]
        self.assertEqual([option["height"] for option in picture["options"]], [720, 480])

    def test_falls_to_the_next_best_when_the_top_one_is_dead(self):
        self.dead = {"https://cdn.example/1080.mp4"}
        self.assertEqual(self.resolve({})["height"], 720)

    def test_a_stuck_link_does_not_hold_the_provider(self):
        with env(STREAM_QUALITY_LINK_GRACE_SEC=0.2):
            started = time.monotonic()
            data = self.resolve({"https://cdn.example/1080.mp4": 3})
            self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(data["height"], 720)


class ChainOrderTests(TestCase):
    def run_chain(self, rows, *, race, grace="0.6", lang="en", prefer=None):
        """rows: {proveedor: (tarda, altura)}. Devuelve el orden de entrega y lo que tardó el primero."""
        offered, started = [], time.monotonic()

        def resolve(token, name, *args):
            delay, height = rows[name]
            threading.Event().wait(delay)
            return {"provider": name, "stream_url": f"https://{name}.example/a.m3u8", "height": height}

        def candidate(raw):
            offered.append((raw["provider"], time.monotonic() - started))
            return len(offered) >= 2

        with (
            ThreadPoolExecutor(max_workers=4) as pool,
            patch.object(registry, "_PROVIDER_POOL", pool),
            patch.object(registry, "_PROVIDER_WORKERS", 4),
            patch.object(registry, "_FULL_HD_PROVIDERS", frozenset({"top", "late"})),
            patch.object(registry, "chain_for_lang", return_value=list(rows)),
            patch.object(registry, "_ranked_chain", side_effect=lambda chain: chain),
            patch.object(registry, "_lang_mismatch", return_value=False),
            patch.object(registry, "_run_provider", side_effect=resolve),
            patch.object(registry, "_record_outcome"),
            patch.object(registry, "_save_rank"),
            env(STREAM_QUALITY_GRACE_SEC=grace),
        ):
            best = registry.resolve_with_chain(
                lang=lang, content_type="movie", content_id="42", prefer=prefer,
                **({"on_candidate": candidate, "stopped": lambda: False} if race else {}),
            )
        return [name for name, _ in offered] if race else best["provider"], (
            offered[0][1] if race else time.monotonic() - started
        )

    def test_a_better_provider_that_arrives_soon_goes_first(self):
        rows = {"low": (0.05, 480), "top": (0.3, 1080)}
        self.assertEqual(self.run_chain(rows, race=True)[0], ["top", "low"])
        self.assertEqual(self.run_chain(rows, race=False)[0], "top")

    def test_1080p_is_delivered_at_once(self):
        rows = {"slow": (1.2, 1080), "top": (0.05, 1080)}
        self.assertLess(self.run_chain(rows, race=True, grace="1")[1], 0.6)
        self.assertEqual(self.run_chain(rows, race=False, grace="1")[0], "top")

    def test_a_slow_provider_only_costs_the_grace(self):
        names, first = self.run_chain({"low": (0.05, 720), "late": (1.5, 1080)}, race=True, grace="0.3")
        self.assertEqual(names, ["low", "late"])
        self.assertLess(first, 1)

    def test_verified_dub_beats_an_unverified_1080p(self):
        rows = {"pelisplus": (0.05, 1080), "verified": (0.2, 720)}
        self.assertEqual(self.run_chain(rows, race=True, lang="es-MX")[0][0], "verified")
        self.assertEqual(self.run_chain(rows, race=False, lang="es-MX")[0], "verified")

    def test_the_requested_provider_wins_whatever_its_quality(self):
        rows = {"top": (0.3, 1080), "asked": (0.05, 480)}
        self.assertEqual(self.run_chain(rows, race=False, prefer="asked")[0], "asked")

    def test_no_wait_when_nobody_running_usually_gives_more(self):
        rows = {"low": (0.05, 720), "other": (0.9, 1080)}
        self.assertLess(self.run_chain(rows, race=True, grace="2")[1], 0.6)
        self.assertEqual(self.run_chain(rows, race=False, grace="2")[0], "low")


class DeliveryTests(TestCase):
    def test_every_quality_has_its_own_signed_position(self):
        import server

        raw = {
            "provider": "site", "stream_type": "mp4", "codec": "hevc",
            "quality_by_url": {"https://cdn.example/1080.mp4": {
                "height": 1080, "options": [{"height": 720, "url": "https://cdn.example/720.mp4"}],
            }},
        }
        streams = service._stream_items(
            ["https://cdn.example/1080.mp4", "https://other.example/b.mp4"], raw, force_proxy=False,
        )
        result = {"ok": True, "streams": streams}
        granted = server._grant_sources(server._playable_streams(result))
        self.assertEqual([row[0].rsplit("/", 1)[1] for row in granted], ["1080.mp4", "b.mp4", "720.mp4"])
        public = server._public_stream_payload(result, "grant")["streams"]
        self.assertEqual((public[0]["height"], public[0]["codec"], public[0]["max_height"]), (1080, "hevc", 1080))
        option = public[0]["qualities"][0]
        self.assertEqual(option["height"], 720)
        self.assertTrue(option["proxy_url"].endswith("k=2"))
        self.assertNotIn("qualities", public[1])


class LastResortTests(TestCase):
    """Lo que no deja adelantar va detrás de todo, por buena calidad que tenga."""

    run_chain = ChainOrderTests.run_chain

    def test_video_without_seeking_waits_for_any_other(self):
        rows = {"telelatino": (0.05, 1080), "other": (0.3, 720)}
        self.assertEqual(self.run_chain(rows, race=False, lang="es-MX")[0], "other")

    def test_it_is_used_when_nothing_else_works(self):
        self.assertEqual(self.run_chain({"telelatino": (0.05, 1080)}, race=False, lang="es-MX")[0], "telelatino")

    def test_remembered_provider_does_not_block_a_better_one(self):
        rows = {"low": (0.05, 480), "top": (0.2, 1080)}
        real = registry.resolve_with_chain
        with patch.object(registry, "resolve_with_chain", side_effect=lambda **kw: real(**kw, insist=False)):
            self.assertEqual(self.run_chain(rows, race=False, prefer="low")[0], "top")
