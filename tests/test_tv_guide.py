from datetime import date, datetime, timezone
from gzip import compress
import json
import unittest
from unittest.mock import patch

from streams import tv_guide


class TvGuideTests(unittest.TestCase):
    def setUp(self):
        cache = patch.dict(tv_guide._CACHE, clear=True)
        cache.start()
        self.addCleanup(cache.stop)

    def test_matching_mjh_channels_share_one_download(self):
        url = "https://i.mjh.nz/.r/sport.m3u8"
        feed = {"mjh-sport": {"mjh_master": url, "programs": [
            [200, "Final"],
            [100, "Semifinal"],
            [300, "Resumen"],
        ]}}
        channel = {"id": "en-mjh-sport", "url": url}
        with patch.object(tv_guide, "_read", return_value=compress(json.dumps(feed).encode())) as read:
            self.assertEqual(tv_guide.programmes(channel, now=150), [
                {"title": "Semifinal", "starts_at": 100, "ends_at": 200},
                {"title": "Final", "starts_at": 200, "ends_at": 300},
                {"title": "Resumen", "starts_at": 300, "ends_at": None},
            ])
            self.assertEqual(tv_guide.programmes(channel, now=310), [])
            self.assertEqual(tv_guide.programmes(dict(channel, url=url.replace("sport", "news")), now=150), [])
            read.assert_called_once_with(tv_guide._MJH_GUIDE)

    def test_unsupported_signal_never_fetches_a_guide(self):
        with patch.object(tv_guide, "_read") as read:
            for channel in (
                {"id": "fifa", "url": "https://example.com/fifa.m3u8"},
                {"id": "senal-colombia", "url": "https://example.com/senal.m3u8"},
                {"id": "en-mjh-sport", "url": "https://example.com/sport.m3u8"},
            ):
                self.assertEqual(tv_guide.programmes(channel), [])
            read.assert_not_called()

    def test_senal_validates_the_published_day_and_uses_bogota_hours(self):
        day = date(2026, 11, 29)
        midnight = int(datetime(2026, 11, 29, 5, tzinfo=timezone.utc).timestamp())
        html = f"""
          <span class="slider-item active" rel-timestamp="{midnight}">29</span>
          <div class="row the_row">
            <div class="the_hour">12:00 am</div>
            <strong>Señal Colombia</strong>
            <p class="parrilla-duration">06h 00m de duración</p>
          </div>
          <div class="row the_row">
            <div class="the_hour">6:00 am</div>
            <strong>Franja Infantil</strong>
            <p class="parrilla-duration">01h 30m de duración</p>
          </div>
        """.encode()
        with patch.object(tv_guide, "_read", return_value=html) as read:
            self.assertEqual(tv_guide._senal_day(day), [
                (midnight + 6 * 3600, midnight + 7 * 3600 + 1800, "Franja Infantil"),
            ])
            read.assert_called_once_with(f"{tv_guide._SENAL_GUIDE}?date={midnight}")
            with self.assertRaises(ValueError):
                tv_guide._senal_day(date(2026, 11, 30))
