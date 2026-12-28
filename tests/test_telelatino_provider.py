"""TeleLatino: temporada y obra correctas, y una sola prueba por aparato."""
import calendar
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from streams.providers import telelatino
from streams.title_match import TitleVariants


def season(number, sid, released, episodes=3):
    return {"id": sid, "season": number, "released": released, "episodes": episodes}


class Portal:
    """Portal de mentira: cada temporada es una ficha, como en el de verdad."""

    def __init__(self, rows, shows=()):
        self.rows, self.shows, self.calls = rows, shows, []

    def __call__(self, _sess, endpoint, bean=None, **_kw):
        self.calls.append(endpoint)
        if endpoint == "searchResourceOrPerson":
            return {"resourceResult": {"resourceList": [
                {"contentId": sid, "name": name, "releaseTime": released, "type": kind, "programType": program}
                for sid, name, released, kind, program in self.rows
            ]}}
        if endpoint == "v4/getItemData":
            for show in self.shows:
                for item in show:
                    if item["id"] in (bean or {}).values():
                        return {"assetData": {
                            "releaseTime": item["released"],
                            "sameSeasonSeriesList": [
                                {"contentId": s["id"], "seasonNumber": s["season"]} for s in show
                            ],
                            "simpleProgramList": [
                                {"contentId": f"{item['id']}-e{n}", "seriesNumber": n}
                                for n in range(1, item["episodes"] + 1)
                            ],
                        }}
        if endpoint == "v10/startPlayVOD":
            return {"played": bean["contentId"]}
        return {}


def series(sid, name, released):
    return sid, name, released, "0", "teleplay"


def movie(sid, name, released):
    return sid, name, released, "1", "movie"


class TeleLatinoCase(unittest.TestCase):
    def resolve(self, portal, titles, year, *, tv=(1, 1), dates=()):
        """Id que se manda a reproducir, o el error."""
        telelatino._cache.clear()
        self.addCleanup(telelatino._cache.clear)
        with patch.object(telelatino, "_call", portal), \
                patch.object(telelatino, "_session", return_value=object()), \
                patch.object(telelatino.BaseProvider, "titles", return_value=TitleVariants(titles, year)), \
                patch.object(telelatino, "details", return_value={"season_dates": [list(d) for d in dates]}), \
                patch.object(telelatino, "_variants", lambda play: [{"code": play["played"], "quality": "1080p"}]), \
                patch.object(telelatino, "_rank_variants", lambda items: items), \
                patch.object(telelatino, "_cdns", return_value=[{"host": "cdn"}]), \
                patch.object(telelatino, "_cdn_url", lambda code, _cdn: f"http://cdn/{code}"):
            season_no, episode = tv or (1, 1)
            out = telelatino._resolve("1", is_tv=bool(tv), season=season_no, episode=episode)
        return out["error"] or out["stream_url"].rsplit("/", 1)[-1]


class SeasonTests(TeleLatinoCase):
    simpsons = [season(36, "s36", "2024-09-29"), season(37, "s37", "2025-09-28")]

    def test_missing_season_never_serves_another_one(self):
        portal = Portal([series("s37", "Los Simpson T37", "2025-09-28")], [self.simpsons])
        got = self.resolve(portal, ["Los Simpson"], 1989, tv=(38, 2), dates=[(38, "2026-09-27")])
        self.assertEqual(got, "telelatino_no_season")
        self.assertNotIn("v10/startPlayVOD", portal.calls)

    def test_jumps_to_the_sibling_season(self):
        portal = Portal([series("s37", "Los Simpson T37", "2025-09-28")], [self.simpsons])
        got = self.resolve(portal, ["Los Simpson"], 1989, tv=(36, 2), dates=[(36, "2024-09-29")])
        self.assertEqual(got, "s36-e2")

    def test_season_with_a_final_dot_is_not_the_first(self):
        show = [season(1, "a1", "2007-04-22"), season(17, "a17", "2026-11-16")]
        rows = [series("a17", "La que se avecina T17.", "2026-11-16"), series("a1", "La que se avecina T1", "2007-04-22")]
        got = self.resolve(Portal(rows, [show]), ["La que se avecina"], 2007, dates=[(1, "2007-04-22")])
        self.assertEqual(got, "a1-e1")

    def test_missing_episode_is_not_replaced_by_position(self):
        self.assertIsNone(telelatino._episode_id({"simpleProgramList": [
            {"contentId": "x3", "seriesNumber": 3}, {"contentId": "x4", "seriesNumber": 4},
        ]}, 1))
        self.assertEqual(telelatino._episode_id({"simpleProgramList": [{"contentId": "a"}, {"contentId": "b"}]}, 2), "b")

    def test_one_word_titles_match_with_their_season(self):
        rows = [series("h3", "Hechizada T3", "1966-09-15")]
        got = self.resolve(Portal(rows, [[season(3, "h3", "1966-09-15", 33)]]), ["Hechizada"], 1964,
                           tv=(3, 5), dates=[(3, "1966-09-15")])
        self.assertEqual(got, "h3-e5")

    def test_title_match_stays_strict(self):
        rows = [series("x", "Thomas and Friends T1", "1994-09-22")]
        self.assertEqual(self.resolve(Portal(rows), ["Friends"], 1994, dates=[(1, "1994-09-22")]), "telelatino_no_match")


