"""Duración de MP4 sin extensión, cabeceras del guardia y espejos en carrera."""
import struct
import threading
import time
import unittest
from unittest.mock import patch

from streams import content_guard, host_headers
from streams.providers import hosters

DOOD = "https://pv1.cloudatacdn.com/u5kj/abc~def?token=x&expiry=1"
MIXDROP = "https://zz.mxcontent.net/v2/abc.mp4?s=1"


def _mp4(seconds):
    """MP4 mínimo: ftyp + moov/mvhd con la duración pedida."""
    mvhd = struct.pack(">I4sIIIII", 108, b"mvhd", 0, 0, 0, 1000, seconds * 1000) + b"\0" * 80
    return struct.pack(">I4s", 16, b"ftyp") + b"isom\0\0\0\0" + struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd


class _File:
    """Respuesta que cuenta cuántos bytes se leen del cuerpo."""

    def __init__(self, chunks, status=206):
        self.status_code = status
        self.read = 0
        self._chunks = chunks

    @property
    def text(self):
        raise AssertionError("se leyó el cuerpo entero")

    def iter_content(self, chunk_size=1):
        for chunk in self._chunks:
            self.read += len(chunk)
            yield chunk

    def close(self):
        pass


class DurationGuardTests(unittest.TestCase):
    def setUp(self):
        host_headers.clear()
        content_guard._VERDICT_CACHE.clear()

    tearDown = setUp

    def _check(self, url, get, stream_type="hls", ref="https://portal.test/"):
        with patch.object(content_guard, "get", side_effect=get), \
                patch.object(content_guard, "tmdb_runtime", return_value=7200):
            return content_guard.check_stream(url, stream_type, ref, "1")

    def test_extensionless_mp4_is_measured_as_mp4(self):
        body = _mp4(600)

        def get(url, headers=None, **kwargs):
            start, end = (int(part) for part in headers["Range"][6:].split("-"))
            return _File([body[start:end + 1]])

        ok, reason, found = self._check(DOOD, get)
        self.assertEqual((ok, reason, found), (False, "wrong_file", 600.0))

    def test_endless_body_is_not_read_as_a_playlist(self):
        response = _File((b"\0" * 65536 for _ in range(10_000)), status=200)
        ok, _, _ = self._check("https://cdn.test/video?id=1", lambda *a, **k: response)
        self.assertTrue(ok)
        self.assertEqual(response.read, 65536)

    def test_oversized_playlist_stops_at_the_cap(self):
        chunks = [b"#EXTM3U\n"] + [b"#EXTINF:4,\nseg.ts\n" * 4000] * 200
        response = _File(chunks, status=200)
        ok, _, _ = self._check("https://cdn.test/master.m3u8", lambda *a, **k: response)
        self.assertTrue(ok)
        self.assertGreater(response.read, 0)
        self.assertLess(response.read, 3 * 1024 * 1024)

    def test_master_playlist_duration_still_works(self):
        bodies = {
            "https://cdn.test/master.m3u8": b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nlow.m3u8\n",
            "https://cdn.test/low.m3u8": b"#EXTM3U\n" + b"#EXTINF:100.0,\ns.ts\n" * 72,
        }
        ok, reason, found = self._check(
            "https://cdn.test/master.m3u8", lambda url, **k: _File([bodies[url]], status=200))
        self.assertEqual((ok, reason, found), (True, "ok", 7200.0))

    def test_uses_the_headers_the_cdn_requires(self):
        host_headers.remember(MIXDROP, {"Referer": "https://mxdrop.to/", "Origin": "https://mxdrop.to"})
        seen = []

        def get(url, headers=None, **kwargs):
            seen.append((headers.get("Referer"), headers.get("Origin")))
            return _File([], status=403)

        self._check(MIXDROP, get, "mp4")
        self.assertEqual(set(seen), {("https://mxdrop.to/", "https://mxdrop.to")})

    def test_uses_the_hoster_referer_instead_of_the_portal(self):
        seen = []

        def get(url, headers=None, **kwargs):
            seen.append(headers.get("Referer"))
            return _File([], status=403)

        self._check("https://a4.mp4upload.com:183/d/x/video.mp4", get, "mp4")
        self.assertEqual(set(seen), {"https://www.mp4upload.com/"})


