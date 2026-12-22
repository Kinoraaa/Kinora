import io
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import server
from streams import smart_search

PLAN = {
    "message": "Mira  esto https://spam.example/x hoy",
    "titles": [
        {"title": "Scarface", "year": 1983, "media": "movie"},
        {"title": "Invented Movie", "year": 1990, "media": "movie"},
        {"title": "Bad", "year": 2000, "media": "book"},
    ],
    "mode": "title",
    "filters": {"media": "any", "genres": ["crime", "cooking"], "keywords": ["Gangster", "crime"],
                "year_from": 1980, "year_to": 3, "language": "english", "popularity": "x"},
    "refine": ["Más antiguas", "Más antiguas", "Solo series"],
}


def movie(mid, title, year, original=None, **extra):
    return {"id": mid, "title": title, "original_title": original or title, "release_date": f"{year}-01-01",
            "poster_path": "/p.jpg", "genre_ids": [80], **extra}


class SuggestTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {
            "GEMINI_API": "clave", "CLOUDFLARE_API_TOKEN": "", "CLOUDFLARE_ACCOUNT_ID": ""}))
        self.enterContext(patch.dict(smart_search._usage, {"day": "", "count": 0}))
        for store in (smart_search._cache, smart_search._resting):
            store.clear()
            self.addCleanup(store.clear)

    def test_cleans_the_answer_and_caches_it(self):
        with patch.object(smart_search, "_ask", return_value=PLAN) as ask:
            plan = smart_search.suggest("sacrface")
            self.assertIs(smart_search.suggest("  SACRFACE "), plan)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(plan["message"], "Mira esto hoy")
        self.assertEqual([row["title"] for row in plan["titles"]], ["Scarface", "Invented Movie"])
        self.assertEqual(plan["refine"], ["Más antiguas", "Solo series"])

    def test_falls_to_the_next_model_and_rests_the_failed_one(self):
        busy = HTTPError("https://x", 503, "busy", {}, io.BytesIO(b""))
        with patch.object(smart_search, "_ask", side_effect=[busy, PLAN, PLAN]) as ask:
            smart_search.suggest("uno")
            smart_search.suggest("dos")
        self.assertEqual([call.args[0] for call in ask.call_args_list],
                         [smart_search.MODELS[0][0], smart_search.MODELS[1][0], smart_search.MODELS[1][0]])

    def test_every_failure_means_no_ai(self):
        for error in (TimeoutError(), KeyError("candidates"), json.JSONDecodeError("x", "", 0)):
            smart_search._resting.clear()
            with patch.object(smart_search, "_ask", side_effect=error):
                self.assertIsNone(smart_search.suggest("algo"))

    def test_daily_limit_and_missing_key_never_call_the_model(self):
        with patch.object(smart_search, "_ask", return_value=PLAN) as ask:
            with patch.dict("os.environ", {"SMART_SEARCH_DAILY_LIMIT": "1"}):
                self.assertIsNotNone(smart_search.suggest("uno"))
                self.assertIsNone(smart_search.suggest("dos"))
            with patch.dict("os.environ", {"GEMINI_API": ""}):
                self.assertIsNone(smart_search.suggest("tres"))
        self.assertEqual(ask.call_count, 1)

    def test_key_travels_in_a_header(self):
        answer = {"candidates": [{"content": {"parts": [{"text": json.dumps(PLAN)}]}}]}
        with patch.object(smart_search, "urlopen", return_value=io.BytesIO(json.dumps(answer).encode())) as call:
            smart_search.suggest("algo")
        request = call.call_args.args[0]
        self.assertNotIn("clave", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "clave")


    def test_cloudflare_answers_when_gemini_fails(self):
        answer = {"choices": [{"message": {"content": f"```json\n{json.dumps(PLAN)}\n```"}}]}
        asked = []

        def fake(request, timeout):
            asked.append(request)
            if "googleapis" in request.full_url:
                raise HTTPError(request.full_url, 429, "quota", {}, io.BytesIO(b""))
            return io.BytesIO(json.dumps(answer).encode())

        account = "a" * 32
        with patch.dict("os.environ", {"CLOUDFLARE_API_TOKEN": "secreto", "CLOUDFLARE_ACCOUNT_ID": account}), \
                patch.object(smart_search, "urlopen", side_effect=fake):
            plan = smart_search.suggest("sacrface")
        self.assertEqual(plan["titles"][0]["title"], "Scarface")
        self.assertEqual(len(asked), len(smart_search.MODELS))
        self.assertIn(f"/accounts/{account}/ai/v1/", asked[-1].full_url)
        self.assertEqual(asked[-1].get_header("Authorization"), "Bearer secreto")

    def test_cloudflare_needs_a_valid_account_id(self):
        for account in ("", "../otra", "corto"):
            with patch.dict("os.environ", {
                    "GEMINI_API": "", "CLOUDFLARE_API_TOKEN": "secreto", "CLOUDFLARE_ACCOUNT_ID": account}):
                self.assertFalse(smart_search.enabled())


    def test_filters_are_validated(self):
        self.assertEqual(smart_search._clean(PLAN)["filters"], {
            "media": "", "genres": [80], "keywords": ["gangster"], "year_from": 1980, "year_to": 0,
            "language": "", "popularity": "any"})
        plan = smart_search._clean({"titles": [], "filters": "x", "mode": 3})
        self.assertEqual((plan["mode"], plan["filters"]["genres"]), ("theme", []))