class ReleaseDateTests(TeleLatinoCase):
    def test_same_name_series_are_told_apart_by_date(self):
        old, new = [season(3, "b66", "1967-09-14", 26)], [season(3, "b04", "2004-09-11", 13)]
        rows = [series("b04", "Batman T3", "2004-09-11"), series("b66", "Batman T3", "1967-09-14")]
        got = self.resolve(Portal(rows, [new, old]), ["Batman"], 1966, tv=(3, 1), dates=[(3, "1967-09-14")])
        self.assertEqual(got, "b66-e1")

    def test_season_dated_with_the_show_premiere_is_accepted(self):
        rows = [series("b04", "Batman T4", "2004-09-11")]
        got = self.resolve(Portal(rows, [[season(4, "b04", "2004-09-11")]]), ["Batman"], 2004,
                           tv=(4, 1), dates=[(4, "2006-09-24")])
        self.assertEqual(got, "b04-e1")

    def test_sibling_season_of_another_show_is_rejected(self):
        rows = [series("n2", "Batman T2", "2005-09-10")]
        show = [season(2, "n2", "2005-09-10"), season(3, "n3", "2006-09-10")]
        got = self.resolve(Portal(rows, [show]), ["Batman"], 1966, tv=(3, 1), dates=[(3, "1967-09-14")])
        self.assertEqual(got, "telelatino_no_season")

    def test_same_name_movies_are_told_apart_by_date(self):
        rows = [movie("v22", "Venus", "2022-12-02"), movie("v07", "Venus", "2007-02-23")]
        self.assertEqual(self.resolve(Portal(rows), ["Venus"], 2006, tv=None), "v07")
        self.assertEqual(self.resolve(Portal(rows), ["Venus"], 2010, tv=None), "telelatino_no_match")

    def test_sequel_of_the_next_year_is_not_the_first_movie(self):
        rows = [movie("rr", "My Little Pony: Equestria Girls - Rainbow Rocks", "2014-09-27")]
        titles = ["My Little Pony: Equestria Girls"]
        self.assertEqual(self.resolve(Portal(rows), titles, 2013, tv=None), "telelatino_no_match")
        self.assertEqual(self.resolve(Portal(rows), titles, 2014, tv=None), "rr")

    def test_a_well_dated_sibling_confirms_a_badly_dated_season(self):
        show = [season(1, "l1", "2009-06-17"), season(2, "l2", "2006-04-27")]
        rows = [series("l1", "LazyTown T1", "2009-06-17"), series("l2", "LazyTown T2", "2006-04-27")]
        dates = [(1, "2004-08-16"), (2, "2006-05-08")]
        self.assertEqual(self.resolve(Portal(rows, [show]), ["LazyTown"], 2004, dates=dates), "l1-e1")
        self.assertEqual(
            self.resolve(Portal(rows, [show]), ["LazyTown"], 1994, dates=[(1, "1994-01-01"), (2, "1995-01-01")]),
            "telelatino_no_season",
        )

    def test_without_dates_the_title_decides(self):
        self.assertEqual(self.resolve(Portal([movie("m", "Venus", "")]), ["Venus"], 2006, tv=None), "m")
        self.assertEqual(self.resolve(Portal([movie("m", "Venus", "2022-12-02")]), ["Venus"], None, tv=None), "m")


class TrialTests(unittest.TestCase):
    now = calendar.timegm((2026, 12, 28, 18, 19, 6))

    def test_uses_the_real_expiry_not_the_signup_time(self):
        auths = [{"status": "1", "invalidTime": "2026-12-28 18:19:05", "expInvalidTime": "2026-12-31 18:19:05"}]
        self.assertEqual(telelatino._trial_end(auths, 3, self.now), self.now - 1 + 3 * 86400)

    def test_falls_back_to_the_remaining_days(self):
        auths = [{"status": "1", "invalidTime": "2026-12-28 18:19:05"}]
        self.assertEqual(telelatino._trial_end(auths, "3", self.now), self.now + 3 * 86400)
        self.assertIsNone(telelatino._trial_end(None, None, self.now))

    def saved(self, meta, at):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "sess.json"
        path.write_text(json.dumps({"scalar": "11" * 32, "userToken": "viejo", "meta": meta, "at": at}), encoding="utf-8")
        fresh = patch.dict(telelatino._session_cache, {"sess": None, "at": 0.0})
        where = patch.object(telelatino, "_session_path", return_value=path)
        for item in (fresh, where):
            item.start()
            self.addCleanup(item.stop)
        return path

    def test_old_session_file_keeps_its_device_and_stores_the_new_token(self):
        path = self.saved({"memberUntil": "2026-12-28 18:19:05", "remainingDays": 3}, time.time() - 3600)
        with patch.object(telelatino, "_call", return_value={"userToken": "nuevo"}), \
                patch.object(telelatino, "_activate") as activate:
            self.assertEqual(telelatino._session().user_token, "nuevo")
        activate.assert_not_called()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["userToken"], "nuevo")

    def test_finished_trial_is_not_reused(self):
        self.saved({"remainingDays": 3}, time.time() - 4 * 86400)
        with patch.object(telelatino, "_call") as call, patch.object(telelatino, "_activate", return_value="otro"):
            self.assertEqual(telelatino._session(), "otro")
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
