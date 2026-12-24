import os
import tempfile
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


class XuperLiveTests(unittest.TestCase):
    def setUp(self):
        xuper_live._catalog_state.update({"at": 0.0, "version": 0, "data": None})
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

    def test_each_channel_has_its_own_lock(self):
        from streams import hls_local

        one, two = _Session(), _Session()
        self.assertIs(hls_local._source_lock(one.headers, "live.example"),
                      hls_local._source_lock(one.headers, "live.example"))
        self.assertIsNot(hls_local._source_lock(one.headers, "live.example"),
                         hls_local._source_lock(two.headers, "live.example"))

    def test_lock_is_released_before_writing_to_the_viewer(self):
        import io
        from unittest.mock import Mock

        from streams import hls_local

        session = _Session()
        lock = hls_local._source_lock(session.headers, "live.example")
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
