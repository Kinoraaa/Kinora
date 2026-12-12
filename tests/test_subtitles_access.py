"""Subtítulos solo para navegadores que pasaron la barrera del reproductor."""
from unittest import TestCase
from unittest.mock import patch

from streams import playback_access
from tests.test_public_security import media_headers


class SubtitlesAccessTests(TestCase):
    def setUp(self):
        playback_access._subtitle_browsers.clear()

    def test_browser_needs_a_recent_playback_check(self):
        headers, _ = media_headers("198.51.100.7")
        self.assertFalse(playback_access.subtitles_allowed(headers, ip="198.51.100.7"))
        playback_access.allow_subtitles(headers, ip="198.51.100.7")
        self.assertTrue(playback_access.subtitles_allowed(headers, ip="198.51.100.7"))

    def test_other_browser_and_missing_cookie_are_rejected(self):
        headers, _ = media_headers("198.51.100.7")
        other, _ = media_headers("198.51.100.7")
        playback_access.allow_subtitles(headers, ip="198.51.100.7")
        self.assertFalse(playback_access.subtitles_allowed(other, ip="198.51.100.7"))
        self.assertFalse(playback_access.subtitles_allowed({}, ip="198.51.100.7"))

    def test_permission_expires(self):
        headers, _ = media_headers("198.51.100.7")
        playback_access.allow_subtitles(headers, ip="198.51.100.7")
        later = playback_access.time.monotonic() + playback_access._SUBTITLE_TTL + 1
        with patch.object(playback_access.time, "monotonic", return_value=later):
            self.assertFalse(playback_access.subtitles_allowed(headers, ip="198.51.100.7"))
