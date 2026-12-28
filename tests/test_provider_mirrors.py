import base64
import codecs
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from urllib.parse import urlencode

from streams import cancel, hls_local, registry, tmdb_metadata
from streams.providers import hosters, hosters_scrape_extra, pelisserieshoy, smartpelis, sololatino


class ProviderMirrorTests(TestCase):
    def test_sololatino_co_keeps_only_verified_candidates(self):
        page = "https://sololatino.co/pelicula/example"
        stale = "https://media.invalid/master.txt"
        active = "https://media.invalid/master.m3u8"
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.text = '<title>Example Film</title><button data-player-token="demo"></button>'
        candidates = {"stream_url": stale, "stream_type": "hls", "candidates": [stale, active], "ref_url": page}
        with (
            patch.object(sololatino, "_api_search", return_value=page),
            patch.object(sololatino, "_sanctum", return_value={}),
            patch.object(sololatino, "_player_url", return_value="https://player.invalid/video"),
            patch.object(sololatino, "_embed_to_stream", return_value=candidates),
            patch.object(sololatino, "validate_candidates", return_value=[active]) as validate,
        ):
            result = sololatino._try_api(session, sololatino._CO_MOVIE_MIRROR, ["Example Film"], False, 1, 1)
        validate.assert_called_once_with([stale, active], stream_type="hls", ref=page, timeout=sololatino._TIMEOUT)
        self.assertEqual(result["stream_url"], active)
        self.assertEqual(result["candidates"], [active])

    def test_pelisserieshoy_uses_only_the_published_signed_proxy(self):
        cdn = "https://edge.acek-cdn.com/demo/master.m3u8"
        query = urlencode({"url": cdn, "sig": "fixture"})
        page = "https://player.pelisserieshoy.com/f/tt100-1x2"
        signed = f"https://player.pelisserieshoy.com/p.php?{query}"
        html = (
            f'<script>const urls = ["/p.php?{query.replace("&", "&amp;")}", '
            f'"/p.php?{urlencode({"url": cdn})}", "{cdn}"];</script>'
        )
        with patch.object(hosters_scrape_extra, "_get_document", return_value=html):
            self.assertEqual(hosters.resolve_hoster_url(page), [signed])
        self.assertTrue(hls_local._host_allowed("player.pelisserieshoy.com"))
        self.assertFalse(hls_local._host_allowed("player.pelisserieshoy.com.example.test"))

    def test_pelisserieshoy_resolves_episodes_through_embed69_mirror(self):
        stream = "https://edge.example/hls/demo/master.m3u8"
        with (
            patch.object(tmdb_metadata, "details", return_value={"imdb_id": "tt100"}) as details,
            patch(
                "streams.providers.embed69._resolve",
                return_value={
                    "stream_url": stream,
                    "stream_type": "hls",
                    "candidates": [stream],
                    "ref_url": "https://pelismart.mov/",
                },
            ) as resolve,
        ):
            result = pelisserieshoy.PelisSeriesHoyProvider().resolve_tv("312", 1, 2)
        self.assertEqual(result["stream_url"], stream)
        details.assert_called_once_with("312", "tv")
        resolve.assert_called_once_with("tt100", 1, 2)

    def test_sololatino_uses_public_episode_embed_without_requesting_a_player_token(self):
        page = "https://sololatino.co/serie/example"
        embed = "https://player.pelisserieshoy.com/f/tt100-1x2"
        signed = "https://player.pelisserieshoy.com/p.php?fixture"
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.text = f'<title>Example</title><iframe src="{embed}"></iframe>'
        with (
            patch.object(sololatino, "_api_search", return_value=page),
            patch.object(sololatino, "_player_url") as player,
            patch.object(hosters_scrape_extra, "resolve_pelisser_proxy", return_value=[signed]) as resolve,
            patch.object(sololatino, "validate_candidates", return_value=[signed]),
        ):
            result = sololatino._try_api(session, sololatino._CO_MOVIE_MIRROR, ["Example"], True, 1, 2)
        player.assert_not_called()
        self.assertEqual(resolve.call_args.args, (embed,))
        self.assertEqual(result["ref_url"], embed)
        self.assertEqual(result["stream_url"], signed)

    def test_smartpelis_keeps_the_requested_episode_and_is_listed_for_latino_series(self):
        self.addCleanup(cancel.audio_language.reset, cancel.audio_language.set("es-MX"))
        provider = smartpelis.SmartPelisProvider()
        series = "https://smartpelis.tv/series/example/"
        episode = "https://smartpelis.tv/capitulo/example-temporada-1-capitulo-2/"
        server = "https://smartpelis.tv/?trembed=0&trid=60&trtype=2"
        hoster = "https://fastream.to/embed-fixture.html"
        stream = "https://edge.fastream.to/hls/demo/master.m3u8"
        pages = {
            "https://smartpelis.tv/?s=Example": '<a href="/series/example/">Example</a>',
            series: '<a href="/capitulo/example-temporada-1-capitulo-20/">Other episode</a>',
            episode: '<iframe src="/?trembed=0&trid=60&trtype=2"></iframe>',
            server: f'<iframe src="{hoster}"></iframe>',
        }
        with (
            patch.object(provider, "titles", return_value=["Example"]),
            patch.object(provider, "_fetch", side_effect=lambda url, *args: pages.get(url, "")) as fetch,
            patch.object(smartpelis, "resolve_hoster_url", return_value=[stream]) as resolve,
        ):
            result = provider.resolve_tv("312", 1, 2)
        self.assertEqual(result["stream_url"], stream)
        self.assertNotIn("capitulo-20", str(fetch.call_args_list))
        resolve.assert_called_once_with(hoster, referer=episode)
        self.assertIn("smartpelis", registry.chain_for_lang("es-MX"))
        self.assertIn("smartpelis", registry._TV_ONLY_PROVIDERS)
        # En Castellano solo responde para series españolas (audio original);
        # el resto lo rechaza el provider (test_cuevana2.SmartPelisFallbackTests).
        self.assertEqual(registry.chain_for_lang("es-ES")[-1], "smartpelis")
        self.assertIsInstance(registry.get_provider("pelisserieshoy"), pelisserieshoy.PelisSeriesHoyProvider)

    def test_vidara_preserves_the_published_stream_url(self):
        embed = "https://vidara.to/e/example"
        manifest = "https://edge.97bf1.com/hls/example/master.m3u8?token=fixture"
        html = f'<script>let source="{manifest}";</script>'
        with patch.object(hosters_scrape_extra, "_get_document", return_value=html):
            self.assertEqual(hosters.resolve_hoster_url(embed), [manifest])

    def test_tv_metadata_includes_external_ids_in_the_same_request(self):
        response = Mock()
        response.json.return_value = {"name": "Example", "external_ids": {"imdb_id": "tt100"}}
        with patch.object(tmdb_metadata.guarded_requests, "get") as get:
            get.return_value.__enter__.return_value = response
            result = tmdb_metadata._fetch("tv", "312", "fixture")
        self.assertEqual(result["imdb_id"], "tt100")
        get.assert_called_once()
        self.assertIn("external_ids", get.call_args.kwargs["params"]["append_to_response"])

    def test_voe_reads_player_json_before_demo_video(self):
        media = "https://video.example.net/hls/real-source/master.m3u8"
        payload = json.dumps({"source": media}).encode()
        inner = base64.b64encode(payload)[::-1]
        outer = base64.b64encode(bytes((byte + 3) & 255 for byte in inner)).decode()
        blob = codecs.encode(outer[:20] + "@$" + outer[20:], "rot_13")
        document = (
            '<script>var demo="https://test-videos.co.uk/clip.mp4";</script>'
            '<script id="video" type="application/json">' + json.dumps([blob]) + '</script>' + " " * 500
        )
        original = "https://arianathankspecial.com/e/example"
        with patch.object(hosters, "_get", side_effect=lambda url, _: document if url == original else "") as fetch:
            self.assertEqual(hosters.resolve_hoster_url(original), [media])
        fetch.assert_any_call(original, "https://embed69.org/")

    def test_voe_mirror_match_uses_a_domain_boundary(self):
        self.assertEqual(hosters._host_family("https://notarianathankspecial.com/e/example"), "generic")
