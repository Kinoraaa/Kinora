"""Tipo de vídeo por enlace, tope de lectura y reintento sin Range."""
import unittest
from unittest.mock import Mock, patch

from streams import content_guard, registry, service, stream_type, validate
from streams.base import guess_stream_type, ok_result

MP4_HEAD = b"\0\0\0\x20ftypisom" + b"\0" * 2036
HLS = "https://cdn.test/a/master.m3u8"
MP4 = "https://cdn.test/b/video.mp4"
BARE = "https://cdn.test/v/abc123?token=x"


class _Body:
    """Respuesta por partes que cuenta lo leído y puede cortar a mitad."""

    def __init__(self, chunks, status=200, error=None, url=None):
        self.status_code, self.url, self.read = status, url, 0
        self._chunks, self._error = chunks, error

    @property
    def text(self):
        raise AssertionError("se leyó el cuerpo entero")

    def iter_content(self, chunk_size=1):
        for chunk in self._chunks:
            self.read += len(chunk)
            yield chunk
        if self._error:
            raise self._error

    def close(self):
        pass


class _Clean(unittest.TestCase):
    def setUp(self):
        stream_type.forget()
        validate._HOST_FAILS.clear()
        content_guard._VERDICT_CACHE.clear()

    tearDown = setUp


class RangeRetryTests(_Clean):
    def probe(self, *replies):
        sent = []

        def get(url, headers=None, **_):
            sent.append("Range" in headers)
            return replies[len(sent) - 1]

        with patch.object(validate, "get", side_effect=get):
            return validate._probe_bytes("https://cdn.test/seg.tar", {}, 5), sent

    def test_retries_without_range_when_the_body_is_cut(self):
        for first in (_Body([], 206, ConnectionError("cortado")), _Body([], 206)):
            result, sent = self.probe(first, _Body([b"\x47\x40"]))
            self.assertEqual((result, sent), ((True, None), [True, False]))

    def test_read_timeout_is_not_retried(self):
        result, sent = self.probe(_Body([], 206, TimeoutError("Read timed out")))
        self.assertEqual((result, sent), ((False, validate.ERR_DOWN), [True]))

    def test_two_empty_bodies_are_dead(self):
        result, sent = self.probe(_Body([], 206), _Body([]))
        self.assertEqual((result, sent), ((False, validate.ERR_DEAD), [True, False]))


class StreamTypeTests(_Clean):
    def test_type_depends_on_the_link(self):
        for url, declared, expected in (
            (MP4, "hls", "mp4"),
            ("https://cdn.test/video.mkv?x=1", "hls", "mp4"),
            ("https://streamtape.com/get_video?id=1", "hls", "mp4"),
            ("https://pv1.cloudatacdn.com/a/b~c", None, "mp4"),
            (HLS, "mp4", "hls"),
            (HLS, "hls", "hls"),
            ("https://cdn.test/,a.mp4,.urlset/master.m3u8", None, "hls"),
            (BARE, "mp4", "mp4"),
            (BARE, "hls", "hls"),
            (BARE, None, "hls"),
            ("https://cdn.test/live.ts", "hls", "ts"),
            ("http://cdn.test/live", "ts", "ts"),
            ("http://cdn.test/live.ts", "hls", "hls"),
        ):
            self.assertEqual(stream_type.stream_type_for(url, declared), expected, (url, declared))

    def test_providers_never_get_ts_from_the_guess(self):
        self.assertEqual(guess_stream_type("https://cdn.test/live.ts"), "hls")
        self.assertEqual(guess_stream_type("https://pv1.cloudatacdn.com/a/b~c"), "mp4")

    def test_mp4_link_is_delivered_as_mp4_even_if_the_provider_says_hls(self):
        items = service._stream_items([HLS, MP4], ok_result("x", HLS, stream_type="hls"), force_proxy=True)
        self.assertEqual([item["type"] for item in items], ["hls", "mp4"])


