import json
import tempfile
import unittest
from pathlib import Path
from threading import BoundedSemaphore
from unittest.mock import patch

import server
from streams import nuvio_sports, tv_groups, tv_health, xuper_live


class TvGroupsTests(unittest.TestCase):
    def test_known_categories_and_names(self):
        for cid, label, name, expected in (
            ("ns-golf", "Nuvio Sports · Golf", "Golf Channel", "deportes"),
            ("ns-football", "Nuvio Sports · Fútbol", "Barcelona vs Sevilla", "partidos"),
            ("ns-football", "Nuvio Sports · Fútbol", "V Sport Football Fi", "deportes"),
            ("tvv-co", "TV en Vivo · Colombia", "Caracol", "nacionales"),
            ("cvh-otros", "CablevisionHD · Otros", "Liga 1 Max", "deportes"),
            ("cvh-otros", "CablevisionHD · Otros", "Tlnovelas", "cine"),
            ("epic-9", "Películas", "Canal X", "cine"),
            ("algo-nuevo", "Categoría rara", "Canal X", "entretenimiento"),
            ("anime", "Anime y gaming", "Naruto", "infantil"),
        ):
            self.assertEqual(tv_groups.group_of(cid, label, name), expected, (cid, name))
        for name, expected in (
            ("Discovery Kids HD", "infantil"), ("Discovery Channel HD", "cultura"),
            ("TNT SPORTS PREMIUM HD", "deportes"), ("TNT HD", "cine"), ("CNN Español", "noticias"),
            ("WIN Sports+ COL HD", "deportes"), ("Caracol", ""),
            ("24/7 Dr House T6-8", "cine"), ("24/7 Bob Esponja", "infantil"),
        ):
            self.assertEqual(tv_groups.by_name(name), expected, name)

    def test_catalog_keeps_every_channel_in_few_groups(self):
        raw = {"categories": [
            {"id": "ns-golf", "label": "Golf", "channels": [{"id": "ns-a", "name": "Golf TV"}]},
            {"id": "ns-live", "label": "En vivo", "channels": [{"id": "ns-b", "name": "A vs B"}]},
            {"id": "raro", "label": "Raro", "channels": [{"id": "ns-c", "name": "Zeta"}]},
        ]}
        server._TV_CACHE.pop("nuvio", None)
        self.addCleanup(server._TV_CACHE.pop, "nuvio", None)
        with patch.object(nuvio_sports, "catalog_snapshot", return_value=("t", raw)):
            groups = server._tv_catalog("nuvio")
        self.assertEqual([group["id"] for group in groups], ["deportes", "partidos", "entretenimiento"])
        channels = [channel for group in groups for channel in group["channels"]]
        self.assertEqual({channel["id"] for channel in channels}, {"ns-a", "ns-b", "ns-c"})
        for group in groups:
            for channel in group["channels"]:
                self.assertEqual((channel["categoryId"], channel["category"]), (group["id"], group["label"]))


class XuperColumnsTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(xuper_live._columns.update, next=0.0, groups={}, running=False)

    def test_reads_every_page(self):
        pages = {1: [{"channelCode": f"c{i}"} for i in range(1000)], 2: [{"channelCode": "ultimo"}]}
        with patch.object(xuper_live, "_call", side_effect=lambda _m, bean: {"channelList": pages[bean["pageNum"]]}):
            self.assertEqual(len(xuper_live._channel_list(1)), 1001)

    def test_columns_give_group_and_country(self):
        columns = {1: ["a", "b", "kids"], 2: ["a", "kids", "c"]}
        with patch.object(xuper_live, "_channel_list",
                          side_effect=lambda cid: [{"channelCode": code} for code in columns[cid]]):
            xuper_live._load_columns([{"id": 1, "name": "Colombia"}, {"id": 2, "name": "Deportes"},
                                      {"id": 3, "name": "ChannelList"}])
        self.assertEqual(xuper_live._place("a", "RCN"), ("nacionales", "CO"))
        self.assertEqual(xuper_live._place("b", "Canal 1"), ("nacionales", "CO"))
        self.assertEqual(xuper_live._place("kids", "Discovery Kids"), ("infantil", "CO"))
        self.assertEqual(xuper_live._place("c", "Equis"), ("deportes", ""))
        self.assertEqual(xuper_live._place("otro", "Equis"), ("entretenimiento", ""))


class TvHealthTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "tv-health.json"
        self.now = 1_800_000_000.0
        for patcher in (patch.object(tv_health, "FILE", self.file),
                        patch.object(tv_health.time, "time", side_effect=lambda: self.now)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.reset()
        self.addCleanup(self.reset)

    def reset(self):
        tv_health._state.update(loaded=False, salt="", channels={})
        tv_health._opened.clear()
        tv_health._recent.clear()

    def fail_three(self, channel="c", **options):
        return [tv_health.failed(channel, f"10.0.0.{n}", **options) for n in range(3)]

    def test_three_different_users_hide_it(self):
        self.assertEqual(self.fail_three(), [False, False, True])
        self.assertEqual(tv_health.hidden(), {"c"})

    def test_same_network_or_account_counts_once(self):
        for _ in range(5):
            tv_health.failed("c", "10.0.0.1")
        for n in range(5):
            tv_health.failed("c", f"10.1.0.{n}", "cuenta")
        self.assertEqual(tv_health.hidden(), frozenset())

    def test_success_resets_and_reveals(self):
        tv_health.failed("c", "1.1.1.1")
        tv_health.failed("c", "1.1.1.2")
        tv_health.worked("c")
        self.assertFalse(tv_health.failed("c", "1.1.1.3"))
        self.fail_three("d")
        tv_health.worked("d")
        self.assertEqual(tv_health.hidden(), frozenset())

    def test_comes_back_and_rests_longer_if_it_relapses(self):
        self.fail_three()
        self.now += tv_health._REST + 1
        self.assertEqual(tv_health.hidden(), frozenset())
        self.fail_three()
        self.now += tv_health._REST + 1
        self.assertEqual(tv_health.hidden(), {"c"})

    def test_events_rest_briefly(self):
        self.fail_three(event=True)
        self.now += tv_health._EVENT_REST + 1
        self.assertEqual(tv_health.hidden(), frozenset())

    def test_general_outage_hides_nothing(self):
        for n in range(3):
            for channel in range(20):
                tv_health.failed(f"canal-{channel}", f"10.0.0.{n}")
        self.assertEqual(tv_health.hidden(), frozenset())

    def test_survives_restart_without_storing_the_ip(self):
        self.fail_three()
        tv_health.failed("otro", "203.0.113.7", "usuario-1")
        text = self.file.read_text(encoding="utf-8")
        self.assertNotIn("203.0.113.7", text)
        self.assertNotIn("usuario-1", text)
        self.assertEqual(set(json.loads(text)), {"salt", "channels"})
        tv_health._state.update(loaded=False, salt="", channels={})
        self.assertEqual(tv_health.hidden(), {"c"})

    def test_can_be_turned_off(self):
        self.fail_three()
        with patch.dict("os.environ", {"KINORA_TV_AUTOHIDE": "0"}):
            self.assertEqual(tv_health.hidden(), frozenset())

    def test_busy_is_not_the_channels_fault(self):
        slots = BoundedSemaphore(1)
        tv_health.begin()
        self.assertTrue(tv_health.acquire(slots))
        self.assertFalse(tv_health.was_busy())
        with patch.object(tv_health, "_WAIT", 0.01):
            self.assertFalse(tv_health.acquire(slots))
        self.assertTrue(tv_health.was_busy())
        tv_health.begin()

    def test_hidden_leaves_the_list_but_not_the_direct_link(self):
        channel = next(channel for channel in server._tv_channels("intl"))
        only = [{"id": channel["categoryId"], "label": channel["category"], "channels": [channel]}]
        with patch.object(server, "_tv_language_catalog", return_value=only):
            self.assertEqual(len(server._public_tv_catalog("intl")["categories"][0]["channels"]), 1)
            self.fail_three(channel["id"])
            self.assertEqual(server._public_tv_catalog("intl")["categories"][0]["channels"], [])
            self.assertEqual(server._tv_find(channel["id"])["id"], channel["id"])


class NuvioCopiesTests(unittest.TestCase):
    def test_tries_the_other_copies_when_the_first_fail(self):
        ordered = [{"url": f"https://x/{n}"} for n in range(8)]
        nuvio_sports._tries.clear()
        self.addCleanup(nuvio_sports._tries.clear)
        with patch.object(nuvio_sports, "_get_json", return_value={"streams": ordered}), \
                patch.object(nuvio_sports, "_stream_playable", side_effect=lambda s: s["url"] == "https://x/5"):
            found = nuvio_sports.resolve("ns-nuvio_sport_x")
        self.assertEqual(found["url"], "https://x/5")


if __name__ == "__main__":
    unittest.main()
