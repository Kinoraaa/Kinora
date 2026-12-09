import unittest
from unittest.mock import MagicMock, Mock, patch

from streams import cancel, http_client, registry
from streams.providers import asiaflix, candyshop, cinejoy, n1mwq, seriesgod, vidmoly, yapgrid
from streams.signing import proxy_url
from streams.session_cache import SessionCache
from streams.title_match import TitleVariants


class NewProviderTests(unittest.TestCase):
    @staticmethod
    def _response(text="", status=200, data=None):
        response = MagicMock(status_code=status, text=text)
        response.__enter__.return_value = response
        response.json.return_value = data
        return response

    def test_seriesgod_resolves_only_the_requested_episode_and_language(self):
        search = (
            '<a href="/ver-serie/example-story-2004/">Remake</a>'
            '<a href="https://example.invalid/ver-serie/example-story-2024/">Other site</a>'
            '<a href="/ver-serie/example-story-2024/">Example Story</a>'
        )
        series = (
            '<title>Ver Serie Example Story (2024) Online Castellano Latino Subtitulado - seriesgod</title>'
            '<h1>Example Story (2024)</h1>'
            '<a href="/ver-episode/example-story-1x10/">Episode 10</a>'
            '<a href="/ver-episode/other-story-1x1/">Other series</a>'
            '<a href="/ver-episode/example-story-1x1/">Episode 1</a>'
        )
        player = (
            '<div id="embed-mx"><ul><li data-type="tv" data-post="100" data-nume="3">'
            '<span class="title">Luluvdo</span></li></ul></div>'
            '<div id="embed-es"><ul><li data-nume="10" data-type="tv" data-post="100">'
            '<span class="title">Luluvido</span></li></ul></div>'
        )
        embed = "https://lulustream.com/example"
        media = "https://media.example.net/example.m3u8"
        token = cancel.audio_language.set("es-ES")
        try:
            with (
                patch.object(seriesgod, "titles_for", return_value=TitleVariants(["Example Story"], 2024)),
                patch.object(seriesgod.requests, "Session") as factory,
                patch.object(seriesgod, "resolve_lulu", return_value=[media]) as resolve,
            ):
                session = factory.return_value.__enter__.return_value
                session.get.side_effect = [self._response(page) for page in (search, series, player)]
                session.post.return_value = self._response(data={"embed_url": embed})
                result = seriesgod.SeriesGodProvider().resolve_tv("400", 1, 1)

            self.assertEqual(result["stream_url"], media)
            episode = "https://www.seriesgod.sbs/ver-episode/example-story-1x1/"
            self.assertEqual(session.get.call_args.args[0], episode)
            self.assertEqual(session.post.call_args.kwargs["data"]["nume"], "10")
            resolve.assert_called_once_with(embed, referer=episode)
        finally:
            cancel.audio_language.reset(token)
        self.assertIsNone(seriesgod._lulu_option(player, "jp"))

    def test_vidmoly_discovers_movies_from_the_catalogue(self):
        source = 'https://stream.vmpx.online/movie/master.m3u8?t=current'
        for cid, name, imdb in [('100', 'Example Film', 'tt123'), ('200', 'Second Title', 'tt456')]:
            with self.subTest(movie=name), \
                 patch.object(vidmoly.requests, 'Session') as factory, \
                 patch.object(vidmoly, 'titles_for', return_value=TitleVariants([name], 2024, name)), \
                 patch.object(vidmoly, 'tmdb_imdb', return_value=imdb), \
                 patch.object(vidmoly, 'trust_host') as trust:
                catalogue_page = (
                    f'<script type="application/ld+json">{{"@type":"Movie","name":"{name}",'
                    '"datePublished":"2024-01-01","inLanguage":"en"}</script>'
                    '<div class="watch_block" data-token="public-player-id"></div>'
                )
                media_page = f"<title>{imdb}</title><script>player.setup({{sources: [{{ file: '{source}' }}]}})</script>"
                session = factory.return_value.__enter__.return_value
                session.get.side_effect = [self._response(catalogue_page), self._response(media_page)]
                session.post.return_value = self._response(data=[
                    {"name": "Another player", "link": "https://unrelated.invalid/player"},
                    {"name": "Vidmoly", "link": "https://kaembed.net/embed-demo.html"},
                ])
                result = vidmoly.VidmolyProvider().resolve_movie(cid)
                self.assertEqual(result["stream_url"], source)
                self.assertEqual(result["ref_url"], "https://kaembed.net/embed-demo.html")
                self.assertEqual(session.post.call_args.kwargs["files"], {"players": (None, "public-player-id")})
                self.assertFalse(session.post.call_args.kwargs["allow_redirects"])
                trust.assert_called_once_with("stream.vmpx.online")
        self.assertTrue(proxy_url(source, worker_base='https://worker.invalid').startswith('/api/hls?'))

    def test_vidmoly_search_rejects_remakes_and_non_english_movies(self):
        catalogue_page = (
            '<script type="application/ld+json">{"@type":"Movie","name":"Example Film",'
            '"datePublished":"2024-01-01","inLanguage":"fr"}</script>'
            '<div id="main-wrapper" data-token="public-player-id"></div>'
        )
        results = (
            '<a href="/watch-movie/example-film-1974-watch-online/">1974</a>'
            '<a href="/watch-movie/the-example-film-2024-watch-online/">2024</a>'
        )
        with patch.object(vidmoly.requests, 'Session') as factory, \
             patch.object(vidmoly, 'titles_for', return_value=TitleVariants(['Example Film'], 2024)):
            session = factory.return_value.__enter__.return_value
            session.get.side_effect = [self._response(status=404), self._response(results), self._response(catalogue_page)]
            result = vidmoly.VidmolyProvider().resolve_movie('100')
        self.assertEqual(result['error'], 'vidmoly_no_stream_for_lang')
        self.assertTrue(session.get.call_args.args[0].endswith('/the-example-film-2024-watch-online/'))
        session.post.assert_not_called()

    def test_vidmoly_rejects_an_embed_for_the_wrong_imdb_id(self):
        with patch.object(vidmoly.requests, 'Session') as factory, \
             patch.object(vidmoly, 'titles_for', return_value=TitleVariants(['Example Film'], 2024)), \
             patch.object(vidmoly, '_find_movie', return_value=('/example', ('public', 'en'))), \
             patch.object(vidmoly, '_vidmoly_embed', return_value='https://kaembed.net/embed-demo.html'), \
             patch.object(vidmoly, 'tmdb_imdb', return_value='tt123'), \
             patch.object(vidmoly, 'trust_host') as trust:
            session = factory.return_value.__enter__.return_value
            session.get.return_value = self._response('<title>tt456</title>')
            self.assertEqual(vidmoly.VidmolyProvider().resolve_movie('100')['error'], 'title_mismatch')
        trust.assert_not_called()

    def test_experimental_sources_require_explicit_enablement(self):
        with patch.dict('os.environ', {'STREAM_EXPERIMENTAL_PROVIDERS': ''}):
            self.assertNotIn('yapgrid', registry._en_chain())
            self.assertNotIn('cinejoy', registry._en_chain())
        with patch.dict('os.environ', {'STREAM_EXPERIMENTAL_PROVIDERS': 'yapgrid,cinejoy,n1mwq'}):
            self.assertIn('cinejoy', registry._en_chain())
            self.assertIn('n1mwq', registry._es_chain())
            self.assertIn('yapgrid', registry._fr_chain())
        for chain in registry.CHAINS.values():
            self.assertNotIn('candyshop', chain)

    def test_yapgrid_uses_requested_audio_without_english_fallback(self):
        token = cancel.audio_language.set('fr')
        try:
            with patch.object(yapgrid, '_from_yapgrid', return_value=[]) as fetch, \
                 patch.object(yapgrid, '_from_vsembed') as fallback:
                yapgrid.YapGridProvider().resolve_tv('123', 2, 3)
            fetch.assert_called_once_with('123', 'tv', 2, 3, 'fr')
            fallback.assert_not_called()
        finally:
            cancel.audio_language.reset(token)

    def test_yapgrid_does_not_return_embed_page_as_stream(self):
        embed = 'https://stellarconductornexus.com/embed/movie/550?vs=JTJon9tTvxsNOCr8Q'
        with patch.object(yapgrid, '_from_yapgrid', return_value=[]), \
             patch.object(yapgrid, '_from_vsembed', return_value=[embed]):
            result = yapgrid._resolve('550', 'movie', lang='en')
        self.assertFalse(result['stream_url'])
        self.assertEqual(result['error'], 'yapgrid_no_playable')

    def test_n1mwq_search_breaks_phrases_into_words(self):
        variants = n1mwq._search_variants('El club de la pelea')
        self.assertEqual(variants[0], 'El club de la pelea')
        self.assertIn('pelea', variants)

    def test_n1mwq_follows_mp4nu_to_okhd_and_returns_m3u8(self):
        page = '<iframe src="https://mp4.nu/?h=abc123"></iframe>'
        m3u8 = 'https://w.okhd.nu/hls2/01/00003/ud3chsamyg6q_,l,h,.urlset/master.m3u8?t=1'
        with patch.object(n1mwq, '_get', return_value=(200, page)), \
             patch.object(n1mwq, '_get_no_redirect', return_value=(302, 'https://okhd.nu/embed-ud3chsamyg6q.html')), \
             patch.object(n1mwq, '_resolve_okhd', return_value=[m3u8]) as okhd:
            got = n1mwq._resolve_from_page('https://www2.pelisforte.se/pelicula/x')
        self.assertEqual(got, [m3u8])
        okhd.assert_called_once_with('https://okhd.nu/embed-ud3chsamyg6q.html')

    def test_asiaflix_resolves_vidmoly_to_m3u8(self):
        page = ('<script>jwplayer("v").setup({sources:[{file:'
                '"https://prx.vmpx.online/hls2/01/03007/wg61afint3jc_,n,l,.urlset/master.m3u8?t=abc"}]})</script>')
        with patch.object(asiaflix, '_get', return_value=(200, page)):
            got = asiaflix._resolve_vidmoly('https://vidmoly.org/embed-0f9xwct05lx8.html')
        self.assertEqual(len(got), 1)
        self.assertIn('master.m3u8', got[0])

    def test_asiaflix_skips_unrelated_dramas(self):
        links = ['https://asiaflix.in/drama/ashes-to-crown']
        with patch.object(asiaflix, '_search', return_value=links), \
             patch.object(asiaflix, '_resolve_episode') as episode:
            result = asiaflix.AsiaflixProvider().resolve_tv('123', 1, 1)
        self.assertFalse(result['stream_url'])
        episode.assert_not_called()

    def test_catalog_matching_rejects_unrelated_results(self):
        with patch.object(n1mwq, '_search_pelisforte', return_value=['https://www2.pelisforte.se/pelicula/thomas-and-friends-2021/']), \
             patch.object(n1mwq, '_resolve_from_page') as resolve:
            result = n1mwq._resolve_by_query('Friends', TitleVariants(['Friends'], 1994))
        self.assertFalse(result['stream_url'])
        resolve.assert_not_called()

    def test_candyshop_never_treats_tmdb_ids_as_channels(self):
        with patch.object(candyshop, 'http_get') as get:
            self.assertFalse(candyshop.CandyShopProvider().resolve_movie('12')['stream_url'])
            self.assertFalse(candyshop.resolve_channel('CA999')['stream_url'])
        get.assert_not_called()
        self.assertEqual(candyshop._normalize_code('live:CA2'), 'CA2')

    def test_cinejoy_fetches_title_variants_once(self):
        with patch.object(cinejoy, 'titles_for', return_value=TitleVariants(['Film'], 2000)) as titles:
            self.assertEqual(cinejoy._meta_for('123', False)['year'], '2000')
        titles.assert_called_once()

    def test_post_failure_does_not_repeat_with_another_client(self):
        client = Mock()
        client.Session.return_value.request.side_effect = TimeoutError()
        with patch.object(http_client, '_curl', return_value=client), \
             patch.object(http_client, 'provider_sessions', SessionCache(capacity=2, idle_seconds=30)), \
             patch('streams.guarded_requests.post') as fallback:
            with self.assertRaises(TimeoutError):
                http_client.post('https://api.invalid/test', data=b'test')
        fallback.assert_not_called()

    def test_post_respects_cancellation(self):
        token = cancel.Token()
        token.cancel()
        cancel.set_current(token)
        try:
            with patch.object(http_client, '_curl') as client:
                with self.assertRaises(cancel.ChainCancelled):
                    http_client.post('https://api.invalid/test')
            client.assert_not_called()
        finally:
            cancel.set_current(None)