class PlaylistReadTests(_Clean):
    def test_mp4_without_extension_is_recognised_by_its_bytes(self):
        body = _Body((MP4_HEAD for _ in range(100_000)))
        with patch.object(validate, "get", return_value=body):
            self.assertEqual(validate.validate_stream(BARE), (True, None))
        self.assertLessEqual(body.read, 65536)
        self.assertEqual(stream_type.stream_type_for(BARE, "hls"), "mp4")
        self.assertEqual(service._annotate(BARE, "hls", "", force_proxy=True)["type"], "mp4")

    def test_endless_garbage_is_rejected_without_reading_it(self):
        body = _Body((b"x" * 65536 for _ in range(10_000)))
        with patch.object(validate, "get", return_value=body):
            self.assertEqual(validate.validate_stream(BARE), (False, validate.ERR_NOT_M3U))
        self.assertLessEqual(body.read, 131072)

    def test_huge_playlist_is_read_up_to_the_cap(self):
        chunks = [b"#EXTM3U\n"] + [b"#EXTINF:4,\nseg.ts\n" * 4000] * 500
        body = _Body(chunks, url=BARE)
        with patch.object(validate, "get", return_value=body), \
                patch.object(validate, "_probe_bytes", return_value=(True, None)):
            self.assertEqual(validate.validate_stream(BARE), (True, None))
        self.assertLess(body.read, 3 * 1024 * 1024)

    def test_cloudflare_page_is_still_blocked(self):
        body = _Body([b"<html><title>Just a moment...</title>"], status=200)
        with patch.object(validate, "get", return_value=body):
            self.assertEqual(validate.validate_stream(BARE), (False, validate.ERR_BLOCKED))

    def test_normal_playlists_keep_the_pooled_connection(self):
        reply = Mock(status_code=200, url=HLS, text="#EXTM3U\n" + "#EXTINF:10,\na.ts\n" * 5)
        with patch.object(validate, "get", return_value=reply) as get, \
                patch.object(validate, "_probe_bytes", return_value=(True, None)):
            self.assertEqual(validate.validate_stream(HLS), (True, None))
        self.assertFalse(get.call_args.kwargs.get("stream"))


class MixedCandidatesTests(_Clean):
    def resolve(self, alive, stype="hls", urls=(HLS, MP4)):
        seen = []

        def check(url, *, stream_type="hls", **_):
            seen.append((url, stream_type))
            return (url in alive, None if url in alive else validate.ERR_DEAD)

        provider = Mock()
        provider.resolve_movie.return_value = ok_result("fake", urls[0], stream_type=stype, candidates=list(urls))
        with patch.object(registry, "_circuit_open", return_value=False), \
                patch.object(registry, "get_provider", return_value=provider), \
                patch.object(registry, "_ids_for_provider", return_value=["1"]), \
                patch.object(registry, "_title_guard_ok", return_value=True), \
                patch.object(validate, "validate_stream", side_effect=check), \
                patch("streams.content_guard.check_stream", return_value=(True, None, None)) as guard:
            return registry._try_one_provider("fake", "1", None, False, 1, 1), seen, guard

    def test_dead_hls_falls_back_to_the_mp4(self):
        result, seen, guard = self.resolve({MP4})
        self.assertEqual((result["stream_url"], result["stream_type"]), (MP4, "mp4"))
        self.assertEqual(seen, [(HLS, "hls"), (MP4, "mp4")])
        self.assertEqual(guard.call_args.kwargs["stream_type"], "mp4")

    def test_other_type_is_only_a_backup(self):
        result, seen, _ = self.resolve({HLS, MP4})
        self.assertEqual((result["stream_url"], result["stream_type"]), (HLS, "hls"))
        self.assertEqual(seen, [(HLS, "hls")])

    def test_cuevana_providers_keep_links_of_both_types(self):
        from streams.cancel import audio_language
        from streams.providers import cuevana, cuevana2

        links = {"https://voe.test/e/1": [HLS], "https://mix.test/e/2": [MP4]}
        token = audio_language.set("es-MX")
        try:
            with patch.object(cuevana, "_embeds_by_group", return_value={cuevana._GROUPS["es-MX"]: list(links)}), \
                    patch.object(cuevana, "resolve_hoster_url", side_effect=lambda url, **_: links[url]):
                result = cuevana._resolve_page("https://x.test/p", "html")
            self.assertEqual(set(result["candidates"]), {HLS, MP4})
            players = [{"result": url} for url in links]
            provider = cuevana2.Cuevana2Provider()
            with patch.object(cuevana2, "_players", return_value=players), \
                    patch.object(cuevana2, "_hoster_url", side_effect=lambda html: html), \
                    patch.object(provider, "_fetch", side_effect=lambda url, *_: url), \
                    patch.object(cuevana2, "resolve_hoster_url", side_effect=lambda url, **_: links[url]):
                result = provider._resolve("https://x.test/p", {})
            self.assertEqual(set(result["candidates"]), {HLS, MP4})
        finally:
            audio_language.reset(token)


if __name__ == "__main__":
    unittest.main()
