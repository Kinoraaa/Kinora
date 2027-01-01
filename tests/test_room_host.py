"""Quién lleva el mando de la sala cuando alguien está solo para conversar (la app de celular)."""
from unittest import TestCase

from streams.livechat.state import Hub

ROOM = "sala:abcdef123456"


class RoomHostTests(TestCase):
    def setUp(self):
        self.hub = Hub()

    def enter(self, uid, watches=True, sid="tab"):
        client = self.hub.register_virtual({"id": uid, "name": uid.title()}, sid)
        return client, self.hub.join(client, ROOM, "", watches)

    def test_someone_who_only_talks_never_gets_the_controls(self):
        phone, joined = self.enter("ana", watches=False)
        self.assertEqual((joined["isHost"], joined["playback"], joined["online"]), (False, None, 1))
        web, joined = self.enter("luis")
        self.assertTrue(joined["isHost"])
        self.assertEqual(self.hub.playback_control(web, "play", 90)["t"], "ok")
        self.assertEqual(self.hub.playback_control(phone, "pause", 3)["error"], "host_only")

        self.hub.unregister(web)
        state = [e["state"] for e in phone.queue if e["t"] == "playback"][-1]
        self.assertEqual((state["host"], state["playing"]), ("", False))
        self.assertAlmostEqual(state["position"], 90, delta=1)
        _, joined = self.enter("sofi")
        self.assertTrue(joined["isHost"])
        self.assertAlmostEqual(joined["playback"]["position"], 90, delta=1)

    def test_the_same_account_on_the_phone_does_not_hold_the_controls(self):
        web, _ = self.enter("ana")
        self.enter("ana", watches=False, sid="celular")
        guest, joined = self.enter("luis")
        self.assertFalse(joined["isHost"])
        self.hub.unregister(web)
        self.assertEqual(self.hub.playback_control(guest, "play", 5)["t"], "ok")

    def test_an_empty_room_forgets_its_minute(self):
        phone, _ = self.enter("ana", watches=False)
        web, _ = self.enter("luis")
        self.hub.playback_control(web, "play", 90)
        self.hub.unregister(web)
        self.hub.unregister(phone)
        self.assertEqual(self.hub._playback, {})

    def states(self, client):
        return [e["state"] for e in client.queue if e["t"] == "playback"]

    def room_of(self, uid="ana"):
        """Sala creada de verdad: devuelve su nombre y la sesión que recibió quien la creó."""
        from streams import rooms

        made = rooms.create_room(tmdb_id="27205")
        self.addCleanup(rooms._STORE.pop, made["room_id"], None)
        return "sala:" + made["room_id"], made["session_id"]

    def go(self, room, uid, **kw):
        client = self.hub.register_virtual({"id": uid, "name": uid.title()}, kw.pop("sid", "tab"))
        return client, self.hub.join(client, room, **kw)

    def test_the_creator_gets_the_controls_back(self):
        room, own = self.room_of()
        ana, joined = self.go(room, "ana", creator=own)
        self.assertEqual((joined["isHost"], joined["isCreator"]), (True, True))
        luis, joined = self.go(room, "luis", creator="s_inventada")
        self.assertEqual((joined["isHost"], joined["isCreator"]), (False, False))
        self.hub.playback_control(ana, "play", 100, 1.5, "movie:27205")

        self.hub.unregister(ana)
        state = self.states(luis)[-1]
        self.assertEqual((state["host"], state["playing"], state["rate"], state["item"]), ("luis", True, 1.5, "movie:27205"))
        ana, joined = self.go(room, "ana")
        self.assertEqual((joined["isHost"], joined["isCreator"]), (True, True))
        self.assertEqual(self.states(luis)[-1]["host"], "ana")
        self.assertEqual(self.hub.playback_control(luis, "pause", 0)["error"], "host_only")

    def test_the_creator_leads_even_if_someone_entered_before(self):
        room, own = self.room_of()
        luis, joined = self.go(room, "luis")
        self.assertTrue(joined["isHost"])
        _, joined = self.go(room, "ana", creator=own)
        self.assertTrue(joined["isHost"])
        self.assertEqual(self.states(luis)[-1]["host"], "ana")

    def test_copying_the_link_does_not_take_the_controls(self):
        room, own = self.room_of()
        ana, _ = self.go(room, "ana", creator=own)
        luis, _ = self.go(room, "luis")
        sofi, _ = self.go(room, "sofi")
        self.hub.create_share(room, "title", "27205", "/", owner="sofi")
        self.hub.unregister(sofi)
        self.hub.unregister(ana)
        self.assertEqual(self.hub.playback_control(luis, "play", 5)["t"], "ok")

    def test_the_minute_keeps_running_when_the_controls_change_hands(self):
        ana, _ = self.enter("ana")
        luis, _ = self.enter("luis")
        self.hub.playback_control(ana, "play", 100, 2)
        self.hub._playback[ROOM]["updatedAt"] -= 10_000
        self.hub.unregister(ana)
        self.assertAlmostEqual(self.states(luis)[-1]["position"], 120, delta=1)

    def test_watching_on_your_own(self):
        ana, _ = self.enter("ana")
        luis, _ = self.enter("luis")
        self.hub.playback_control(ana, "play", 10)
        self.hub.playback_control(luis, "unfollow", None)
        self.hub.unregister(ana)
        state = self.states(luis)[-1]
        self.assertEqual((state["host"], state["playing"]), ("", False))
        self.hub.playback_control(luis, "follow", None)
        self.assertEqual(self.states(luis)[-1]["host"], "luis")

    def test_odd_values_are_ignored(self):
        ana, _ = self.enter("ana")
        state = self.hub.playback_control(ana, "play", "nan", "99", "tv:1:1:1<script>")["state"]
        self.assertEqual((state["position"], state["rate"], "item" in state), (0.0, 1.0, False))
