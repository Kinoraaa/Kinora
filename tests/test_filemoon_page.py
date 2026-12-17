"""FileMoon player nuevo (filemoon.org): /es|en/<code>/embed → /stream?hls=1."""
from unittest import TestCase
from unittest.mock import patch

from streams.providers import hosters


class FilemoonPageTests(TestCase):
    def test_extracts_codes_from_new_routes(self):
        self.assertEqual(hosters._filemoon_code_from_url("https://filemoon.org/es/Y2xm0BJazRO1/embed"), "Y2xm0BJazRO1")
        self.assertEqual(hosters._filemoon_code_from_url("https://filemoon.org/en/E9Qz9M8VzOL2/watch"), "E9Qz9M8VzOL2")
        self.assertEqual(hosters._filemoon_code_from_url("https://filemoon.org/E9Qz9M8VzOL2/embed"), "E9Qz9M8VzOL2")
        self.assertEqual(hosters._filemoon_code_from_url("https://filemoon.sx/e/abc123"), "abc123")

    def test_new_domain_is_routed_to_filemoon_family(self):
        self.assertEqual(hosters._host_family("https://filemoon.org/es/Y2xm0BJazRO1/embed"), "filemoon")

    def test_resolves_the_stream_endpoint_from_data_hls_url(self):
        page = (
            '<div data-quality-sources=\'[{"value":"auto","url":"https://filemoon.org/es/Y2xm0BJazRO1/stream"}]\'>'
            '<video data-hls-url="https://filemoon.org/es/Y2xm0BJazRO1/stream?hls=1"></video></div>'
        )

        class Response:
            status_code = 200
            text = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1800000\nvariant/480p/index.m3u8\n"

        with patch.object(hosters, "_get", return_value=page), \
                patch.object(hosters.http_client, "get", return_value=Response()) as get, \
                patch.object(hosters, "_filemoon_api", side_effect=AssertionError("no debe usar la API vieja")):
            streams = hosters.resolve_filemoon("https://filemoon.org/es/Y2xm0BJazRO1/embed")

        self.assertEqual(streams, ["https://filemoon.org/es/Y2xm0BJazRO1/stream?hls=1"])
        self.assertEqual(get.call_args.args[0], "https://filemoon.org/es/Y2xm0BJazRO1/stream?hls=1")

    def test_returns_empty_when_stream_endpoint_does_not_serve_m3u8(self):
        page = '<video data-hls-url="https://filemoon.org/es/Y2xm0BJazRO1/stream?hls=1"></video>'

        class Response:
            status_code = 200
            text = "<html>error</html>"

        with patch.object(hosters, "_get", return_value=page), \
                patch.object(hosters.http_client, "get", return_value=Response()), \
                patch.object(hosters, "_filemoon_html", return_value=[]):
            streams = hosters.resolve_filemoon("https://filemoon.org/es/Y2xm0BJazRO1/embed")

        self.assertEqual(streams, [])
