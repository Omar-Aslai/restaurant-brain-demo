"""The chat screen's hours table (ui.table_for for hours_and_closures)."""

from __future__ import annotations

import unittest

from . import __name__ as _setup  # noqa: F401  (pins test settings)
from app import ui

from .test_simulated import call


def hours(date: str | None = None):
    result = call("hours_and_closures", date) if date else call("hours_and_closures")
    return ui.table_for("hours_and_closures", {"date": date} if date else {}, result.get("data"))


class HoursTable(unittest.TestCase):
    def test_full_week_uses_day_names_one_row_each(self):
        view, rows, cols = hours()
        self.assertEqual(view, "table")
        week = rows[:7]
        self.assertEqual([r["day"] for r in week],
                         ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])
        self.assertFalse(any(r["day"].startswith(("Code", "Day ")) for r in rows))
        self.assertEqual([c["key"] for c in cols], ["day", "hours"])

    def test_monday_reads_closed(self):
        _, rows, _ = hours()
        monday = rows[0]
        self.assertEqual(monday["hours"], "Closed")
        self.assertTrue(monday["highlight"])

    def test_open_days_lead_with_dine_in_and_note_what_differs(self):
        _, rows, _ = hours()
        tuesday = rows[1]
        # Simulated data: dine-in and pickup 11 to 9, delivery 11:30 to 8:30.
        self.assertEqual(tuesday["hours"], "11 AM to 9 PM (delivery 11:30 AM to 8:30 PM)")

    def test_holiday_closures_follow_the_week(self):
        _, rows, _ = hours()
        self.assertTrue(any("Christmas" in r["hours"] for r in rows[7:]))

    def test_dated_monday_reads_closed(self):
        _, rows, _ = hours("2026-11-23")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["hours"].startswith("Closed"))

    def test_dated_tuesday_is_one_named_row(self):
        _, rows, _ = hours("2026-11-24")
        self.assertEqual([r["day"] for r in rows], ["Tuesday"])

    def test_names_match_the_executor_weekday_policy(self):
        names = ui._weekday_names()
        self.assertEqual(sorted(names.values()), sorted(ui._DAY_ORDER))
        data = call("hours_and_closures", "2026-11-24")["data"][0]  # a Tuesday
        code = data["opening_hours"][0]["weekday"]
        self.assertEqual(names[code], "Tuesday")


if __name__ == "__main__":
    unittest.main()
