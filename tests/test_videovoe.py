"""VideoVoe: buscador, variantes de audio y episodios de una ficha de serie."""
from unittest import TestCase
from unittest.mock import patch

from streams import cancel
from streams.providers import videovoe

SEARCH = """
<article class="media-card"><a class="media-title" href="index.php?pagina=detalle&amp;tipo=peliculas&amp;id=justicia-ciega-1994">Justicia Ciega</a>
<span class="media-meta">
    1994                            <span>Acción</span>
</span>
</article>
<article class="media-card"><a class="media-title" href="index.php?pagina=detalle&amp;tipo=series&amp;id=the-elite-army-rangers-0">The Elite Army Rangers</a>
<span class="media-meta">
    2025                            <span>Acción</span>
</span>
</article>
"""

MOVIE = """
<div class="variant-row">
    <div><strong>Latino 720P</strong><span>Justicia Ciega (1994)</span></div>
    <div class="variant-actions">
        <button class="watch-button player-button" data-player-url="https://voe.sx/e/t61sevv9fh4n">Ver</button>
    </div>
</div>
<div class="variant-row">
    <div><strong>Castellano</strong><span>Justicia Ciega (1994)</span></div>
    <div class="variant-actions">
        <button class="watch-button player-button" data-player-url="https://voe.sx/e/cccccccccccc">Ver</button>
    </div>
</div>
"""

SERIES = """
<details class="season-panel"><summary>Temporada 2</summary>
    <div class="episode-block"><h3>Episodio 1</h3>
        <div class="variant-row">
            <div><strong>Latino</strong><span>Serie - S02E01.mp4</span></div>
            <div class="variant-actions"><button data-player-url="https://voe.sx/e/eeeeeeeeeeee">Ver</button></div>
        </div>
    </div>
    <div class="episode-block"><h3>Episodio 2</h3>
        <div class="variant-row">
            <div><strong>Subtitulado</strong><span>Serie - S02E02.mp4</span></div>
            <div class="variant-actions"><button data-player-url="https://voe.sx/e/ffffffffffff">Ver</button></div>
        </div>
    </div>
</details>
"""


class ParsingTests(TestCase):
    def test_search_keeps_type_title_and_year(self):
        found = videovoe.parse_search(SEARCH, "peliculas")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["id"], "justicia-ciega-1994")
        self.assertEqual(found[0]["year"], 1994)

    def test_audio_labels(self):
        self.assertEqual(videovoe.lang_of("Latino 720P"), "lat")
        self.assertEqual(videovoe.lang_of("Castellano"), "esp")
        self.assertEqual(videovoe.lang_of("Subtitulado"), "sub")

    def test_series_episodes_are_grouped_by_season(self):
        episodes = videovoe.parse_episodes(SERIES)
        self.assertEqual(sorted(episodes), [(2, 1), (2, 2)])
        self.assertEqual(episodes[(2, 1)][0][1], "https://voe.sx/e/eeeeeeeeeeee")


class ResolveTests(TestCase):
    def setUp(self):
        cancel.audio_language.set("es-MX")

    def test_movie_prefers_latino_variant(self):
        with patch.object(videovoe.VideoVoeProvider, "titles", return_value=[]), \
                patch.object(videovoe, "_get", side_effect=[SEARCH, MOVIE]), \
                patch.object(videovoe, "resolve_hoster_url",
                             side_effect=lambda u: [f"https://cdn.example/{u.rsplit('/', 1)[-1]}.m3u8"]):
            provider = videovoe.VideoVoeProvider()
            provider.titles = lambda *_a, **_k: _Titles(["Justicia Ciega"], 1994)
            result = provider.resolve_movie("1")
        self.assertIsNone(result["error"])
        self.assertIn("t61sevv9fh4n", result["stream_url"])
        self.assertIn("justicia-ciega-1994", result["ref_url"])

    def test_unknown_episode_is_reported(self):
        with patch.object(videovoe, "_get", side_effect=[SEARCH, SERIES]), \
                patch.object(videovoe, "resolve_hoster_url", return_value=[]):
            provider = videovoe.VideoVoeProvider()
            provider.titles = lambda *_a, **_k: _Titles(["The Elite Army Rangers"], 2025)
            result = provider.resolve_tv("1", season=1, episode=8)
        self.assertEqual(result["error"], "videovoe_episode_not_found")


class _Titles(list):
    def __init__(self, items, year):
        super().__init__(items)
        self.year = year
