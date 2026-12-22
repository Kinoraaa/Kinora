import io
import unittest
from http import HTTPStatus
from unittest.mock import patch

import server
from web.error_log import ErrorOnlyStream


class ErrorLogTests(unittest.TestCase):
    def test_only_error_lines_survive(self):
        target = io.StringIO()
        out = ErrorOnlyStream(target)
        print("[SERIESMETRO] OK streams=2", file=out)
        print("[MOVIEDAYS] fail: No se encontraron servidores", file=out)
        print("[smart-search] gemini: TimeoutError", file=out)
        print('[stream] lookup {"outcome":"ok","error":null}', file=out)
        print('[stream] lookup {"outcome":"unavailable"}', file=out)
        lines = target.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("MOVIEDAYS", lines[0])
        self.assertIn("unavailable", lines[2])

    def _logged(self, code, env):
        handler = object.__new__(server.Handler)
        handler.command, handler.path, handler.request_version = "GET", "/api/home?x=1", "HTTP/1.1"
        with patch.dict("os.environ", env), patch.object(handler, "log_message", create=True) as log:
            handler.log_request(code)
        return log.called

    def test_requests_that_went_well_are_skipped_only_with_the_flag(self):
        on = {"KINORA_LOG_ERRORS_ONLY": "1"}
        self.assertFalse(self._logged(200, on))
        self.assertFalse(self._logged(HTTPStatus.NOT_MODIFIED, on))
        self.assertTrue(self._logged(502, on))
        self.assertTrue(self._logged(200, {"KINORA_LOG_ERRORS_ONLY": "0"}))


if __name__ == "__main__":
    unittest.main()
