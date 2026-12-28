"""Un enlace que el proveedor ya comprobó no se vuelve a pedir en el mismo intento."""
import unittest
from unittest.mock import patch

from streams import cancel, validate
from streams.concurrent_lookup import probes

URL = "https://cdn.invalid/film/master.m3u8"
PLAYLIST = "#EXTM3U\n" + "#EXTINF:10.0,\nseg.ts\n" * 300


class VerifiedLinkTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(cancel._contact.set, None)
        cancel.watch_contact()
        self.loads = 0
        self.alive = True

        def load(url, headers, timeout):
            self.loads += 1
            return (PLAYLIST, url, None) if self.alive else ("", url, validate.ERR_DEAD)

        for name, value in (("_load_playlist", load), ("_probe_bytes", lambda *a, **k: (True, None))):
            patcher = patch.object(validate, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_second_check_is_free_and_keeps_the_duration(self):
        self.assertEqual(validate.validate_stream(URL, ref="https://site.invalid/"), (True, None))
        probe = validate.MediaProbe()
        self.assertEqual(validate.validate_stream(URL, ref="https://site.invalid/", probe=probe), (True, None))
        self.assertEqual((self.loads, probe.duration, probe.hls_checked), (1, 3000.0, True))

    def test_other_headers_are_checked_again(self):
        validate.validate_stream(URL, ref="https://site.invalid/")
        validate.validate_stream(URL, ref="https://other.invalid/")
        validate.validate_stream(URL, ref="https://site.invalid/", headers={"X-Key": "1"})
        self.assertEqual(self.loads, 3)

    def test_a_failure_is_not_remembered(self):
        self.alive = False
        self.assertFalse(validate.validate_stream(URL)[0])
        self.alive = True
        self.assertTrue(validate.validate_stream(URL)[0])
        self.assertEqual(self.loads, 2)

    def test_each_attempt_starts_from_zero(self):
        validate.validate_stream(URL)
        cancel.watch_contact()
        validate.validate_stream(URL)
        cancel._contact.set(None)
        validate.validate_stream(URL)
        validate.validate_stream(URL)
        self.assertEqual(self.loads, 4)

    def test_the_parallel_checks_of_the_chain_see_it_too(self):
        validate.validate_stream(URL)
        results = list(probes.results(lambda url: validate.validate_stream(url), [URL]))
        self.assertEqual((results, self.loads), ([(True, None)], 1))


if __name__ == "__main__":
    unittest.main()
