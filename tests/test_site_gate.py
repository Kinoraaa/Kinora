import json
from contextlib import nullcontext
from email.message import Message
from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import server
from streams import media_turnstile
from tests.test_public_security import media_headers

ORIGIN = server.SITE_URL
HOST = urlsplit(ORIGIN).netloc
ENV = {
    "KINORA_TURNSTILE_MODE": "on",
    "KINORA_TURNSTILE_SITE_KEY": "public-fixture",
    "KINORA_TURNSTILE_SECRET_KEY": "private-fixture",
    "STREAM_SIGN_KEY": "fixture-sign-key",
}


def cloudflare(result):
    return patch.object(media_turnstile, "urlopen", return_value=nullcontext(BytesIO(json.dumps(result).encode())))


class SiteGateTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", ENV))
        self.enterContext(patch.object(server, "_RL", server._RateLimiter()))

    def handler(self, method, path, cookie="", body=b""):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler.command = method
        handler.client_address = ("192.0.2.40", 5300)
        headers = Message()
        for name, value in {
            "Host": HOST, "User-Agent": "Fixture Browser", "Origin": ORIGIN, "Referer": ORIGIN + "/",
            "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty",
            "Content-Type": "application/json", "Content-Length": str(len(body)),
        }.items():
            headers[name] = value
        if cookie:
            headers["Cookie"] = cookie
        handler.headers = headers
        handler.rfile = BytesIO(body)
        handler.send_json = Mock()
        handler._session_user = Mock(return_value=None)
        handler._scrape_reject = Mock(return_value=False)
        return handler

    def test_cookie_roundtrip_is_signed_expiring_and_bound_to_the_site(self):
        cookie = media_turnstile.site_cookie(ORIGIN, secure=True)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Secure", cookie)
        value = cookie.split(";", 1)[0]
        self.assertTrue(media_turnstile.site_passed({"Cookie": value}, ORIGIN))
        self.assertFalse(media_turnstile.site_passed({"Cookie": value}, "https://other.example"))
        forged = value[:-1] + ("0" if value[-1] != "0" else "1")
        self.assertFalse(media_turnstile.site_passed({"Cookie": forged}, ORIGIN))
        with patch.object(media_turnstile, "time", return_value=10 ** 10):
            self.assertFalse(media_turnstile.site_passed({"Cookie": value}, ORIGIN))

    def test_gate_asks_once_and_verify_sets_the_cookie(self):
        gate = self.handler("GET", "/api/site/gate")
        gate.do_GET()
        code, payload = gate.send_json.call_args.args
        self.assertEqual(code, 200)
        self.assertEqual(payload, {"ok": True, "required": True, "sitekey": "public-fixture", "action": "site"})
        self.assertNotIn("private-fixture", json.dumps(payload))

        body = json.dumps({"token": "fixture-token"}).encode()
        wrong = self.handler("POST", "/api/site/verify", body=body)
        with cloudflare({"success": True, "hostname": urlsplit(ORIGIN).hostname, "action": "playback"}):
            wrong.do_POST()
        self.assertEqual(wrong.send_json.call_args.args, (403, {"ok": False, "error": "site_turnstile_failed"}))

        good = self.handler("POST", "/api/site/verify", body=body)
        with cloudflare({"success": True, "hostname": urlsplit(ORIGIN).hostname, "action": "site"}):
            good.do_POST()
        self.assertEqual(good.send_json.call_args.args, (200, {"ok": True}))
        cookie = good.send_json.call_args.kwargs["headers"]["Set-Cookie"].split(";", 1)[0]

        again = self.handler("GET", "/api/site/gate", cookie=cookie)
        again.do_GET()
        self.assertEqual(again.send_json.call_args.args, (200, {"ok": True, "required": False}))

    def test_players_skip_turnstile_after_the_site_check(self):
        ip = "192.0.2.41"
        headers, _ = media_headers(ip, ORIGIN)
        config = media_turnstile.configuration(None, "Fixture Browser")
        values = dict(browser="b" * 48, ip=ip, origin=ORIGIN, config=config)
        self.assertFalse(media_turnstile.verified(headers, **values))
        cookie = media_turnstile.site_cookie(ORIGIN, secure=True).split(";", 1)[0]
        headers["Cookie"] += "; " + cookie
        self.assertTrue(media_turnstile.verified(headers, **values))

    def test_off_mode_and_tv_browsers_never_see_the_gate(self):
        with patch.dict("os.environ", {"KINORA_TURNSTILE_MODE": "off"}):
            self.assertIsNone(media_turnstile.site_configuration("Fixture Browser"))
        self.assertIsNone(media_turnstile.site_configuration("Mozilla/5.0 (SMART-TV; Tizen 6.0)"))
