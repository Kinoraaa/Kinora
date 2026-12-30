"""Redecanais (portugués): token, sobre, decoder, catálogo, episodios y registro."""
import base64
import json
import unittest
from unittest.mock import patch

from streams import registry
from streams.providers import redecanais
from streams.title_match import TitleVariants

MOVIE_CATALOG = (
    '<b>Matrix</b><br />\n'
    'Matrix (Dublado) - 1999 - 1080p - <a href="/matrix-dublado-1999-1080p_2ceb232dc.html" target="_blank"><b>Assistir</b></a><br />\n'
    'Matrix (Legendado) - 1999 - 1080p - <a href="/matrix-legendado-1999-1080p_aaaaaaaaa.html" target="_blank"><b>Assistir</b></a><br />\n'
    'Matrix Reloaded (Dublado) - 2003 - 1080p - <a href="/matrix-reloaded-dublado-2003-1080p_6bb481e56.html" target="_blank"><b>Assistir</b></a><br />\n'
    'Matrix (Nacional) - 1999 - 720p - <a href="/matrix-nacional-1999-720p_bbbbbbbbb.html" target="_blank"><b>Assistir</b></a><br />\n'
    'Outro Filme (Dublado) - 2020 - 1080p - <a href="/outro-filme-dublado-2020-1080p_ccccccccc.html" target="_blank"><b>Assistir</b></a><br />\n'
)

TV_CATALOG = (
    '<b>Series</b><br />\n'
    'Breaking Bad (Dublado / Legendado) - <b><a href="/browse-breaking-bad-videos-1-date.html" target="_blank">Acessar</a></b><br />\n'
    'Outra Serie (Legendado) - <b><a href="/browse-outra-serie-videos-1-date.html" target="_blank">Acessar</a></b><br />\n'
)

BROWSE_PAGE = (
    '<a href="/browse-breaking-bad-videos-1-date.html">Data</a>'
    '<a href="/breaking-bad-1a-temporada-episodio-01-piloto-video_e61f7fad3.html" target="_blank"><strong>Dublado</strong></a>'
    ' / <a href="/musicvideo.php?vid=63de7bce8" target="_blank"><strong>Legendado</strong></a><br />'
    '<a href="/breaking-bad-1a-temporada-episodio-02-ressurreicao-video_8a0d7dbb9.html" target="_blank"><strong>Dublado</strong></a><br />'
    '<a href="/breaking-bad-2a-temporada-episodio-01-0737-video_26380dbe7.html" target="_blank"><strong>Dublado</strong></a><br />'
)

MOVIE_PAGE = '<iframe src="/embed.php?vid=2ceb232dc"></iframe>'
TV_PAGE = '<iframe src="/embed.php?vid=e61f7fad3"></iframe>'
PLAYER_PATH = "/player3/server.php?categoria=vod&server=RCFServer3&subfolder=ondemand&vid=MTRX"
TV_PLAYER_PATH = "/player3/server.php?categoria=vod&server=RCServer05&subfolder=ondemand&vid=BBT01EP01"
EMBED_PAGE = '<iframe src="%s"></iframe>' % PLAYER_PATH.replace("&", "&amp;")
TV_EMBED_PAGE = '<iframe src="%s"></iframe>' % TV_PLAYER_PATH.replace("&", "&amp;")

VOD = "//host.null-null.shop/tos-alisg-avt-0068/proxy?container=videos&url=https://neosoro.gq/V/RCFServer3/ondemand/MTRX.mp4?sv=1&ip=1.2.3.4"
VOD_URL = "https:" + VOD
VARIANT_NORMAL = "//host.null-null.shop/tos-alisg-avt-0068/proxy?container=videos&url=https://neosoro.gq/V/RCFServer3/ondemand/MTRX.mp4?sv=1&cc=y"
VARIANT_NORMAL_URL = "https:" + VARIANT_NORMAL
PAYLOAD = {
    "v": 2,
    "vod": VOD,
    "variants": [
        {"id": "normal", "url": VARIANT_NORMAL},
        {"id": "direct-normal", "url": VARIANT_NORMAL},
    ],
}


