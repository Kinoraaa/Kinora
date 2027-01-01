import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import server
from streams import auth_session, comments, desktop_auth


class DesktopAuthTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(comments, DB_PATH=str(Path(folder) / "kinora.sqlite"), _READY=False))
        self.user = {"id": "discord:desktop-test", "name": "Desktop Test", "provider": "discord"}
        comments.upsert_user(self.user)
        self.user["session_epoch"] = comments.session_epoch(self.user["id"])

    def begin(self):
        proof = "a" * 64
        status, request = desktop_auth.start({"proof_hash": hashlib.sha256(proof.encode()).hexdigest()})
        self.assertEqual(status, 200)
        approval = {"id": request["id"], "code": request["code"]}
        redemption = {"id": request["id"], "proof": proof}
        return approval, redemption

    def test_approval_proves_the_code_and_redemption_proves_possession(self):
        approval, redemption = self.begin()
        self.assertEqual(desktop_auth.redeem(redemption)[0], 202)
        wrong = "0" * 6 if approval["code"] != "0" * 6 else "1" * 6
        self.assertEqual(desktop_auth.approve({**approval, "code": wrong}, self.user)[0], 400)
        self.assertEqual(desktop_auth.approve(approval, self.user)[0], 200)
        self.assertEqual(desktop_auth.approve(approval, self.user)[0], 410)
        self.assertEqual(desktop_auth.redeem({**redemption, "proof": "b" * 64})[0], 404)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(desktop_auth.redeem, [redemption, redemption]))
        tokens = [token for status, _, token in results if status == 200]
        self.assertEqual(len(tokens), 1)
        self.assertEqual(desktop_auth.redeem(redemption)[0], 404)
        handler = Mock(headers={"Cookie": f"{auth_session.COOKIE_NAME}={tokens[0]}"})
        self.assertEqual(auth_session.read_cookie(handler)["id"], self.user["id"])

    def test_the_phone_app_needs_the_pass_its_own_browser_received(self):
        approval, redemption = self.begin()
        status, answer = desktop_auth.approve({"id": approval["id"], "app": True}, self.user)
        self.assertEqual(status, 200)
        # Quien mandó el enlace a otra persona tiene la prueba, pero no el pase: sigue esperando.
        self.assertEqual(desktop_auth.redeem(redemption)[0], 202)
        self.assertEqual(desktop_auth.redeem({**redemption, "grant": "0" * 64})[0], 202)
        self.assertEqual(desktop_auth.redeem({**redemption, "proof": "b" * 64, "grant": answer["grant"]})[0], 404)
        self.assertEqual(desktop_auth.approve(approval, self.user)[0], 410)
        status, _, token = desktop_auth.redeem({**redemption, "grant": answer["grant"]})
        self.assertEqual(status, 200)
        handler = Mock(headers={"Cookie": f"{auth_session.COOKIE_NAME}={token}"})
        self.assertEqual(auth_session.read_cookie(handler)["id"], self.user["id"])
        # Solo un «sí» explícito evita el código.
        approval, _ = self.begin()
        self.assertEqual(desktop_auth.approve({"id": approval["id"], "app": "true"}, self.user)[0], 400)

    def test_expired_codes_cannot_authorize_a_session(self):
        with patch.object(desktop_auth.time, "time", return_value=100):
            approval, redemption = self.begin()
        with patch.object(desktop_auth.time, "time", return_value=100 + desktop_auth.TTL):
            self.assertEqual(desktop_auth.approve(approval, self.user)[0], 410)
            self.assertEqual(desktop_auth.redeem(redemption)[0], 404)

    def test_revoked_browser_session_cannot_be_redeemed(self):
        approval, redemption = self.begin()
        self.assertEqual(desktop_auth.approve(approval, self.user)[0], 200)
        comments.bump_session_epoch(self.user["id"])
        self.assertEqual(desktop_auth.redeem(redemption)[0], 410)

    def test_approval_requires_a_browser_session(self):
        handler = Mock()
        handler.path = "/api/auth/desktop/approve"
        handler._ip_ban_reject.return_value = False
        handler._scrape_reject.return_value = False
        handler._session_user.return_value = None
        handler.headers.get_content_type.return_value = "application/json"
        handler.headers.get.return_value = ""
        handler._read_body.return_value = b"{}"
        # Use the same route dispatcher as the HTTP server.
        handler._desktop_auth.side_effect = lambda path: server.Handler._desktop_auth(handler, path)
        server.Handler.do_POST(handler)
        handler.send_json.assert_called_once_with(401, {"ok": False, "error": "login_required"})
