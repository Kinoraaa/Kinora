import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from streams import portal, xuper_live
from streams.xuper_sign import sign_o3


class XuperSignTests(unittest.TestCase):
    def test_signature_matches_known_vector(self):
        self.assertEqual(
            sign_o3("941d98961990d67e249dcd1ac57378c8", 1786229709567),
            "0cccdfc85f900a6ee407eedd13003494",
        )


class PortalSessionTests(unittest.TestCase):
    def test_a_new_activation_is_used_without_restarting(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "seed.json"
            state = {"host": "", "dead": {}, "session": None, "session_at": 0.0, "seed_file": None}
            with patch.object(portal, "seed_path", return_value=path), patch.dict(portal._state, state, clear=True):
                portal.save_seed({"sn": "a", "userId": "1", "userToken": "viejo"})
                self.assertEqual(portal.current_session()["userToken"], "viejo")
                portal.save_seed({"sn": "b", "userId": "2", "userToken": "nuevo"})
                os.utime(path, ns=(1, 1))
                self.assertEqual(portal.current_session()["userToken"], "nuevo")
                with patch.object(portal, "load_seed") as load:
                    portal.current_session()
                load.assert_not_called()

    def run_portal(self, seed, replies, action):
        """Corre `action` contra un portal simulado; devuelve (resultado, llamadas, semilla final)."""
        calls = []

        def send(method, bean=None, *, session=None, base_fields=True, timeout=None):
            token = (session or {}).get("userToken")
            calls.append((method, token, bean))
            return replies(method, token)

        clean = {"host": "", "dead": {}, "session": None, "session_at": 0.0, "seed_file": None,
                 "login_at": None, "beat_at": time.monotonic()}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "seed.json"
            with patch.object(portal, "seed_path", return_value=path), patch.object(portal, "_send", side_effect=send), \
                    patch.dict(portal._state, clean, clear=True):
                if seed:
                    portal.save_seed(seed)
                try:
                    result = action()
                except portal.PortalError as exc:
                    result = exc.code
                return result, calls, portal.load_seed()

    @staticmethod
    def expired(method, token):
        if method == "v3/snToken":
            return {"snToken": "x", "sn": "a"}
        if method == "v8/active":
            return {"userId": "1", "userToken": "nuevo"}
        if token != "nuevo":
            raise portal.PortalError("vencida", code="aaa100028")
        return {"ok": 1}

    def test_an_expired_session_logs_in_again_with_the_same_device(self):
        device = {"androidId": "huella"}
        seed = {"sn": "a", "userId": "1", "userToken": "viejo", "device": device}
        result, calls, saved = self.run_portal(
            seed, self.expired, lambda: [portal.call("getNextColumns", {}) for _ in range(2)])
        self.assertEqual(result, [{"ok": 1}] * 2)
        self.assertEqual([c[0] for c in calls],
                         ["getNextColumns", "v3/snToken", "v8/active", "getNextColumns", "getNextColumns"])
        self.assertEqual(calls[1][2]["androidId"], "huella")
        self.assertEqual((saved["userToken"], saved["device"]), ("nuevo", device))

    def test_a_failed_login_is_not_repeated_on_every_visit(self):
        def dead(method, token):
            raise portal.PortalError("no", code="aaa100028")

        def twice():
            for _ in range(2):
                with self.assertRaises(portal.PortalError):
                    portal.call("getNextColumns", {})

        _, calls, _ = self.run_portal({"sn": "a", "userId": "1", "userToken": "viejo"}, dead, twice)
        self.assertEqual([c[0] for c in calls].count("v3/snToken"), 1)

    def test_a_dead_account_or_missing_seed_never_logs_in(self):
        def dead(method, token):
            raise portal.PortalError("cuenta", code="portal200001")

        for seed, code in (({"sn": "a", "userId": "1", "userToken": "viejo"}, "portal200001"), (None, "needs_seed")):
            result, calls, _ = self.run_portal(seed, dead, lambda: portal.call("getNextColumns", {}))
            self.assertEqual(result, code)
            self.assertNotIn("v3/snToken", [c[0] for c in calls])

    def test_the_heartbeat_keeps_the_token_the_portal_returns(self):
        seed = {"sn": "a", "userId": "1", "userToken": "viejo", "device": {"androidId": "h"}}
        _, calls, saved = self.run_portal(
            seed, lambda method, token: {"userToken": "nuevo"}, lambda: portal._beat(portal.current_session()))
        self.assertEqual(calls[0][0], "v5/heartbeat")
        self.assertEqual((saved["userToken"], saved["device"]), ("nuevo", {"androidId": "h"}))

    def test_the_heartbeat_runs_once_per_interval(self):
        with patch.dict(portal._state, {"beat_at": None}), patch.object(portal, "_beat") as beat:
            for _ in range(3):
                portal._keep_alive({"userToken": "t"})
        self.assertEqual(beat.call_count, 1)


class XuperLiveTests(unittest.TestCase):
    def setUp(self):
        xuper_live._catalog_state.update({"at": 0.0, "version": 0, "data": None, "retry": 0.0})
        xuper_live._slb_cache.clear()

    def test_catalog_discovered_from_portal(self):
        calls = {}

        def fake(method, bean, timeout=None):
            calls[method] = dict(bean)
            if method == "getNextColumns":
                return {"recommendList": [
                    {"columnId": 76206, "name": "Deportes"},
                    {"columnId": 76182, "name": "ChannelList"},
                ]}
            if method == "v6/getLiveData":
                return {"channelList": [
                    {"channelCode": "cyx_ABC_720p", "name": "La Granja VIP 1 HD",
                     "posterUrl": "https://cdn.example/logo.png"},
                    {"channelCode": "cyx_ABC_720p", "name": "Duplicado"},
                    {"channelCode": "", "name": "Sin código"},
                ]}
            raise AssertionError(method)

        with patch.object(xuper_live.portal, "call", side_effect=fake):
            version, catalog = xuper_live.catalog_snapshot()

        self.assertEqual(version, 1)
        self.assertEqual(calls["getNextColumns"]["columnCode"], "masnew_live")
        self.assertEqual(calls["v6/getLiveData"]["columnId"], 76182)
        channels = catalog["categories"][0]["channels"]
        self.assertEqual(len(channels), 1)
        self.assertEqual(channels[0]["id"], "xu-cyx_ABC_720p")
        self.assertEqual(channels[0]["slug"], "xu-cyx_ABC_720p")
        self.assertEqual(channels[0]["name"], "La Granja VIP 1 HD")
        self.assertEqual(channels[0]["logo"], "https://cdn.example/logo.png")

    def test_catalog_keeps_last_copy_when_portal_fails(self):
        with patch.object(xuper_live.portal, "call", side_effect=RuntimeError("caído")):
            version, catalog = xuper_live.catalog_snapshot()
        self.assertEqual(version, 0)
        self.assertEqual(catalog, {"categories": []})

    def test_a_failing_portal_is_not_asked_on_every_visit(self):
        with patch.object(xuper_live.portal, "call", side_effect=RuntimeError("caído")) as call:
            for _ in range(3):
                self.assertEqual(xuper_live.catalog_snapshot()[1], {"categories": []})
        self.assertEqual(call.call_count, 1)

    def test_resolve_uses_cfl_cdn_and_signs_each_request(self):
        def fake(method, bean, timeout=None):
            if method == "v4/startPlayLive":
                return {"liveAddressList": [{"license": "license-value", "AVFormat": "ts"}]}
            if method == "v15/getSlbInfo":
                return {"cdn_list": [
                    {"tag": "vod", "main_addr": "vod.example", "url_list": [{"url": "sign_type=cs"}]},
                    {"tag": "live", "main_addr": "http://live.example/v3/youshi/",
                     "url_list": [{"url": "client_ip=1.2.3.4&sign_type=cfl&token=" + "A" * 32 + "&expired=9999999999"}]},
                ]}
            raise AssertionError(method)

        with patch.object(xuper_live.portal, "call", side_effect=fake):
            resolved = xuper_live.resolve("cyx_ABC_720p")

        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["url"], "http://live.example/live/cyx_ABC_720p.m3u8")
        self.assertTrue(resolved["allow_http"])
        with patch.object(xuper_live, "now_moment_ms", return_value=1786229709567):
            headers = resolved["headers"]()
        self.assertEqual(headers["Content-License"], "license-value")
        self.assertEqual(headers["User-Agent"], xuper_live.portal.UA_CDN)
        self.assertIn("sign2_method=sign_o3", headers["Content-Auth"])
        self.assertIn("start_moment=1786229709567", headers["Content-Auth"])
        self.assertIn("sign2=" + sign_o3("A" * 32, 1786229709567), headers["Content-Auth"])

    def test_resolve_uses_play_code_for_the_media_url(self):
        def fake(method, bean, timeout=None):
            if method == "v4/startPlayLive":
                return {"liveAddressList": [
                    {"playCode": "cyx-A5D9472D45499488E99968CA933B", "license": "license-value"},
                ]}
            if method == "v15/getSlbInfo":
                return {"cdn_list": [{"tag": "live", "main_addr": "http://live.example",
                                      "url_list": [{"url": "sign_type=cfl&token=" + "A" * 32 + "&expired=9999999999"}]}]}
            raise AssertionError(method)

        with patch.object(xuper_live.portal, "call", side_effect=fake):
            resolved = xuper_live.resolve("cyx-NatGeoWildHD")

        self.assertEqual(
            resolved["url"],
            "http://live.example/live/cyx-A5D9472D45499488E99968CA933B.m3u8",
        )

    def test_resolve_without_license_returns_none(self):
        def fake(method, bean, timeout=None):
            if method == "v4/startPlayLive":
                return {"liveAddressList": []}
            return {"cdn_list": [{"tag": "live", "main_addr": "http://live.example",
                                  "url_list": [{"url": "sign_type=cfl&token=" + "A" * 32 + "&expired=9999999999"}]}]}

        with patch.object(xuper_live.portal, "call", side_effect=fake):
            self.assertIsNone(xuper_live.resolve("cyx_ABC_720p"))


