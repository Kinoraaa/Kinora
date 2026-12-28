"""LuluStream como hoster: mirrors actuales (luplaylu, lplaygo, streamhihi)."""
import unittest
from unittest.mock import patch

from streams import cancel
from streams.providers import hosters, seriesgod
from streams.title_match import TitleVariants

LULU_URLS = (
    "https://lulustream.com/e/abc1234567",
    "https://luplaylu.com/e/abc1234567",
    "https://lplaygo.com/e/abc1234567",
    "https://streamhihi.com/e/abc1234567",
    "https://luluvido.com/e/abc1234567",
    "https://cdn1.site/e/abc1234567",
    "https://luluvdo.com/e/abc1234567",
    "https://luluvid.com/e/abc1234567",
)


class LuluHosterTests(unittest.TestCase):
    def test_current_mirrors_are_routed_to_lulu(self):
        for url in LULU_URLS:
            host = url.split("/")[2]
            self.assertTrue(hosters.is_lulu_host(host), host)
            self.assertEqual(hosters._host_family(url), "lulu", host)

    def test_streamhihi_is_lulu_not_vidhide(self):
        self.assertEqual(hosters._host_family("https://streamhihi.com/e/abc1234567"), "lulu")

    def test_luplaylu_embed_dispatches_to_resolve_lulu(self):
        with patch.object(hosters, "resolve_lulu", return_value=["https://cdn.example.test/a.m3u8"]) as resolve:
            streams = hosters.resolve_hoster_url("https://luplaylu.com/e/abc1234567", referer="https://www.seriesgod.sbs/")
        self.assertEqual(streams, ["https://cdn.example.test/a.m3u8"])
        resolve.assert_called_once_with("https://luplaylu.com/e/abc1234567", "https://www.seriesgod.sbs/")

    def test_dead_mirror_falls_back_to_lulustream(self):
        html = '<script>sources: [{file: "https://cdn.example.test/hls/master.m3u8"}];</script>'
        seen = []

        def fetch(url, referer=""):
            seen.append((url, referer))
            if "lulustream.com" in url:
                return html
            raise RuntimeError("dns")

        with patch.object(hosters, "_get", side_effect=fetch):
            streams = hosters.resolve_lulu("https://luluvdo.com/e/abc1234567", referer="https://site.example/")

        self.assertEqual(streams, ["https://cdn.example.test/hls/master.m3u8"])
        self.assertEqual(seen[0][0], "https://luluvdo.com/e/abc1234567")
        self.assertIn("https://lulustream.com/e/abc1234567", [url for url, _ in seen])

    def test_direct_luplaylu_url_resolves_sources(self):
        html = '<script>sources: [{file: "https://cdn.example.test/hls/master.m3u8"}];</script>'
        with patch.object(hosters, "_get", return_value=html) as fetch:
            streams = hosters.resolve_lulu("https://luplaylu.com/e/abc1234567")
        self.assertEqual(streams, ["https://cdn.example.test/hls/master.m3u8"])
        self.assertEqual(fetch.call_args.args[0], "https://luplaylu.com/e/abc1234567")
        self.assertEqual(fetch.call_args.args[1], "https://lulustream.com/")


class SeriesGodLuluHostTests(unittest.TestCase):
    @staticmethod
    def _response(text="", data=None):
        from unittest.mock import MagicMock

        response = MagicMock(status_code=200, text=text)
        response.__enter__.return_value = response
        response.json.return_value = data
        return response

    def test_accepts_luplaylu_embed(self):
        search = '<a href="/ver-serie/example-story-2024/">Example Story</a>'
        series = (
            '<h1>Example Story (2024)</h1>'
            '<a href="/ver-episode/example-story-1x1/">Episode 1</a>'
        )
        player = (
            '<div id="embed-mx"><ul><li data-type="tv" data-post="100" data-nume="3">'
            '<span class="title">Luluvdo</span></li></ul></div>'
        )
        embed = "https://luplaylu.com/e/example"
        token = cancel.audio_language.set("es-MX")
        try:
            with (
                patch.object(seriesgod, "titles_for", return_value=TitleVariants(["Example Story"], 2024)),
                patch.object(seriesgod.requests, "Session") as factory,
                patch.object(seriesgod, "resolve_lulu", return_value=["https://media.example.test/x.m3u8"]) as resolve,
            ):
                session = factory.return_value.__enter__.return_value
                session.get.side_effect = [self._response(search), self._response(series), self._response(player)]
                session.post.return_value = self._response(data={"embed_url": embed})
                result = seriesgod.SeriesGodProvider().resolve_tv("987654", 1, 1)
            self.assertIsNone(result["error"])
            self.assertEqual(result["stream_url"], "https://media.example.test/x.m3u8")
            resolve.assert_called_once()
        finally:
            cancel.audio_language.reset(token)


if __name__ == "__main__":
    unittest.main()
