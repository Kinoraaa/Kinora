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
        self.assertEqual((state["host"], state["playing"], state["position"]), ("", False, 90.0))
        _, joined = self.enter("sofi")
        self.assertTrue(joined["isHost"])
        self.assertEqual(joined["playback"]["position"], 90.0)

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
