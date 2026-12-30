"""El iframe público usa cookies particionadas; el resto del sitio conserva las estrictas."""
import unittest

from streams import media_turnstile, playback_access

ORIGIN = "https://kinora.com.co"
IP = "203.0.113.7"


def _cookie(embed, secure=True):
    result = playback_access.bootstrap(
        {"User-Agent": "Mozilla/5.0"}, ip=IP, secure=secure, origin=ORIGIN, embed=embed)
    headers = next(part for part in result if isinstance(part, dict) and "Set-Cookie" in part)
    return headers["Set-Cookie"]


class EmbedCookieTests(unittest.TestCase):
    def test_browser_cookie_is_partitioned_only_in_the_embed(self):
        self.assertIn("SameSite=None; Secure; Partitioned", _cookie(True))
        for value in (_cookie(False), _cookie(True, secure=False)):
            self.assertIn("SameSite=Strict", value)
            self.assertNotIn("Partitioned", value)

    def test_document_visit_from_a_frame_counts_only_in_the_embed(self):
        frame = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe", "User-Agent": "Mozilla/5.0"}
        self.assertFalse(playback_access.document_visit_cookie(frame, ip=IP, origin=ORIGIN))
        self.assertIn("Partitioned", playback_access.document_visit_cookie(
            frame, ip=IP, origin=ORIGIN, embed=True))
        page = {**frame, "Sec-Fetch-Dest": "document"}
        self.assertIn("SameSite=Lax", playback_access.document_visit_cookie(page, ip=IP, origin=ORIGIN))

    def test_site_cookie(self):
        self.assertIn("SameSite=Lax; Secure", media_turnstile.site_cookie(ORIGIN, secure=True))
        self.assertIn("Partitioned", media_turnstile.site_cookie(ORIGIN, secure=True, embed=True))


if __name__ == "__main__":
    unittest.main()