class _Session:
    """Sesión firmada de mentira: dueña del getter, como _CdnSession."""

    def headers(self):
        return {"Content-Auth": "fresh"}


class SignedProxyTests(unittest.TestCase):
    def test_quality_playlists_inherit_the_signature_of_their_source(self):
        from streams.playback_access import _inherit_signing

        getter = _Session().headers
        sources = (("http://live.example/live/a.m3u8", "", getter, True),)
        variant = ("http://live.example/live/a_720p.m3u8", "")
        self.assertEqual(_inherit_signing(sources, variant), (*variant, getter, True))
        other = ("https://cdn.other/seg.m3u8", "")
        self.assertEqual(_inherit_signing(sources, other), other)
        plain = (("https://cdn.example/master.m3u8", ""),)
        self.assertEqual(_inherit_signing(plain, variant), variant)

    def test_segments_inherit_only_the_fixed_headers_of_their_source(self):
        from streams.playback_access import _inherit_signing

        credential = {"X-XVS-Playback": "abc"}
        segment = ("https://s1.vimeos.net/seg-1.ts", "")
        fixed = (("https://s1.vimeos.net/master.m3u8", "", credential),)
        self.assertEqual(_inherit_signing(fixed, segment, segment=True), (*segment, credential))
        other = ("https://cdn.other/seg-1.ts", "")
        self.assertEqual(_inherit_signing(fixed, other, segment=True), other)
        # XuperTV: sus fragmentos ya van autorizados en la URL y no se firman.
        signed = (("https://s1.vimeos.net/a.m3u8", "", _Session().headers, True),)
        self.assertEqual(_inherit_signing(signed, segment, segment=True), segment)

    def setUp(self):
        from streams import hls_local

        self.enterContext(patch.object(hls_local, "_LIVE_COPIES", hls_local._LiveCopies()))

    def request(self, session, name):
        import io
        from unittest.mock import Mock

        from streams import hls_local

        handler = Mock(headers={}, wfile=io.BytesIO())
        with patch.object(hls_local, "signed_query", return_value="p=x&m=segment"):
            hls_local._request_hls(
                handler, Mock(), f"http://live.example/live/{name}.m3u8", "", "live.example", "a" * 32, True,
                source_headers=session.headers, allow_http=True,
            )
        return handler.send_response.call_args[0][0]

    @staticmethod
    def answer(status=200):
        from unittest.mock import Mock

        body = b"#EXTM3U\n#EXTINF:6,\nhttp://live.example/live/seg1.ts\n" if status == 200 else b""
        reply = Mock(status_code=status, headers={"Content-Type": "application/vnd.apple.mpegurl"},
                     url="http://live.example/live/a.m3u8")
        reply.iter_content.return_value = iter([body])
        return reply

    def test_different_channels_take_turns(self):
        import threading
        import time

        from streams import hls_local

        inside, together = [], []

        def fetch(*args, **kwargs):
            inside.append(1)
            together.append(len(inside))
            time.sleep(0.03)
            inside.pop()
            return self.answer()

        codes = []
        with patch.object(hls_local, "fetch_media", side_effect=fetch):
            viewers = [
                threading.Thread(target=lambda n=n: codes.append(self.request(_Session(), f"c{n}")))
                for n in range(5)
            ]
            for viewer in viewers:
                viewer.start()
            for viewer in viewers:
                viewer.join()
        self.assertEqual(codes, [200] * 5)
        self.assertEqual(together, [1] * 5)

    def test_signatures_reach_the_cdn_in_order(self):
        import itertools
        import threading
        import time

        from streams import hls_local

        clock, sent = itertools.count(1), []

        class Clocked:
            def headers(self):
                return {"Content-Auth": str(next(clock))}

        def fetch(*args, headers=None, **kwargs):
            sent.append(int(headers["Content-Auth"]))
            time.sleep(0.02)
            return self.answer()

        with patch.object(hls_local, "fetch_media", side_effect=fetch):
            viewers = [threading.Thread(target=self.request, args=(Clocked(), f"c{n}")) for n in range(6)]
            for viewer in viewers:
                viewer.start()
            for viewer in viewers:
                viewer.join()
        # Lo firmado antes de hacer cola llegaría atrasado y el CDN lo rechaza.
        self.assertEqual(sent, sorted(sent))
        self.assertGreater(sent[0], 1)

    def test_a_conflict_is_asked_again(self):
        from streams import hls_local

        replies = [self.answer(409), self.answer(409), self.answer()]
        with patch.object(hls_local, "fetch_media", side_effect=replies), patch.object(hls_local.time, "sleep"):
            self.assertEqual(self.request(_Session(), "a"), 200)

    def test_a_rejected_channel_rests_and_keeps_its_last_list(self):
        from streams import hls_local

        clock = [100.0]
        with patch.object(hls_local.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(hls_local.time, "sleep"), patch.object(hls_local, "fetch_media") as cdn:
            def ask(*replies):
                cdn.reset_mock()
                cdn.side_effect = replies
                return self.request(_Session(), "a"), cdn.call_count

            self.assertEqual(ask(self.answer()), (200, 1))
            self.assertEqual(ask(), (200, 0))  # otro espectador en el mismo instante
            clock[0] += 4
            self.assertEqual(ask(*[self.answer(409)] * 3), (200, 3))  # el corte no llega al reproductor
            clock[0] += 2
            self.assertEqual(ask(), (200, 0))  # descansa: no se le pregunta
            clock[0] += 2
            self.assertEqual(ask(self.answer(409)), (200, 1))  # sigue rechazando: un solo intento
            clock[0] += 5
            self.assertEqual(ask(), (200, 0))
            clock[0] += 2
            self.assertEqual(ask(self.answer()), (200, 1))  # volvió
            clock[0] += 60
            self.assertEqual(ask(*[self.answer(409)] * 3), (502, 3))  # la lista ya es vieja: se dice la verdad

    def test_a_dead_channel_is_not_covered_by_its_last_list(self):
        from streams import hls_local

        with patch.object(hls_local._LiveCopies, "FRESH", 0), \
                patch.object(hls_local, "fetch_media", side_effect=[self.answer(), self.answer(404)]):
            self.assertEqual(self.request(_Session(), "a"), 200)
            self.assertEqual(self.request(_Session(), "a"), 404)

    def test_lock_is_released_before_writing_to_the_viewer(self):
        import io
        from unittest.mock import Mock

        from streams import hls_local

        session = _Session()
        lock = hls_local._source_lock("live.example")
        seen = {}
        body = b"#EXTM3U\n#EXTINF:6,\nhttp://live.example/live/seg1.ts\n"
        upstream = Mock(status_code=200, headers={"Content-Type": "application/vnd.apple.mpegurl"},
                        url="http://live.example/live/a.m3u8")
        upstream.iter_content.return_value = iter([body])

        class Out(io.BytesIO):
            def write(self, data):
                seen["locked"] = lock.locked()
                return super().write(data)

        handler = Mock(headers={}, wfile=Out())
        with patch.object(hls_local, "fetch_media", return_value=upstream), \
                patch.object(hls_local, "signed_query", return_value="p=x&m=segment"):
            hls_local._request_hls(
                handler, Mock(), "http://live.example/live/a.m3u8", "", "live.example", "a" * 32, True,
                source_headers=session.headers, allow_http=True,
            )
        self.assertIn("locked", seen)
        self.assertFalse(seen["locked"])
        self.assertFalse(lock.locked())


if __name__ == "__main__":
    unittest.main()
