import os
import unittest
from pathlib import Path
from unittest.mock import patch

from streams import media_turnstile


ENV = {
    "KINORA_TURNSTILE_MODE": "all",
    "KINORA_TURNSTILE_SITE_KEY": "site",
    "KINORA_TURNSTILE_SECRET_KEY": "secret",
    "KINORA_ADMINS": "discord:1, google:2",
}
TIZEN = "Mozilla/5.0 (SMART-TV; LINUX; Tizen 6.5) AppleWebKit/537.36 (KHTML, like Gecko) Version/6.5 TV Safari/537.36"
WEBOS = "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/87.0 Safari/537.36"
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


class TurnstileAdminBypassTest(unittest.TestCase):
    def test_admin_skips_captcha_in_all_mode(self):
        with patch.dict(os.environ, ENV):
            self.assertIsNone(media_turnstile.configuration({"id": "discord:1"}))
            self.assertIsNone(media_turnstile.configuration({"id": "google:2"}))

    def test_signed_in_users_skip_and_guests_still_verify(self):
        with patch.dict(os.environ, ENV):
            self.assertIsNone(media_turnstile.configuration({"id": "discord:9"}, CHROME))
            self.assertEqual(media_turnstile.configuration(None, CHROME), ("site", "secret"))

    def test_strict_mode_challenges_users_but_not_admins(self):
        with patch.dict(os.environ, {**ENV, "KINORA_TURNSTILE_MODE": "strict"}):
            self.assertEqual(media_turnstile.configuration({"id": "discord:9"}), ("site", "secret"))
            self.assertIsNone(media_turnstile.configuration({"id": "discord:1"}))

    def test_tv_browsers_never_get_the_widget(self):
        with patch.dict(os.environ, {**ENV, "KINORA_TURNSTILE_MODE": "strict"}):
            for agent in (TIZEN, WEBOS, "Mozilla/5.0 (Linux; Android 9; AFTMM Build/PS7233) Silk/1.0"):
                self.assertIsNone(media_turnstile.configuration(None, agent), agent)
            self.assertFalse(media_turnstile.is_tv_browser(CHROME))

    def test_boxes_that_only_say_their_model_are_tvs(self):
        for model in ("SMART_TV", "Apollo Premium TV", "Telecentro 4K S2", "KSTB7259", "MiTV-AYFR0",
                      "onn. 4K Streaming Box", "2K SMART TV", "KODAK Smart TV", "HiDPTAndroid Hi3751V350"):
            agent = f"Mozilla/5.0 (Linux; Android 12; {model} Build/X; wv) AppleWebKit/537.36 Chrome/159.0 Mobile Safari/537.36"
            self.assertTrue(media_turnstile.is_tv_browser(agent), model)
        for model in ("SM-G970U1", "Pixel 8 Pro", "moto g(60)s", "K", "BNTV400"):
            self.assertFalse(media_turnstile.is_tv_browser(f"Mozilla/5.0 (Linux; Android 12; {model}) Chrome/159.0"), model)

    def test_tv_cookie_from_the_page_skips_the_widget(self):
        for cookie, expected in (("kinora_tv=1", None), ("a=b; kinora_tv=1", None),
                                 ("kinora_tv=", ("site", "secret")), ("", ("site", "secret"))):
            with patch.dict(os.environ, ENV):
                agent = media_turnstile.visitor_agent({"User-Agent": CHROME, "Cookie": cookie})
                self.assertEqual(media_turnstile.site_configuration(agent), expected, cookie)
                self.assertEqual(media_turnstile.configuration(None, agent), expected, cookie)

    def test_page_and_server_recognize_the_same_tvs(self):
        source = (Path(__file__).parents[1] / "src/lib/tvDevice.js").read_text(encoding="utf-8")
        self.assertIn(f"TV_BROWSER = /{media_turnstile._TV_BROWSER.pattern}/i", source)

    def test_off_mode_unchanged(self):
        with patch.dict(os.environ, {**ENV, "KINORA_TURNSTILE_MODE": "off"}):
            self.assertIsNone(media_turnstile.configuration(None))


if __name__ == "__main__":
    unittest.main()
