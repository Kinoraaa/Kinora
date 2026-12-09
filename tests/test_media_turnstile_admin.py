import os
import unittest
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

    def test_off_mode_unchanged(self):
        with patch.dict(os.environ, {**ENV, "KINORA_TURNSTILE_MODE": "off"}):
            self.assertIsNone(media_turnstile.configuration(None))


if __name__ == "__main__":
    unittest.main()
