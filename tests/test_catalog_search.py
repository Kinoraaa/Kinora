from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch

import server
from streams.catalog_search import Intent, parse_intent


class CatalogIntentTests(TestCase):
    def test_animation_and_recency_in_every_ui_locale(self):
        examples = {
            "es": ("películas de animación", "películas recientes"),
            "en": ("show me animated movies", "recent movies"),
            "pt": ("filmes de animação", "filmes recém-lançados"),
            "fr": ("films d’animation", "films récents"),
            "de": ("Animationsfilme", "neueste Filme"),
            "it": ("film di animazione", "film recenti"),
            "ru": ("анимационные фильмы", "новые фильмы"),
            "ja": ("アニメーション映画", "最近の映画"),
            "ko": ("애니메이션 영화", "최신 영화"),
            "zh": ("动画电影", "最近上映的电影"),
            "ar": ("أفلام رسوم متحركة", "أفلام حديثة"),
            "hi": ("एनिमेटेड फ़िल्में", "नई फ़िल्में"),
            "tr": ("animasyon filmleri", "yeni filmler"),
            "id": ("film animasi", "film terbaru"),
            "vi": ("phim hoạt hình", "phim mới nhất"),
        }
        self.assertEqual(set(examples), set(server.UI_TMDB_LANG))
        for locale, (animation, recent) in examples.items():
            with self.subTest(locale=locale):
                intent = parse_intent(animation, locale)
                self.assertIsNotNone(intent)
                self.assertEqual(intent.media, "movie")
                self.assertEqual(intent.genres, (16,))
                self.assertEqual(parse_intent(recent, locale), Intent("movie", (), True, False))

    def test_combination_and_word_boundaries(self):
        self.assertEqual(
            parse_intent("pelicuas recientes de comedia y animacion", "es"),
            Intent("movie", (16, 35), True, False),
        )
        self.assertEqual(parse_intent("phim hanh dong", "vi"), Intent("movie", (28,), False, False))
        self.assertEqual(parse_intent("最新动画剧集", "zh"), Intent("tv", (16,), True, False))
        for text in ("La vida de Pi", "Acción de Gracias", "Terror en la niebla", "Scream", "The Last of Us"):
            self.assertIsNone(parse_intent(text, "es"))


