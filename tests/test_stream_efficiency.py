import io
import json
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from streams import cancel, content_guard, hls_local, http_client, provider_metrics, registry, service, tmdb_metadata, validate
from streams import guarded_requests
from streams.base import BaseProvider
from streams.providers.aether import AetherProvider
from streams.providers.devideosrc import DeVideoSrcProvider
from streams.providers.frembed import FrembedProvider
from streams.signing import proxy_url
from streams.session_cache import SessionCache


class StreamEfficiencyTests(TestCase):
    def tearDown(self):
        cancel.set_current(None)

    def test_provider_contract_and_source_languages(self):
        self.assertTrue(all(issubclass(provider, BaseProvider) for provider in registry._builtin().values()))
        self.assertEqual(BaseProvider.tmdb_id("tmdb:123", allow_prefix=True), "123")
        self.assertIsNone(BaseProvider.tmdb_id("tt0123"))
        self.assertEqual(BaseProvider.slug("Amélie à Paris"), "amelie-a-paris")
        with patch.object(http_client, "get") as fetch:
            registry.get_provider("animeflv").get("https://fixture.invalid/")
            fetch.assert_called_once_with("https://fixture.invalid/", timeout=3.5)
        for source, lang in {
            "cinejoy": "en", "yapgrid": "en", "asiaflix": "en", "n1mwq": "es",
            "candyshop": "es", "coflix": "fr", "2embed": "en",
        }.items():
            with self.subTest(source=source):
                self.assertEqual(registry.lang_from_source(source), lang)

    def test_tls_exception_is_exact_and_stops_at_redirects(self):
        with (
            patch.dict("os.environ", {
                "STREAM_TLS_INSECURE_HOSTS": "broken.example", "STREAM_VERIFY_SSL": "0",
            }),
            patch.object(http_client, "_curl", return_value=None),
            patch.object(guarded_requests, "get") as get,
        ):
            http_client.get("https://broken.example/embed")
            self.assertFalse(get.call_args.kwargs["verify"])
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            for url in (
                "https://sub.broken.example/", "https://broken.example.invalid/",
                "https://broken.example@elsewhere.example/", "http://broken.example/",
            ):
                http_client.get(url)
                self.assertTrue(get.call_args.kwargs["verify"])
                self.assertTrue(get.call_args.kwargs["allow_redirects"])

    def test_animeflv_timeout_opens_its_circuit_without_stalling_other_providers(self):
        now = [100.0]

        def timeout(*args):
            self.assertEqual(cancel.current().deadline, now[0] + 4.0)
            now[0] += 4.0
            cancel.check()

        with (
            patch.object(registry.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(registry.time, "time", side_effect=lambda: now[0]),
            patch.object(registry, "_CIRCUIT", {}),
            patch.object(registry, "_CIRCUIT_FAILS", {}),
            patch.object(registry, "_CIRCUIT_THRESHOLD", 3),
            patch.object(registry, "_CIRCUIT_TTL", 600),
            patch.object(registry, "_try_one_provider", side_effect=timeout),
            patch.object(provider_metrics, "record_open") as opened,
        ):
            for expected in (False, True):
                result = registry._run_provider(cancel.Token(120), "animeflv", "31911", None, True, 1, 1)
                self.assertEqual(result["error"], "provider_budget_timeout")
                self.assertEqual(registry._circuit_open("animeflv"), expected)
            opened.assert_called_once_with("animeflv")
            self.assertFalse(registry._circuit_open("latanime"))
            self.assertEqual(registry._CIRCUIT["animeflv"], now[0] + 900)
        chain = registry.chain_for_lang("es-MX", is_anime=True)
        for name in ("animeav1", "latanime"):
            self.assertLess(chain.index(name), chain.index("animeflv"))

    def test_provider_metrics_keep_failures_and_exclude_cancelled_latency(self):
        name = "fixture_metrics"
        provider_metrics.record_attempt(name, 100, None)
        provider_metrics.record_attempt(name, 200, "validation_failed")
        provider_metrics.record_attempt(name, 1000, "cancelled")
        provider_metrics.record_validation_failure(name)
        provider_metrics.record_open(name)
        provider_metrics.record_win(name)
        snapshot = provider_metrics.snapshot({name: True})["providers"][name]
        self.assertEqual(snapshot, {
            "attempts": 3, "circuit_open": True, "circuit_opens": 1, "wins": 1,
            "validation_failed": 1, "resolve": {"samples": 2, "p50_ms": 100, "p95_ms": 200},
        })

    def test_local_playlists_keep_the_request_origin(self):
        handler = Mock(headers={"Host": "127.0.0.1:5205"})
        with patch.dict("os.environ", {"STREAM_PUBLIC_ORIGIN": "https://kinora.example"}):
            handler._direct_local.return_value = True
            self.assertEqual(hls_local._public_origin(handler), "")
            handler._direct_local.return_value = False
            self.assertEqual(hls_local._public_origin(handler), "https://kinora.example")

    def test_hls_proxy_streams_segment_with_one_iterator(self):
        url = "https://cdn.example/segment.ts"
        handler = Mock(headers={"Range": "bytes=0-7"}, wfile=io.BytesIO())
        upstream = Mock(url=url, status_code=206, headers={
            "Content-Type": "video/mp2t",
            "Content-Length": "8",
            "Content-Range": "bytes 0-7/8",
        })
        upstream.iter_content.return_value = iter([b"head", b"body"])
        with (
            patch.object(hls_local, "open_media", return_value=((url, "", "vod"), 200)),
            patch.object(hls_local, "_host_ok", return_value=(True, "")),
            patch.object(hls_local, "_session_for") as session,
        ):
            client = session.return_value.__enter__.return_value
            client.get.return_value = upstream
            hls_local.handle_hls(handler, {})
        upstream.iter_content.assert_called_once()
        upstream.close.assert_called_once()
        headers = client.get.call_args.kwargs["headers"]
        self.assertEqual(headers["Range"], "bytes=0-7")
        self.assertEqual(headers["Accept-Encoding"], "identity")
        handler.send_response.assert_called_once_with(206)
        handler.send_header.assert_any_call("Content-Length", "8")
        self.assertEqual(handler.wfile.getvalue(), b"headbody")

    def test_segments_with_a_credential_carry_it_and_are_not_cut(self):
        url = "https://s1.vimeos.net/seg-1.ts"
        part = b"x" * (1024 * 1024)
        handler = Mock(headers={"X-Kinora-Accel": "1"}, wfile=io.BytesIO())
        upstream = Mock(url=url, status_code=200, headers={"Content-Type": "video/mp2t"})
        upstream.iter_content.return_value = iter([part] * 4)
        with (
            patch.object(hls_local, "open_media", return_value=((url, "", "vod", {"X-XVS-Playback": "abc"}), 200)),
            patch.object(hls_local, "_host_ok", return_value=(True, "")),
            patch.object(hls_local, "_session_for") as session,
            redirect_stdout(io.StringIO()),
        ):
            client = session.return_value.__enter__.return_value
            client.get.return_value = upstream
            hls_local.handle_hls(handler, {})
        self.assertEqual(client.get.call_args.kwargs["headers"]["X-XVS-Playback"], "abc")
        self.assertEqual(len(handler.wfile.getvalue()), 4 * len(part))

    def test_hls_proxy_reports_a_missing_origin_segment_as_404(self):
        url = "https://cdn.example/segment.image"
        for origin_status in (404, 410):
            handler = Mock(headers={}, wfile=io.BytesIO())
            upstream = Mock(url=url, status_code=origin_status, headers={"Content-Type": "text/plain"})
            upstream.iter_content.return_value = iter([b"Not Found"])
            with (
                patch.object(hls_local, "open_media", return_value=((url, "", "vod"), 200)),
                patch.object(hls_local, "_host_ok", return_value=(True, "")),
                patch.object(hls_local, "_session_for") as session,
                redirect_stdout(io.StringIO()),
            ):
                session.return_value.__enter__.return_value.get.return_value = upstream
                hls_local.handle_hls(handler, {})
            handler.send_response.assert_called_once_with(404)
            self.assertEqual(json.loads(handler.wfile.getvalue()), {"error": "segment_missing"})

    def _proxied(self, url, kind, status, ctype, body):
        handler = Mock(headers={}, wfile=io.BytesIO())
        upstream = Mock(url=url, status_code=status, headers={"Content-Type": ctype})
        upstream.iter_content.return_value = iter([body] if body else [])
        with (
            patch.object(hls_local, "open_media", return_value=((url, "", kind), 200)),
            patch.object(hls_local, "_host_ok", return_value=(True, "")),
            patch.object(hls_local, "_session_for") as session,
            patch("curl_cffi.requests.get", return_value=upstream),  # reintento TLS de los 401/403
            redirect_stdout(io.StringIO()),
        ):
            session.return_value.__enter__.return_value.get.return_value = upstream
            hls_local.handle_hls(handler, {})
        return handler.send_response.call_args.args[0], handler.wfile.getvalue()

    def test_an_aes_key_labelled_as_a_playlist_is_delivered(self):
        key = bytes(range(16))
        kind = "application/vnd.apple.mpegurl"
        self.assertEqual(self._proxied("https://cdn.example/a.key", "live", 200, kind, key), (200, key))
        # Otra cosa que no sea una lista ni una clave sigue sin pasar.
        for body in (b"", key + b"x", b"<html>no hay</html>"):
            self.assertEqual(self._proxied("https://cdn.example/a.key", "live", 200, kind, body)[0], 502)
        self.assertEqual(self._proxied("https://cdn.example/a.key", "live", 403, kind, key)[0], 404)

    def test_a_dead_playlist_is_not_reported_as_a_network_failure(self):
        for status, expected in ((401, 404), (403, 404), (404, 404), (410, 404), (500, 502), (503, 502)):
            self.assertEqual(self._proxied("https://cdn.example/x.m3u8", "vod", status, "text/plain", b"no")[0], expected)

    def test_progressive_proxy_resumes_only_an_identical_remaining_range(self):
        url = "https://cdn.example/movie.mp4"

        def interrupted():
            yield b"head"
            raise hls_local.requests.exceptions.ChunkedEncodingError("fixture cut")

        for case in ("matching", "moved-range", "different-file"):
            with self.subTest(case=case):
                first = Mock(url=url, status_code=206, headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": "8",
                    "Content-Range": "bytes 100-107/256",
                    "ETag": '"film-version"',
                })
                first.iter_content.return_value = interrupted()
                second = Mock(url=url, status_code=206, headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": "4",
                    "Content-Range": "bytes 104-107/256" if case != "moved-range" else "bytes 204-207/256",
                    "ETag": '"film-version"' if case != "different-file" else '"other-version"',
                })
                second.iter_content.return_value = iter([b"body"])
                handler = Mock(headers={"Range": "bytes=100-107"}, wfile=io.BytesIO(), close_connection=False)
                with (
                    patch.object(hls_local, "open_media", return_value=((url, "", "vod"), 200)),
                    patch.object(hls_local, "_host_ok", return_value=(True, "")),
                    patch.object(hls_local, "_session_for") as session,
                ):
                    client = session.return_value.__enter__.return_value
                    client.get.side_effect = [first, second]
                    hls_local.handle_hls(handler, {"k": "0"})
                self.assertEqual(client.get.call_count, 2)
                resumed_headers = client.get.call_args.kwargs["headers"]
                self.assertEqual(resumed_headers["Range"], "bytes=104-107")
                self.assertEqual(resumed_headers["If-Range"], '"film-version"')
                self.assertEqual(handler.wfile.getvalue(), b"headbody" if case == "matching" else b"head")
                self.assertEqual(handler.close_connection, case != "matching")
                handler.send_response.assert_called_once_with(206)
                handler.send_header.assert_any_call("Content-Length", "8")
                second.close.assert_called_once()

    def test_aether_accepts_only_its_broker_and_media_domains(self):
        media = 'https://cdn1.cdn-tnmr.org/film/master.m3u8?t=issued'
        lookup = Mock(status_code=200)
        redirect = MagicMock(is_redirect=True, headers={'Location': media})
        with patch('streams.providers.aether.requests.Session') as factory:
            session = factory.return_value.__enter__.return_value
            session.get.side_effect = [lookup, lookup, redirect]
            lookup.json.return_value = {'stream': 'https://cflul.bx5.workers.dev.invalid/vid/test'}
            provider = AetherProvider()
            self.assertEqual(provider.resolve_tv('1396', 1, 2)['error'], 'aether_unknown_broker')
            self.assertEqual(session.get.call_count, 1)

            lookup.json.return_value = {'stream': 'https://cflul.bx5.workers.dev/vid/test'}
            result = provider.resolve_tv('1396', 1, 2)
        self.assertEqual(result['stream_url'], media)
        self.assertTrue(session.get.call_args_list[1].args[0].endswith('/tv/1396/1/2'))
        self.assertTrue(proxy_url(media, ref=result['ref_url'], worker_base='https://proxy.invalid').startswith('/api/hls?'))

    def test_aether_cdn_uses_regular_http_and_keeps_range(self):
        headers = {'Referer': 'https://aether.ist/', 'Range': 'bytes=0-1'}
        with patch.object(guarded_requests, 'get') as client, patch.object(http_client, '_curl') as curl:
            http_client.get('https://cdn1.cdn-tnmr.org/film/segment.ts', headers=headers, stream=True)
        curl.assert_not_called()
        self.assertEqual(client.call_args.kwargs['headers']['Range'], 'bytes=0-1')
        self.assertFalse(client.call_args.kwargs['allow_redirects'])
        self.assertIsNone(http_client.aether_media_headers('https://cdn-tnmr.org.invalid/segment.ts', headers))

    def test_cached_series_never_queries_tmdb(self):
        with patch.object(service, '_cache_get', return_value={'ok': True}), patch.object(tmdb_metadata, 'details') as get:
            self.assertTrue(service.resolve_stream(media='tv', tmdb_id='123')['cached'])
        get.assert_not_called()

    def test_devideosrc_uses_imdb_and_only_the_requested_episode(self):
        payload = {'ok': True, 'imdb_id': 'tt0903747', 'season': 1, 'episode': 2}
        payload['sources'] = [
            {'url': 'https://dr0pstream.com.evil.invalid/e/untrusted'},
            {'url': 'https://dr0pstream.com/e/valid'},
        ]
        stream = 'https://r1.dropcdn.io/video/master-playlist.m3u8'
        with patch('streams.providers.devideosrc.requests.Session') as factory, \
             patch('streams.providers.devideosrc.resolve_hoster_url', return_value=[
                 'https://127.0.0.1/private/master.m3u8', stream,
             ]) as hoster:
            session = factory.return_value.__enter__.return_value
            session.get.return_value = Mock(status_code=200, text='<main data-resolve-token="public-test-session">')
            session.post.return_value = Mock(status_code=200, json=Mock(return_value=payload))
            provider = DeVideoSrcProvider()
            self.assertEqual(provider.resolve_tv('tt0903747', 1, 1)['error'], 'devideosrc_wrong_episode')
            hoster.assert_not_called()
            result = provider.resolve_tv('tt0903747', 1, 2)
            self.assertEqual(result['candidates'], [stream])
            self.assertEqual(session.post.call_args.kwargs['json']['token'], 'public-test-session')
            self.assertEqual(hoster.call_args.args[0], 'https://dr0pstream.com/e/valid')

        self.assertEqual(registry._ids_for_provider('devideosrc', '1396', 'tt0903747'), ['tt0903747'])
        self.assertIn('devideosrc', registry.chain_for_lang('de'))
        self.assertNotIn('devideosrc', registry.chain_for_lang('en'))

    def test_frembed_checks_episode_and_uses_only_approved_mirrors(self):
        catalogue = Mock(status_code=200, json=Mock(return_value={
            'tmdb': '1396', 'sa': 1, 'epi': 2, 'link4': '/api/stream?server=4',
        }))
        redirect = Mock(is_redirect=True, headers={'Location': 'https://uqload.vc/embed-test.html'})
        stream = 'https://strm4.uqload.vc/video/episode-test.mp4'
        with patch('streams.providers.frembed._bases', return_value=('https://frembed.rest',)), \
             patch('streams.providers.frembed.requests.Session') as factory, \
             patch('streams.providers.frembed.resolve_hoster_url', return_value=[stream]) as hoster:
            session = factory.return_value.__enter__.return_value
            session.get.side_effect = [catalogue, catalogue, redirect]
            provider = FrembedProvider()
            self.assertEqual(provider.resolve_tv('1396', 1, 1)['error'], 'frembed_wrong_episode')
            hoster.assert_not_called()
            result = provider.resolve_tv('1396', 1, 2)
            self.assertEqual(result['stream_url'], stream)
            self.assertEqual(result['audio_by_url'], {stream: 'vf'})
            self.assertEqual(session.get.call_args_list[1].kwargs['params']['epi'], 2)
        self.assertIn('frembed', registry.chain_for_lang('fr'))
        self.assertNotIn('frembed', registry.chain_for_lang('en'))

    def test_frembed_moves_to_the_next_domain_when_one_is_gone(self):
        catalogue = Mock(status_code=200, json=Mock(return_value={
            'tmdb': '1396', 'sa': 1, 'epi': 1, 'link4': '/api/stream?server=4',
        }))
        redirect = Mock(is_redirect=True, headers={'Location': 'https://uqload.vc/embed-test.html'})
        stream = 'https://strm4.uqload.vc/video/episode-test.mp4'
        with patch('streams.providers.frembed._bases',
                   return_value=('https://frembed.pics', 'https://frembed.rest')), \
             patch('streams.providers.frembed.requests.Session') as factory, \
             patch('streams.providers.frembed.resolve_hoster_url', return_value=[stream]):
            session = factory.return_value.__enter__.return_value
            session.get.side_effect = [guarded_requests.RequestException('dns'), catalogue, redirect]
            result = FrembedProvider().resolve_tv('1396', 1, 1)
        self.assertEqual(result['stream_url'], stream)
        self.assertEqual(result['ref_url'], 'https://uqload.vc/')

    def test_anime_metadata_reused_across_episodes(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.json.return_value = {'genres': [{'id': 16}], 'original_language': 'ja'}
        with patch.object(tmdb_metadata, '_CACHE', {}), patch.object(service, '_cache', {}), \
             patch.object(service, '_inflight', {}), patch.dict('os.environ', {'TMDB_API_KEY': 'test-only'}), \
             patch.object(guarded_requests, 'get', return_value=response) as get, \
             patch.object(service, 'resolve_with_chain', return_value={'error': 'no_stream'}) as chain:
            for episode in (1, 2):
                service.resolve_stream(media='tv', tmdb_id='123', episode=episode, lang='en')
            get.assert_called_once()
            self.assertTrue(chain.call_args.kwargs['is_anime'])
            self.assertFalse(service._inflight)

    def test_tmdb_coalesces_the_same_id_without_blocking_other_titles(self):
        entered = threading.Event()
        finish = threading.Event()

        def fetch(kind, cid, key):
            if cid == '101':
                entered.set()
                self.assertTrue(finish.wait(2))
            return {'id': cid}

        with patch.object(tmdb_metadata, '_CACHE', {}), \
             patch.dict('os.environ', {'TMDB_API_KEY': 'test-only'}), \
             patch.object(tmdb_metadata, '_fetch', side_effect=fetch) as request, \
             ThreadPoolExecutor(max_workers=3) as pool:
            leader = pool.submit(tmdb_metadata.details, '101', 'movie')
            try:
                self.assertTrue(entered.wait(1))
                follower = pool.submit(tmdb_metadata.details, '101', 'movie')
                separate = pool.submit(tmdb_metadata.details, '202', 'movie')
                self.assertEqual(separate.result(timeout=1), {'id': '202'})
            finally:
                finish.set()
            self.assertEqual(leader.result(timeout=1), follower.result(timeout=1))
            self.assertCountEqual([call.args[1] for call in request.call_args_list], ['101', '202'])

    def test_exception_releases_resolve_waiters(self):
        with patch.object(service, '_cache', {}), patch.object(service, '_inflight', {}), \
             patch.object(service, 'resolve_with_chain', return_value={'stream_url': 'https://cdn.invalid/a', 'validated': True}), \
             patch.object(service, '_annotate', side_effect=RuntimeError('test')):
            with self.assertRaises(RuntimeError):
                service.resolve_stream(media='movie', tmdb_id='123', lang='en')
            self.assertFalse(service._inflight)

    def test_prefetch_deduplicates_queued_jobs_and_bounds_backlog(self):
        jobs = []
        with patch.object(service, '_PREFETCH_PENDING', set()), patch.object(service, '_PREFETCH_LIMIT', 1), \
             patch.object(service, '_cache_get', return_value=None), patch.object(service, '_inflight', {}), \
             patch.object(service._PREFETCH_POOL, 'submit', side_effect=jobs.append), \
             patch.object(service, 'resolve_stream') as resolve:
            self.assertTrue(service.prefetch_stream(media='anime', tmdb_id='123')['started'])
            self.assertTrue(service.prefetch_stream(media='anime', tmdb_id='123')['inflight'])
            self.assertTrue(service.prefetch_stream(media='movie', tmdb_id='456')['deferred'])
            self.assertEqual(len(jobs), 1)
            jobs[0]()
            self.assertEqual(resolve.call_args.kwargs['media'], 'anime')
            self.assertFalse(service._PREFETCH_PENDING)

    def test_prefetch_submit_failure_releases_reservation(self):
        with patch.object(service, '_PREFETCH_PENDING', set()), patch.object(service, '_inflight', {}), \
             patch.object(service, '_cache_get', return_value=None), \
             patch.object(service._PREFETCH_POOL, 'submit', side_effect=RuntimeError('closed')):
            self.assertFalse(service.prefetch_stream(media='movie', tmdb_id='123')['ok'])
            self.assertFalse(service._PREFETCH_PENDING)

    def test_first_valid_per_audio_retains_guards_and_skips_duplicates(self):
        urls = ['https://cdn.invalid/' + str(i) for i in range(4)]
        data = {'stream_url': urls[0], 'candidates': urls + [urls[0]],
                'audio_by_url': {u: ('vf' if i < 3 else 'vostfr') for i, u in enumerate(urls)}}
        slow_started = threading.Event()
        decoy_checked = threading.Event()
        release = threading.Event()

        def probe_url(url, **kwargs):
            if url == urls[0]:
                slow_started.set()
                release.wait(3)
                cancel.check()
                return False, 'dead'
            if url == urls[2]:
                self.assertTrue(slow_started.wait(2))
                self.assertTrue(decoy_checked.wait(2))
            return True, None

        def check_content(url, **kwargs):
            if url == urls[1]:
                decoy_checked.set()
                return False, 'wrong_file', 1
            return True, None, 100

        provider = Mock()
        provider.resolve_movie.return_value = data
        try:
            with patch.object(registry, '_circuit_open', return_value=False), \
                 patch.object(registry, 'get_provider', return_value=provider), \
                 patch.object(registry, '_ids_for_provider', return_value=['123']), \
                 patch.object(registry, '_title_guard_ok', return_value=True) as title, \
                 patch.object(registry, '_circuit_ok'), \
                 patch.object(validate, 'validate_stream', side_effect=probe_url) as probe, \
                 patch('streams.content_guard.check_stream', side_effect=check_content) as guard:
                result = registry._try_one_provider('fake', '123', None, False, 1, 1)
        finally:
            release.set()
        self.assertEqual(result['candidates'], [urls[2], urls[3]])
        self.assertEqual(probe.call_count, 4)
        self.assertEqual(guard.call_count, 3)
        title.assert_called_once()

    def test_cancelled_queued_provider_never_starts_network_work(self):
        token = cancel.Token()
        token.cancel()
        with patch.object(registry, '_try_one_provider') as resolve:
            result = registry._run_provider(token, 'fake', '123', None, False, 1, 1)
        resolve.assert_not_called()
        self.assertEqual(result['error'], 'cancelled')
        self.assertIsNone(cancel.current())

    def test_invalid_primary_source_does_not_mask_valid_alternative(self):
        rejected = "http://cdn.invalid/old.m3u8"
        valid = "https://cdn.invalid/live.m3u8"
        provider = Mock()
        provider.resolve_tv.return_value = {"stream_url": rejected, "candidates": [rejected, valid]}
        with patch.object(registry, '_circuit_open', return_value=False), \
             patch.object(registry, 'get_provider', return_value=provider), \
             patch.object(registry, '_title_guard_ok', return_value=True), \
             patch.object(registry, '_circuit_ok'), \
             patch.object(validate, '_validate_hls', return_value=(True, None)), \
             patch('streams.content_guard.check_stream', return_value=(True, None, 100)):
            result = registry._try_one_provider('fake', '123', None, True, 2, 1)
        self.assertEqual(result['stream_url'], valid)
        self.assertEqual(result['candidates'], [valid])

    def test_gumball_cdn_matches_only_its_domain(self):
        with patch.dict('os.environ', {'STREAM_HOST_STRICT': '1', 'STREAM_HOST_ALLOW': ''}):
            for domain in ('dramiyos-cdn.com', 'acek-cdn.com'):
                with self.subTest(domain=domain):
                    self.assertTrue(hls_local._host_allowed(f'video.{domain}'))
                    self.assertFalse(hls_local._host_allowed(f'{domain}.example.invalid'))

    def test_parallel_validation_inherits_cancellation(self):
        token = cancel.Token(deadline=registry.time.monotonic() + 5)
        cancel.set_current(token)
        self.addCleanup(cancel.set_current, None)
        def probe(*args, **kwargs):
            self.assertEqual(cancel.current().deadline, token.deadline)
            self.assertFalse(cancel.current().cancelled)
            return True, None
        with patch.object(validate, 'validate_stream', side_effect=probe):
            self.assertEqual(len(validate.validate_candidates(['https://a.invalid', 'https://b.invalid'])), 2)

    def test_guarded_requests_caps_socket_budget_and_closes_cancelled_response(self):
        clock = registry.time.monotonic()
        token = cancel.Token(clock + 2)
        cancel.set_current(token)
        response = Mock()

        def send(*args, **kwargs):
            connect, read = kwargs["timeout"]
            self.assertLessEqual(connect, 2)
            self.assertLessEqual(read, 2)
            token.cancel()
            return response

        with patch("requests.sessions.Session.send", side_effect=send) as transport:
            with self.assertRaises(cancel.ChainCancelled):
                guarded_requests.get("https://fixture.invalid/", timeout=20)
            response.close.assert_called_once()
            with self.assertRaises(cancel.ChainCancelled):
                guarded_requests.get("https://fixture.invalid/", timeout=20)
            transport.assert_called_once()

    def test_prefetch_uses_separate_provider_pool(self):
        done = Future()
        done.set_result({'error': 'no_stream'})
        with patch.object(registry, '_PROVIDER_POOL') as foreground, \
             patch.object(registry, '_PREFETCH_PROVIDER_POOL') as prefetch, \
             patch.object(registry, 'chain_for_lang', return_value=['fixture']):
            prefetch.submit.return_value = done
            registry.resolve_with_chain(lang='en', content_type='movie', content_id='123', prefetch=True)
            prefetch.submit.assert_called_once()
            foreground.submit.assert_not_called()

    def test_expired_provider_budget_keeps_exhausted_search_retryable(self):
        finished = Future()
        finished.set_result({"error": "no_stream"})
        timed_out = Future()
        timed_out.set_result({"error": "provider_budget_timeout"})
        with patch.object(registry, "_PROVIDER_POOL") as pool, \
             patch.object(registry, "chain_for_lang", return_value=["slow", "empty"]), \
             patch.object(registry, "_ranked_chain", side_effect=list):
            pool.submit.side_effect = [timed_out, finished]
            result = registry.resolve_with_chain(lang="en", content_type="movie", content_id="123")
        self.assertEqual(result["error"], "provider_timeout")

    def test_direct_lookup_validates_an_eligible_mirror_before_a_resolver_can_win(self):
        proxy_only = "https://cdn.example:8443/first.m3u8"
        direct = "https://cdn.example/second.m3u8"
        provider = Mock()
        provider.resolve_tv.return_value = {"provider": "fixture", "stream_url": proxy_only,
                                            "candidates": [proxy_only, direct]}
        with patch.object(registry, "get_provider", return_value=provider),              patch.object(registry, "_title_guard_ok", return_value=True),              patch.object(validate, "validate_stream", return_value=(True, None)) as probe,              patch.object(content_guard, "check_stream", return_value=(True, None, None)):
            result = registry._try_one_provider("fixture", "308007", None, True, 1, 1,
                                                accept_url=lambda url: ":8443" not in url)
        self.assertEqual(result["stream_url"], direct)
        probe.assert_called_once()
        self.assertEqual(probe.call_args.args[0], direct)

    def test_outcome_comes_from_all_servers_instead_of_the_last_one(self):
        for failed, expected in (("provider_missing", "providers_unreachable"),
                                 ("validation_failed", "sources_unplayable"),
                                 ("no_direct_source", "no_direct_source")):
            with self.subTest(failed=failed):
                first, last = Future(), Future()
                first.set_result({"error": failed})
                last.set_result({"error": "not_in_catalog"})
                with patch.object(registry, "_PROVIDER_POOL") as pool,                      patch.object(registry, "chain_for_lang", return_value=["first", "last"]),                      patch.object(registry, "_ranked_chain", side_effect=list):
                    pool.submit.side_effect = [first, last]
                    result = registry.resolve_with_chain(lang="en", content_type="tv", content_id="308007")
                self.assertEqual(result["error"], expected)

    def test_deadline_tracks_pending_providers_as_timeout(self):
        finished = Future()
        finished.set_result({'error': 'no_stream'})
        pending = Future()
        pool = Mock()
        pool.submit.side_effect = [finished, pending]
        with patch.object(registry, '_PROVIDER_POOL', pool), \
             patch.object(registry, 'chain_for_lang', return_value=['finished', 'pending']), \
             patch.object(registry, '_ranked_chain', side_effect=lambda x: x), \
             patch.object(registry, '_record_outcome'), \
             patch.dict('os.environ', {'STREAM_PROVIDER_DEADLINE_SEC': '0.05', 'STREAM_FIRST_WAVE': '2'}):
            result = registry.resolve_with_chain(lang='en', content_type='movie', content_id='123')
        self.assertEqual(result['error'], 'provider_timeout')
        self.assertEqual([trial['error'] for trial in result['tried']], ['no_stream', 'provider_timeout'])
        self.assertTrue(pending.cancelled())

    def test_slow_first_wave_can_hedge_without_filling_the_shared_pool(self):
        futures = [Future() for _ in range(7)]
        pool = Mock()
        pool.submit.side_effect = futures
        now = Mock(return_value=100.0)

        def wait(pending, *, timeout, return_when):
            now.return_value += timeout
            return set(), set(pending)

        with patch.object(registry, '_PROVIDER_POOL', pool), \
             patch.object(registry, 'chain_for_lang', return_value=list('abcdefg')), \
             patch.object(registry, '_ranked_chain', side_effect=lambda names: names), \
             patch.object(registry.time, 'monotonic', now), patch.object(registry, 'wait', side_effect=wait), \
             patch.dict('os.environ', {'STREAM_FIRST_WAVE': '2', 'STREAM_WAVE_SIZE': '1', 'STREAM_WAVE_SEC': '0.25'}):
            result = registry.resolve_with_chain(
                lang='en', content_type='movie', content_id='123', deadline=101.0,
            )
        self.assertEqual(result['error'], 'provider_timeout')
        self.assertEqual([call.args[2] for call in pool.submit.call_args_list], ['a', 'b', 'c'])
        self.assertEqual([entry['error'] for entry in result['tried'][3:]], ['not_started'] * 4)
        self.assertTrue(all(future.cancelled() for future in futures[:3]))
        self.assertFalse(any(future.cancelled() for future in futures[3:]))

    def test_subtitled_lookup_uses_its_own_chain(self):
        self.assertEqual(registry.normalize_audio_lang('sub'), 'sub')
        self.assertEqual(registry.chain_for_lang('sub'), registry.CHAINS['sub'])

    def test_shared_http_does_not_start_requests_after_the_deadline(self):
        old_token = cancel.current()
        cancel.set_current(cancel.Token(deadline=103))
        self.addCleanup(cancel.set_current, old_token)
        default_client = Mock()
        with patch.object(cancel.time, 'monotonic', return_value=100) as clock, \
             patch.object(http_client, 'provider_sessions', SessionCache(capacity=2, idle_seconds=30)), \
             patch.object(http_client, '_curl', return_value=default_client):
            http_client.get('https://cdn.example/stream.m3u8', timeout=7)
            request = default_client.Session.return_value.request
            self.assertEqual(request.call_args.kwargs['timeout'], 3)
            clock.return_value = 103
            with self.assertRaises(cancel.ChainCancelled):
                http_client.get('https://cdn.example/stream.m3u8', timeout=7)
        request.assert_called_once()

    def test_session_cache_expires_idle_clients_and_protects_active_transfers(self):
        cache = SessionCache(capacity=1, idle_seconds=30)
        first, overflow, replacement = Mock(), Mock(), Mock()
        with patch('streams.session_cache.time.monotonic', return_value=100) as clock:
            with cache.borrow('one', lambda: first):
                clock.return_value = 150
                cache.close_idle()
                first.close.assert_not_called()
                with cache.borrow('two', lambda: overflow):
                    overflow.close.assert_not_called()
                overflow.close.assert_called_once()
            with cache.borrow('one', lambda: self.fail('session should be reused')) as reused:
                self.assertIs(reused, first)
            clock.return_value = 181
            cache.close_idle()
            first.close.assert_called_once()
            with cache.borrow('one', lambda: replacement) as new:
                self.assertIs(new, replacement)

    def test_hls_closes_upstream_if_client_disconnects_during_headers(self):
        url = "https://cdn.example/segment.ts"
        handler = Mock(headers={}, wfile=io.BytesIO())
        handler.end_headers.side_effect = BrokenPipeError
        response = Mock(url=url, status_code=200, headers={"Content-Type": "video/mp2t"})
        response.iter_content.return_value = iter([b"segment"])
        with (
            patch.object(hls_local, "open_media", return_value=((url, "", "vod"), 200)),
            patch.object(hls_local, "_host_ok", return_value=(True, "")),
            patch.object(hls_local, "_session_for") as session,
        ):
            session.return_value.__enter__.return_value.get.return_value = response
            with self.assertRaises(BrokenPipeError):
                hls_local.handle_hls(handler, {})
        response.close.assert_called_once()

    def test_vod_media_probe_reuses_the_playlist_duration_and_checks_segments(self):
        playlist = '#EXTM3U\n' + '#EXTINF:10.5,\nfragment.ts\n' * 5 + '#EXT-X-ENDLIST\n'
        url = 'https://cdn.example/stream.m3u8'
        media = validate.MediaProbe()
        response = Mock(status_code=200, text=playlist, url='https://cdn.example/redirected/stream.m3u8')
        with patch.object(validate, 'get', return_value=response) as fetch, \
             patch.object(validate, '_probe_bytes', return_value=(True, None)) as check_bytes:
            self.assertEqual(validate.validate_stream(url, probe=media), (True, None))
            self.assertEqual(media.duration, 52.5)
            self.assertEqual(check_bytes.call_args.args[0], 'https://cdn.example/redirected/fragment.ts')
            check_bytes.return_value = (False, validate.ERR_DEAD)
            self.assertEqual(validate.validate_stream(url), (False, validate.ERR_DEAD))
        self.assertEqual(fetch.call_count, 2)

    def test_hls_master_and_variant_are_fetched_once_for_validation_and_duration(self):
        url = 'https://cdn.invalid/film/master.m3u8'
        master = Mock(status_code=200, url='https://cdn.invalid/redirect/master.m3u8',
                      text='#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100000\nmain.m3u8\n')
        variant = Mock(status_code=200, text='#EXTM3U\n' + '#EXTINF:6,\nmedia.ts\n' * 1000)
        probe = validate.MediaProbe()
        with patch.object(validate, 'get', side_effect=[master, variant]) as fetch, \
             patch.object(validate, '_probe_bytes', return_value=(True, None)) as check_bytes, \
             patch.object(content_guard, 'tmdb_runtime', return_value=6000), \
             patch.object(content_guard, 'probe_duration') as fallback:
            self.assertEqual(validate.validate_stream(url, probe=probe), (True, None))
            # El primer segmento de la variante también se prueba.
            self.assertEqual(check_bytes.call_args.args[0], 'https://cdn.invalid/redirect/media.ts')
            self.assertEqual(content_guard.check_stream(
                url, tmdb_id='123', validated_duration=probe.duration, hls_checked=probe.hls_checked,
            ), (True, 'ok', 6000))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [
            url, 'https://cdn.invalid/redirect/main.m3u8',
        ])
        fallback.assert_not_called()

    def test_hls_master_whose_first_segment_is_missing_is_rejected(self):
        master = Mock(status_code=200, url='https://cdn.invalid/master.m3u8',
                      text='#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100000\nmain.m3u8\n')
        variant = Mock(status_code=200, url='https://cdn.invalid/main.m3u8',
                       text='#EXTM3U\n' + '#EXTINF:10,\nhttps://p16.cdn.invalid/seg.png\n' * 600)
        with patch.object(validate, 'get', side_effect=[master, variant]), \
             patch.object(validate, '_probe_bytes', return_value=(False, validate.ERR_DEAD)):
            self.assertEqual(validate.validate_stream('https://cdn.invalid/master.m3u8'),
                             (False, validate.ERR_DEAD))

    def test_ranking_is_restored_from_the_database_directory(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict('os.environ', {'STREAM_STATS_PATH': '', 'KINORA_DB': str(Path(directory) / 'kinora.db')}), \
             patch.multiple(registry, _RANK={}, _RANK_LOADED=False, _RANK_PATH=None, _RANK_DIRTY=False):
            registry._record_outcome('verified-provider', True)
            registry._save_rank()
            registry._RANK.clear()
            registry._RANK_LOADED = False
            registry._ranked_chain(['verified-provider'])
            self.assertAlmostEqual(registry._RANK['verified-provider'][0], 1, places=5)

    def test_sibling_deadline_does_not_cache_a_missing_result(self):
        with patch.object(service, '_cache_get', return_value=None), patch.object(service, '_cache_set') as cache, \
             patch.object(service, '_get_mapped_provider', return_value=None), patch.object(service, '_inflight', {}), \
             patch.object(service, 'resolve_with_chain', side_effect=[
                 {'error': 'no_stream'}, {'error': 'provider_timeout', 'error_class': registry.PROVIDER_DOWN},
             ]):
            result = service.resolve_stream(media='movie', tmdb_id='123', lang='es-MX')
        # El audio pedido respondió "no está": eso se dice, pero sin cachearlo
        # porque la alternativa (castellano) no llegó a terminar.
        self.assertEqual(result['error'], 'no_stream')
        cache.assert_not_called()

    def test_spanish_fallback_uses_remaining_budget_and_logs_the_result(self):
        trace = '0123456789abcdef'
        url = 'https://cdn.invalid/master.m3u8?token=test-secret'
        output = io.StringIO()
        with patch.object(service, '_cache', {}), patch.object(service, '_inflight', {}), \
             patch.object(service, '_PROVIDER_MAP', {}), patch.object(service, 'provider_budget_seconds', return_value=40), \
             patch.object(service.time, 'monotonic', return_value=100), \
             patch.object(service, 'original_language', return_value='es'), \
             patch.object(service, 'resolve_with_chain', side_effect=[
                 {'error': 'provider_timeout'},
                 {'provider': 'test', 'stream_url': url, 'stream_type': 'hls', 'validated': True},
             ]) as chain, redirect_stdout(output):
            result = service.resolve_stream(media='movie', tmdb_id='123', lang='es-MX', trace_id=trace)
            cached = service.resolve_stream(media='movie', tmdb_id='123', lang='es-MX', trace_id=trace, origin='prefetch')
        calls = [call.kwargs for call in chain.call_args_list]
        self.assertEqual([(call['lang'], call['deadline']) for call in calls], [('es-MX', 140), ('es-ES', 140)])
        self.assertTrue(result['sibling_es'])
        self.assertTrue(cached['cached'])
        first, second = [json.loads(line.removeprefix('[stream] lookup ')) for line in output.getvalue().splitlines()]
        self.assertEqual((first['trace'], second['trace']), (trace, trace))
        self.assertEqual((first['outcome'], first['served_lang'], second['resolution']), ('ok', 'es-ES', 'cache'))
        self.assertNotIn('test-secret', output.getvalue())

    def test_follower_times_out_without_starting_another_chain(self):
        key = service._cache_key('movie', '123', 'en', 1, 1)
        leader = Mock()
        leader.wait.return_value = False
        with patch.object(service, '_cache', {}), patch.object(service, '_inflight', {key: leader}), \
             patch.object(service, 'provider_budget_seconds', return_value=3), \
             patch.object(service.time, 'monotonic', return_value=100), \
             patch.object(service, 'resolve_with_chain') as chain:
            result = service.resolve_stream(media='movie', tmdb_id='123', lang='en')
            self.assertIs(service._inflight[key], leader)
        leader.wait.assert_called_once_with(timeout=3)
        chain.assert_not_called()
        self.assertEqual(result['error'], 'provider_timeout')

    def test_spanish_series_reuses_the_provider_that_found_the_episode(self):
        with patch.object(service, '_get_mapped_provider', return_value=None), \
             patch.object(service, 'original_language', return_value='es'), \
             patch.object(service, 'provider_budget_seconds', return_value=40), \
             patch.object(service.time, 'monotonic', return_value=100), \
             patch.object(service, 'resolve_with_chain', side_effect=[
                 {'error': 'provider_timeout', 'tried': [{'source': 'seriesgod', 'error': 'seriesgod_no_option'}]},
                 {'provider': 'seriesgod', 'stream_url': 'https://cdn.invalid/master.m3u8', 'validated': True},
             ]) as chain:
            result = service.resolve_stream(media='tv', tmdb_id='123', lang='es-MX', skip_cache=True)
        primary, fallback = (call.kwargs for call in chain.call_args_list)
        self.assertEqual(primary['deadline'], 140)
        self.assertEqual((fallback['lang'], fallback['deadline'], fallback['prefer']), ('es-ES', 140, 'seriesgod'))
        self.assertEqual((result['lang'], result['lang_fallback']), ('es-ES', True))

    def test_default_wave_uses_preferred_provider_and_stops_after_valid_source(self):
        names = ['first', 'second', 'third', 'fourth', 'fifth', 'preferred']
        pending = [Future() for _ in range(5)]
        winner = Future()
        winner.set_result({'provider': 'preferred', 'stream_url': 'https://cdn.invalid/play.m3u8'})
        pool = Mock()
        pool.submit.side_effect = [winner, *pending]
        with patch.object(registry, '_PROVIDER_POOL', pool), \
             patch.object(registry, 'chain_for_lang', return_value=names), \
             patch.object(registry, '_ranked_chain', side_effect=lambda chain: chain), \
             patch.object(registry, '_record_outcome'), \
             patch.dict('os.environ', {'STREAM_FIRST_WAVE': '', 'STREAM_PROVIDER_DEADLINE_SEC': '2'}):
            result = registry.resolve_with_chain(lang='en', content_type='movie', content_id='123', prefer='preferred')
        self.assertEqual(result['provider'], 'preferred')
        self.assertEqual([call.args[2] for call in pool.submit.call_args_list], ['preferred', 'first', 'second', 'third', 'fourth', 'fifth'])
        self.assertTrue(all(future.cancelled() for future in pending))

    def test_vidsrc_family_tries_independent_backup_after_other_providers(self):
        chain = ["vidsrc", "twoembed", "hnembed", "ythd", "other"]
        for preferred, expected in ((None, "vidsrc"), ("hnembed", "hnembed")):
            with self.subTest(preferred=preferred):
                done = Future()
                done.set_result({"error": "no_stream"})
                pool = Mock()
                pool.submit.return_value = done
                with (
                    patch.object(registry, "_PROVIDER_POOL", pool),
                    patch.object(registry, "chain_for_lang", return_value=chain),
                    patch.object(registry, "_ranked_chain", side_effect=list),
                    patch.dict("os.environ", {"STREAM_FIRST_WAVE": "4"}),
                ):
                    registry.resolve_with_chain(lang="en", content_type="movie", content_id="123", prefer=preferred)
                self.assertEqual([call.args[2] for call in pool.submit.call_args_list], [expected, "other", "twoembed"])

    def test_grace_expires_without_waiting_for_stalled_priority_provider(self):
        release = threading.Event()
        pool = ThreadPoolExecutor(max_workers=2)
        def run(token, name, *args):
            if name == 'slow':
                release.wait(3)
                return {'error': 'timeout'}
            return {'provider': name, 'stream_url': 'https://cdn.invalid/play.m3u8'}
        try:
            with patch.object(registry, '_PROVIDER_POOL', pool), \
                 patch.object(registry, 'chain_for_lang', return_value=['slow', 'fast']), \
                 patch.object(registry, '_ranked_chain', side_effect=lambda x: x), \
                 patch.object(registry, '_record_outcome'), patch.object(registry, '_lang_mismatch', return_value=False), \
                 patch.object(registry, '_run_provider', side_effect=run), \
                 patch.dict('os.environ', {'STREAM_PROVIDER_GRACE_SEC': '0.05', 'STREAM_QUALITY_GRACE_SEC': '0.05', 'STREAM_PROVIDER_DEADLINE_SEC': '2', 'STREAM_FIRST_WAVE': '2'}):
                import time
                start = time.monotonic()
                result = registry.resolve_with_chain(lang='fr', content_type='movie', content_id='123')
                elapsed = time.monotonic() - start
            self.assertEqual(result['provider'], 'fast')
            self.assertLess(elapsed, 1.5)
            self.assertFalse(pool._shutdown)
        finally:
            release.set()
            pool.shutdown(wait=True)

    def test_spanish_hedge_runs_concurrently_and_favors_requested_audio(self):
        for primary_wins in (True, False):
            with self.subTest(primary_wins=primary_wins):
                primary_started = threading.Event()
                secondary_verified = threading.Event()
                release_primary = threading.Event()
                primary_finished = threading.Event()
                primary_cancelled = threading.Event()

                def run(lang, prefer=None, token=None, secondary=False):
                    if secondary:
                        self.assertTrue(primary_started.wait(1))
                        secondary_verified.set()
                        return {'stream_url': 'spanish'}
                    primary_started.set()
                    try:
                        self.assertTrue(secondary_verified.wait(1))
                        if not primary_wins:
                            self.assertTrue(release_primary.wait(2))
                            if token.cancelled:
                                primary_cancelled.set()
                        return {'stream_url': 'latin'}
                    finally:
                        primary_finished.set()
                try:
                    with patch.dict('os.environ', {
                        'STREAM_ES_HEDGE_SEC': '0', 'STREAM_ES_PREFERRED_GRACE_SEC': '0.05',
                    }):
                        raw, alternate = service._spanish_race(run, 'es-MX', 'es-ES', None, time.monotonic() + 2)
                    self.assertEqual(raw.get('stream_url'), 'latin' if primary_wins else None)
                    if not primary_wins:
                        self.assertEqual(alternate.get('stream_url'), 'spanish')
                finally:
                    release_primary.set()
                    self.assertTrue(primary_finished.wait(1))
                self.assertEqual(primary_cancelled.is_set(), not primary_wins)
