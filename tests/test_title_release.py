from unittest import TestCase

from streams.title_release import public_release_date


class TitleReleaseTests(TestCase):
    def test_festival_date_does_not_hide_upcoming_theatrical_release(self):
        data = {
            "release_date": "2026-10-12",
            "release_dates": {"results": [
                {"iso_3166_1": "US", "release_dates": [
                    {"type": 1, "release_date": "2026-10-12T00:00:00.000Z"},
                    {"type": 3, "release_date": "2026-12-11T00:00:00.000Z"},
                ]},
                {"iso_3166_1": "CO", "release_dates": [
                    {"type": 2, "release_date": "2026-12-03T00:00:00.000Z"},
                ]},
            ]},
        }
        self.assertEqual(public_release_date(data, "movie"), "2026-12-03")

    def test_public_digital_release_counts_before_a_later_cinema_date(self):
        data = {"release_dates": {"results": [{"release_dates": [
            {"type": 3, "release_date": "2026-12-11"},
            {"type": 4, "release_date": "2026-10-01"},
        ]}]}}
        self.assertEqual(public_release_date(data, "movie"), "2026-10-01")

    def test_main_date_is_fallback_but_a_festival_alone_is_not_a_public_schedule(self):
        data = {"release_date": "2026-12-02"}
        self.assertEqual(public_release_date(data, "movie"), "2026-12-02")
        data["release_dates"] = {"results": [{"release_dates": [
            {"type": 1, "release_date": "2026-12-02T00:00:00.000Z"},
        ]}]}
        self.assertIsNone(public_release_date(data, "movie"))

    def test_series_check_first_episode_not_next_episode(self):
        data = {"first_air_date": "2024-03-06", "next_episode_to_air": {"air_date": "2026-12-15"}}
        self.assertEqual(public_release_date(data, "tv"), "2024-03-06")
        self.assertIsNone(public_release_date({"first_air_date": "2026-02-30"}, "tv"))

    def test_seasons_publish_their_own_premiere_dates(self):
        from server import season_list

        data = {
            "seasons": [
                {"season_number": 0, "air_date": "2026-01-01"},
                {"season_number": 1, "air_date": "2024-05-02"},
                {"season_number": 2, "air_date": None},
                {"season_number": 3},
            ],
            "next_episode_to_air": {
                "season_number": 2, "episode_number": 1, "air_date": "2027-08-12"
            },
        }
        self.assertEqual(
            [(season["number"], season["air_date"]) for season in season_list(data)],
            [(1, "2024-05-02"), (2, "2027-08-12"), (3, "")],
        )
        data["next_episode_to_air"]["episode_number"] = 2
        self.assertEqual(season_list(data)[1]["air_date"], "")
