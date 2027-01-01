"""Streamtape: enlace directo del embed (robotlink partido en trozos de JS)."""
from unittest import TestCase
from unittest.mock import patch

from streams.providers import hosters

# La URL llega partida: el trozo con `ip=` aparece dos veces seguidas y el
# player lo une con el resto.
EMBED = """
<script>
var part = 'id=abc123&amp;expires=1797100000&amp;ip=181.59.3.4&amp;token=XyZ';
var again = 'id=abc123&amp;expires=1797100000&amp;ip=181.59.3.4&amp;token=XyZ';
document.getElementById('robotlink').innerHTML = part + '&stream=1';
</script>
"""

PLAIN = """<div id="robotlink" style="display:none">//streamtape.com/get_video?id=zz9&expires=1&ip=1.2.3.4&token=Q</div>"""

# El div trae un token señuelo (`...cde`); el bueno sale de la asignación JS.
ROBOT_JS = """
<div id="robotlink" style="display:none;">/streamtape.com/get_video?id=YVYB&amp;expires=1&amp;ip=1&amp;token=señuelo_cde</div>
<script>document.getElementById('robotlink').innerHTML = '//stream'+ ('xcdtape.com/get_video?id=YVYB&expires=1&ip=1&token=valido').substring(2).substring(1);</script>
"""


class ParseTests(TestCase):
    def test_builds_the_direct_url_from_the_repeated_chunk(self):
        link = hosters.streamtape_url(EMBED)
        self.assertTrue(link.startswith("https://streamtape.com/get_video?id=abc123"))
        self.assertIn("ip=", link)

    def test_prefers_the_js_robotlink_assignment_over_the_decoy_div(self):
        self.assertEqual(
            hosters.streamtape_url(ROBOT_JS),
            "https://streamtape.com/get_video?id=YVYB&expires=1&ip=1&token=valido",
        )

    def test_falls_back_to_the_robotlink_text(self):
        self.assertEqual(
            hosters.streamtape_url(PLAIN),
            "https://streamtape.com/get_video?id=zz9&expires=1&ip=1.2.3.4&token=Q",
        )

    def test_page_without_a_link_returns_empty(self):
        self.assertEqual(hosters.streamtape_url("<html>404 not found</html>"), "")

    def test_family_is_detected(self):
        self.assertEqual(hosters._host_family("https://streamtape.com/e/abc"), "streamtape")
        self.assertEqual(hosters._host_family("https://tapecontent.net/e/abc"), "streamtape")


class ResolveTests(TestCase):
    def test_resolve_returns_the_direct_mp4(self):
        with patch.object(hosters, "_get", return_value=EMBED) as fetch:
            streams = hosters.resolve_streamtape("https://streamtape.com/e/abc123")
        self.assertEqual(len(streams), 1)
        self.assertIn("/get_video?id=abc123", streams[0])
        self.assertIn("streamtape.com/e/abc123", fetch.call_args[0][1])

    def test_deleted_file_returns_nothing(self):
        with patch.object(hosters, "_get", return_value="<html>Video not found</html>"):
            self.assertEqual(hosters.resolve_streamtape("https://streamtape.com/e/dead"), [])
