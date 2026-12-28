"""El Referer con el que se comprueba un enlace es el mismo con el que se entrega."""
import unittest

from streams import referers, service, validate


class RefererTests(unittest.TestCase):
    def test_checking_and_playing_use_the_same_referer(self):
        portal = "https://portal.invalid/"
        hosts = [mark for marks, _ in referers._BY_HOST for mark in marks] + ["otro"]
        for mark in hosts:
            for ref in (portal, "https://voe.sx/e/abc", ""):
                url = f"https://cdn1.{mark}.com/film/master.m3u8"
                with self.subTest(url=url, ref=ref):
                    checked = validate.stream_request_headers(url, ref).get("Referer", "")
                    self.assertEqual(service._annotate(url, "hls", ref, force_proxy=True)["ref"], checked)

    def test_a_known_hoster_ignores_the_portal(self):
        self.assertEqual(referers.referer_for("https://a4.mp4upload.com:183/v.mp4", "https://monoschinos.invalid/"),
                         "https://www.mp4upload.com/")
        self.assertEqual(referers.referer_for("https://m1.uqload.is/v.m3u8", "https://site.invalid/"),
                         "https://uqload.vc/")

    def test_other_hosts_keep_what_the_provider_says(self):
        self.assertEqual(referers.referer_for("https://cdn.invalid/v.m3u8", "https://site.invalid/"),
                         "https://site.invalid/")
        self.assertEqual(referers.referer_for("", ""), "")


if __name__ == "__main__":
    unittest.main()
