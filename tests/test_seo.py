from unittest import TestCase
from unittest.mock import patch

import server


class SeoTests(TestCase):
    def setUp(self):
        server._SEO_CACHE.clear()
        server._SITEMAP.update({"at": 0.0, "entries": [], "xml": b"", "busy": False})

    def test_title_page_has_video_type_body_and_no_borrowed_rating(self):
        meta = {
            "media": "movie", "id": 1, "title": "Duna <b>", "year": 2024, "overview": "Arena & especia.",
            "poster": "https://image.tmdb.org/t/p/w500/a.jpg", "backdrop": "", "rating": 8.1,
            "genres": ["Ciencia ficción"], "slug": "duna-b", "runtime": 160,
        }
        template = (
            '<head><title>K</title><meta property="og:type" content="website" /></head>'
            '<body><div id="root"></div></body>'
        )
        with (
            patch.object(server, "_seo_title_meta", return_value=meta),
            patch.object(server, "_index_raw_html", return_value=template),
        ):
            seo = server._seo_for_path("/peliculas/duna-b")
            rendered = server._render_index("/peliculas/duna-b")

        self.assertNotIn("aggregateRating", seo["jsonld"])
        self.assertIn('content="video.movie"', rendered)
        self.assertIn("<h1", rendered)
        self.assertIn("Duna &lt;b&gt; (2024)", rendered)
        self.assertIn("Arena &amp; especia.", rendered)
        self.assertNotIn("<b>", rendered)

    def test_title_page_carries_the_title_for_the_app(self):
        # Google no puede llamar a /api/search: la app abre la ficha con este bloque.
        meta = {"media": "tv", "id": 7, "title": "Duna </script>", "year": 2024, "overview": "x" * 300, "poster": "",
                "backdrop": "", "rating": 8, "genres": [], "slug": "duna", "runtime": None}
        with (
            patch.object(server, "_seo_title_meta", return_value=meta),
            patch.object(server, "_index_raw_html", return_value='<head></head><div id="root"></div>'),
        ):
            rendered = server._render_index("/series/duna")
            watch = server._render_index("/series/duna/watch")
        block = rendered.split('id="kinora-page-title">')[1].split("</script>")[0]
        item = server.json.loads(block)
        self.assertEqual((item["slug"], item["id"], item["media"]), ("duna", 7, "tv"))
        self.assertEqual(item["title"], "Duna </script>")
        self.assertEqual(len(item["overview"]), 300)
        self.assertNotIn("kinora-page-title", watch)

    def test_tmdb_outage_does_not_mark_the_page_noindex(self):
        with patch.object(server, "search", side_effect=server.URLError("caido")):
            seo = server._seo_for_path("/peliculas/duna")
            watch = server._seo_for_path("/peliculas/duna/watch")
        self.assertTrue(seo["robots"].startswith("index"))
        self.assertEqual(seo["canonical"], f"{server.SITE_URL}/peliculas/duna")
        self.assertTrue(watch["robots"].startswith("noindex"))
        self.assertEqual(server._SEO_CACHE, {})
        with patch.object(server, "search", return_value=([], {})):
            self.assertTrue(server._seo_for_path("/peliculas/duna")["robots"].startswith("noindex"))

    def test_watch_page_stays_without_body(self):
        meta = {"media": "movie", "id": 1, "title": "Duna", "year": 2024, "overview": "", "poster": "",
                "backdrop": "", "rating": "", "genres": [], "slug": "duna", "runtime": None}
        with (
            patch.object(server, "_seo_title_meta", return_value=meta),
            patch.object(server, "_index_raw_html", return_value='<div id="root"></div>'),
        ):
            rendered = server._render_index("/peliculas/duna/watch")
        self.assertIn('<div id="root"></div>', rendered)

    def test_sitemap_lists_titles_once_with_app_slugs(self):
        def fake_browse(media, category, page, audio):
            if page > 1:
                return {"items": []}
            title = "Friends" if media == "tv" else "Duna: Parte dos"
            return {"items": [{"title": title}, {"title": title}]}

        with patch.object(server, "browse", side_effect=fake_browse):
            xml = server.sitemap_document().decode()

        self.assertEqual(xml.count("<loc>https://kinora.com.co/peliculas/duna-parte-dos</loc>"), 1)
        self.assertEqual(xml.count("<loc>https://kinora.com.co/series/friends</loc>"), 1)
        self.assertIn("<loc>https://kinora.com.co/tv</loc>", xml)

    def test_home_body_links_to_cached_titles(self):
        server._SITEMAP.update({
            "at": server.time.time(),
            "entries": [{"media": "movie", "title": "Duna", "path": "/peliculas/duna"}],
        })
        template = '<div id="root"></div>'
        with patch.object(server, "_index_raw_html", return_value=template):
            rendered = server._render_index("/")
        self.assertIn('href="/peliculas/duna"', rendered)
        self.assertIn("<h1", rendered)


class SagaSeoTests(TestCase):
    def setUp(self):
        server._SEO_CACHE.clear()

    def test_saga_pages_are_not_resolved_as_movie_titles(self):
        with patch.object(server, "_seo_title_meta", side_effect=AssertionError("no es una película")):
            index = server._seo_for_path("/sagas")
            bible = server._seo_for_path("/sagas/la-biblia")
            unknown = server._seo_for_path("/sagas/no-existe")
        self.assertEqual(index["canonical"], f"{server.SITE_URL}/sagas")
        self.assertTrue(bible["title"].startswith("La Biblia:"))
        self.assertEqual(bible["canonical"], f"{server.SITE_URL}/sagas/la-biblia")
        self.assertTrue(bible["robots"].startswith("index"))
        self.assertTrue(unknown["robots"].startswith("noindex"))

    def test_sitemap_lists_sagas(self):
        xml = server._sitemap_xml([]).decode()
        self.assertIn("/sagas/el-senor-de-los-anillos</loc>", xml)
        self.assertIn("/sagas/dune</loc>", xml)
