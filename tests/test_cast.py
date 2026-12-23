import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from unittest import TestCase
from unittest.mock import Mock, patch

import server
from streams import hls_local, playback_access

MASTER = "https://media.example/film.m3u8"
PLAYLIST = b"#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\nseg-1.ts\n#EXT-X-ENDLIST\n"
IP = "192.0.2.8"
GOOGLE = "https://www.gstatic.com"


def browser_headers(ip=IP, origin=server.SITE_URL):
    headers = {"User-Agent": "Fixture Browser", "Referer": origin + "/",
               "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}
    _, response = playback_access.bootstrap(headers, ip=ip, secure=True, origin=origin)
    headers["Cookie"] = response["Set-Cookie"].split(";", 1)[0]
    return headers


class CastPermitTests(TestCase):
    def setUp(self):
        self.now = 1000.0
        self.enterContext(patch.object(playback_access.time, "monotonic", side_effect=lambda: self.now))
        self.addCleanup(playback_access._grants.clear)
        self.headers = browser_headers()
        self.grant = self.issue(self.headers)

    def issue(self, headers):
        return playback_access.issue(headers, "vod", ip=IP, origin=server.SITE_URL,
                                     sources=[("https://other.example/a.m3u8", ""), (MASTER, "ref")])

    def cast(self, headers=None, slot=1, **extra):
        return playback_access.issue_cast(headers or self.headers, ip=extra.pop("ip", IP), origin=server.SITE_URL,
                                          grant=extra.pop("grant", self.grant), slot=slot, **extra)

    def open(self, token, ip=IP, **extra):
        # La TV no manda cookies, Referer ni el origen de Kinora.
        handler = Mock(headers={"Origin": GOOGLE}, _client_ip=Mock(return_value=ip))
        return playback_access.open_media(handler, {"p": token, "k": "0"}, cast=True, **extra)[1]

    def test_tv_reads_only_the_chosen_source_without_cookies(self):
        token = self.cast()
        handler = Mock(headers={}, _client_ip=Mock(return_value=IP))
        self.assertEqual(playback_access.open_media(handler, {"p": token, "k": "0"}, cast=True),
                         ((MASTER, "ref", "vod"), 200))
        self.assertEqual(playback_access.open_media(handler, {"p": token, "k": "1"}, cast=True), (None, 403))

    def test_only_the_browser_that_owns_the_playback_can_cast_it(self):
        self.assertEqual(self.cast(browser_headers()), "")
        self.assertEqual(self.cast(ip="198.51.100.4"), "")
        self.assertEqual(self.cast(slot=9), "")
        self.assertEqual(self.cast(grant="0" * 32), "")
        self.assertEqual(self.cast(grant=self.cast()), "")  # no se encadena

    def test_link_stays_on_the_first_network_of_each_family(self):
        token = self.cast()
        self.assertEqual(self.open(token), 200)
        self.assertEqual(self.open(token, "198.51.100.4"), 403)
        self.assertEqual(self.open(token, "2001:db8:1::1"), 200)
        self.assertEqual(self.open(token, "2001:db8:2::1"), 403)

    def test_link_must_be_opened_soon_and_survives_a_long_pause(self):
        late = self.cast()
        self.now += playback_access.START_SECONDS + 1
        self.assertEqual(self.open(late), 403)
        token = self.cast()  # el permiso original sin usar no impide transmitir
        self.assertEqual(self.open(token), 200)
        self.now += 50 * 60
        self.assertEqual(self.open(token), 200)
        self.now += 61 * 60
        self.assertEqual(self.open(token), 403)

    def test_each_browser_keeps_one_tv_and_permits_do_not_mix(self):
        first, second = self.cast(), self.cast()
        self.assertEqual((self.open(first), self.open(second)), (403, 200))
        self.assertEqual(self.open(self.grant), 403)
        browser = Mock(headers=self.headers, _client_ip=Mock(return_value=IP),
                       _media_origin=Mock(return_value=server.SITE_URL))
        self.assertEqual(playback_access.open_media(browser, {"p": second, "k": "0"})[1], 403)

    def test_subtitles_need_the_cast_permit(self):
        self.assertEqual(playback_access.cast_subtitle(self.cast(subtitle=77), ip=IP), 77)
        self.assertEqual(playback_access.cast_subtitle(self.grant, ip=IP), 0)


class CastHttpTests(TestCase):
    def setUp(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.addCleanup(playback_access._grants.clear)
        self.port = httpd.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.enterContext(patch.object(hls_local, "_host_ok", return_value=(True, "ok")))
        self.fetch = self.enterContext(patch.object(hls_local, "fetch_media", side_effect=self.upstream))

    @staticmethod
    def upstream(_get, url, **_kwargs):
        body, kind = (PLAYLIST, "application/vnd.apple.mpegurl") if ".m3u8" in url else (b"video", "video/mp2t")
        return Mock(status_code=200, headers={"Content-Type": kind}, url=url,
                    iter_content=lambda chunk_size=0: iter([body]))

    def request(self, method, path, headers, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response, response.read()

    def start(self, **body):
        headers = browser_headers("127.0.0.1", self.origin)
        grant = playback_access.issue(headers, "vod", ip="127.0.0.1", origin=self.origin, sources=[(MASTER, "")])
        response, raw = self.request("POST", "/api/cast/start", headers, json.dumps({"p": grant, "k": 0, **body}))
        self.assertEqual(response.status, 200, raw)
        return json.loads(raw)

    def test_the_receiver_can_follow_the_playlist_from_google(self):
        url = self.start()["url"]
        self.assertTrue(url.startswith(self.origin + "/api/cast?"))
        tv = {"Origin": GOOGLE, "Referer": GOOGLE + "/", "Sec-Fetch-Site": "cross-site", "User-Agent": "CrKey/1.56"}
        response, playlist = self.request("GET", url[len(self.origin):], tv)
        self.assertEqual((response.status, response.getheader("Access-Control-Allow-Origin")), (200, "*"))
        self.assertIsNone(response.getheader("Access-Control-Allow-Credentials"))
        segment = next(line for line in playlist.decode().splitlines() if line.startswith("/"))
        self.assertTrue(segment.startswith("/api/cast?"))
        # Nginx no añade CORS: los segmentos de la TV no se le delegan.
        response, video = self.request("GET", segment, {**tv, "X-Kinora-Accel": "1"})
        self.assertEqual((response.status, video), (200, b"video"))
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), "*")
        # Y el mismo enlace no sirve por la ruta del navegador.
        self.assertEqual(self.request("GET", segment.replace("/api/cast", "/api/hls"), tv)[0].status, 403)

    def test_preflight_and_foreign_sites(self):
        response, _ = self.request("OPTIONS", "/api/cast?p=x", {"Origin": GOOGLE})
        self.assertEqual((response.status, response.getheader("Access-Control-Allow-Origin")), (204, "*"))
        response, _ = self.request("POST", "/api/cast/start", {"Origin": "https://evil.example"}, "{}")
        self.assertEqual(response.status, 403)

    def test_bad_requests_are_rejected(self):
        headers = browser_headers("127.0.0.1", self.origin)
        for body in ("[]", "{}", '{"p":"x","k":"a"}', '{"p":"x","k":0,"sub":-1}'):
            self.assertEqual(self.request("POST", "/api/cast/start", headers, body)[0].status, 400, body)

    def test_subtitles_reach_the_tv_only_for_verified_browsers(self):
        self.assertEqual(self.start(sub=77)["subtitles"], "")
        with (patch.object(playback_access, "subtitles_allowed", return_value=True),
              patch("streams.subtitles.download_sub", return_value={"ok": True, "vtt": "WEBVTT\n"}) as download):
            url = self.start(sub=77)["subtitles"]
            response, raw = self.request("GET", url[len(self.origin):], {"Origin": GOOGLE})
        download.assert_called_once_with(77)
        self.assertEqual((response.status, raw, response.getheader("Access-Control-Allow-Origin")), (200, b"WEBVTT\n", "*"))