class _Response:
    def __init__(self, status_code=200, text="", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data
        self.headers = {}

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json


class _Session:
    def __init__(self, routes):
        self.routes = routes
        self.gets = []
        self.posts = []
        self.closed = False

    def _route(self, url, headers, data=None):
        value = self.routes.get(url)
        if value is None:
            return _Response(200, "")
        if callable(value):
            return value(url, headers, data)
        return value

    def get(self, url, headers=None, timeout=None, **kwargs):
        self.gets.append({"url": url, "headers": headers or {}})
        return self._route(url, headers or {})

    def post(self, url, data=None, headers=None, timeout=None, **kwargs):
        self.posts.append({"url": url, "data": data, "headers": headers or {}})
        return self._route(url, headers or {}, data)

    def close(self):
        self.closed = True


def _envelope(inner, key=42):
    raw = json.dumps(inner).encode("utf-8")[::-1]
    data = bytes(byte ^ key for byte in raw)
    return {"rcEnvelope": 1, "key": key, "data": base64.b64encode(data).decode()}


def _decoder_response(payloads):
    left = ""
    for i, payload in enumerate(payloads):
        inner = json.dumps(payload, separators=(",", ":"))
        literal = json.dumps(inner)[1:-1]
        left += 'const VIDEO_URL_POST_BASE64_%d = "%s";' % (i, literal)
    codes = ",".join(str(ord(ch)) for ch in left)
    js = "var c=[" + codes + "];" + left
    return base64.b64encode(js.encode("utf-8")).decode()


def _full_routes(*, is_tv=False, forms_status=200, page=None):
    routes = {
        "https://redecanais.id/final_mapafilmes.txt": _Response(200, MOVIE_CATALOG),
        "https://redecanais.id/final_mapa.txt": _Response(200, TV_CATALOG),
        "https://redecanais.id/matrix-dublado-1999-1080p_2ceb232dc.html": _Response(200, MOVIE_PAGE),
        "https://redecanais.id/browse-breaking-bad-videos-1-date.html": _Response(200, BROWSE_PAGE),
        "https://redecanais.id/breaking-bad-1a-temporada-episodio-01-piloto-video_e61f7fad3.html": _Response(200, TV_PAGE),
        "https://redecanais.id/embed.php?vid=2ceb232dc": _Response(200, EMBED_PAGE),
        "https://redecanais.id/embed.php?vid=e61f7fad3": _Response(200, TV_EMBED_PAGE),
        "https://redecanais.id" + PLAYER_PATH: _Response(200, "<html>player</html>"),
        "https://redecanais.id" + TV_PLAYER_PATH: _Response(200, "<html>player</html>"),
        "https://redecanais.id/player3/serverforms.api": _Response(
            forms_status,
            json_data=_envelope({"b83e14d9": "r5_test"}),
        ),
        "https://redecanais.id/player3/rc-player/player/dist/jquery.videojs.4.5.2.api": _Response(
            200, text=_decoder_response([PAYLOAD])
        ),
    }
    if page is not None:
        routes.update(page)
    return routes


class RedecanaisTokenTests(unittest.TestCase):
    def test_token_roundtrip_uses_reversible_table_and_random_key(self):
        payload = '{"8f1c3a":3,"71b8d2":"RCFServer3","0a6d84":"MTRX"}'
        token = redecanais._make_token(payload)
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        self.assertEqual(raw[0], redecanais._TOKEN_VERSION)
        key = raw[1:17]
        plain = bytes(
            byte ^ redecanais._TOKEN_TABLE[j % 256] ^ key[j % 16]
            for j, byte in enumerate(raw[17:])
        )
        self.assertEqual(plain.decode("utf-8"), payload)
        other = base64.urlsafe_b64decode(redecanais._make_token(payload) + "==")
        self.assertNotEqual(other[1:17], key)

    def test_form_carries_token_and_random_nonce(self):
        form = redecanais._make_form("RCFServer3", "ondemand", "MTRX", "2ceb232dc", PLAYER_PATH, ts="1700000000000")
        params = dict(part.split("=", 1) for part in form.split("&"))
        self.assertIn("3c91e7a4", params)
        self.assertIn("7e3a91", params)
        self.assertEqual(params["rc_delivery"], "1")
        self.assertEqual(params["rc_release"], "1.6.1")
        self.assertEqual(params["cache"], "false")
        nonce = base64.urlsafe_b64decode(params["7e3a91"] + "==")
        self.assertEqual(len(nonce), 36)


class RedecanaisDecodeTests(unittest.TestCase):
    def test_decode_envelope(self):
        inner = {"b83e14d9": "r5_abc", "rc43": 1}
        self.assertEqual(redecanais._decode_envelope(_envelope(inner, key=200)), inner)
        self.assertIsNone(redecanais._decode_envelope({"key": "x", "data": "zz"}))
        self.assertIsNone(redecanais._decode_envelope(None))

    def test_decode_decoder_reads_vod_and_variants(self):
        payloads = redecanais._decode_decoder(_decoder_response([PAYLOAD, {"v": 2, "vod": "//other/x"}]))
        self.assertEqual(len(payloads), 2)
        self.assertEqual(payloads[0]["vod"], VOD)
        self.assertEqual(payloads[1]["vod"], "//other/x")

    def test_direct_urls_adds_https_and_dedupes(self):
        urls = redecanais._direct_urls([PAYLOAD])
        self.assertEqual(urls, [VOD_URL, VARIANT_NORMAL_URL])

    def test_bad_decoder_response_returns_empty(self):
        self.assertEqual(redecanais._decode_decoder("not-base64!!"), [])


class RedecanaisCatalogTests(unittest.TestCase):
    def test_parse_movie_catalog_marks_dubbed_and_year(self):
        entries = redecanais._parse_catalog(MOVIE_CATALOG, is_tv=False)
        self.assertEqual(len(entries), 5)
        matrix = [e for e in entries if e["base"] == "matrix"]
        self.assertEqual(len(matrix), 3)
        self.assertTrue(any(e["dubbed"] and e["year"] == 1999 for e in matrix))
        self.assertFalse(any(e["dubbed"] for e in matrix if "Legendado" in e["title"]))

    def test_match_prefers_dubbed_and_year(self):
        entries = redecanais._parse_catalog(MOVIE_CATALOG, is_tv=False)
        entry = redecanais._match_entry(entries, ["Matrix"], year=1999)
        self.assertEqual(entry["url"], "/matrix-dublado-1999-1080p_2ceb232dc.html")
        self.assertTrue(entry["dubbed"])
        self.assertIsNone(redecanais._match_entry(entries, ["Matrix"], year=1995))
        self.assertEqual(
            redecanais._match_entry(entries, ["Matrix Reloaded"], year=2003)["url"],
            "/matrix-reloaded-dublado-2003-1080p_6bb481e56.html",
        )

    def test_series_without_subtitled_version_use_the_plain_link(self):
        page = (
            '<a href="/1923-1a-temporada-episodio-01-legendado_a.html">Assistir</a>'
            '<a href="/1923-1a-temporada-episodio-01-1923_ff85ca16f.html" rel="x">Assistir</a>'
        )
        wanted = "/1923-1a-temporada-episodio-01-1923_ff85ca16f.html"
        self.assertEqual(redecanais._episode_href(page, 1, 1, True), wanted)
        self.assertEqual(redecanais._episode_href(page, 1, 1), "")
        self.assertTrue(redecanais._only_dubbed("1923 (Dublado)"))
        self.assertFalse(redecanais._only_dubbed("Euphoria (Dublado / Legendado)"))
        self.assertFalse(redecanais._only_dubbed("A Madrasta (2026) (Original)"))

    def test_year_is_never_taken_from_the_name(self):
        line = '%s - <a href="/%s">x</a>'
        entries = redecanais._parse_catalog("\n".join([
            line % ("1923 (Dublado)", "browse-1923-videos-1-date.html"),
            line % ("Shaman King (Dublado)", "browse-sk-videos-1-date.html"),
            line % ("Shaman King (2021) (Dublado)", "browse-sk21-videos-1-date.html"),
            line % ("One Piece (Dublado / Legendado)", "browse-op-videos-1-date.html"),
            line % ("One Piece: A S\u00e9rie (Dublado)", "browse-opl-videos-1-date.html"),
        ]), is_tv=True)

        def pick(year, *titles):
            found = redecanais._match_entry(entries, list(titles), year=year)
            return found and found["url"]

        self.assertEqual(pick(2022, "1923"), "/browse-1923-videos-1-date.html")
        self.assertEqual(pick(2021, "Shaman King"), "/browse-sk21-videos-1-date.html")
        self.assertEqual(pick(2001, "Shaman King"), "/browse-sk-videos-1-date.html")
        self.assertEqual(pick(1999, "One Piece"), "/browse-op-videos-1-date.html")
        self.assertEqual(pick(2023, "One Piece", "One Piece: A S\u00e9rie"), "/browse-opl-videos-1-date.html")
        movies = redecanais._parse_catalog("\n".join([
            line % ("A Coisa (Dublado) 1985 - 1080p", "a.html"),
            line % ("Bleach (Dublado) - Filme 01 - 2006 - 1080p", "b.html"),
        ]), is_tv=False)
        self.assertEqual([(e["base"], e["year"]) for e in movies][0], ("a coisa", 1985))
        self.assertIsNone(redecanais._match_entry(movies, ["Bleach"], year=2006))

    def test_series_catalog_only_keeps_browse_entries(self):
        entries = redecanais._parse_catalog(TV_CATALOG, is_tv=True)
        entry = redecanais._match_entry(entries, ["Breaking Bad"], year=2008)
        self.assertEqual(entry["url"], "/browse-breaking-bad-videos-1-date.html")
        self.assertTrue(entry["dubbed"])
        self.assertIsNone(redecanais._match_entry(entries, ["Outra Serie"], year=2008))

    def test_episode_href_uses_only_dubbed_link(self):
        self.assertEqual(
            redecanais._episode_href(BROWSE_PAGE, 1, 1),
            "/breaking-bad-1a-temporada-episodio-01-piloto-video_e61f7fad3.html",
        )
        self.assertEqual(
            redecanais._episode_href(BROWSE_PAGE, 2, 1),
            "/breaking-bad-2a-temporada-episodio-01-0737-video_26380dbe7.html",
        )
        self.assertEqual(redecanais._episode_href(BROWSE_PAGE, 1, 5), "")
        self.assertEqual(redecanais._episode_href(BROWSE_PAGE, 1, 2), "/breaking-bad-1a-temporada-episodio-02-ressurreicao-video_8a0d7dbb9.html")


class RedecanaisResolveTests(unittest.TestCase):
    def setUp(self):
        redecanais._catalog_cache.clear()

    def _resolve_movie(self, routes, titles=None):
        session = _Session(routes)
        if titles is None:
            titles = TitleVariants(["Matrix"], year=1999)
        with (
            patch.object(redecanais.http_client, "session", return_value=session),
            patch.object(redecanais, "titles_for", return_value=titles),
        ):
            out = redecanais.RedecanaisProvider().resolve_movie("603")
        return out, session

    def test_resolve_movie_returns_dubbed_mp4_with_sw_headers(self):
        out, session = self._resolve_movie(_full_routes())
        self.assertIsNone(out["error"])
        self.assertEqual(out["provider"], "redecanais")
        self.assertEqual(out["stream_url"], VOD_URL)
        self.assertEqual(out["stream_type"], "mp4")
        self.assertEqual(out["candidates"], [VOD_URL, VARIANT_NORMAL_URL])
        self.assertEqual(out["audio"], "pt-BR")
        self.assertEqual(out["audio_label"], "Dublado")
        self.assertEqual(out["ref_url"], "https://redecanais.id/")
        self.assertEqual(out["stream_headers"], redecanais._SW_HEADERS)
        forms = [p for p in session.posts if p["url"].endswith("/serverforms.api")]
        decoder = [p for p in session.posts if p["url"].endswith(".api") and "serverforms" not in p["url"]]
        self.assertEqual(len(forms), 1)
        self.assertEqual(len(decoder), 1)
        for post in forms + decoder:
            self.assertEqual(post["headers"]["x-requested-with"], "RC-Site-Requests")
            self.assertEqual(post["headers"]["h31ffadrg3bb7"], "h31ffadrg3fj345a")
            self.assertEqual(post["headers"]["referer"], "https://redecanais.id" + PLAYER_PATH)
        self.assertIn("3c91e7a4=", forms[0]["data"])
        self.assertIn("rctoken=r5_test", decoder[0]["data"])
        self.assertIn("7e3a91=", decoder[0]["data"])
        self.assertTrue(session.closed)
        warm = [g["url"] for g in session.gets if "serverforms.api?" in g["url"]]
        self.assertEqual(len(warm), 4)

    def test_resolve_tv_uses_browse_page_and_dubbed_episode(self):
        session = _Session(_full_routes(is_tv=True))
        with (
            patch.object(redecanais.http_client, "session", return_value=session),
            patch.object(redecanais, "titles_for", return_value=TitleVariants(["Breaking Bad"], year=2008)),
        ):
            out = redecanais.RedecanaisProvider().resolve_tv("1396", 1, 1)
        self.assertIsNone(out["error"])
        self.assertEqual(out["stream_url"], VOD_URL)
        self.assertEqual(out["audio"], "pt-BR")
        urls = [g["url"] for g in session.gets]
        self.assertIn("https://redecanais.id/browse-breaking-bad-videos-1-date.html", urls)
        self.assertIn(
            "https://redecanais.id/breaking-bad-1a-temporada-episodio-01-piloto-video_e61f7fad3.html",
            urls,
        )
        self.assertIn("https://redecanais.id/embed.php?vid=e61f7fad3", urls)

    def test_non_numeric_id_needs_tmdb(self):
        out = redecanais.RedecanaisProvider().resolve_movie("tt0133093")
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "redecanais_needs_tmdb")

    def test_missing_titles_needs_title(self):
        out, _session = self._resolve_movie(_full_routes(), titles=TitleVariants())
        self.assertEqual(out["error"], "redecanais_needs_title")

    def test_legendado_only_title_is_rejected(self):
        catalog = 'Matrix (Legendado) - 1999 - 1080p - <a href="/matrix-legendado-1999-1080p_aaaaaaaaa.html"><b>Assistir</b></a><br />\n'
        out, _session = self._resolve_movie({"https://redecanais.id/final_mapafilmes.txt": _Response(200, catalog)})
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "redecanais_no_dub")

    def test_unknown_title_is_not_found(self):
        out, _session = self._resolve_movie(
            _full_routes(),
            titles=TitleVariants(["Titulo Inexistente"], year=1999),
        )
        self.assertEqual(out["error"], "redecanais_not_found")

    def test_forms_521_maps_to_forms_http_error(self):
        out, _session = self._resolve_movie(_full_routes(forms_status=521))
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "redecanais_forms_http_521")

    def test_missing_episode_is_not_found(self):
        session = _Session(_full_routes(is_tv=True))
        with (
            patch.object(redecanais.http_client, "session", return_value=session),
            patch.object(redecanais, "titles_for", return_value=TitleVariants(["Breaking Bad"], year=2008)),
        ):
            out = redecanais.RedecanaisProvider().resolve_tv("1396", 9, 9)
        self.assertIsNone(out["stream_url"])
        self.assertEqual(out["error"], "redecanais_not_found")

    def test_catalog_is_cached_between_resolves(self):
        routes = _full_routes()
        session = _Session(routes)
        with (
            patch.object(redecanais.http_client, "session", return_value=session),
            patch.object(redecanais, "titles_for", return_value=TitleVariants(["Matrix"], year=1999)),
        ):
            redecanais.RedecanaisProvider().resolve_movie("603")
            redecanais.RedecanaisProvider().resolve_movie("603")
        catalog_calls = [g for g in session.gets if g["url"].endswith("final_mapafilmes.txt")]
        self.assertEqual(len(catalog_calls), 1)


class RedecanaisRegistryTests(unittest.TestCase):
    def test_provider_is_registered_in_the_portuguese_chain(self):
        self.assertEqual(redecanais.RedecanaisProvider.langs, ("pt-BR",))
        self.assertEqual(registry.get_provider("redecanais").name, "redecanais")
        chain = registry.chain_for_lang("pt-BR")
        self.assertIn("redecanais", chain)
        self.assertLess(chain.index("pobreflix"), chain.index("redecanais"))
        self.assertLess(chain.index("redecanais"), chain.index("pomfy"))
        self.assertEqual(registry.chain_for_lang("pt-BR")[0], "brflix")
        self.assertEqual(registry.normalize_source("redecanais"), "redecanais")
        self.assertEqual(registry.normalize_source("redecanais.id"), "redecanais")
        self.assertEqual(registry._ids_for_provider("redecanais", "603", None), ["603"])
        self.assertIn("redecanais", registry._ID_BASED_PROVIDERS)


if __name__ == "__main__":
    unittest.main()
