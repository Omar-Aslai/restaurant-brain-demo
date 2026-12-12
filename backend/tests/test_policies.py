"""Database-mode policies: weekday codes, coverage from the loader's run log, and freshness."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from . import __name__ as _setup  # noqa: F401
from app import policies
_WEEKDAYS = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}  # Monday = 0

LA = ZoneInfo("America/Los_Angeles")


def bounds(day: date) -> tuple[datetime, datetime]:
    return policies._day_bounds(day, LA)


class WeekdayTests(unittest.TestCase):
    def test_server_and_loader_use_the_same_weekday_codes(self):
        monday = date(2026, 12, 7)
        for name, code in _WEEKDAYS.items():
            day = monday + timedelta(days=code)
            self.assertEqual(policies.weekday_number(day), code, name)
            self.assertEqual(day.strftime("%a").upper(), name)


class DayCoverageTests(unittest.TestCase):
    now = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)  # Dec 7, noon in Los Angeles

    def test_a_finished_day_needs_a_run_that_loaded_all_of_it(self):
        start, end = bounds(date(2026, 12, 5))
        self.assertTrue(policies.day_is_covered(start, end, self.now, [(start, end)]))
        self.assertFalse(policies.day_is_covered(start, end, self.now, [(start, end - timedelta(hours=3))]))
        self.assertFalse(policies.day_is_covered(start, end, self.now, []))  # only failed runs: none passed in

    def test_overlapping_runs_still_cover_the_day_once(self):
        start, end = bounds(date(2026, 12, 5))
        self.assertTrue(policies.day_is_covered(start, end, self.now, [(start, end), (start, end)]))

    def test_today_is_covered_once_loaded_from_midnight(self):
        start, end = bounds(date(2026, 12, 7))
        self.assertTrue(policies.day_is_covered(start, end, self.now, [(start, self.now - timedelta(minutes=10))]))
        self.assertFalse(policies.day_is_covered(start, end, self.now, []))

    def test_a_future_day_is_never_covered(self):
        start, end = bounds(date(2026, 12, 8))
        self.assertFalse(policies.day_is_covered(start, end, self.now, [(start, end)]))

    def test_daylight_saving_days_have_their_real_length(self):
        start, end = bounds(date(2026, 11, 1))  # clocks go back: a 25-hour day
        self.assertEqual(end - start, timedelta(hours=25))
        self.assertEqual(policies._local_days(start, end, LA), [date(2026, 11, 1)])


class FreshnessTests(unittest.TestCase):
    now = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)

    def meta(self, loaded):
        with mock.patch.object(policies, "_loaded_until", lambda session, rid, entity: loaded.get(entity)):
            return policies._db_meta("staff_hours", self.now, object(), "rid")

    def test_as_of_is_the_oldest_input_and_fresh_within_two_pulls(self):
        meta = self.meta({"orders": self.now - timedelta(minutes=10), "shifts": self.now - timedelta(minutes=20)})
        self.assertEqual(meta["data_as_of"], (self.now - timedelta(minutes=20)).isoformat())
        self.assertFalse(meta["is_stale"])

    def test_stale_after_two_missed_pulls(self):
        self.assertTrue(self.meta({"orders": self.now - timedelta(minutes=45), "shifts": self.now})["is_stale"])

    def test_never_loaded_is_stale_and_said(self):
        meta = self.meta({"orders": self.now})
        self.assertTrue(meta["is_stale"])
        self.assertIn("POS timesheet have never been loaded.", meta["caveats"])



class StaleFooter(unittest.TestCase):
    """Today's load being late says nothing about a period that already ended."""

    def footer(self, end, as_of="2026-12-07T15:00:00+00:00"):
        from app.ui import meta_for
        meta = {"period_start": "2026-11-23", "period_end": end, "timezone": "America/Los_Angeles",
                "source": "POS orders", "data_as_of": as_of, "is_stale": True, "caveats": []}
        return meta_for({"meta": meta}, loaded_by_day=True).stale

    def test_finished_period_has_no_warning(self):
        self.assertFalse(self.footer("2026-11-29"))

    def test_snapshot_data_keeps_it(self):
        from app.ui import meta_for
        meta = {"period_end": "2026-11-29", "timezone": "America/Los_Angeles", "data_as_of": "2026-12-07T15:00:00+00:00",
                "is_stale": True, "caveats": []}
        self.assertTrue(meta_for({"meta": meta}).stale)  # reviews: a later review may still be missing
        self.assertTrue(policies.loaded_by_day("sales_summary"))
        self.assertFalse(policies.loaded_by_day("review_summary"))

    def test_period_that_includes_today_keeps_it(self):
        self.assertEqual(self.footer("2026-12-07"), "This data may be out of date.")
        # 03:00 UTC on Dec 8 is still Dec 7 in Los Angeles, so Dec 7 is today there.
        self.assertEqual(self.footer("2026-12-07", "2026-12-08T03:00:00+00:00"), "This data may be out of date.")


if __name__ == "__main__":
    unittest.main()
