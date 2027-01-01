from contextlib import nullcontext, redirect_stdout
from email.message import Message
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import json
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlsplit

import server
from streams import admin, auth_session, comments, hls_local, media_turnstile, playback_access, signing


def visit_cookie(ip, origin=server.SITE_URL):
    return playback_access.document_visit_cookie(
        {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}, ip=ip, origin=origin,
    )


def media_headers(ip, origin=server.SITE_URL, *, auth=None):
    headers = {"User-Agent": "Fixture Browser", "Referer": origin + "/",
               "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
    nonce, response = playback_access.bootstrap(headers, ip=ip, secure=True, origin=origin)
    headers["Cookie"] = response["Set-Cookie"].split(";", 1)[0] + "; " + visit_cookie(ip, origin).split(";", 1)[0]
    if auth:
        headers["Cookie"] += f"; {auth_session.COOKIE_NAME}={auth}"
    headers["X-Kinora-Media"] = f"{nonce}.{sha256(nonce.encode()).hexdigest()}"
    return headers, response


class PublicSecurityTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "dist"
        self.root.mkdir()
        (self.root / "assets").mkdir()
        (self.root / "index.html").write_text("<html>Public page</html>", encoding="utf-8")
        (self.root / "assets" / "site.js").write_text("/* public file */", encoding="utf-8")

    def static_handler(self, path):
        handler = object.__new__(server.Handler)
        handler.directory = str(self.root)
        handler.path = path
        handler.headers = Message()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.send_error = Mock()
        handler.end_headers = Mock()
        return handler

    def request_handler(self, method, path, *, peer="192.0.2.8", extra_headers=b""):
        handler = self.static_handler(path)
        handler.client_address = (peer, 5300)
        handler.raw_requestline = f"{method} {path} HTTP/1.1\r\n".encode()
        host = urlsplit(server.SITE_URL).netloc
        handler.rfile = BytesIO(f"Host: {host}\r\n".encode() + extra_headers + b"\r\n")
        handler.wfile = BytesIO()
        handler._session_user = Mock(return_value=None)
        return handler

    def test_banned_ip_is_rejected_before_dispatch_for_every_method(self):
        with (
            patch.dict("os.environ", {"KINORA_ADMIN_TOKEN": "", "KINORA_REQUIRE_TRUSTED_PROXY": "0"}),
            patch.object(admin, "ip_banned", return_value={"ip": "192.0.2.8"}),
        ):
            for method, path in (
                ("GET", "/"), ("GET", "/ws/chat"), ("HEAD", "/"), ("OPTIONS", "/api/stream"),
                ("DELETE", "/api/comments/1"), ("POST", "/api/session/bootstrap"),
                ("GET", "/api/admin/provider-metrics"),
            ):
                with self.subTest(method=method, path=path):
                    handler = self.request_handler(method, path)
                    self.assertFalse(handler.parse_request())
                    if path.startswith("/api/"):
                        handler.send_response.assert_called_once_with(403)
                    else:
                        handler.send_error.assert_called_once_with(403, "Acceso bloqueado")

    def test_security_database_failure_rejects_ban_and_session_checks(self):
        handler = self.request_handler("GET", "/api/stream")
        with patch.object(admin, "ip_banned", side_effect=sqlite3.OperationalError):
            self.assertFalse(handler.parse_request())
        handler.send_response.assert_called_once_with(503)
        token = auth_session.issue_session({"id": "google:4", "name": "Test"}, "google", epoch=0)
        handler.headers["Cookie"] = f"{auth_session.COOKIE_NAME}={token}"
        with patch.object(comments, "session_epoch", side_effect=sqlite3.OperationalError):
            self.assertIsNone(auth_session.read_cookie(handler))

    def test_proxy_only_mode_requires_trusted_socket_and_valid_client_ip(self):
        with (
            patch.dict("os.environ", {"KINORA_REQUIRE_TRUSTED_PROXY": "1"}),
            patch.object(admin, "ip_banned", return_value=None) as bans,
        ):
            forwarded = b"X-Real-IP: 198.51.100.10\r\n"
            for peer, headers in (("192.0.2.8", forwarded), ("127.0.0.1", b"")):
                handler = self.request_handler("GET", "/", peer=peer, extra_headers=headers)
                self.assertFalse(handler.parse_request())
                handler.send_error.assert_called_once_with(403)
            bans.assert_not_called()
            handler = self.request_handler("GET", "/", peer="127.0.0.1", extra_headers=forwarded)
            self.assertTrue(handler.parse_request())
            bans.assert_called_once_with("198.51.100.10")

    def test_ip_bans_use_canonical_addresses_and_refresh_on_mutations(self):
        self.enterContext(patch.multiple(admin, DB_PATH=str(self.root.parent / "bans.db"),
                                        _READY=False, _BAN_CACHE={}, _BAN_REFRESH_AT=0))
        self.assertIsNone(admin.ip_banned("192.0.2.40"))
        self.assertTrue(admin.ban_ip("::ffff:192.0.2.40")["ok"])
        self.assertIsNotNone(admin.ip_banned("192.0.2.40"))
        self.assertTrue(admin.unban_ip("192.0.2.40")["ok"])
        self.assertIsNone(admin.ip_banned("::ffff:192.0.2.40"))
        self.assertFalse(admin.ban_ip("bad")["ok"])

    def test_seo_preserves_catalog_text_without_creating_markup(self):
        title = r"Película </script><strong>Ejemplo</strong> & \g<0>"
        meta = {
            "title": title,
            "description": title,
            "canonical": "https://example.test/ficha",
            "image": "https://example.test/image.webp",
            "robots": "index",
            "jsonld": {"name": title},
            "breadcrumb": [{"name": title}],
        }
        template = '<head><title>Kinora</title><meta name="description" content="" /></head>'
        with (
            patch.object(server, "_index_raw_html", return_value=template),
            patch.object(server, "_seo_for_path", return_value=meta),
        ):
            rendered = server._render_index("/peliculas/ejemplo")

        self.assertNotIn("<strong>", rendered)
        self.assertIn(r"Película &lt;/script&gt;&lt;strong&gt;Ejemplo&lt;/strong&gt; &amp; \g&lt;0&gt;", rendered)
        blocks = rendered.split('<script type="application/ld+json"')[1:]
        self.assertEqual(len(blocks), 2)
        catalog, breadcrumbs = [json.loads(block.split(">", 1)[1].split("</script>", 1)[0]) for block in blocks]
        self.assertEqual(catalog["name"], title)
        self.assertEqual(breadcrumbs["itemListElement"], [{"name": title}])

    def test_static_handler_keeps_private_files_and_source_maps_out(self):
        for path in (".env", "assets/site.js.map", "assets/store.sqlite3", "server.py"):
            with self.subTest(path=path):
                (self.root / path).write_text("test content", encoding="utf-8")
                handler = self.static_handler("/" + path)
                handler.send_head()
                handler.send_error.assert_called_once_with(404)
        handler = self.static_handler("/assets/")
        handler.send_head()
        handler.send_error.assert_called_once_with(404)

    def test_links_outside_the_output_directory_are_not_served(self):
        private = self.root.parent / "private.txt"
        private.write_text("test content", encoding="utf-8")
        try:
            (self.root / "assets" / "shortcut.js").symlink_to(private)
        except OSError:
            self.skipTest("this host cannot create symbolic links")
        handler = self.static_handler("/assets/shortcut.js")
        handler.send_head()
        handler.send_error.assert_called_once_with(404)

    def test_public_assets_and_spa_routes_still_load(self):
        handler = self.static_handler("/assets/site.js")
        with handler.send_head() as body:
            self.assertEqual(body.read(), b"/* public file */")
        handler.send_response.assert_called_once_with(200)

        handler = self.static_handler("/series")
        with patch.object(server, "_render_index", return_value="<html>Series</html>"):
            with handler.send_head() as body:
                self.assertEqual(body.read(), b"<html>Series</html>")
        handler.send_response.assert_called_once_with(200)

    def test_public_errors_and_request_logs_omit_sensitive_values(self):
        handler = Mock(path="/api/home?state=private-test-value", command="GET", request_version="HTTP/1.1")
        logs = StringIO()
        with redirect_stdout(logs):
            server.Handler.send_error_json(handler, RuntimeError("private-test-value"))
        handler.send_json.assert_called_once_with(500, {"error": "No se pudo completar la solicitud."})
        self.assertNotIn("private-test-value", logs.getvalue())
        server.Handler.log_request(handler, 200, 15)
        self.assertNotIn("private-test-value", str(handler.log_message.call_args))

    def test_admin_access_is_from_the_server_and_is_never_cached(self):
        handler = Mock(path="/api/admin/users", headers={})
        handler._admin_ok.return_value = False
        handler._session_user.return_value = {"id": "google:visitor", "admin": True}
        with patch.dict("os.environ", {"KINORA_ADMINS": "google:operator"}):
            self.assertIsNone(server.Handler._admin_user(handler))
            self.assertFalse(server.Handler._mod_ok(handler))
        handler._session_user.return_value = None
        server.Handler.send_json(handler, 200, {"ok": True})
        handler.send_header.assert_any_call("Cache-Control", "no-store")
        handler.send_header.assert_any_call("Cross-Origin-Resource-Policy", "same-origin")

    def test_provider_metrics_require_an_admin_session_and_are_never_cached(self):
        handler = self.static_handler("/api/admin/provider-metrics")
        handler.wfile = BytesIO()
        with (
            patch.object(server.Handler, "_reject_public_host", return_value=False),
            patch.object(handler, "_ip_ban_reject", return_value=False),
            patch.object(handler, "_scrape_reject", return_value=False),
            patch.object(handler, "_client_ip", return_value="192.0.2.153"),
            patch.object(server._RL, "allow", return_value=True),
            patch.object(handler, "_admin_ok", return_value=False),
            patch.object(handler, "_session_user", return_value={"id": "google:visitor", "admin": True}) as session,
            patch.dict("os.environ", {"KINORA_ADMINS": "google:operator"}),
            patch("streams.registry.metrics_snapshot", return_value={"providers": {}}) as snapshot,
        ):
            handler.do_GET()
            handler.send_response.assert_called_once_with(403)
            snapshot.assert_not_called()
            handler.send_response.reset_mock()
            handler.send_header.reset_mock()
            session.return_value = {"id": "google:operator"}
            handler.do_GET()
            handler.send_response.assert_called_once_with(200)
            handler.send_header.assert_any_call("Cache-Control", "private, no-store")
            snapshot.assert_called_once_with()

    def test_play_stats_require_an_admin_session(self):
        handler = self.static_handler("/api/admin/play-stats?days=7")
        handler.wfile = BytesIO()
        with (
            patch.object(server.Handler, "_reject_public_host", return_value=False),
            patch.object(handler, "_ip_ban_reject", return_value=False),
            patch.object(handler, "_scrape_reject", return_value=False),
            patch.object(handler, "_client_ip", return_value="192.0.2.154"),
            patch.object(server._RL, "allow", return_value=True),
            patch.object(handler, "_admin_ok", return_value=False),
            patch.object(handler, "_session_user", return_value={"id": "google:visitor"}) as session,
            patch.dict("os.environ", {"KINORA_ADMINS": "google:operator"}),
            patch("streams.play_stats.snapshot", return_value={"today": {}}) as snapshot,
        ):
            handler.do_GET()
            handler.send_response.assert_called_once_with(403)
            snapshot.assert_not_called()
            handler.send_response.reset_mock()
            session.return_value = {"id": "google:operator"}
            handler.do_GET()
            handler.send_response.assert_called_once_with(200)
            snapshot.assert_called_once_with(days=7)

    def test_oauth_needs_its_own_client_id(self):
        with (
            patch.object(auth_session, "_expected_google_aud", return_value=""),
            patch.object(auth_session, "_expected_discord_app", return_value=""),
            patch("requests.get") as request,
        ):
            for provider in ("google", "discord"):
                self.assertIsNone(auth_session.verify_provider(provider, "test-token"))
        request.assert_not_called()

    def test_tv_catalog_exposes_metadata_and_preserves_english_entries(self):
        expected = {"id", "name", "logo", "slug", "language", "country", "categoryId", "tags", "color", "playable"}
        union = set()
        for language in server._TV_FILES:
            catalog = server._public_tv_catalog(language)["categories"]
            self.assertTrue(catalog)
            for cat in catalog:
                for channel in cat["channels"]:
                    self.assertEqual(set(channel), expected)
                    self.assertEqual(channel["language"], language)
                    self.assertRegex(channel["country"], r"^(?:[A-Z]{2})?$")
                    union.add(channel["id"])
        aggregate = [channel["id"] for cat in server._public_tv_catalog("all")["categories"] for channel in cat["channels"]]
        self.assertEqual(len(aggregate), len(union))
        self.assertEqual(set(aggregate), union)
        base_english = next(row for cat in server._tv_catalog("es") for row in cat["channels"] if row["language"] == "en")
        self.assertEqual(server._tv_find(base_english["id"]), base_english)

    def test_public_vod_delivery_keeps_a_proxy_fallback_and_hides_urls_when_direct_is_off(self):
        url = "https://media.example/video.mp4"
        payload = server._public_stream_payload({"ok": True, "streams": [{"url": url, "type": "mp4"}]}, "permit")
        media = payload["streams"][0]
        self.assertTrue(media["direct"])
        self.assertEqual(media["url"], url)
        query = dict(parse_qsl(urlsplit(media["proxy_url"]).query))
        self.assertEqual(query, {"p": "permit", "k": "0"})
        self.assertEqual(payload["playback_ttl"], playback_access.START_SECONDS)
        proxied = server._public_stream_payload(
            {"ok": True, "streams": [{"url": url, "type": "mp4"}]}, "permit", allow_direct=False,
        )["streams"][0]
        self.assertFalse(proxied["direct"])
        self.assertNotIn(url, str(proxied))
        self.assertEqual(proxied["proxy_url"], "/api/hls?p=permit&k=0")
        failed = server._public_stream_payload({"ok": False, "error": f"upstream: {url}"}, "")
        self.assertEqual(failed["error"], "unavailable")

    def test_each_source_decides_direct_or_proxy_and_carries_its_own_fallback(self):
        from collections import deque
        from time import monotonic

        from streams import direct_routes

        allowed = "https://edge.vimeos.net/movie.m3u8"
        hoster = "https://cdn.streamwish.to/movie.m3u8"
        result = {"ok": True, "streams": [
            {"url": allowed, "type": "hls"},
            {"url": hoster, "type": "hls"},
        ]}
        with patch.dict("os.environ", {"DIRECT_HOST_SUFFIXES": "vimeos.net"}):
            media = server._public_stream_payload(result, "permit")["streams"]
            self.assertEqual(media[0], {
                "type": "hls", "direct": True, "max_height": 1080, "proxy_url": "/api/hls?p=permit&k=0", "url": allowed,
            })
            self.assertEqual(media[1], {
                "type": "hls", "direct": False, "proxy_url": "/api/hls?p=permit&k=1",
            })
            self.assertNotIn(hoster, str(media[1]))
            # Un host que ya falló en directo en esta red sale solo por el proxy.
            direct_routes._history[("198.51.100.4", "edge.vimeos.net")] = deque(
                [(monotonic(), False, "browser-a"), (monotonic(), False, "browser-b")], maxlen=8,
            )
            self.assertFalse(
                server._public_stream_payload(result, "permit", ip="198.51.100.4")["streams"][0]["direct"]
            )

    def test_referer_locked_hoster_cdns_are_never_offered_as_direct(self):
        """El CDN de StreamWish/Lulu rota de dominio y fija CORS al portal.

        El navegador no puede leerlo nunca: si se anuncia como directo, el
        player gasta un manifiesto colgado y el proxy llega tarde (permiso
        vencido) → "No pudimos reproducir el video" con el stream encontrado.
        """
        from streams import service

        for url in (
            "https://jzdkefw9oeu0.learnspanishonline.site/yEbr/hls3/01/15292/x_n/master.txt",
            "https://dnj8ngd6kq6y.tnmr.org/hls2/03/04757/,olhxx_h,lang/spa/x,.urlset/master",
            "https://s1.fsvid.lol/hls2/01/00032/finlu_o/master.m3u8?t=token",
            "https://media.example/serie/index.txt",
        ):
            with self.subTest(url=url):
                self.assertFalse(service.direct_delivery_allowed(url))
                payload = server._public_stream_payload(
                    {"ok": True, "streams": [{"url": url, "type": "hls"}]}, "permit",
                )["streams"][0]
                self.assertFalse(payload["direct"])
                self.assertNotIn(url, str(payload))
                self.assertEqual(payload["proxy_url"], "/api/hls?p=permit&k=0")
        # Un CDN que sí responde con CORS sigue intentándose directo.
        self.assertTrue(service.direct_delivery_allowed("https://edge.vimeos.net/movie.m3u8"))

    def test_vod_direct_delivery_is_opt_in_with_a_protected_fallback(self):
        from streams import service

        url = "https://edge.vimeos.zip/movie.m3u8"
        with patch.dict("os.environ", {"DIRECT_HOST_SUFFIXES": "vimeos.zip,vimeos.net,mxcontent.net"}):
            source = service._annotate(url, "hls", "")
            self.assertTrue(source["direct"])
            result = {"ok": True, "streams": [source]}
            media = server._public_stream_payload(result, "permit")["streams"][0]
            self.assertEqual(media["url"], url)
            self.assertTrue(media["direct"])
            self.assertEqual(media["proxy_url"], "/api/hls?p=permit&k=0")
            self.assertNotIn(url, str(server._public_stream_payload(result, "permit", allow_direct=False)))
            self.assertNotIn(url, str(server._public_stream_payload(result, "")))
            cached_proxy_source = {"ok": True, "streams": [{**source, "direct": False}]}
            self.assertTrue(server._public_stream_payload(cached_proxy_source, "permit")["streams"][0]["direct"])
            for blocked in (
                "https://vimeos.zip.test.invalid/movie.m3u8",
                "https://edge.vimeos.zip:8443/movie.m3u8",
                "https://sample:secret@edge.vimeos.zip/movie.m3u8",
                "http://edge.vimeos.zip/movie.m3u8",
                "https://edge.mxcontent.net/movie.mp4",
            ):
                with self.subTest(blocked=blocked):
                    self.assertFalse(service.direct_playback_allowed(blocked))
            self.assertFalse(service._annotate(url, "hls", "", force_proxy=True)["direct"])

    def test_playback_permission_renews_only_for_the_same_browser_and_network(self):
        ip = "2001:db8:1::1"
        origin = server.SITE_URL
        url = "https://media.example/live.m3u8"
        with (
            patch.object(playback_access.time, "monotonic", return_value=0) as clock,
            patch.dict("os.environ", {"KINORA_BIND_PLAYBACK_IP": "1"}),
        ):
            headers, response = media_headers(ip, origin)
            grant = playback_access.issue(headers, "live", ip=ip, origin=origin, sources=[(url, "")])
            header = response["Set-Cookie"]
            self.assertIn("HttpOnly", header)
            self.assertIn("SameSite=Strict", header)
            self.assertIn("Secure", header)
            query = {"p": grant, "k": "0"}
            handler = Mock(headers={}, _media_origin=Mock(return_value=origin), _client_ip=Mock(return_value=ip))
            self.assertEqual(playback_access.open_media(handler, query), (None, 403))
            handler.headers.update(headers)
            stale = playback_access.issue(handler.headers, "live", ip=ip, origin=origin, sources=[(url, "")])
            handler._client_ip.return_value = "2001:db8:2::1"
            self.assertEqual(playback_access.open_media(handler, query), (None, 403))
            handler._client_ip.return_value = "2001:db8:1::2"
            self.assertEqual(playback_access.open_media(handler, query, download=True), (None, 403))
            clock.return_value = 59
            self.assertEqual(playback_access.open_media(handler, query), ((url, "", "live"), 200))
            clock.return_value = playback_access.START_SECONDS + 1
            self.assertEqual(playback_access.open_media(handler, {**query, "p": stale}), (None, 403))
            self.assertEqual(playback_access.open_media(handler, query), ((url, "", "live"), 200))
            # Sin latido durante el margen de inactividad, el permiso se cierra.
            clock.return_value = playback_access.START_SECONDS + 1 + playback_access._IDLE_SECONDS + 1
            self.assertEqual(playback_access.open_media(handler, query), (None, 403))

    def test_segments_require_activation_valid_signature_cookie_and_same_login(self):
        origin, ip = server.SITE_URL, "192.0.2.8"
        source = "https://media.example/film.m3u8"
        headers, _ = media_headers(ip, origin, auth="first-session")
        grant = playback_access.issue(headers, "vod", ip=ip, origin=origin,
                                               sources=[(source, "")], user_id="google:6")

        handler = Mock(headers=headers, _media_origin=Mock(return_value=origin), _client_ip=Mock(return_value=ip))
        root = {"p": grant, "k": "0"}
        segment = "https://media.example/first.ts"
        child = dict(parse_qsl(signing.signed_query(segment, grant=grant, ttl=120)))
        self.assertEqual(playback_access.open_media(handler, child), (None, 403))
        self.assertEqual(playback_access.open_media(handler, root), ((source, "", "vod"), 200))
        self.assertEqual(playback_access.open_media(handler, child), ((segment, "", "vod"), 200))
        self.assertEqual(playback_access.open_media(handler, child, download=True), (None, 403))
        for bad in ({**child, "m": "manifest"}, {**child, "e": "0"}, {**child, "s": "forged"}):
            self.assertEqual(playback_access.open_media(handler, bad), (None, 403))
        original = headers["Cookie"]
        headers["Cookie"] = original.replace("first-session", "second-session")
        self.assertEqual(playback_access.open_media(handler, child), (None, 403))
        headers["Cookie"] = original
        handler._media_origin.return_value = "https://other.example"
        self.assertEqual(playback_access.open_media(handler, child), (None, 403))
        handler._media_origin.return_value = origin
        self.assertEqual(playback_access.revoke(user_id="google:6"), 1)
        self.assertEqual(playback_access.open_media(handler, child), (None, 403))
        self.assertFalse(playback_access.keep_alive(grant))

    def test_master_and_segments_have_separate_throttles(self):
        ip, origin = "192.0.2.8", server.SITE_URL
        source = "https://media.example/film.m3u8"
        with patch.object(playback_access.time, "monotonic", return_value=0):
            headers, _ = media_headers(ip, origin)
            grant = playback_access.issue(headers, "vod", ip=ip, origin=origin, sources=[(source, "")])
            handler = Mock(headers=headers,
                           _media_origin=Mock(return_value=origin), _client_ip=Mock(return_value=ip))
            root = {"p": grant, "k": "0"}
            for _ in range(8):
                self.assertEqual(playback_access.open_media(handler, root)[1], 200)
            self.assertEqual(playback_access.open_media(handler, root)[1], 429)
            child = dict(parse_qsl(signing.signed_query("https://media.example/a.ts", grant=grant)))
            self.assertEqual(playback_access.open_media(handler, child)[1], 200)
            self.assertEqual(playback_access.open_media(handler, root, download=True)[1], 200)

    def test_login_only_limits_concurrent_browsers_for_an_account(self):
        ip, origin = "192.0.2.8", server.SITE_URL
        with (
            patch.object(playback_access.time, "monotonic", return_value=0),
            patch.dict("os.environ", {"KINORA_MEDIA_REQUIRE_LOGIN": "1"}),
        ):
            for expected in (200, 200, 200, 200, 429):
                headers, _ = media_headers(ip, origin, auth="fixture-login")
                grant = playback_access.issue(
                    headers, "vod", ip=ip, origin=origin,
                    sources=[("https://media.example/film.m3u8", "")], user_id="google:83",
                )

                handler = Mock(headers=headers, _media_origin=Mock(return_value=origin), _client_ip=Mock(return_value=ip))
                self.assertEqual(playback_access.open_media(handler, {"p": grant, "k": "0"})[1], expected)

    def test_proxy_uses_only_the_address_set_by_local_nginx(self):
        handler = self.static_handler("/api/stream")
        handler.client_address = ("127.0.0.1", 12345)
        handler.headers["X-Real-IP"] = "192.0.2.10"
        handler.headers["CF-Connecting-IP"] = "198.51.100.10"
        handler.headers["X-Forwarded-For"] = "203.0.113.12"
        self.assertEqual(handler._client_ip(), "192.0.2.10")
        del handler.headers["X-Real-IP"]
        self.assertEqual(handler._client_ip(), "127.0.0.1")
        handler.client_address = ("192.0.2.11", 12345)
        handler.headers["X-Real-IP"] = "192.0.2.10"
        self.assertEqual(handler._client_ip(), "192.0.2.11")

    def test_playback_origin_uses_configured_https_host_and_exact_referrer(self):
        handler = self.static_handler("/api/hls")
        handler.client_address = ("192.0.2.8", 5300)
        handler.headers["Host"] = urlsplit(server.SITE_URL).netloc
        with patch.dict("os.environ", {"KINORA_ORIGINS": "", "KINORA_MEDIA_ALLOW_HEADERLESS": "0"}):
            self.assertEqual(handler._media_origin(), "")
            handler.headers["Sec-Fetch-Site"] = "same-origin"
            self.assertEqual(handler._media_origin(), server.SITE_URL)
            handler.headers["Origin"] = "http://" + handler.headers["Host"]
            self.assertEqual(handler._media_origin(), "")
            del handler.headers["Origin"]
            handler.headers["Referer"] = "https://foreign.example/player"
            self.assertEqual(handler._media_origin(), "")
            handler.headers.replace_header("Referer", server.SITE_URL + "/player")
            self.assertEqual(handler._media_origin(), server.SITE_URL)
            handler.headers.replace_header("Host", "foreign.example")
            self.assertEqual(handler._media_origin(), "")

    def test_media_responses_only_expose_cors_to_the_matching_origin(self):
        handler = self.static_handler("/api/hls")
        handler.client_address = ("192.0.2.8", 5300)
        handler.headers["Host"] = urlsplit(server.SITE_URL).netloc
        handler.headers["Origin"] = "https://foreign.example"
        with patch("http.server.SimpleHTTPRequestHandler.end_headers"):
            server.Handler.end_headers(handler)
            emitted = [call.args[0] for call in handler.send_header.call_args_list]
            self.assertNotIn("Access-Control-Allow-Origin", emitted)
            handler.send_header.assert_any_call("Cross-Origin-Resource-Policy", "same-origin")
            handler.send_header.reset_mock()
            handler.headers.replace_header("Origin", server.SITE_URL)
            server.Handler.end_headers(handler)
            handler.send_header.assert_any_call("Access-Control-Allow-Origin", server.SITE_URL)
            handler.send_header.assert_any_call("Access-Control-Allow-Credentials", "true")

    def test_document_visit_is_issued_only_for_navigation_and_bound_to_site_and_network(self):
        ip = "192.0.2.8"
        nav = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        with patch.dict("os.environ", {"KINORA_BIND_PLAYBACK_IP": "1"}):
            cookie = visit_cookie(ip)
            self.assertIn("; HttpOnly; Secure; SameSite=Lax;", cookie)
            headers = {"Cookie": cookie.split(";", 1)[0]}
            self.assertTrue(playback_access.has_document_visit(headers, ip=ip, origin=server.SITE_URL))
            self.assertFalse(playback_access.has_document_visit(headers, ip="192.0.2.9", origin=server.SITE_URL))
            self.assertFalse(playback_access.has_document_visit(headers, ip=ip, origin="https://test.example"))
            self.assertIsNone(playback_access.document_visit_cookie(
                {**nav, "Sec-Fetch-Dest": "iframe"}, ip=ip, origin=server.SITE_URL,
            ))
            self.assertIsNone(playback_access.document_visit_cookie(
                {**nav, **headers}, ip=ip, origin=server.SITE_URL,
            ))
            with patch.object(playback_access.time, "time", return_value=playback_access.time.time() + 86401):
                self.assertFalse(playback_access.has_document_visit(headers, ip=ip, origin=server.SITE_URL))

    def test_only_chrome_79_may_omit_sec_fetch_dest(self):
        ip, site = "192.0.2.8", server.SITE_URL
        lg = "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 Chrome/79.0.3945.79 Safari/537.36"
        modern = lg.replace("Chrome/79.0.3945.79", "Chrome/159.0.0.0")
        page = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"}
        api = {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin", "Referer": site + "/tv"}
        cookie = playback_access.document_visit_cookie({**page, "User-Agent": lg}, ip=ip, origin=site)
        self.assertTrue(playback_access.has_document_visit(
            {"Cookie": cookie.split(";", 1)[0]}, ip=ip, origin=site))
        self.assertTrue(playback_access.browser_request({**api, "User-Agent": lg}, site))
        for ua in (modern, lg.replace("Chrome/79.", "Chrome/790."), "curl/8.0", ""):
            self.assertIsNone(playback_access.document_visit_cookie({**page, "User-Agent": ua}, ip=ip, origin=site))
            self.assertFalse(playback_access.browser_request({**api, "User-Agent": ua}, site))
        # A Chrome 79 se le perdona la ausencia, no un valor equivocado ni que falten las demás.
        for extra in ({"Sec-Fetch-Dest": "iframe"}, {"Sec-Fetch-Mode": "cors"}, {"Sec-Fetch-Mode": None}):
            self.assertIsNone(playback_access.document_visit_cookie(
                {**page, "User-Agent": lg, **extra}, ip=ip, origin=site))
        for extra in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": None}, {"Referer": "https://otro.example/"}):
            self.assertFalse(playback_access.browser_request({**api, "User-Agent": lg, **extra}, site))

    def test_media_bootstrap_preserves_guest_navigation_and_authenticated_users(self):
        handler = self.static_handler("/api/session/bootstrap")
        handler.client_address = ("192.0.2.8", 5300)
        handler.headers = {
            "Host": urlsplit(server.SITE_URL).netloc,
            "User-Agent": "Fixture Browser", "Referer": server.SITE_URL + "/",
            "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty",
        }
        handler._session_user = Mock(return_value=None)
        handler.send_json = Mock()
        with (
            patch.dict("os.environ", {"KINORA_MEDIA_REQUIRE_WEB_VISIT": "1"}),
            patch.object(server, "_RL", server._RateLimiter()),
        ):
            handler.do_POST()
            handler.send_json.assert_called_once_with(403, {"ok": False, "error": "media_visit"})
            handler.send_json.reset_mock()
            handler.headers["Cookie"] = visit_cookie(handler._client_ip()).split(";", 1)[0]
            handler.do_POST()
            self.assertEqual(handler.send_json.call_args.args[0], 200)
            self.assertIn("kinora_media=", handler.send_json.call_args.kwargs["headers"]["Set-Cookie"])
            handler.send_json.reset_mock()
            del handler.headers["Cookie"]
            handler._session_user.return_value = {"id": "account"}
            handler.do_POST()
            self.assertEqual(handler.send_json.call_args.args[0], 200)

    def test_media_start_requires_cookie_and_one_use_challenge(self):
        handler = self.static_handler("/api/stream?id=27205")
        handler.client_address = ("192.0.2.8", 5300)
        handler.headers["Host"] = urlsplit(server.SITE_URL).netloc
        handler.headers["Origin"] = "https://foreign.example"
        handler.headers["User-Agent"] = "Fixture Browser"
        handler._ip_ban_reject = Mock(return_value=False)
        handler._session_user = Mock(return_value=None)
        handler.send_json = Mock()
        with (
            patch("streams.resolve_stream", return_value={"ok": True, "streams": [
                {"url": "https://media.example/film.mp4", "type": "mp4"},
            ]}) as resolve,
            patch.object(handler, "_parental_enabled", return_value=False),
            patch.object(server, "_RL", server._RateLimiter()),
            patch.dict("os.environ", {
                "KINORA_MEDIA_REQUIRE_LOGIN": "1", "KINORA_MEDIA_REQUIRE_WEB_VISIT": "1",
                "KINORA_MEDIA_DIRECT_ONLY": "0",
            }),
        ):
            handler.do_GET()
            handler.send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
            handler.send_json.reset_mock()
            handler.headers.replace_header("Origin", server.SITE_URL)
            handler.do_GET()
            handler.send_json.assert_called_once_with(401, {"ok": False, "error": "media_session"})
            resolve.assert_not_called()
            handler.send_json.reset_mock()
            headers, _ = media_headers(handler._client_ip())
            handler.headers = {**dict(handler.headers), **headers}
            handler.do_GET()
            resolve.assert_called_once()
            code, payload = handler.send_json.call_args.args
            self.assertEqual(code, 200)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["streams"][0]["proxy_url"].startswith("/api/hls?p="))
            self.assertFalse(handler.send_json.call_args.kwargs)
            handler.send_json.reset_mock()
            handler.do_GET()
            handler.send_json.assert_called_once_with(403, {"ok": False, "error": "media_challenge"})

    def test_turnstile_gates_direct_vod_and_tv_and_binds_verification_to_browser(self):
        ip, origin = "192.0.2.8", server.SITE_URL
        host = urlsplit(origin).netloc
        url = "https://media.example/stream.m3u8"
        handler = self.static_handler("/api/stream?id=27205")
        handler.client_address = (ip, 5300)
        headers, _ = media_headers(ip, origin)
        handler.headers = {"Host": host, **headers}
        handler.send_json = Mock()
        handler._session_user = Mock(return_value={"id": "fixture"})
        handler._parental_enabled = Mock(return_value=False)
        config = {
            "KINORA_MEDIA_DIRECT_ONLY": "1", "KINORA_TURNSTILE_MODE": "strict",
            "KINORA_TURNSTILE_SITE_KEY": "public-fixture", "KINORA_TURNSTILE_SECRET_KEY": "private-fixture",
        }
        with (
            patch.dict("os.environ", config),
            patch.object(server, "_RL", server._RateLimiter()),
            patch.object(server, "_MEDIA_HOURLY", server._RateLimiter()),
            patch("streams.resolve_stream", return_value={"ok": True, "streams": [
                {"url": url, "type": "hls", "ref": "private-ref"},
                {"url": "https://127.0.0.1/private", "type": "hls"},
            ]}) as resolve,
        ):
            handler.do_GET()
            handler.send_json.assert_called_once_with(403, {"ok": False, "error": "media_turnstile_required"})
            resolve.assert_not_called()

            def prepare():
                handler.path = "/api/session/bootstrap"
                handler.send_json.reset_mock()
                handler.do_POST()
                _, payload = handler.send_json.call_args.args
                nonce = payload["challenge"]
                handler.headers["X-Kinora-Media"] = f"{nonce}.{sha256(nonce.encode()).hexdigest()}"
                handler.send_json.reset_mock()
                return nonce, payload

            nonce, bootstrap = prepare()
            self.assertEqual(bootstrap["turnstile"], {
                "sitekey": "public-fixture", "action": "playback", "guest": False,
            })
            self.assertNotIn("private-fixture", str(bootstrap))
            handler.headers["X-Kinora-Turnstile"] = "fixture-token"
            handler.path = "/api/stream?id=27205"
            result = {"success": True, "hostname": "foreign.example", "action": "playback", "cdata": nonce}
            with patch.object(media_turnstile, "urlopen", return_value=nullcontext(BytesIO(json.dumps(result).encode()))):
                handler.do_GET()
            handler.send_json.assert_called_once_with(403, {"ok": False, "error": "media_turnstile_failed"})
            resolve.assert_not_called()

            nonce, _ = prepare()
            handler.path = "/api/session/verify"
            result.update(hostname=host, cdata=nonce)
            with patch.object(media_turnstile, "urlopen", return_value=nullcontext(BytesIO(json.dumps(result).encode()))):
                handler.do_POST()
            handler.send_json.assert_called_once_with(200, {"ok": True})
            # Con el motor local no se pasa por /api/stream: esta comprobación también abre los subtítulos.
            self.assertTrue(playback_access.subtitles_allowed(handler.headers, ip=handler._client_ip()))
            del handler.headers["X-Kinora-Turnstile"]
            _, verified_bootstrap = prepare()
            self.assertNotIn("turnstile", verified_bootstrap)
            handler.path = "/api/stream?id=27205"
            handler.do_GET()
            code, payload = handler.send_json.call_args.args
            self.assertEqual(code, 200)
            self.assertEqual(payload["streams"], [{"url": url, "type": "hls", "direct": True, "max_height": 1080}])
            self.assertTrue(payload["direct_only"])

            _, bootstrap = prepare()
            self.assertNotIn("turnstile", bootstrap)
            handler.path = "/api/tv/play?channel=fixture"
            with patch.object(server, "_tv_find", return_value={
                "id": "fixture", "url": url, "alternates": ["https://user:pass@media.example/stream"], "type": "hls",
            }):
                handler.do_GET()
            self.assertEqual(handler.send_json.call_args.args, (200, {
                "ok": True, "streams": [{
                    "url": url, "type": "hls", "direct": True,
                    "feedback": handler.send_json.call_args.args[1]["streams"][0]["feedback"],
                }],
            }))
            feedback = handler.send_json.call_args.args[1]["streams"][0]["feedback"]
            handler.path = "/api/stream/feedback"
            handler.headers["X-Kinora-Route"] = feedback
            handler.headers["X-Kinora-Played"] = "1"
            handler.send_json.reset_mock()
            handler.do_POST()
            handler.send_json.assert_called_once_with(200, {"ok": True})
            handler.send_json.reset_mock()
            handler.do_POST()
            handler.send_json.assert_called_once_with(403, {"ok": False, "error": "invalid_feedback"})

            changed_headers, _ = media_headers(ip, origin)
            handler.headers = {"Host": host, **changed_headers}
            handler.path = "/api/tv/play?channel=fixture"
            handler.send_json.reset_mock()
            handler.do_GET()
            handler.send_json.assert_called_once_with(403, {"ok": False, "error": "media_turnstile_required"})

    def test_direct_race_sends_two_frames_after_authorization_without_an_account(self):
        ip, origin = "192.0.2.8", server.SITE_URL
        handler = self.static_handler("/api/stream?id=27205")
        handler.client_address = (ip, 5300)
        headers, _ = media_headers(ip, origin)
        handler.headers = {
            "Host": urlsplit(origin).netloc, "Accept": "application/x-ndjson", **headers,
        }
        handler._session_user = Mock(return_value=None)
        handler._parental_enabled = Mock(return_value=False)
        handler.wfile = BytesIO()

        def lookup(*, race, **params):
            def offer(host):
                return race.offer({
                    "ok": True, "lang": "es-MX", "provider": host,
                    "streams": [{"url": f"https://{host}.example/film.m3u8", "type": "hls"}],
                })
            self.assertFalse(offer("first"))
            self.assertTrue(offer("backup"))
            self.assertTrue(offer("third"))
            return {"ok": True}

        with (
            patch.dict("os.environ", {
                "KINORA_MEDIA_DIRECT_ONLY": "1", "KINORA_MEDIA_STREAM_RACE": "1",
                "KINORA_MEDIA_REQUIRE_LOGIN": "1", "KINORA_TURNSTILE_MODE": "off",
            }),
            patch.object(server, "_RL", server._RateLimiter()),
            patch("streams.resolve_stream", side_effect=lookup),
        ):
            handler.do_GET()
        handler.send_response.assert_called_once_with(200)
        events = [json.loads(line) for line in handler.wfile.getvalue().splitlines()]
        self.assertEqual([event["event"] for event in events], ["primary", "backup", "done"])
        self.assertEqual(
            [event["data"]["streams"][0]["url"] for event in events[:2]],
            ["https://first.example/film.m3u8", "https://backup.example/film.m3u8"],
        )

    def test_backup_renewal_resolves_only_its_original_provider_content_and_audio(self):
        from streams import backup_links, service

        ip, origin = "192.0.2.8", server.SITE_URL
        handler = self.static_handler("/api/stream/backup")
        handler.client_address = (ip, 5300)
        headers, _ = media_headers(ip, origin)
        handler.headers = {"Host": urlsplit(origin).netloc, **headers}
        handler._session_user = Mock(return_value=None)
        handler.send_json = Mock()
        browser = playback_access.browser_id(handler.headers, ip=ip)
        binding = playback_access.renewal_binding(handler.headers, browser=browser, ip=ip, origin=origin, user_id="")
        params = {"media": "tv", "tmdb_id": "42", "imdb_id": "tt1234567", "season": 2, "episode": 4, "lang": "fr"}
        fixed = 1797000000
        with patch.object(backup_links.time, "time", return_value=fixed):
            issued = backup_links.issue(
                "https://backup.example/old?exp=1797000020",
                binding=binding, provider="frembed", params=params, primary_host="primary.example", audio="vf",
            )
        handler.headers["X-Kinora-Backup"] = issued["ticket"]
        with (
            patch.dict("os.environ", {"KINORA_MEDIA_BACKUP_RENEWAL": "1", "KINORA_MEDIA_DIRECT_ONLY": "1",
                                     "KINORA_TURNSTILE_MODE": "all"}),
            patch.object(server, "_RL", server._RateLimiter()),
            patch.object(backup_links.time, "time", return_value=fixed + 21),
            patch.object(service, "refresh_direct_backup", return_value=[
                {"url": "https://primary.example/collides", "type": "hls", "audio": "vf"},
                {"url": "https://backup.example/wrong-audio", "type": "hls", "audio": "vostfr"},
                {"url": "https://backup.example/stale?exp=1797000010", "type": "hls", "audio": "vf"},
                {"url": "https://new-backup.example/watch?exp=1797001000", "type": "hls", "audio": "vf"},
            ]) as resolve,
        ):
            handler.do_POST()
            resolve.assert_called_once_with("frembed", params)
            status, payload = handler.send_json.call_args.args
            self.assertEqual(status, 200)
            self.assertEqual(payload["streams"][0]["url"], "https://new-backup.example/watch?exp=1797001000")
            self.assertNotIn("proxy_url", payload["streams"][0])
            self.assertEqual(payload["renewal"]["ticket"], issued["ticket"])
            handler.send_json.reset_mock()
            handler.do_POST()
            handler.send_json.assert_called_once_with(429, {"ok": False, "error": "backup_unavailable"})
            resolve.assert_called_once()

    def test_direct_only_filters_invalid_sources_without_creating_proxy_urls(self):
        for url in (
            "http://media.example/stream", "https://127.0.0.1/stream", "https://[::1]/stream",
            "https://127.0.0.0x1/stream", "https://test.local./stream", "https://user@media.example/stream",
            "https://media.example:444/stream", "https://media.example/stream\n",
        ):
            with self.subTest(url=url):
                self.assertFalse(server._direct_source_url(url))
        self.assertTrue(server._direct_source_url("https://media.example/stream?sig=%2B"))

    def test_tvplus_plays_matching_signal_or_offers_the_public_channel_page(self):
        ip, origin = "192.0.2.19", server.SITE_URL
        handler = self.static_handler("")
        handler.client_address = (ip, 5300)
        handler._session_user = Mock(return_value={"id": "fixture"})
        handler._turnstile_error = Mock(return_value=None)
        handler.send_json = Mock()
        with (
            patch.dict("os.environ", {"KINORA_TVPLUS_ENABLED": "1", "KINORA_MEDIA_STREAM_RACE": "0"}),
            patch.object(server, "_RL", server._RateLimiter()),
            patch.object(server, "_MEDIA_HOURLY", server._RateLimiter()),
            patch("streams.tvplus_provider.resolve", return_value=None) as resolve,
        ):
            for channel, playable in (("las-estrellas", True), ("telefe", False)):
                with self.subTest(channel=channel):
                    headers, _ = media_headers(ip, origin)
                    handler.headers = {"Host": urlsplit(origin).netloc, **headers}
                    handler.path = f"/api/tv/play?channel=tvplus-{channel}"
                    handler.do_GET()
                    code, payload = handler.send_json.call_args.args
                    self.assertEqual(code, 200)
                    self.assertEqual(bool(payload["streams"]), playable)
                    self.assertEqual(payload["watch_url"], f"https://www.tvplusgratis.org/{channel}-en-vivo.php")
            resolve.assert_called_once_with("telefe")

    def test_tvplus_signal_is_proxied_with_the_player_referer(self):
        ip, origin = "192.0.2.21", server.SITE_URL
        handler = self.static_handler("")
        handler.client_address = (ip, 5300)
        handler._session_user = Mock(return_value={"id": "fixture"})
        handler._turnstile_error = Mock(return_value=None)
        handler.send_json = Mock()
        source = "https://deportes.ksdjugfssddeports.com/playlist/39/index.m3u8?token=fixture"
        referer = "https://deportes.ksdjugfssddeports.com/stream.php?canal=liga1&sig=fixture"
        headers, _ = media_headers(ip, origin)
        handler.headers = {"Host": urlsplit(origin).netloc, **headers}
        handler.path = "/api/tv/play?channel=tvplus-liga-1"
        with (
            patch.dict("os.environ", {"KINORA_TVPLUS_ENABLED": "1", "KINORA_MEDIA_STREAM_RACE": "0"}),
            patch.object(server, "_RL", server._RateLimiter()),
            patch.object(server, "_MEDIA_HOURLY", server._RateLimiter()),
            patch("streams.tvplus_provider.resolve", return_value={"url": source, "ref": referer}),
            patch("streams.playback_access.issue", return_value="grant") as issue,
        ):
            handler.do_GET()
        code, payload = handler.send_json.call_args.args
        self.assertEqual(code, 200)
        self.assertEqual(issue.call_args.kwargs["sources"], [(source, referer)])
        self.assertEqual(payload["streams"], [{"proxy_url": "/api/hls?p=grant&k=0", "type": "hls", "direct": False}])
        self.assertEqual(payload["watch_url"], "https://www.tvplusgratis.org/liga-1-en-vivo.php")

    def test_stream_renewal_calls_only_the_saved_provider_and_keeps_its_language(self):
        ip, origin = "192.0.2.29", server.SITE_URL
        url = "https://media.example/stream.m3u8"
        handler = self.static_handler("")
        handler.client_address = (ip, 5300)
        handler._session_user = Mock(return_value={"id": "fixture"})
        handler._turnstile_error = Mock(return_value=None)
        handler._parental_enabled = Mock(return_value=False)
        handler.send_json = Mock()
        with (
            patch.dict("os.environ", {"KINORA_MEDIA_DIRECT_ONLY": "0"}),
            patch.object(server, "_RL", server._RateLimiter()),
            patch.object(server, "_MEDIA_HOURLY", server._RateLimiter()),
            patch("streams.resolve_stream", return_value={
                "ok": True, "provider": "fixture", "lang": "es-ES",
                "streams": [{"url": url, "type": "hls"}],
            }) as resolve,
            patch("streams.service.refresh_direct_backup", return_value=[{"url": url, "type": "hls"}]) as renew,
        ):
            headers, _ = media_headers(ip, origin)
            handler.headers = {"Host": urlsplit(origin).netloc, **headers}
            handler.path = "/api/stream?id=42&lang=es-MX"
            handler.do_GET()
            token = handler.send_json.call_args.args[1]["alt_token"]

            for content in ("43", "42"):
                nonce, _ = playback_access.bootstrap(handler.headers, ip=ip, secure=True, origin=origin)
                handler.headers["X-Kinora-Media"] = f"{nonce}.{sha256(nonce.encode()).hexdigest()}"
                handler.path = f"/api/stream?id={content}&lang=es-MX&renew={token}"
                handler.do_GET()
                code, payload = handler.send_json.call_args.args
                if content == "43":
                    self.assertEqual(code, 403)
                    renew.assert_not_called()
                else:
                    self.assertEqual(code, 200)
                    self.assertTrue(payload["ok"])
                    self.assertEqual(payload["lang"], "es-ES")
            resolve.assert_called_once()
            renew.assert_called_once_with("fixture", {
                "media": "movie", "tmdb_id": "42", "imdb_id": None,
                "season": 1, "episode": 1, "lang": "es-ES",
            })

    def test_guests_play_any_number_of_titles_and_only_the_button_counts_as_a_play(self):
        ip, origin = "192.0.2.15", server.SITE_URL
        handler = self.static_handler("/api/stream")
        handler.client_address = (ip, 5300)
        handler._session_user = Mock(return_value=None)
        handler._parental_enabled = Mock(return_value=False)
        handler.send_json = Mock()
        with (
            patch("streams.resolve_stream", return_value={"ok": True, "streams": [
                {"url": "https://media.example/film.mp4", "type": "mp4"},
            ]}),
            patch("streams.play_stats.record") as record,
            patch.object(server, "_RL", server._RateLimiter()),
            patch.dict("os.environ", {
                "KINORA_MEDIA_REQUIRE_LOGIN": "1", "KINORA_MEDIA_DIRECT_ONLY": "0", "KINORA_TURNSTILE_MODE": "off",
            }),
        ):
            for title in range(1, 7):
                headers, _ = media_headers(ip, origin)
                handler.headers = {"Host": urlsplit(origin).netloc, **headers}
                handler.path = f"/api/stream?id={title}&auto=1"
                handler.do_GET()
                code, payload = handler.send_json.call_args.args
                self.assertEqual((code, payload["ok"]), (200, True))
            record.assert_not_called()
            handler.path = "/api/stream/started"
            handler.do_POST()
            self.assertEqual(handler.send_json.call_args.args, (200, {"ok": True}))
            record.assert_called_once()

    def test_downloads_require_an_account(self):
        handler = self.static_handler("/api/download?p=x&k=0")
        handler.client_address = ("192.0.2.15", 5300)
        headers, _ = media_headers("192.0.2.15", server.SITE_URL)
        handler.headers = {"Host": urlsplit(server.SITE_URL).netloc, **headers}
        handler._session_user = Mock(return_value=None)
        handler.send_json = Mock()
        with patch("streams.download.handle_download") as download, patch.object(server, "_RL", server._RateLimiter()):
            handler.do_GET()
            handler.send_json.assert_called_once_with(401, {"ok": False, "error": "login_required"})
            download.assert_not_called()
            handler._session_user.return_value = {"id": "google:1"}
            handler.do_GET()
            download.assert_called_once()

    def test_hls_rejects_a_copied_permission_before_contacting_the_source(self):
        handler = self.static_handler("/api/hls")
        handler._client_ip = Mock(return_value="198.51.100.2")
        handler.wfile = Mock()
        with patch.dict("os.environ", {"KINORA_BIND_PLAYBACK_IP": "1"}):
            handler._media_origin = Mock(return_value=server.SITE_URL)
            headers, _ = media_headers("192.0.2.10")
            grant = playback_access.issue(
                headers, "vod", ip="192.0.2.10", origin=server.SITE_URL,
                sources=[("https://cdn.example/stream.m3u8", "")],
            )
            handler.headers["Cookie"] = headers["Cookie"]
            query = {"p": grant, "k": "0"}
            with patch.object(hls_local, "_host_ok") as validate_host:
                hls_local.handle_hls(handler, query)
                validate_host.assert_not_called()
        handler.send_response.assert_called_once_with(403)

    def test_third_party_worker_cannot_start_or_relay_media(self):
        handler = self.static_handler("/api/stream")
        handler.client_address = ("127.0.0.1", 12345)
        handler.headers["User-Agent"] = "Example Browser"
        handler.headers["CF-Worker"] = "external.example"
        with patch.dict("os.environ", {"KINORA_BLOCK_MEDIA_WORKERS": "1"}):
            for path in ("/api/stream", "/api/tv/play", "/api/prefetch", "/api/hls", "/api/download",
                         "/api/session/bootstrap", "/api/search", "/api/tv/catalog", "/api/subs/download"):
                with self.subTest(path=path):
                    handler.path = path
                    self.assertTrue(handler._scrape_reject())
            handler.path = "/api/tv/catalog"
            del handler.headers["CF-Worker"]
            self.assertFalse(handler._scrape_reject())

    def test_playback_starts_and_prefetch_share_a_network_budget(self):
        handler = self.static_handler("/api/stream")
        handler.client_address = ("2001:db8:1::1", 12345)
        with patch.object(server, "_RL", server._RateLimiter()):
            for path in ("/api/stream", "/api/tv/play", "/api/prefetch") * 8:
                handler.path = path
                self.assertTrue(handler._playback_budget())
            handler.client_address = ("2001:db8:1::2", 12345)
            self.assertFalse(handler._playback_budget())
            handler.client_address = ("2001:db8:2::1", 12345)
            self.assertTrue(handler._playback_budget())

    def test_production_host_redirect_preserves_path_and_omits_query(self):
        handler = self.static_handler("/peliculas/pelicula?state=private-test-value")
        handler.command = "GET"
        handler.client_address = ("192.0.2.1", 12345)
        handler.headers["Host"] = "alias.example"
        with patch.dict("os.environ", {"KINORA_PUBLIC_HOST_ONLY": "1"}):
            self.assertTrue(handler._reject_public_host())
            handler.send_response.assert_called_once_with(308)
            handler.send_header.assert_any_call("Location", server.SITE_URL + "/peliculas/pelicula")
            handler.headers.replace_header("Host", "localhost:8000")
            handler.client_address = ("127.0.0.1", 12345)
            self.assertFalse(handler._reject_public_host())

    def test_protected_live_playlist_rewrites_sources_and_remains_live(self):
        source = "https://media.example/live.m3u8"
        manifest = '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="https://keys.example/key"\n#EXTINF:4,\npart.ts\n'
        with patch.object(signing.time, "time", return_value=100) as clock:
            result = hls_local._rewrite_playlist(manifest, source, "", grant="permit", live=True)
            self.assertNotIn("https://", result)
            self.assertNotIn("#EXT-X-ENDLIST", result)
            child = dict(parse_qsl(urlsplit(result.splitlines()[-1]).query))
            self.assertEqual(child["p"], "permit")
            self.assertEqual(child["e"], "220")
            self.assertEqual(signing.verify_signed(child), (("https://media.example/part.ts", ""), "ok"))
            clock.return_value = 220
            self.assertEqual(signing.verify_signed(child), (None, "expired"))

    def test_blocked_redirect_is_checked_before_opening_it(self):
        response = Mock(status_code=302, headers={"Location": "https://blocked.example/"})
        request = Mock(return_value=response)
        with patch.object(hls_local, "_host_ok", return_value=(False, "rejected")):
            with self.assertRaises(ValueError):
                hls_local.fetch_media(request, "https://media.example/", headers={}, validated=True)
        request.assert_called_once()
        self.assertFalse(request.call_args.kwargs["allow_redirects"])
        response.close.assert_called_once()


    def test_subtitles_route_requires_a_passed_playback_check(self):
        playback_access._subtitle_browsers.clear()
        ip = "198.51.100.9"
        for path in ("/api/subs?id=1418&media=tv&season=1&episode=1", "/api/subs/download?file_id=7"):
            handler = self.static_handler(path)
            handler.client_address = (ip, 12345)
            handler._media_origin = Mock(return_value=server.SITE_URL)
            headers, _ = media_headers(ip)
            for key, value in headers.items():
                handler.headers[key] = value
            handler.send_json = Mock()
            handler._web_only_reject = Mock(return_value="")
            handler._scrape_reject = Mock(return_value=False)
            handler.wfile = __import__("io").BytesIO()
            with patch("streams.subtitles.search_subs", return_value={"ok": True, "subs": []}) as search, \
                 patch("streams.subtitles.download_sub", return_value={"ok": True, "vtt": "WEBVTT"}) as download:
                handler.do_GET()
                self.assertEqual(handler.send_json.call_args.args[:2][0], 403, path)
                self.assertEqual(handler.send_json.call_args.args[1]["error"], "subs_need_playback")
                search.assert_not_called()
                download.assert_not_called()
                playback_access.allow_subtitles(handler.headers, ip=ip)
                handler.send_json.reset_mock()
                handler.do_GET()
                self.assertTrue(search.called or download.called, path)
            playback_access._subtitle_browsers.clear()
