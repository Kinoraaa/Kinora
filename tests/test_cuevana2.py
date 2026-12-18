import json
from unittest import TestCase
from unittest.mock import patch

from streams import cancel
from streams.providers import cuevana2, smartpelis


def _page(props):
    return '<script id="__NEXT_DATA__" type="application/json">%s</script>' % json.dumps(
        {"props": {"pageProps": props}})


_SEARCH = _page({"results": {"data": [
    {"TMDbId": "37858", "url": {"slug": "series/37858/otra"}, "slug": {"name": "otra"}},
    {"TMDbId": "343835", "url": {"slug": "series/343835/expediente-linares"},
     "slug": {"name": "expediente-linares"}},
]}})
_EPISODE = _page({
    "serie": {"TMDbId": "343835"},
    "episode": {"players": {
        "latino": [],
        "spanish": [
            {"cyberlocker": "doodstream", "result": "https://player.cuevana2.lat/player.php?h=dood"},
            {"cyberlocker": "streamwish", "result": "https://player.cuevana2.lat/player.php?h=wish"},
        ],
        "english": [],
    }},
})


class Cuevana2Tests(TestCase):
    def _provider(self, pages):
        prov = cuevana2.Cuevana2Provider()
        prov.titles = lambda *a, **k: ["Expediente Linares"]
        prov._fetch = lambda url, ref="": pages.get(url.split("?q=")[0] if "?q=" in url else url, "")
        return prov

    def test_matches_by_tmdb_id_and_uses_the_audio_group_in_hoster_order(self):
        pages = {
            "https://www.cuevana2.lat/search": _SEARCH,
            "https://www.cuevana2.lat/episodio/expediente-linares-1x1": _EPISODE,
            "https://player.cuevana2.lat/player.php?h=wish":
                '<script>location.href="https://hglink.to/e/abc123"</script>'
                '<img src="https://mc.yandex.ru/watch/1">',
        }
        prov = self._provider(pages)
        resolved = []
        with patch.object(cuevana2, "resolve_hoster_url",
                          side_effect=lambda url, referer="": resolved.append(url) or ["https://cdn/m.m3u8"]):
            token = cancel.audio_language.set("es-ES")
            try:
                result = prov.resolve_tv("343835", 1, 1)
            finally:
                cancel.audio_language.reset(token)
        self.assertEqual(result["stream_url"], "https://cdn/m.m3u8")
        self.assertEqual(resolved[0], "https://hglink.to/e/abc123")

    def test_missing_language_and_unknown_title(self):
        pages = {
            "https://www.cuevana2.lat/search": _SEARCH,
            "https://www.cuevana2.lat/episodio/expediente-linares-1x1": _EPISODE,
        }
        prov = self._provider(pages)
        token = cancel.audio_language.set("es-MX")
        try:
            self.assertEqual(prov.resolve_tv("343835", 1, 1)["error"], "cuevana2_no_lang")
            self.assertEqual(prov.resolve_tv("999", 1, 1)["error"], "not_in_catalog")
        finally:
            cancel.audio_language.reset(token)
        # Francés no tiene grupo: no debe caer al latino ni al castellano.
        token = cancel.audio_language.set("fr")
        try:
            self.assertEqual(prov.resolve_tv("343835", 1, 1)["error"], "cuevana2_no_lang")
        finally:
            cancel.audio_language.reset(token)

    def test_hoster_url_skips_trackers_and_own_domain(self):
        html = ('<a href="https://player.cuevana2.lat/e/x"></a>'
                '<script src="https://cvt-s1.adangle.online/o?x"></script>'
                '<iframe src="https://voe.sx/e/33vrksqdiacm"></iframe>')
        self.assertEqual(cuevana2._hoster_url(html), "https://voe.sx/e/33vrksqdiacm")


class SmartPelisFallbackTests(TestCase):
    def test_blocked_search_falls_back_to_the_validated_series_slug(self):
        pages = {"https://smartpelis.tv/serie/la-que-se-avecina/":
                 '<a href="https://smartpelis.tv/capitulo/la-que-se-avecina-temporada-1-capitulo-1/">'}
        fetch = lambda url, ref="": pages.get(url, "")
        self.assertEqual(smartpelis._find_series(fetch, ["La que se avecina"]),
                         "https://smartpelis.tv/serie/la-que-se-avecina/")
        self.assertIsNone(smartpelis._find_series(fetch, ["Aquí no hay quien viva"]))

    def test_castilian_requests_only_for_spanish_originals(self):
        prov = smartpelis.SmartPelisProvider()
        token = cancel.audio_language.set("es-ES")
        try:
            with patch.object(smartpelis, "details", return_value={"original_language": "en"}):
                self.assertEqual(prov.resolve_tv("1", 1, 1)["error"], "smartpelis_latino_only")
        finally:
            cancel.audio_language.reset(token)

    def test_other_languages_get_nothing(self):
        prov = smartpelis.SmartPelisProvider()
        token = cancel.audio_language.set("de")
        try:
            self.assertEqual(prov.resolve_tv("1", 1, 1)["error"], "smartpelis_latino_only")
        finally:
            cancel.audio_language.reset(token)
