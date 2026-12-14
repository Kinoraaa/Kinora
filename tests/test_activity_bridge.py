"""Puente de la Discord Activity: solo el token de servicio salta los filtros de la web."""
from unittest import TestCase
from unittest.mock import Mock, patch

import server

TOKEN = "t" * 40


def handler(headers, path="/api/home"):
    h = Mock(path=path, headers=headers)
    h._activity_bridge = lambda: server.Handler._activity_bridge(h)
    h._local_preview.return_value = False
    h._direct_local.return_value = False
    h._session_user.return_value = None
    h._client_ip.return_value = "203.0.113.9"
    h._media_target.return_value = server.SITE_URL
    h._trusted_hosts.return_value = {"kinora.com.co"}
    h._external_worker.return_value = False
    return h


class ActivityBridgeTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {
            "KINORA_SERVICE_TOKEN": TOKEN,
            "KINORA_API_REQUIRE_WEB_VISIT": "1",
            "KINORA_BLOCK_BOTS": "1",
        }))

    def test_valid_token_identifies_the_discord_user(self):
        h = handler({"X-Kinora-Service": TOKEN, "X-Kinora-User": "discord:123"})
        self.assertEqual(server.Handler._activity_bridge(h), "discord:123")

    def test_wrong_token_or_user_is_ignored(self):
        cases = [
            {"X-Kinora-Service": "x" * 40, "X-Kinora-User": "discord:123"},
            {"X-Kinora-User": "discord:123"},
            {"X-Kinora-Service": TOKEN, "X-Kinora-User": "google:123"},
            {"X-Kinora-Service": TOKEN},
        ]
        for headers in cases:
            self.assertEqual(server.Handler._activity_bridge(handler(headers)), "", headers)

    def test_short_or_missing_server_token_disables_the_bridge(self):
        for value in ("", "corto"):
            with patch.dict("os.environ", {"KINORA_SERVICE_TOKEN": value}):
                h = handler({"X-Kinora-Service": value, "X-Kinora-User": "discord:1"})
                self.assertEqual(server.Handler._activity_bridge(h), "")

    def test_bridge_skips_web_only_and_scrape_filters(self):
        headers = {"X-Kinora-Service": TOKEN, "X-Kinora-User": "discord:5", "User-Agent": "node"}
        h = handler(headers)
        self.assertEqual(server.Handler._web_only_reject(h, "/api/home"), "")
        self.assertFalse(server.Handler._scrape_reject(h))

    def test_bridge_skips_turnstile_and_guest_visit_and_budgets_per_user(self):
        h = handler({"X-Kinora-Service": TOKEN, "X-Kinora-User": "discord:5"})
        with patch.dict("os.environ", {"KINORA_TURNSTILE_MODE": "strict", "KINORA_MEDIA_REQUIRE_WEB_VISIT": "1"}):
            self.assertEqual(server.Handler._turnstile_error(h, "b", "203.0.113.9", server.SITE_URL, None), "")
            self.assertTrue(server.Handler._guest_media_visit(h, server.SITE_URL))
        with patch.object(server._RL, "allow", return_value=True) as allow:
            self.assertTrue(server.Handler._playback_budget(h))
        allow.assert_called_once_with("media-start:discord:5", 12)

    def test_without_token_the_filters_still_apply(self):
        h = handler({"User-Agent": "undici"})
        with patch("streams.playback_access.has_document_visit", return_value=False):
            self.assertEqual(server.Handler._web_only_reject(h, "/api/home"), "visit_required")
        self.assertTrue(server.Handler._scrape_reject(h))

    def test_guild_allowlist_limits_the_bridge(self):
        base = {"X-Kinora-Service": TOKEN, "X-Kinora-User": "discord:7"}
        with patch.dict("os.environ", {"KINORA_ACTIVITY_GUILDS": "1530701935999586315, 99"}):
            self.assertEqual(server.Handler._activity_bridge(
                handler({**base, "X-Kinora-Guild": "1530701935999586315"})), "discord:7")
            self.assertEqual(server.Handler._activity_bridge(handler({**base, "X-Kinora-Guild": "123"})), "")
            self.assertEqual(server.Handler._activity_bridge(handler(base)), "")
        with patch.dict("os.environ", {"KINORA_ACTIVITY_GUILDS": ""}):
            self.assertEqual(server.Handler._activity_bridge(handler(base)), "discord:7")
