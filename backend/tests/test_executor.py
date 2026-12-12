"""The executor is the safety layer between Claude and the query functions."""

from __future__ import annotations

import asyncio
import time
import unittest
from decimal import Decimal
from unittest import mock

from . import __name__ as _setup  # noqa: F401
from app import executor
from app.brain import build_context
from app.jsonutil import dumps

import memory.queries as real


def run(name, args, role="owner"):
    return asyncio.run(executor.run_tool(build_context(role), "toolu_1", name, args))


class Validation(unittest.TestCase):
    def test_unknown_tool(self):
        self.assertEqual(run("drop_tables", {}).code, "BAD_INPUT")

    def test_schema_errors_are_bad_input(self):
        call = run("sales_summary", {"start": "2026-11-23"})
        self.assertEqual(call.code, "BAD_INPUT")
        self.assertIn("end", call.result["error"]["message"])

    def test_extra_arguments_are_rejected(self):
        # restaurant_id can never be passed by Claude
        self.assertEqual(run("menu_lookup", {"search": "taco", "restaurant_id": "x"}).code, "BAD_INPUT")

    def test_bad_date_format(self):
        self.assertEqual(run("get_sales_by_hour", {"date": "Nov 27"}).code, "BAD_INPUT")


class Access(unittest.TestCase):
    def test_manager_cannot_see_staff_or_hourly(self):
        self.assertEqual(run("staff_hours", {"start": "2026-11-23", "end": "2026-11-29", "group_by": "staff"}, "manager").code,
                         "NOT_ALLOWED")
        self.assertEqual(run("get_sales_by_hour", {"date": "2026-11-27"}, "manager").code, "NOT_ALLOWED")

    def test_manager_can_see_sales(self):
        self.assertTrue(run("sales_summary", {"start": "2026-11-23", "end": "2026-11-29"}, "manager").ok)

    def test_unknown_role_is_treated_as_manager(self):
        self.assertEqual(build_context("admin").role, "manager")


class Failures(unittest.TestCase):
    def test_timeout(self):
        def slow(*args, **kwargs):
            time.sleep(0.5)
            return {"ok": True, "data": [], "meta": {}}

        with mock.patch.object(executor, "resolve_function", return_value=slow), \
                mock.patch.object(executor, "get_settings") as settings:
            settings.return_value.tool_timeout_seconds = 0.1
            call = run("menu_lookup", {"search": "taco"})
        self.assertEqual(call.code, "TIMEOUT")

    def test_server_side_errors_are_hidden_from_claude(self):
        def broken(*args, **kwargs):
            raise real.QueryMetadataNotConfigured("server_meta.source must be a non-empty string")

        with mock.patch.object(executor, "resolve_function", return_value=broken):
            call = run("menu_lookup", {"search": "taco"})
        self.assertEqual(call.code, "TIMEOUT")
        self.assertNotIn("server_meta", call.result["error"]["message"])
        self.assertIn("server_meta", call.internal_error)

    def test_unexpected_exception_does_not_escape(self):
        def crash(*args, **kwargs):
            raise ZeroDivisionError("boom")

        with mock.patch.object(executor, "resolve_function", return_value=crash):
            self.assertEqual(run("menu_lookup", {"search": "taco"}).code, "TIMEOUT")

    def test_change_sort_becomes_bad_input(self):
        def change(*args, **kwargs):
            raise real.QueryPolicyNotConfigured("The item_sales change metric has not been defined")

        with mock.patch.object(executor, "resolve_function", return_value=change):
            call = run("item_sales", {"start": "2026-11-23", "end": "2026-11-29"})
        self.assertEqual(call.code, "BAD_INPUT")


class Privacy(unittest.TestCase):
    def test_phone_and_email_removed_from_reviews(self):
        call = run("review_summary", {"start": "2026-11-01", "end": "2026-11-30", "source": "yelp",
                                      "keyword": "catering", "group_by": "none"})
        text = call.result["data"][0]["text"]
        self.assertNotIn("510-555-0142", text)
        self.assertNotIn("@example.com", text)
        self.assertIn("[phone removed]", text)
        self.assertIn("Contact details in review text were removed.", call.result["meta"]["caveats"])


class Money(unittest.TestCase):
    def test_decimals_are_exact_in_json(self):
        self.assertEqual(dumps({"a": Decimal("1240.00"), "b": [Decimal("0.10")]}), '{"a": 1240.00, "b": [0.10]}')

    def test_tool_result_keeps_two_decimals(self):
        call = run("sales_summary", {"start": "2026-11-24", "end": "2026-11-24"})
        self.assertIn('"net_sales": 1240.00', dumps(call.result))


if __name__ == "__main__":
    unittest.main()
