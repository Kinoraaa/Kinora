"""Mirrors de Cuevana: cuevana3.is (provider `cuevana`) y cuevana3.eu (`cuevana3`)."""
import json
from unittest import TestCase
from unittest.mock import patch

from streams import cancel, registry
from streams.providers import cuevana, cuevana2
from streams.title_match import TitleVariants


def _next(props):
    return '<script id="__NEXT_DATA__" type="application/json">%s</script>' % json.dumps(
        {"props": {"pageProps": props}})


_FICHA = """
<h1 class="Title">Deadpool &amp; Wolverine</h1><span>7.7</span><span>2024</span>
<ul class="TPlayerNv">
 <li><img src="/static/img/latino.png"><ul>
   <li data-tr="https://streamtape.com/e/lat2"></li>
   <li data-tr="https://streamwish.to/e/lat1"></li>
 </ul></li>
 <li><img src="/static/img/english.png"><ul>
   <li data-video="https://voe.sx/e/sub1"></li>
 </ul></li>
 <li><img src="/static/img/spanish.png"><ul>
   <li data-tr="//vidhidepro.com/v/esp1"></li>
 </ul></li>
</ul>
<footer>2026</footer>
"""


def _lang(code):
    return cancel.audio_language.set(code)


class CuevanaIsTests(TestCase):
    def test_groups_embeds_by_language_header(self):
        groups = cuevana._embeds_by_group(_FICHA)
        self.assertEqual(groups["latino"], ["https://streamtape.com/e/lat2", "https://streamwish.to/e/lat1"])
        self.assertEqual(groups["english"], ["https://voe.sx/e/sub1"])
        self.assertEqual(groups["spanish"], ["https://vidhidepro.com/v/esp1"])

    def test_ficha_check_uses_h1_and_year(self):
        right = TitleVariants(["Deadpool & Wolverine", "Deadpool y Lobezno"])
        right.year = 2024
        self.assertTrue(cuevana._ficha_ok(right, _FICHA))
        other = TitleVariants(["Deadpool"])
        other.year = 2016
        self.assertFalse(cuevana._ficha_ok(other, _FICHA))
        remake = TitleVariants(["Deadpool & Wolverine"])
        remake.year = 2030
        self.assertFalse(cuevana._ficha_ok(remake, _FICHA))

    def test_only_requested_audio_group_best_hoster_first(self):
        resolved = []

        def fake_resolve(url, referer=""):
            resolved.append(url)
            return [f"https://cdn.example/{url.rsplit('/', 1)[-1]}.m3u8"]

        token = _lang("es-ES")
        try:
            with patch.object(cuevana, "resolve_hoster_url", side_effect=fake_resolve):
                result = cuevana._resolve_page("https://www3.cuevana3.is/ver-pelicula/x", _FICHA)
        finally:
            cancel.audio_language.reset(token)
        self.assertEqual(resolved, ["https://vidhidepro.com/v/esp1"])
        self.assertEqual(result["candidates"], ["https://cdn.example/esp1.m3u8"])

        token = _lang("es-MX")
        try:
            with patch.object(cuevana, "resolve_hoster_url", side_effect=fake_resolve):
                result = cuevana._resolve_page("https://www3.cuevana3.is/ver-pelicula/x", _FICHA)
        finally:
            cancel.audio_language.reset(token)
        # streamwish va antes que streamtape aunque la ficha los liste al revés.
        self.assertEqual(result["candidates"][0], "https://cdn.example/lat1.m3u8")

    def test_language_without_group_is_rejected(self):
        token = _lang("fr")
        try:
            self.assertEqual(cuevana._resolve("533535")["error"], "cuevana_no_lang")
        finally:
            cancel.audio_language.reset(token)


class Cuevana3EuTests(TestCase):
    def test_movie_and_episode_routes(self):
        search = _next({"movies": [
            {"TMDbId": "1", "url": {"slug": "movies/1/otra"}, "slug": {"name": "otra"}},
            {"TMDbId": "1396", "url": {"slug": "series/1396/breaking-bad"}, "slug": {"name": "breaking-bad"}},
            {"TMDbId": "533535", "url": {"slug": "movies/533535/deadpool-and-wolverine"},
             "slug": {"name": "deadpool-and-wolverine"}},
        ]})
        player = '<script>location.href="https://streamwish.to/e/abc"</script>'
        videos = {"latino": [{"cyberlocker": "streamwish", "result": "https://player.cuevana3.eu/player.php?h=w"}]}
        pages = {
            "https://wv3.cuevana3.eu/search": search,
            "https://wv3.cuevana3.eu/ver-pelicula/deadpool-and-wolverine":
                _next({"thisMovie": {"TMDbId": "533535", "videos": videos}}),
            "https://wv3.cuevana3.eu/episodio/breaking-bad-temporada-2-episodio-3":
                _next({"serie": {"TMDbId": "1396"}, "episode": {"TMDbId": "62087", "videos": videos}}),
            "https://player.cuevana3.eu/player.php?h=w": player,
        }
        prov = cuevana2.Cuevana3Provider()
        prov.titles = lambda *a, **k: ["Titulo"]
        prov._fetch = lambda url, ref="": pages.get(url.split("?q=")[0], "")
        token = _lang("es-MX")
        try:
            with patch.object(cuevana2, "resolve_hoster_url", return_value=["https://cdn.example/m.m3u8"]) as hoster:
                movie = prov.resolve_movie("533535")
                episode = prov.resolve_tv("1396", 2, 3)
        finally:
            cancel.audio_language.reset(token)
        self.assertIsNone(movie["error"])
        self.assertIsNone(episode["error"])
        self.assertEqual(hoster.call_args[0][0], "https://streamwish.to/e/abc")
        self.assertEqual(hoster.call_args[1]["referer"], "https://player.cuevana3.eu/")

    def test_registered_next_to_cuevana2(self):
        self.assertIsInstance(registry.get_provider("cuevana3"), cuevana2.Cuevana3Provider)
        for lang in ("es-MX", "es-ES"):
            self.assertIn("cuevana3", registry.chain_for_lang(lang))
        self.assertNotIn("cuevana4", registry.chain_for_lang("es-MX"))