class MirrorRaceTests(unittest.TestCase):
    def _slow(self, delay, answer=lambda url: ""):
        """`_get` lento que registra las URL y cuántas hubo a la vez."""
        state = {"calls": [], "now": 0, "peak": 0}
        lock = threading.Lock()

        def get(url, referer="", **kwargs):
            with lock:
                state["calls"].append(url)
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            try:
                time.sleep(delay)
                return answer(url)
            finally:
                with lock:
                    state["now"] -= 1

        return get, state

    def test_vidhide_deleted_file_tries_mirrors_three_at_a_time(self):
        get, state = self._slow(0.05)
        with patch.object(hosters, "_get", side_effect=get):
            self.assertEqual(hosters.resolve_vidhide("https://vidhide.com/e/abc12345"), [])
        self.assertEqual(state["peak"], 3)

    def test_vidhide_gives_up_at_the_mirror_budget(self):
        get, state = self._slow(0.2)
        started = time.monotonic()
        with patch.object(hosters, "_get", side_effect=get), \
                patch.object(hosters, "_MIRROR_SECONDS", 0.3):
            self.assertEqual(hosters.resolve_vidhide("https://vidhide.com/e/abc12345"), [])
        self.assertLess(time.monotonic() - started, 1.2)
        self.assertLess(len(state["calls"]), 15)

    def test_vidhide_original_page_wins_without_asking_mirrors(self):
        page = '<script>sources:[{file:"https://cdn.example.test/hls2/01/abc/master.m3u8"}]</script>' + " " * 600
        get, state = self._slow(0, lambda url: page)
        with patch.object(hosters, "_get", side_effect=get):
            streams = hosters.resolve_vidhide("https://vidhide.com/e/abc12345")
        self.assertEqual(streams, ["https://cdn.example.test/hls2/01/abc/master.m3u8"])
        self.assertEqual(state["calls"], ["https://vidhide.com/e/abc12345"])

    def test_vidhide_does_not_multiply_candidates_by_every_mirror(self):
        with patch.object(hosters, "_get", return_value="x" * 600), \
                patch.object(hosters, "unpack_packer", return_value='x="/stream/a/b/c/master.m3u8"'):
            streams = hosters.resolve_vidhide("https://ryderjet.com/e/abc12345")
        self.assertEqual(streams[0], "https://ryderjet.com/stream/a/b/c/master.m3u8")
        self.assertLessEqual(len(streams), 8)

    def _dood(self, html, delay=0.0):
        calls = []

        class Session:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Page:
            status_code = 200
            text = html

        def get(url, **kwargs):
            calls.append(url)
            time.sleep(delay)
            page = Page()
            page.url = url
            return page

        with patch.object(hosters.http_client, "session", return_value=Session()), \
                patch.object(hosters.http_client, "get", side_effect=get):
            return hosters.resolve_dood("https://dood.to/e/abc12345"), calls

    def test_dood_gives_up_at_the_mirror_budget(self):
        started = time.monotonic()
        with patch.object(hosters, "_MIRROR_SECONDS", 0.3):
            streams, calls = self._dood("nada", delay=0.2)
        self.assertEqual(streams, [])
        self.assertLess(time.monotonic() - started, 1.2)
        self.assertLess(len(calls), 15)

    def test_dood_wall_stops_the_mirrors(self):
        streams, calls = self._dood("<div class='cf-turnstile'></div>" + "x" * 600)
        self.assertEqual(streams, [])
        self.assertLessEqual(len(calls), 5)


if __name__ == "__main__":
    unittest.main()
