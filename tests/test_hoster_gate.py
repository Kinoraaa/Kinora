import base64
import hashlib
import json
import unittest

from streams import hoster_gate


def _challenge(counter: int, *, cost: int = 10, key_length: int = 32, prefix_len: int = 2):
    salt = bytes.fromhex("4c72f50f99f6558bcda296cd8c3a6fe4")
    nonce = bytes.fromhex("4a3d61c5ae2a878b8e7605f69fb1a0b1")
    key = hashlib.pbkdf2_hmac("sha256", nonce + counter.to_bytes(4, "big"), salt, cost, key_length)
    return {
        "algorithm": "PBKDF2/SHA-256",
        "cost": cost,
        "keyLength": key_length,
        "keyPrefix": key.hex()[:prefix_len],
        "nonce": nonce.hex(),
        "salt": salt.hex(),
    }, nonce, salt


GATE_HTML = """
<form method="POST" action="https://loritrainingstate.com/e/abc" class="access-form">
  <input type="hidden" name="_token" value="tok123">
  <script type="module" src="/js/altcha.min.js"></script>
  <altcha-widget challenge="/d6908659f95502e1e7b8f06040e6cfd7"></altcha-widget>
</form>
"""


class HosterGateTests(unittest.TestCase):
    def test_solves_the_pbkdf2_counter(self):
        parameters, nonce, salt = _challenge(37)
        found = hoster_gate.solve(parameters)
        self.assertEqual(found["counter"], 37)
        expected = hashlib.pbkdf2_hmac(
            "sha256", nonce + (37).to_bytes(4, "big"), salt, parameters["cost"], 32,
        ).hex()
        self.assertEqual(found["derivedKey"], expected)

    def test_uses_the_algorithm_and_length_from_the_challenge(self):
        parameters, _, _ = _challenge(5, cost=5, key_length=48, prefix_len=4)
        parameters["algorithm"] = "PBKDF2/SHA-384"
        self.assertIsNotNone(hoster_gate.solve(parameters))

    def test_rejects_broken_parameters(self):
        self.assertIsNone(hoster_gate.solve({"nonce": "zz", "salt": "00", "cost": 10}))
        self.assertIsNone(hoster_gate.solve({"nonce": "00", "salt": "00", "cost": 0}))

    def test_gate_detection_does_not_fire_on_the_player(self):
        self.assertTrue(hoster_gate.gate_present(GATE_HTML))
        player = '<script>const x={"source":"https://cdn/x.m3u8"}</script>'
        self.assertFalse(hoster_gate.gate_present(player))

    def test_reads_the_form_and_signs_the_payload(self):
        form = hoster_gate._form(GATE_HTML)
        self.assertEqual(form["token"], "tok123")
        self.assertEqual(form["action"], "https://loritrainingstate.com/e/abc")
        self.assertEqual(form["challenge"], "/d6908659f95502e1e7b8f06040e6cfd7")
        parameters, _, _ = _challenge(11)
        solution = hoster_gate.solve(parameters)
        raw = base64.b64decode(hoster_gate.payload(
            {"parameters": parameters, "signature": "sig"}, solution,
        )).decode()
        body = json.loads(raw)
        self.assertEqual(body["challenge"]["signature"], "sig")
        self.assertEqual(body["challenge"]["parameters"]["keyPrefix"], parameters["keyPrefix"])
        self.assertEqual(body["solution"]["counter"], 11)

    def test_pass_gate_gives_up_without_a_challenge_page(self):
        self.assertEqual(hoster_gate.pass_gate(""), "")


class VoeGateTests(unittest.TestCase):
    def test_voe_uses_the_solver_when_the_mirror_asks_for_human(self):
        import streams.providers.hosters as hosters
        from unittest import mock

        calls = []

        def fake_get(url, referer="", session=None):
            calls.append(url)
            if "voe.sx/e/" in url:
                return "<html><title>Redirecting...</title></html>"
            return "<html>" + "x" * 300 + '<altcha-widget challenge="/c"></altcha-widget></html>'

        with mock.patch.object(hosters, "_get", fake_get), \
                mock.patch.object(hosters, "voe_redirect", return_value="https://mirror.test/e/abc"), \
                mock.patch.object(hosters.hoster_gate, "gate_present", return_value=True), \
                mock.patch.object(hosters.hoster_gate, "pass_gate", return_value="<html>ok</html>") as passed:
            hosters.resolve_voe("https://voe.sx/e/abc")
        self.assertTrue(passed.called)
        self.assertEqual(passed.call_args[0][0], "https://mirror.test/e/abc")
