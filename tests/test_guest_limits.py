"""Lo que un scraper del embed puede sacar: cupos por red, captcha copiado y precargas."""
from collections import OrderedDict
from unittest import TestCase
from unittest.mock import patch

from streams import media_turnstile, playback_access

ORIGIN = "https://kinora.com.co"
ENV = {"KINORA_TURNSTILE_MODE": "guest", "KINORA_TURNSTILE_SITE_KEY": "public-fixture",
       "KINORA_TURNSTILE_SECRET_KEY": "private-fixture", "STREAM_SIGN_KEY": "fixture-sign-key"}


class GuestTitleTests(TestCase):
    def setUp(self):
        self.now = 100_000.0
        self.enterContext(patch.object(playback_access, "_guest_titles", OrderedDict()))
        self.enterContext(patch.object(playback_access.time, "monotonic", lambda: self.now))

    def ask(self, count, start=0, *, ip="192.0.2.1", verified=True, purpose="play"):
        return sum(playback_access.allow_guest_title(ip, f"movie:{n}", verified=verified, purpose=purpose)
                   for n in range(start, start + count))

    def test_unverified_visitors_get_half_and_repeats_are_free(self):
        self.assertEqual(self.ask(100, verified=False), 30)
        self.assertEqual(self.ask(30, verified=False), 30)
        self.assertEqual(self.ask(100, ip="192.0.2.2"), 60)

    def test_hourly_window_refills_until_the_daily_cap(self):
        total = 0
        for hour in range(12):
            total += self.ask(100, hour * 100)
            self.now += 3601
        self.assertEqual(total, 200)
        self.now += 86400
        self.assertEqual(self.ask(5, 9000), 5)

    def test_prefetch_does_not_spend_the_playback_quota(self):
        self.assertEqual(self.ask(100, purpose="prefetch"), 60)
        self.assertEqual(self.ask(10), 10)


class CopiedPassTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", ENV))
        self.enterContext(patch.object(media_turnstile, "_pass_networks", OrderedDict()))

    def test_one_captcha_stops_working_when_shared_across_many_networks(self):
        headers = {"Cookie": media_turnstile.site_cookie(ORIGIN, secure=True, embed=True).split(";", 1)[0]}
        used = [media_turnstile.site_passed(headers, ORIGIN, f"203.0.113.{n}") for n in range(10)]
        self.assertEqual(used, [True] * 6 + [False] * 4)
        self.assertTrue(media_turnstile.site_passed(headers, ORIGIN, "203.0.113.0"))
        fresh = {"Cookie": media_turnstile.site_cookie(ORIGIN, secure=True).split(";", 1)[0]}
        self.assertTrue(media_turnstile.site_passed(fresh, ORIGIN, "203.0.113.9"))
