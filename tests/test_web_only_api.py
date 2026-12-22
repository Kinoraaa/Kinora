from email.message import Message
from unittest import TestCase
from unittest.mock import Mock, patch

import server
from streams import playback_access

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
HINTS = '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"'
IP = "198.51.100.7"


def headers(**values):
    message = Message()
    for name, value in values.items():
        message[name.replace("_", "-")] = value
    return message


def visit(ip=IP):
    cookie = playback_access.document_visit_cookie(
        {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}, ip=ip, origin=server.SITE_URL,
    )
    return cookie.split(";", 1)[0]


class ClientHintsTests(TestCase):
    def test_chrome_without_hints_is_an_imitation(self):
        self.assertTrue(server._missing_client_hints(headers(User_Agent=CHROME)))  # el plugin de Kino
        self.assertTrue(server._missing_client_hints(headers(User_Agent=CHROME, Sec_CH_UA='"Chromium";v="120"')))
        self.assertFalse(server._missing_client_hints(headers(User_Agent=CHROME, Sec_CH_UA=HINTS)))

    def test_browsers_that_never_send_hints_pass(self):
        for ua in (
            # WebView de Android (apps, Facebook/Instagram) y navegadores basados en él.
            "Mozilla/5.0 (Linux; Android 13; SM-A515F Build/TP1A; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Version/4.0 Chrome/131.0.6778.39 Mobile Safari/537.36",
            "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0 "
            "Mobile DuckDuckGo/5 Safari/537.36",
            "Mozilla/5.0 (Linux; Android 10; SM-T510) AppleWebKit/537.36 (KHTML, like Gecko) "
            "SamsungBrowser/26.0 Chrome/122.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/108.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Electron/33.2.0 Safari/537.36",
            # Chrome viejo (antes de los Client Hints), Firefox, Safari y Chrome de iOS.
            "Mozilla/5.0 (Linux; Android 7.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/88.0 Mobile Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
            "CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1",
        ):
            with self.subTest(ua=ua[:60]):
                self.assertFalse(server._missing_client_hints(headers(User_Agent=ua)))


class WebOnlyApiTests(TestCase):
    def handler(self, path, *, user=None, **values):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler.client_address = ("127.0.0.1", 5000)
        handler.headers = headers(Host="kinora.com.co", X_Forwarded_For=IP, X_Forwarded_Proto="https", **values)
        handler._client_ip = lambda: IP
        handler._session_user = lambda: user
        handler.send_json = Mock()
        return handler

    def reject(self, path="/api/search", **kwargs):
        with patch.dict("os.environ", {"KINORA_API_REQUIRE_WEB_VISIT": "1", "KINORA_API_REQUIRE_CLIENT_HINTS": "1",
                                       "KINORA_ORIGINS": server.SITE_URL}):
            return self.handler(path, **kwargs)._web_only_reject(path)

    def test_a_malformed_third_party_cookie_does_not_hide_the_visit(self):
        for other in ('ad={"a":1}', "suelta", "x=a b", 'y="abierta', "n@x=1"):
            for cookie in (f"{other}; {visit()}", f"{visit()}; {other}"):
                with self.subTest(cookie=other):
                    self.assertEqual(self.reject(User_Agent=CHROME, Sec_CH_UA=HINTS, Cookie=cookie), "")

    def test_the_kino_plugin_is_rejected(self):
        # Mismas cabeceras que manda el plugin: Chrome 131 falso, sin hints ni cookie.
        spoof = dict(User_Agent=CHROME, Origin=server.SITE_URL, Referer=server.SITE_URL + "/",
                     Sec_Fetch_Site="same-origin", Sec_Fetch_Mode="cors", Sec_Fetch_Dest="empty")
        self.assertEqual(self.reject(**spoof), "forbidden")
        self.assertEqual(self.reject(Sec_CH_UA=HINTS, **spoof), "visit_required")

    def test_web_visitors_accounts_and_crawlers_pass(self):
        self.assertEqual(self.reject(User_Agent=CHROME, Sec_CH_UA=HINTS, Cookie=visit()), "")
        self.assertEqual(self.reject(User_Agent=CHROME, Sec_CH_UA=HINTS, user={"id": "u1"}), "")
        self.assertEqual(self.reject(User_Agent="Mozilla/5.0 (compatible; Googlebot/2.1)"), "")
        self.assertEqual(self.reject("/api/stream", User_Agent=CHROME), "")  # otras rutas no cambian

    def test_a_visit_from_another_network_is_not_reused(self):
        self.assertEqual(self.reject(User_Agent=CHROME, Sec_CH_UA=HINTS, Cookie=visit("203.0.113.9")), "visit_required")

    def test_do_get_shows_the_notice_to_the_plugin_instead_of_the_catalog(self):
        for path, key in (("/api/home", "rows"), ("/api/search", "results"), ("/api/browse", "items")):
            handler = self.handler(path, User_Agent=CHROME)
            with patch.dict("os.environ", {"KINORA_API_REQUIRE_CLIENT_HINTS": "1"}), \
                    patch.object(server, "home") as home, patch.object(server, "search") as search:
                handler.do_GET()
            code, body = handler.send_json.call_args.args
            self.assertEqual(code, 200)
            self.assertIn("kinora.com.co", str(body[key]))
            home.assert_not_called()
            search.assert_not_called()
        self.assertIn(server.PLUGIN_NOTICE, str(server._plugin_notice_payload("/api/home")))

    def test_do_get_answers_403_where_there_is_no_notice(self):
        handler = self.handler("/api/tv/catalog", User_Agent=CHROME)
        with patch.dict("os.environ", {"KINORA_API_REQUIRE_CLIENT_HINTS": "1"}):
            handler.do_GET()
        handler.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
