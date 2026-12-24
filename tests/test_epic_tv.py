import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from email.message import Message
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import server
from streams import epic_tv, playback_access


COLUMNS = [
    {
        "columnName": "LATINOAMERICA",
        "liveAddressList": [
            {"channelCode": "espnmx", "channelName": "ESPN · México",
             "logoUrl": "/logos/espn.png", "playUrl": "https://cdn.example/espn.m3u8?tok=1",
             "webPlayable": True},
            {"channelCode": "espn3", "channelName": "ESPN 3", "logoUrl": "",
             "playUrl": "https://cinebetix.com/live/espn3.m3u8", "webPlayable": True},
            {"channelCode": "dsplus", "channelName": "DSports+ HD", "logoUrl": "",
             "playUrl": "https://cdn.example/dsports.m3u8", "webPlayable": True},
            {"channelCode": "hidden", "channelName": "Oculto",
             "playUrl": "https://cdn.example/hidden.m3u8", "webPlayable": False},
            {"channelCode": "noplay", "channelName": "Sin enlace", "webPlayable": True},
        ],
    },
    {
        "columnName": "MÉXICO",
        "liveAddressList": [
            {"channelCode": "azteca", "channelName": "Azteca Uno",
             "logoUrl": "https://cdn.example/logo.png", "playUrl": "/live/azteca.m3u8",
             "webPlayable": True},
        ],
    },
]

EVENTS = [
    {
        "id": "agenda-45017", "deporte": "Básquet", "liga": "EuroLeague",
        "local": "Beşiktaş", "visitante": "Fenerbahçe",
        "enlaces": [
            {"nombre": "DSports Plus", "canal": "DSports Plus"},
            {"nombre": "DSports +", "web": "https://tvf90.com/1.php?stream=dsportsplus"},
        ],
    },
    {"id": "agenda-sin-enlaces", "local": "A", "visitante": "B", "enlaces": []},
]


def visit_cookie(ip, origin=server.SITE_URL):
    return playback_access.document_visit_cookie(
        {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}, ip=ip, origin=origin,
    )


def media_headers(ip, origin=server.SITE_URL):
    headers = {
        "User-Agent": "Fixture Browser", "Referer": origin + "/",
        "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty",
    }
    nonce, response = playback_access.bootstrap(headers, ip=ip, secure=True, origin=origin)
    headers["Cookie"] = (
        response["Set-Cookie"].split(";", 1)[0] + "; " + visit_cookie(ip, origin).split(";", 1)[0]
    )
    headers["X-Kinora-Media"] = f"{nonce}.{sha256(nonce.encode()).hexdigest()}"
    return headers


