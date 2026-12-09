import unittest
from unittest.mock import patch

from streams import registry
from streams.providers import hexa, stremio, vidfast, vidstage, vidup


class _Text:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status


class StageTests(unittest.TestCase):
    def test_page_url_follows_the_site_shape(self):
        self.assertEqual(
            vidstage.page_url("https://vidup.to", "550", is_tv=False),
            "https://vidup.to/movie/550/",
        )
        self.assertEqual(
            vidstage.page_url("https://vidfast.vc/", "1399", is_tv=True, season=1, episode=2),
            "https://vidfast.vc/tv/1399/1/2/",
        )

    def test_relative_stage_urls_get_the_site_host(self):
        self.assertEqual(vidstage._join("https://vidup.to", "/p/muh/abc"), "https://vidup.to/p/muh/abc")
        self.assertEqual(vidstage._join("https://vidup.to", "https://x.example/y"), "https://x.example/y")

    def test_route_not_found_is_detected(self):
        body = '{"message":"Route POST:/APA91abc not found","error":"Not Found","statusCode":404}'
        self.assertTrue(vidstage.route_not_found(body))
        self.assertFalse(vidstage.route_not_found('{"url":"https://cdn.example/a.m3u8"}'))

    def test_token_comes_from_the_next_rsc_payload(self):
        html = 'self.__next_f.push([1,"a:\\\\"en\\\\":\\\\"AGZ7ImV4cCI6MTc5\\\\" ,"b"])'
        self.assertEqual(vidstage.extract_token(html), "AGZ7ImV4cCI6MTc5")
        self.assertEqual(vidstage.extract_token("<html></html>"), "")

    def test_fetch_reports_route_changed_instead_of_no_streams(self):
        page = 'x:\\\\"en\\\\":\\\\"TOKEN123\\\\"'
        enc = '{"status":200,"result":{"stage1":"https://vidup.to/ABC","token":""}}'
        with patch.object(vidstage.http_client, "get", side_effect=[_Text(page), _Text(enc)]), \
             patch.object(vidstage.http_client, "post",
                          return_value=_Text('{"message":"Route POST:/ABC not found"}')):
            urls, error = vidstage.fetch("https://vidup.to", "vidup", "550")

        self.assertEqual(urls, [])
        self.assertEqual(error, "vidup_route_changed")


class ProviderWiringTests(unittest.TestCase):
    def test_live_providers_sit_in_the_english_chain(self):
        chain = registry._en_chain()
        self.assertIn("vidup", chain)
        self.assertIn("hexa", chain)
        self.assertNotIn("hexa", registry._EXPERIMENTAL_PROVIDERS)
        self.assertNotIn("vidup", registry._EXPERIMENTAL_PROVIDERS)

    def test_the_dead_stage_duplicate_is_gone(self):
        self.assertNotIn("vidcore", registry._en_chain())
        self.assertNotIn("vidcore", registry._EXPERIMENTAL_PROVIDERS)
        self.assertNotIn("vidcore", registry._load_builtin())

    def test_stage_providers_share_one_flow(self):
        self.assertEqual(vidup._TAG, "vidup")
        self.assertEqual(vidfast._TAG, "vidfast")
        self.assertEqual(vidup._BASE, "https://vidup.to")
        self.assertEqual(hexa._IMAGES, "https://theemoviedb.hexa.su")

    def test_only_tmdb_ids_reach_the_id_based_providers(self):
        self.assertEqual(registry._ids_for_provider("vidup", "550", "tt0137523"), ["550"])
        self.assertEqual(registry._ids_for_provider("hexa", "550", "tt0137523"), ["550"])


class HexaTests(unittest.TestCase):
    def test_sources_keep_only_http_urls_in_order(self):
        payload = {"sources": [
            {"server": "alpha", "url": "https://cdn.example/a.m3u8"},
            {"server": "bravo", "url": "https://cdn.example/a.m3u8"},
            {"server": "charlie", "url": "not-a-url"},
        ]}
        self.assertEqual(hexa._sources(payload), ["https://cdn.example/a.m3u8"])
        self.assertEqual(hexa._sources({}), [])

    def test_images_path_switches_for_episodes(self):
        self.assertEqual(hexa._images_path("550", False, 1, 1), "/api/tmdb/movie/550/images")
        self.assertEqual(
            hexa._images_path("1399", True, 2, 3),
            "/api/tmdb/tv/1399/season/2/episode/3/images",
        )


class StremioAddonTests(unittest.TestCase):
    def test_addons_are_parsed_in_order_and_deduplicated(self):
        with patch.dict(
            "os.environ",
            {"STREMIO_ADDONS": "Propio=https://propio.example/manifest.json,https://propio.example"},
            clear=False,
        ):
            self.assertEqual(stremio._addons(), [("Propio", "https://propio.example")])

    def test_empty_env_keeps_the_provider_off(self):
        with patch.dict("os.environ", {"STREMIO_ADDONS": ""}, clear=False):
            self.assertEqual(stremio._addons(), [])


if __name__ == "__main__":
    unittest.main()