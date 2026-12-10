import unittest
from unittest.mock import patch

from streams import xuper_live
from streams.xuper_sign import sign_o3


class XuperSignTests(unittest.TestCase):
    def test_signature_matches_known_vector(self):
        self.assertEqual(
            sign_o3("941d98961990d67e249dcd1ac57378c8", 1786229709567),
            "0cccdfc85f900a6ee407eedd13003494",
        )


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


if __name__ == "__main__":
    unittest.main()