class CatalogSearchTests(TestCase):
    @staticmethod
    def movie(key, title, **extra):
        return {"id": key, "title": title, "poster_path": "/poster.png", **extra}

    def test_recent_discovery_respects_media_language_and_safety(self):
        with patch.object(server, "tmdb", return_value={"results": [], "total_pages": 4}) as tmdb:
            _, data = server.search("séries récentes", "all", "all", page=2, ui_lang="fr", safe=True)
        path, = tmdb.call_args.args
        params = tmdb.call_args.kwargs
        self.assertEqual(path, "discover/tv")
        self.assertEqual(params["language"], "fr-FR")
        self.assertEqual(params["page"], 2)
        self.assertEqual(params["certification.lte"], "TV-14")
        self.assertEqual(params["first_air_date.lte"], date.today().isoformat())
        self.assertEqual(params["first_air_date.gte"], (date.today() - timedelta(days=120)).isoformat())
        self.assertEqual(data, {"page": 2, "total_pages": 4})

    def test_discovery_combines_genres_and_preserves_pagination(self):
        responses = [
            {"results": []},
            {"results": [self.movie(1, "Toy Story", popularity=3)], "total_pages": 8},
            {"results": [{"id": 1, "name": "Arcane", "poster_path": "/series.png", "popularity": 8}], "total_pages": 2},
        ]
        with patch.object(server, "tmdb", side_effect=responses) as tmdb:
            results, data = server.search("animación y comedia", "all", "all", ui_lang="es")
        self.assertEqual([call.args[0] for call in tmdb.call_args_list], ["search/multi", "discover/movie", "discover/tv"])
        self.assertEqual(tmdb.call_args.kwargs["with_genres"], "16,35")
        self.assertEqual([(item["media"], item["id"]) for item in results], [("tv", 1), ("movie", 1)])
        self.assertEqual(data["total_pages"], 8)

    def test_limited_typo_recovery_ranks_only_matching_candidates(self):
        responses = [
            {"results": [], "total_pages": 0},
            {"results": []},
            {"results": [self.movie(1, "Spiritual"), self.movie(2, "Spider-Man")]},
        ]
        with patch.object(server, "tmdb", side_effect=responses) as tmdb:
            results, data = server.search("Spidr man", "movie", "all", ui_lang="en")
        self.assertEqual([call.kwargs["query"] for call in tmdb.call_args_list], ["Spidr man", "spidr", "spid"])
        self.assertEqual([item["title"] for item in results], ["Spider-Man"])
        self.assertEqual(data["total_pages"], 1)

    def test_exact_and_keyboard_neighbors_rank_first_without_extra_requests(self):
        rows = [
            self.movie(1, "Perlo"),
            self.movie(2, "Perro"),
            self.movie(3, "Perfo: la secuela"),
            self.movie(4, "Perfo"),
        ]
        with patch.object(server, "tmdb", return_value={"results": rows}) as tmdb:
            items, _ = server.search("Perfo", "movie", "all", ui_lang="es")
        self.assertEqual([item["id"] for item in items], [4, 3, 2, 1])
        tmdb.assert_called_once()

    def test_two_edits_and_transpositions_work_outside_spanish(self):
        dune = self.movie(1, "Duna", original_title="Dune")
        other = self.movie(3, "La Dueña", original_title="La Dueña")
        arcane = {"id": 2, "name": "Бумажный дом", "poster_path": "/p.png"}
        with patch.object(server, "tmdb", side_effect=[
            {"results": [other], "total_pages": 18}, {"results": [other, dune], "total_pages": 4},
            {"results": [arcane]},
        ]) as tmdb:
            first, data = server.search("Duen", "movie", "all", ui_lang="en")
            second, _ = server.search("Буамжны дом", "tv", "all", ui_lang="ru")
        self.assertEqual([item["id"] for item in first], [1])
        self.assertEqual(data["total_pages"], 1)
        self.assertEqual([item["id"] for item in second], [2])
        self.assertEqual([call.kwargs["query"] for call in tmdb.call_args_list],
                         ["Duen", "dune", "Буамжны дом"])

    def test_borrowed_name_rewrite_uses_the_full_title_before_short_probes(self):
        sherlock = {"id": 1, "name": "Sherlock", "poster_path": "/p.png", "media_type": "tv"}
        film = self.movie(2, "Sherlock Holmes", media_type="movie")
        unrelated = self.movie(3, "Sherlock's actor", media_type="person")
        with patch.object(server, "tmdb", side_effect=[
            {"results": [unrelated], "total_pages": 1},
            {"results": [film, unrelated, sherlock], "total_pages": 4},
        ]) as tmdb:
            items, data = server.search("cherlock", "all", "all", ui_lang="es")
        self.assertEqual([call.kwargs["query"] for call in tmdb.call_args_list], ["cherlock", "sherlock"])
        self.assertEqual([item["title"] for item in items], ["Sherlock", "Sherlock Holmes"])
        self.assertEqual(data["total_pages"], 1)

    def test_exact_title_never_triggers_rewrite(self):
        rows = [self.movie(1, "Duen")]
        with patch.object(server, "tmdb", return_value={"results": rows, "total_pages": 3}) as tmdb:
            items, data = server.search("duen", "movie", "all", ui_lang="es")
        tmdb.assert_called_once()
        self.assertEqual([item["id"] for item in items], [1])
        self.assertEqual(data["total_pages"], 3)

    def test_spanish_phonetic_probe_can_recover_a_title_and_avoids_a_catalog_miss(self):
        rows = [self.movie(1, "Gabión"), self.movie(2, "Avión"), self.movie(3, "Avión 2")]
        with patch.object(server, "tmdb", side_effect=[
            {"results": [], "total_pages": 0}, {"results": rows},
        ]) as tmdb:
            items, data = server.search("habion", "movie", "all", ui_lang="es-CO")
        self.assertEqual([call.kwargs["query"] for call in tmdb.call_args_list], ["habion", "avion"])
        self.assertEqual([item["id"] for item in items], [2, 3])
        self.assertFalse(data.get("catalog_miss"))

    def test_phonetics_are_spanish_and_sequel_numbers_are_respected(self):
        from streams.catalog_search import title_score

        self.assertEqual(title_score("seresa", self.movie(1, "Cereza"), "es"), 12)
        self.assertIsNone(title_score("seresa", self.movie(1, "Cereza"), "en"))
        self.assertIsNone(title_score("avion 3", self.movie(3, "Avión 2"), "es"))
        self.assertIsNone(title_score("habion", self.movie(1, "Chavión"), "es"))

    def test_title_lookup_does_not_open_genre_discovery(self):
        response = {"results": [self.movie(1, "Animation")], "total_pages": 2}
        with patch.object(server, "tmdb", return_value=response) as tmdb:
            results, data = server.search("Animation", "movie", "all", ui_lang="en", title_only=True)
        tmdb.assert_called_once_with("search/movie", query="Animation", language="en-US", include_adult="false", page=1)
        self.assertEqual(results[0]["title"], "Animation")
        self.assertEqual(data["total_pages"], 2)

    def test_original_and_localized_titles_keep_original_api_query(self):
        response = {"results": [self.movie(1, "Viaje de Chihiro", original_title="千と千尋の神隠し")]}
        with patch.object(server, "tmdb", return_value=response) as tmdb:
            results, _ = server.search("千と千尋の神隠し", "movie", "all", ui_lang="ja")
        tmdb.assert_called_once_with("search/movie", query="千と千尋の神隠し", language="ja-JP", include_adult="false", page=1)
        self.assertEqual(results[0]["id"], 1)

    def test_search_discovers_christmas_and_romance(self):
        with patch.object(server, "tmdb", return_value={"results": []}) as tmdb:
            server.search("películas navideñas", "all", "all", ui_lang="es")
            self.assertEqual(tmdb.call_args.args, ("discover/movie",))
            self.assertEqual(tmdb.call_args.kwargs["with_keywords"], "207317")
            tmdb.reset_mock()
            server.search("amor o romance", "all", "all", ui_lang="es")
        _, movie, tv = tmdb.call_args_list
        self.assertEqual(movie.kwargs["with_genres"], "10749")
        self.assertEqual(tv.kwargs["with_keywords"], server._ROMANCE_KEYWORD)
        self.assertNotIn("with_genres", tv.kwargs)

    def test_category_does_not_hide_an_exact_title(self):
        tv = {"id": 2, "name": "Love", "poster_path": "/p.png"}
        responses = [{"results": [tv]}, {"results": [{**tv, "id": 3, "name": "Another romance"}]}]
        with patch.object(server, "tmdb", side_effect=responses):
            items, _ = server.search("Love", "tv", "all", ui_lang="en")
        self.assertEqual([item["id"] for item in items], [2, 3])

    def test_multiword_title_wins_over_category_even_when_localized(self):
        movie = self.movie(1, "Otra versión", original_title="Love & War", media_type="movie")
        recommendations = {"results": [self.movie(2, "A related movie"), movie], "total_pages": 7}
        responses = [{"results": [movie]}, recommendations, {"results": []}]
        with patch.object(server, "tmdb", side_effect=responses) as tmdb:
            items, data = server.search("Love & War", "all", "all", ui_lang="en")
        self.assertEqual([call.args[0] for call in tmdb.call_args_list], ["search/multi", "discover/movie", "discover/tv"])
        self.assertEqual([item["id"] for item in items], [1, 2])
        self.assertEqual(data["total_pages"], 7)

    def test_category_failure_still_shows_exact_title(self):
        from urllib.error import URLError

        direct = {"results": [self.movie(1, "Horror Movie", media_type="movie")]}
        with patch.object(server, "tmdb", side_effect=[direct, URLError("offline")]):
            items, data = server.search("Horror Movie", "all", "all", ui_lang="en")
        self.assertEqual([item["id"] for item in items], [1])
        self.assertEqual(data["total_pages"], 1)

    def test_multiword_typos_and_shortened_names_need_multiple_title_words(self):
        holmes = {"id": 1, "name": "Sherlock Holmes", "media_type": "tv", "poster_path": "/p.png"}
        unrelated = {**holmes, "id": 2, "name": "Sherlock Yack"}
        with patch.object(server, "tmdb", side_effect=[
            {"results": []}, {"results": [unrelated, holmes]},
        ]) as tmdb:
            items, data = server.search("cherlon hom", "tv", "all", ui_lang="es")
        self.assertEqual([item["id"] for item in items], [1])
        self.assertFalse(data.get("catalog_miss"))
        self.assertEqual([call.kwargs["query"] for call in tmdb.call_args_list], ["cherlon hom", "sherlo"])

    def test_collection_narrows_a_common_prefix_with_a_fixed_request_budget(self):
        movie = self.movie(1, "Madagascar", media_type="movie")
        with patch.object(server, "tmdb", side_effect=[
            {"results": []}, {"results": []},
            {"results": [{"name": "Madame Freedom Collection"}, {"name": "Madagascar Collection"}]},
            {"results": [movie], "total_pages": 2},
        ]) as tmdb:
            items, data = server.search("Madadascar", "all", "all", ui_lang="es")
        self.assertEqual([item["id"] for item in items], [1])
        self.assertEqual([call.args[0] for call in tmdb.call_args_list],
                         ["search/multi", "search/multi", "search/collection", "search/multi"])
        self.assertEqual(data["total_pages"], 1)

    def test_release_year_accepts_catalog_aliases_and_filters_other_years(self):
        alternate = self.movie(1, "Inmortal", release_date="2015-07-10", popularity=50)
        wrong_year = self.movie(2, "Eternal", release_date="2004-10-01", popularity=100)
        prefix = self.movie(3, "Eternal Princess", release_date="2015-01-01", popularity=1)
        responses = [{"results": []}, {"results": [wrong_year, prefix, alternate]}, {"results": []}]
        with patch.object(server, "tmdb", side_effect=responses) as tmdb:
            items, _ = server.search("eternal 2015", "movie", "all", ui_lang="es")
        self.assertEqual([item["id"] for item in items], [1, 3])
        self.assertEqual(tmdb.call_args_list[1].kwargs["year"], 2015)
        self.assertEqual(tmdb.call_args_list[1].kwargs["query"], "eternal")

        dated_title = self.movie(4, "Wonder Woman 1984", release_date="2020-12-16")
        with patch.object(server, "tmdb", return_value={"results": [dated_title]}) as tmdb:
            items, _ = server.search("Wonder Woman 1984", "movie", "all", ui_lang="es")
        self.assertEqual([item["id"] for item in items], [4])
        tmdb.assert_called_once()

        with patch.object(server, "tmdb", side_effect=[
            {"results": [wrong_year], "total_pages": 7},
            {"results": []}, {"results": []}, {"results": []},
        ]):
            items, data = server.search("eternal 2015", "movie", "all", ui_lang="es")
        self.assertFalse(items)
        self.assertEqual(data["total_pages"], 1)

    def test_attached_first_installment_does_not_match_later_sequels(self):
        films = [self.movie(index, name, media_type="movie")
                 for index, name in enumerate(("Dhoom 2", "Dhoom", "Dhoom 3"), start=1)]
        with patch.object(server, "tmdb", side_effect=[{"results": []}, {"results": films}]) as tmdb:
            items, _ = server.search("dhoom1", "all", "all", ui_lang="es")
        self.assertEqual([item["id"] for item in items], [2])
        self.assertEqual(tmdb.call_args.kwargs["query"], "dhoom")

    def test_top_rated_animated_movies_this_year_constrain_date_and_genre(self):
        with patch.object(server, "tmdb", return_value={"results": []}) as tmdb:
            server.search("Mejores películas de este año de muñeco", "all", "all", ui_lang="es")
        self.assertEqual(tmdb.call_args.args, ("discover/movie",))
        params = tmdb.call_args.kwargs
        self.assertEqual(params["primary_release_date.gte"], date(date.today().year, 1, 1).isoformat())
        self.assertEqual(params["primary_release_date.lte"], date.today().isoformat())
        self.assertEqual(params["sort_by"], "vote_average.desc")
        self.assertEqual(params["with_genres"], "16")
        self.assertGreater(params["vote_count.gte"], 0)

    def test_batch_keeps_tail_and_paginates_filtered_items(self):
        def fetch(page):
            return [{"media": "movie", "id": n} for n in range((page - 1) * 20, page * 20)], {"total_pages": 5}

        def prepare(rows):
            return [row for row in rows if row["id"] % 2 == 0]

        first, cursor, _ = server._catalog_batch(fetch, None, prepare)
        second, end, _ = server._catalog_batch(fetch, cursor, prepare)
        self.assertEqual(len(first), 44)
        self.assertEqual(cursor, "5:4")
        self.assertIsNone(end)
        self.assertEqual([row["id"] for row in first + second], list(range(0, 100, 2)))

    def test_content_warnings_require_explicit_evidence(self):
        from streams.content_descriptors import content_descriptors

        self.assertEqual(content_descriptors({"adult": True, "genres": [{"id": 27}]}), [])
        data = {
            "content_ratings": {"results": [{"iso_3166_1": "US", "descriptors": ["V", "L", "D"]}]},
            "keywords": {"keywords": [{"name": "drug addiction"}, {"name": "nudity"}, {"name": "horror"}]},
        }
        self.assertEqual(content_descriptors(data), ["violence", "language", "drugs", "nudity", "suggestiveDialogue"])

    def test_imdb_guide_uses_title_id_and_excludes_none(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from streams.content_descriptors import content_descriptors

        fallback = {"keywords": {"keywords": [{"name": "drug use"}]}}
        with TemporaryDirectory() as directory:
            export = Path(directory) / "guide.json"
            export.write_text(json.dumps({
                "tt1234567": [
                    {"category": "Profanity", "severity": "None"},
                    {"category": "Sex & Nudity", "severity": "Mild"},
                    {"category": "Alcohol, Drugs & Smoking", "severity": "Moderate"},
                    {"category": "unrecognized", "severity": "Severe"},
                ],
                "tt7654321": [{"category": "Alcohol, Drugs & Smoking", "severity": "None"}],
            }), encoding="utf-8")
            with patch.dict("os.environ", {"KINORA_IMDB_PARENTAL_GUIDE_PATH": str(export)}):
                self.assertEqual(content_descriptors(fallback, "tt1234567"), ["sexOrNudity", "substances"])
                self.assertEqual(content_descriptors(fallback, "tt7654321"), [])
                self.assertEqual(content_descriptors(fallback, "tt2345678"), ["drugs"])