class EpicTvTests(unittest.TestCase):
    def __reset(self):
        epic_tv._catalog_state.update(at=0.0, version=0, data=None)
        epic_tv._channels_state.update(at=0.0, columns=[])
        epic_tv._agenda_state.update(at=0.0, events=None)
        epic_tv._cookie_state.update(key=None, header="", source="", updated_at=0.0)
        epic_tv._status_state.update(
            state="", message="", source="", configured=False,
            updated_at=0.0, checked_at=0.0, last_ok_at=0.0,
        )
        server._TV_CACHE.pop("epic", None)

    def setUp(self):
        self.__reset()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.cookie_file = Path(self._tmpdir.name) / "epic_cookie.txt"
        self._env = patch.dict("os.environ", {
            "KINORA_EPIC_COOKIE_FILE": str(self.cookie_file),
            "KINORA_EPIC_COOKIE": "",
            "KINORA_EPIC_TV_COOKIE": "",
            "KINORA_EPIC_TV_ENABLED": "1",
        })
        self._env.start()
        self.addCleanup(self._env.stop)

    def tearDown(self):
        self.__reset()

    def test_catalog_groups_web_playable_channels_by_column_and_events(self):
        catalog = epic_tv.build_catalog(COLUMNS, EVENTS)
        self.assertEqual(catalog["categories"][0]["id"], "epic-eventos")
        self.assertEqual(catalog["categories"][0]["label"], "Partidos de hoy")
        event = catalog["categories"][0]["channels"][0]
        self.assertEqual(event["slug"], "epic-ev-agenda-45017")
        self.assertEqual(event["epic_slug"], "evt:agenda-45017")
        self.assertEqual(event["name"], "Beşiktaş vs Fenerbahçe")
        groups = {cat["label"]: cat for cat in catalog["categories"][1:]}
        latino = groups["LATINOAMERICA"]
        self.assertEqual([ch["name"] for ch in latino["channels"]], ["ESPN · México", "ESPN 3", "DSports+ HD"])
        first = latino["channels"][0]
        self.assertEqual(first["id"], "epic-latinoamerica-espnmx")
        self.assertEqual(first["slug"], "epic-latinoamerica-espnmx")
        self.assertEqual(first["epic_slug"], "espnmx")
        self.assertEqual(first["logo"], "https://cinebetix.com/logos/espn.png")
        self.assertEqual(first["language"], "es")
        mexico = groups["MÉXICO"]["channels"][0]
        self.assertEqual(mexico["epic_slug"], "azteca")
        self.assertEqual(mexico["logo"], "https://cdn.example/logo.png")

    def test_channel_key_normalizes_names_like_the_plugin(self):
        self.assertEqual(epic_tv._channel_key("DSports+ HD"), epic_tv._channel_key("DSports Plus"))
        self.assertEqual(epic_tv._channel_key("ESPN 3 FHD"), epic_tv._channel_key("ESPN 3"))
        self.assertEqual(epic_tv._channel_key("NBA PASS 03"), epic_tv._channel_key("NBA Pass 3"))
        self.assertNotEqual(epic_tv._channel_key("ESPN"), epic_tv._channel_key("ESPN 3"))

    def test_catalog_snapshot_requires_cookie_and_enabled_flag(self):
        with patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "", "KINORA_EPIC_TV_COOKIE": ""}):
            self.assertEqual(epic_tv.catalog_snapshot(), (0, {"categories": []}))
        with (
            patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=token", "KINORA_EPIC_TV_ENABLED": "1"}),
            patch.object(epic_tv, "_columns", return_value=COLUMNS),
            patch.object(epic_tv, "_load_events", return_value=EVENTS),
        ):
            version, catalog = epic_tv.catalog_snapshot()
        self.assertEqual(version, 1)
        self.assertEqual(catalog["categories"][0]["label"], "Partidos de hoy")
        with (
            patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=token", "KINORA_EPIC_TV_ENABLED": "0"}),
            patch.object(epic_tv, "_columns", return_value=COLUMNS),
        ):
            self.assertEqual(epic_tv.catalog_snapshot(), (0, {"categories": []}))

    def test_cookie_accepts_value_or_full_header(self):
        with patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "abc123"}):
            self.assertEqual(epic_tv.cookie(), "bx_web=abc123")
        with patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "Cookie: bx_web=abc; otras=1"}):
            self.assertEqual(epic_tv.cookie(), "bx_web=abc; otras=1")
        with patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=abc\nX: y"}):
            self.assertEqual(epic_tv.cookie(), "")

    def test_app_and_stream_headers_look_like_a_browser(self):
        with patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=token"}):
            headers = epic_tv._app_headers(json_body=True)
            stream = epic_tv._stream_headers("https://cinebetix.com/live/espn3.m3u8")
        for value in (headers, stream):
            self.assertEqual(value["Accept-Language"], "es-MX,es;q=0.9,en;q=0.8")
            self.assertEqual(value["Sec-Fetch-Dest"], "empty")
            self.assertEqual(value["Sec-Fetch-Mode"], "cors")
            self.assertEqual(value["Sec-Fetch-Site"], "same-origin")
        self.assertEqual(headers["Cookie"], "bx_web=token")
        self.assertEqual(stream["Cookie"], "bx_web=token")

    def test_resolve_channel_sends_cookie_only_to_cinebetix(self):
        with (
            patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=token"}),
            patch.object(epic_tv, "_columns", return_value=COLUMNS),
            patch.object(epic_tv, "_host_ok", return_value=(True, "ok")),
            patch.object(epic_tv, "_playable", side_effect=lambda session, url, headers: url),
        ):
            external = epic_tv.resolve("espnmx")
            internal = epic_tv.resolve("espn3")
            relative = epic_tv.resolve("azteca")
        self.assertEqual(external["url"], "https://cdn.example/espn.m3u8?tok=1")
        self.assertNotIn("Cookie", external["headers"])
        self.assertEqual(internal["url"], "https://cinebetix.com/live/espn3.m3u8")
        self.assertEqual(internal["headers"]["Cookie"], "bx_web=token")
        self.assertEqual(internal["headers"]["Referer"], "https://cinebetix.com/")
        self.assertEqual(relative["url"], "https://cinebetix.com/live/azteca.m3u8")
        self.assertEqual(relative["headers"]["Cookie"], "bx_web=token")

    def test_resolve_returns_none_when_validation_fails_or_cookie_missing(self):
        with (
            patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=token"}),
            patch.object(epic_tv, "_columns", return_value=COLUMNS),
            patch.object(epic_tv, "_host_ok", return_value=(True, "ok")),
            patch.object(epic_tv, "_playable", return_value=""),
        ):
            self.assertIsNone(epic_tv.resolve("espnmx"))
        with patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "", "KINORA_EPIC_TV_COOKIE": ""}):
            self.assertIsNone(epic_tv.resolve("espnmx"))

    def test_resolve_event_matches_channel_name_from_agenda(self):
        with (
            patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=token"}),
            patch.object(epic_tv, "_columns", return_value=COLUMNS),
            patch.object(epic_tv, "_load_events", return_value=EVENTS),
            patch.object(epic_tv, "_host_ok", return_value=(True, "ok")),
            patch.object(epic_tv, "_playable", side_effect=lambda session, url, headers: url),
        ):
            resolved = epic_tv.resolve("evt:agenda-45017")
            missing = epic_tv.resolve("evt:agenda-sin-enlaces")
        self.assertEqual(resolved["url"], "https://cdn.example/dsports.m3u8")
        self.assertIsNone(missing)

    def test_leftover_channels_survive_an_api_failure(self):
        epic_tv._channels_state.update(at=0.0, columns=COLUMNS)
        with (
            patch.dict("os.environ", {"KINORA_EPIC_COOKIE": "bx_web=token"}),
            patch.object(epic_tv, "_api_json_result", return_value=(200, {"success": False})),
        ):
            self.assertEqual(epic_tv._columns(ttl=0), COLUMNS)
            self.assertEqual(epic_tv.status()["state"], "expired")

    def test_cookie_file_hot_reload_clears_caches_without_restart(self):
        self.cookie_file.write_text("Cookie: bx_web=token-uno\n", encoding="utf-8")
        with (
            patch.object(
                epic_tv, "_api_json_result", return_value=(200, {"data": {"liveColumnList": COLUMNS}}),
            ),
            patch.object(epic_tv, "_load_events", return_value=EVENTS),
        ):
            self.assertEqual(epic_tv.cookie(), "bx_web=token-uno")
            self.assertEqual(epic_tv._columns(ttl=0), COLUMNS)
            version, catalog = epic_tv.catalog_snapshot()
            self.assertEqual(catalog["categories"][0]["label"], "Partidos de hoy")
            self.assertEqual(epic_tv.status()["state"], "ok")
            self.assertEqual(epic_tv.status()["source"], "file")

        self.cookie_file.write_text("bx_web=token-dos-mas-largo", encoding="utf-8")
        with (
            patch.object(
                epic_tv, "_api_json_result", return_value=(200, {"data": {"liveColumnList": COLUMNS}}),
            ) as api,
            patch.object(epic_tv, "_load_events", return_value=EVENTS),
        ):
            self.assertEqual(epic_tv.cookie(), "bx_web=token-dos-mas-largo")
            self.assertEqual(epic_tv._channels_state["columns"], [])
            self.assertIsNone(epic_tv._catalog_state["data"])
            self.assertEqual(epic_tv._columns(ttl=0), COLUMNS)
            new_version, _ = epic_tv.catalog_snapshot()
            self.assertEqual(new_version, version + 1)
            self.assertEqual(epic_tv.status()["state"], "ok")
        api.assert_called_once_with("POST", "/api/channels", {})

    def test_expired_cookie_warns_once_and_recovers_after_file_update(self):
        self.cookie_file.write_text("cookie-vieja", encoding="utf-8")
        logs = io.StringIO()
        with (
            patch.object(epic_tv, "_api_json_result", return_value=(401, {"success": False})),
            redirect_stdout(logs),
        ):
            self.assertEqual(epic_tv._columns(ttl=0), [])
            self.assertEqual(epic_tv._columns(ttl=0), [])
            state = epic_tv.status()
        self.assertEqual(state["state"], "expired")
        self.assertIn("HTTP 401", state["message"])
        self.assertTrue(state["configured"])
        self.assertEqual(logs.getvalue().count("AVISO: cookie bx_web vencida"), 1)
        self.assertNotIn("cookie-vieja", logs.getvalue())

        self.cookie_file.write_text("cookie-nueva", encoding="utf-8")
        recovery_logs = io.StringIO()
        with (
            patch.object(
                epic_tv, "_api_json_result", return_value=(200, {"data": {"liveColumnList": COLUMNS}}),
            ),
            redirect_stdout(recovery_logs),
        ):
            self.assertEqual(epic_tv._columns(ttl=0), COLUMNS)
            self.assertEqual(epic_tv.status()["state"], "ok")
        self.assertIn("cookie recargada", recovery_logs.getvalue())
        self.assertIn("cookie bx_web válida", recovery_logs.getvalue())
        self.assertNotIn("cookie-nueva", recovery_logs.getvalue())

    def test_missing_cookie_status_warns_once_without_exposing_value(self):
        logs = io.StringIO()
        with redirect_stdout(logs):
            state = epic_tv.status()
            self.assertEqual(epic_tv.cookie(), "")
            self.assertEqual(epic_tv.status()["state"], "missing")
        self.assertFalse(state["configured"])
        self.assertEqual(state["state"], "missing")
        self.assertIn("falta cookie bx_web", logs.getvalue())
        self.assertEqual(logs.getvalue().count("AVISO: falta cookie"), 1)
        self.assertIn(str(self.cookie_file), state["file"])

    def test_server_catalog_exposes_epic_channel_as_playable_without_leaking_slug(self):
        catalog = epic_tv.build_catalog(COLUMNS, EVENTS)
        with (
            patch.dict("os.environ", {
                "KINORA_EPIC_TV_ENABLED": "1", "KINORA_EPIC_COOKIE": "bx_web=token",
            }),
            patch("streams.epic_tv.catalog_snapshot", return_value=(7, catalog)),
        ):
            cats = server._tv_catalog("epic")
            rows = [channel for cat in cats for channel in cat["channels"]]
            self.assertIn("evt:agenda-45017", [row["epic_slug"] for row in rows if row["categoryId"] == "partidos"])
            found = next(channel for channel in rows if channel["id"] == "epic-latinoamerica-espnmx")
            self.assertEqual(found["epic_slug"], "espnmx")
            self.assertEqual(server._tv_find("epic-latinoamerica-espnmx")["id"], found["id"])
            public = server._public_tv_catalog("es")
            row = next(
                channel for cat in public["categories"] for channel in cat["channels"]
                if channel["id"] == "epic-latinoamerica-espnmx"
            )
        self.assertTrue(row["playable"])
        self.assertNotIn("epic_slug", row)

    def test_tv_play_endpoint_uses_epic_resolver_and_keeps_stream_headers(self):
        ip, origin = "192.0.2.31", server.SITE_URL
        source = "https://cinebetix.com/live/espnmx.m3u8?token=fixture"
        stream_headers = {"Cookie": "bx_web=token", "Referer": "https://cinebetix.com/",
                          "User-Agent": epic_tv._UA}
        catalog = epic_tv.build_catalog(COLUMNS, EVENTS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "dist"
            root.mkdir()
            handler = object.__new__(server.Handler)
            handler.directory = str(root)
            handler.path = "/api/tv/play?channel=epic-latinoamerica-espnmx"
            handler.headers = Message()
            handler.send_response = Mock()
            handler.send_header = Mock()
            handler.send_error = Mock()
            handler.end_headers = Mock()
            handler.client_address = (ip, 5300)
            handler._session_user = Mock(return_value={"id": "fixture"})
            handler._turnstile_error = Mock(return_value=None)
            handler.send_json = Mock()
            headers = media_headers(ip, origin)
            handler.headers = {"Host": urlsplit(origin).netloc, **headers}
            with (
                patch.dict("os.environ", {
                    "KINORA_EPIC_TV_ENABLED": "1", "KINORA_EPIC_COOKIE": "bx_web=token",
                    "KINORA_MEDIA_STREAM_RACE": "0",
                }),
                patch.object(server, "_RL", server._RateLimiter()),
                patch.object(server, "_MEDIA_HOURLY", server._RateLimiter()),
                patch("streams.epic_tv.catalog_snapshot", return_value=(1, catalog)),
                patch("streams.epic_tv.resolve", return_value={
                    "url": source, "ref": "", "headers": stream_headers,
                }) as resolve,
                patch("streams.playback_access.issue", return_value="grant") as issue,
            ):
                handler.do_GET()
        resolve.assert_called_once_with("espnmx")
        self.assertEqual(issue.call_args.kwargs["sources"], [(source, "", stream_headers, False)])
        self.assertEqual(handler.send_json.call_args.args, (200, {
            "ok": True,
            "streams": [{"proxy_url": "/api/hls?p=grant&k=0", "type": "hls", "direct": False}],
        }))


if __name__ == "__main__":
    unittest.main()