class SmartSearchTests(TestCase):
    def run_search(self, plan, tmdb, direct=(), **options):
        with patch.object(smart_search, "suggest", return_value=plan), \
                patch.object(server, "search", return_value=(list(direct), {})), \
                patch.object(server, "tmdb", side_effect=tmdb):
            return server.smart_search("sacrface", options.pop("kind", "all"), "all", **options)

    def test_only_titles_confirmed_by_tmdb_are_returned(self):
        def tmdb(path, query="", **_):
            return {"results": [movie(1, "Scarface", 1932), movie(2, "Caracortada", 1983, "Scarface")]
                    if query == "Scarface" else [movie(3, "Otra cosa", 1990)] if query else []}

        data = self.run_search(smart_search._clean(PLAN), tmdb, ui_lang="es-MX")
        self.assertTrue(data["ai"])
        self.assertEqual([row["id"] for row in data["results"]], [2])

    def test_homonym_from_another_decade_is_rejected(self):
        entry = {"title": "Mask", "year": 2016, "media": "tv"}
        with patch.object(server, "tmdb", return_value={"results": [
            {**movie(1, "Mask", 1985), "name": "Mask", "first_air_date": "1985-01-01"}]}):
            self.assertIsNone(server._resolve_suggestion(entry, "en-US", "all"))

    def test_localized_card_is_matched_by_its_english_title(self):
        def tmdb(path, language="", **_):
            title = "Your Name" if language == "en-US" else "Tu nombre"
            return {"results": [movie(7, title, 2016, "君の名は。")]}

        with patch.object(server, "tmdb", side_effect=tmdb):
            item = server._resolve_suggestion({"title": "Your Name", "year": 2016, "media": "movie"}, "es-MX", "all")
        self.assertEqual((item["id"], item["title"]), (7, "Tu nombre"))

    def test_without_ai_the_regular_results_are_kept(self):
        direct = [server.media_item(movie(9, "Normal", 2001), "movie", "all")]
        data = self.run_search(None, lambda *a, **k: {}, direct)
        self.assertFalse(data["ai"])
        self.assertEqual([row["id"] for row in data["results"]], [9])

    def test_parental_mode_filters_suggestions(self):
        with patch.object(server, "_rating_ok", return_value=False):
            data = self.run_search(
                smart_search._clean(PLAN), lambda *a, **k: {"results": [movie(2, "Scarface", 1983)]}, safe=True)
        self.assertEqual(data["results"], [])
        self.assertTrue(data["parental_filtered"])

    def test_type_filter_applies_to_suggestions(self):
        data = self.run_search(
            smart_search._clean(PLAN), lambda *a, **k: {"results": [movie(2, "Scarface", 1983)]}, kind="tv")
        self.assertEqual(data["results"], [])

    def theme(self, titles=(), mode="theme", **filters):
        return smart_search._clean({"titles": list(titles), "mode": mode, "filters": filters})

    def test_filters_complete_the_list_and_discard_what_does_not_fit(self):
        asked = []

        def tmdb(path, query="", **params):
            asked.append((path, params))
            if path == "search/movie":
                return {"results": [movie(1, query, 2020, vote_count=90)]}
            if path == "search/keyword":
                return {"results": [{"id": 7, "name": query}, {"id": 8, "name": query + " club"}]}
            return {"results": [movie(2, "Relleno", 1995), movie(3, "功夫", 1996)], "total_pages": 1}

        plan = self.theme([{"title": "Moderna", "year": 2020, "media": "movie"}], media="movie",
                          genres=["crime"], keywords=["heist"], year_from=1990, year_to=1999)
        data = self.run_search(plan, tmdb, ui_lang="es-MX")
        self.assertEqual([row["id"] for row in data["results"]], [2])
        params = next(params for path, params in asked if path == "discover/movie")
        self.assertEqual((params["with_genres"], params["with_keywords"]), ("80", "7"))
        self.assertEqual(params["primary_release_date.lte"], "1999-12-31")

    def test_unknown_keywords_never_widen_the_query(self):
        with patch.object(server, "tmdb", return_value={"results": []}) as tmdb:
            filters = self.theme(genres=["action"], keywords=["zzz"])["filters"]
            self.assertEqual(server._smart_discover(filters, "movie", "es-MX", "all", False), [])
        self.assertEqual([call.args[0] for call in tmdb.call_args_list], ["search/keyword"])

    def test_similar_leaves_out_the_reference(self):
        rows = {"results": [movie(1, "Interestelar", 2014), movie(2, "La llegada", 2016)], "total_pages": 1}
        with patch.object(smart_search, "suggest", return_value=self.theme(
                mode="similar", media="movie", genres=["science fiction", "crime"])), \
                patch.object(server, "search", return_value=([], {})), patch.object(server, "tmdb", return_value=rows):
            data = server.smart_search("peliculas como interestelar", "all", "all", ui_lang="es-MX")
        self.assertEqual([row["id"] for row in data["results"]], [2])

    def test_new_release_is_found_by_a_misspelled_title(self):
        def tmdb(path, **_):
            return {"results": [movie(5, "Avengers: Doomsday", 2026)] if path == "movie/upcoming" else []}

        with patch.object(server, "tmdb", side_effect=tmdb):
            self.assertEqual(server._fresh_match("domsday", "es", "es-MX", "all")["id"], 5)
            self.assertIsNone(server._fresh_match("peliculas de accion de nicho", "es", "es-MX", "all"))

    def request(self, allowed=True):
        handler = object.__new__(server.Handler)
        handler.path = "/api/smart-search?q=algo+triste&type=tv&ui_lang=es-MX"
        handler.headers = {}
        handler._ip_ban_reject = lambda: False
        handler._scrape_reject = lambda: False
        handler._client_ip = lambda: "127.0.0.1"
        handler._local_preview = lambda: True
        handler._parental_enabled = lambda: False
        handler._session_user = lambda: None
        handler.send_json = Mock()
        with patch.object(server._RL, "allow", return_value=True), \
                patch.object(server._MEDIA_HOURLY, "allow", return_value=allowed), \
                patch.object(server, "smart_search", return_value={"ai": allowed}) as run:
            handler.do_GET()
        handler.send_json.assert_called_once_with(200, {"ai": allowed})
        return run

    def test_route_answers_and_stops_using_ai_past_the_hourly_limit(self):
        call = self.request().call_args
        self.assertEqual(call.args[:2], ("algo triste", "tv"))
        self.assertTrue(call.kwargs["use_ai"])
        self.assertFalse(self.request(allowed=False).call_args.kwargs["use_ai"])
