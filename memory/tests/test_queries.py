"""Unit tests for read-only query functions; no database or environment needed."""

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import unittest
from uuid import UUID

from sqlalchemy.dialects import postgresql

from memory.queries import (
    COMPLETED_SALES_STATUSES,
    CoveragePolicyUnresolved,
    CoverageStatus,
    QueryInputError,
    QueryPolicyNotConfigured,
    QueryMetadataNotConfigured,
    RestaurantNotFound,
    customer_personas,
    data_coverage,
    get_sales_by_hour,
    hours_and_closures,
    item_sales,
    menu_lookup,
    menu_price_history,
    promotion_performance,
    _review_keyword_pattern,
    restaurant_facts,
    review_summary,
    sales_summary,
    staff_hours,
    staff_list,
    fold_text,
)


RESTAURANT_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def _sales_row(**values):
    """A sales_summary result row; the money columns a test doesn't set are empty."""
    return SimpleNamespace(**{"gross_sales": None, "discounts": None, "refunds": None, "tax": None, "tips": None,
                              "missing_sales_amounts": 0, **values})


class _Result:
    def __init__(self, *, scalar=None, rows=()):
        self._scalar = scalar
        self._rows = rows

    def scalar_one_or_none(self):
        return self._scalar

    def scalar_one(self):
        return self._scalar

    def all(self):
        return self._rows


class _Session:
    def __init__(self, timezone_name="America/Los_Angeles", rows=(), query_rows=None):
        self.timezone_name = timezone_name
        self.rows = rows
        self.query_rows = query_rows
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return _Result(scalar=self.timezone_name)
        if self.query_rows is not None:
            index = len(self.statements) - 2
            return _Result(rows=self.query_rows[index])
        return _Result(rows=self.rows)


SERVER_META = {
    "source": "POS order export",
    "data_as_of": "2026-11-16T14:15:00-08:00",
    "is_stale": False,
    "caveats": [],
}


class GetSalesByHourTests(unittest.TestCase):
    def test_requires_coverage_policy_without_querying_database(self):
        session = _Session()

        with self.assertRaises(QueryPolicyNotConfigured):
            get_sales_by_hour(session, RESTAURANT_ID, "2026-03-08")

        self.assertEqual(session.statements, [])

    def test_uses_local_day_bounds_and_restaurant_scoped_postgres_query(self):
        session = _Session(rows=[SimpleNamespace(hour=9, orders=4, net_sales=Decimal("82.50"))])
        checked_bounds = []

        def coverage_check(_session, restaurant_id, start, end):
            checked_bounds.append((restaurant_id, start, end))
            return CoverageStatus.COVERED

        result = get_sales_by_hour(
            session,
            RESTAURANT_ID,
            "2026-03-08",  # DST starts in Los Angeles on this date.
            coverage_check=coverage_check,
            server_meta={
                "source": "POS order export",
                "data_as_of": "2026-11-16T14:15:00-08:00",
                "is_stale": False,
                "caveats": [],
            },
        )

        self.assertEqual(set(result), {"ok", "data", "meta"})
        self.assertIs(result["ok"], True)
        self.assertEqual(result["data"], [{"hour": 9, "orders": 4, "net_sales": Decimal("82.50")}])
        self.assertEqual(
            result["meta"],
            {
                "period_start": "2026-03-08",
                "period_end": "2026-03-08",
                "timezone": "America/Los_Angeles",
                "weekday": "Sunday",
                "source": "POS order export",
                "data_as_of": "2026-11-16T14:15:00-08:00",
                "is_stale": False,
                "caveats": [],
                "definitions": {
                    "orders_v1": "Include only sales_order rows with status Charged, Partial Charged, Partial Void, Refund, or Partial Refund; exclude Sent to Kitchen, Payment Declined, Cancelled, and Void. Counted once, on the day it was paid, in the hour it was created (as the POS's Sales Trend).",
                    "net_sales_v1": "Sum of sales_order.net: POS Net Sales per order (gross minus discounts minus refunds; excludes tax, tip and fees); a refund made on a later day is not taken off any hour (sales_summary counts it on the day it was made)",
                    "busiest_v1": "Ranked by order count",
                },
                "row_count": 1,
            },
        )
        self.assertIsInstance(result["data"][0]["net_sales"], Decimal)
        restaurant_id, start, end = checked_bounds[0]
        self.assertEqual(restaurant_id, RESTAURANT_ID)
        self.assertEqual(start, datetime(2026, 3, 8, 8, tzinfo=timezone.utc))
        self.assertEqual(end, datetime(2026, 3, 9, 7, tzinfo=timezone.utc))

        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("sales_order.restaurant_id", sql)
        self.assertIn("sales_order.status IN", sql)
        self.assertIn("sales_order.paid_at >=", sql)
        self.assertIn("sales_order.paid_at <", sql)
        self.assertIn("timezone(", sql)
        self.assertIn("sum(sales_order.net)", sql)
        self.assertIn("ORDER BY orders DESC, hour ASC", sql)
        params = session.statements[1].compile(dialect=postgresql.dialect()).params
        self.assertEqual(params["restaurant_id_1"], RESTAURANT_ID)
        self.assertEqual(tuple(params["status_1"]), COMPLETED_SALES_STATUSES)
        self.assertEqual(params["paid_at_1"], datetime(2026, 3, 8, 8, tzinfo=timezone.utc))
        self.assertEqual(params["paid_at_2"], datetime(2026, 3, 9, 7, tzinfo=timezone.utc))

    def test_caps_hourly_results_at_twenty_and_reports_truncation(self):
        rows = [
            SimpleNamespace(hour=index, orders=24 - index, net_sales=Decimal("1.00"))
            for index in range(21)
        ]
        session = _Session(rows=rows)
        result = get_sales_by_hour(
            session,
            RESTAURANT_ID,
            "2026-03-08",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertEqual(result["data"][0]["hour"], 0)
        self.assertTrue(any("limited to 20 hourly rows" in note for note in result["meta"]["caveats"]))
        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("LIMIT", sql)

    def test_missing_paid_or_refunded_amount_is_not_reported_as_zero(self):
        result = get_sales_by_hour(
            _Session(rows=[SimpleNamespace(
                hour=9,
                orders=1,
                net_sales=Decimal("0.00"),
                missing_sales_amounts=1,
            )]),
            RESTAURANT_ID,
            "2026-04-01",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertIsNone(result["data"][0]["net_sales"])
        self.assertTrue(any(
            "NULL amounts are not treated as zero" in item
            for item in result["meta"]["caveats"]
        ))

    def test_does_not_return_success_with_incomplete_server_metadata(self):
        session = _Session(rows=[SimpleNamespace(hour=9, orders=4, net_sales=Decimal("82.50"))])

        with self.assertRaises(QueryMetadataNotConfigured):
            get_sales_by_hour(
                session,
                RESTAURANT_ID,
                "2026-03-08",
                coverage_check=lambda *_: CoverageStatus.COVERED,
            )

    def test_returns_out_of_coverage_without_running_sales_query(self):
        session = _Session()

        result = get_sales_by_hour(
            session,
            RESTAURANT_ID,
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.OUT_OF_COVERAGE,
        )

        self.assertEqual(
            result,
            {
                "ok": False,
                "error": {
                    "code": "OUT_OF_COVERAGE",
                    "message": "The requested date is outside the data loaded.",
                },
                "meta": {
                    "period_start": "2026-04-02",
                    "period_end": "2026-04-02",
                    "timezone": "America/Los_Angeles",
                    "weekday": "Thursday",
                },
            },
        )
        self.assertEqual(len(session.statements), 1)  # Restaurant timezone lookup only.

    def test_returns_no_data_for_covered_day_without_completed_orders(self):
        session = _Session(rows=[])

        result = get_sales_by_hour(
            session,
            RESTAURANT_ID,
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )

        self.assertEqual(
            result,
            {
                "ok": False,
                "error": {"code": "NO_DATA", "message": "No orders were recorded that day."},
                "meta": {
                    "period_start": "2026-04-02",
                    "period_end": "2026-04-02",
                    "timezone": "America/Los_Angeles",
                    "weekday": "Thursday",
                    "row_count": 0,
                },
            },
        )

    def test_unknown_coverage_is_not_reported_as_no_data_or_uncovered(self):
        session = _Session()

        with self.assertRaises(CoveragePolicyUnresolved):
            get_sales_by_hour(
                session,
                RESTAURANT_ID,
                "2026-04-02",
                coverage_check=lambda *_: CoverageStatus.UNKNOWN,
            )

        self.assertEqual(len(session.statements), 1)

    def test_rejects_datetime_for_date_input(self):
        session = _Session()

        result = get_sales_by_hour(
            session,
            RESTAURANT_ID,
            datetime(2026, 4, 2),
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )

        self.assertEqual(
            result,
            {
                "ok": False,
                "error": {"code": "BAD_INPUT", "message": "date must be a calendar date, not a datetime"},
                "meta": {},
            },
        )
        self.assertEqual(session.statements, [])

    def test_rejects_non_canonical_iso_date(self):
        session = _Session()

        result = get_sales_by_hour(
            session,
            RESTAURANT_ID,
            "20260402",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )

        self.assertEqual(
            result,
            {
                "ok": False,
                "error": {"code": "BAD_INPUT", "message": "date must use YYYY-MM-DD format"},
                "meta": {},
            },
        )
        self.assertEqual(session.statements, [])

    def test_centralized_status_rule_matches_confirmed_list(self):
        self.assertEqual(COMPLETED_SALES_STATUSES, ("Charged", "Partial Charged", "Partial Void", "Refund", "Partial Refund"))
        self.assertNotIn("Sent to Kitchen", COMPLETED_SALES_STATUSES)
        self.assertNotIn("Payment Declined", COMPLETED_SALES_STATUSES)
        self.assertNotIn("Cancelled", COMPLETED_SALES_STATUSES)
        self.assertNotIn("Void", COMPLETED_SALES_STATUSES)

    def test_partial_refund_is_included_and_net_sales_uses_remaining_paid_amount(self):
        session = _Session(rows=[SimpleNamespace(
            hour=16,
            orders=1,
            net_sales=Decimal("6.25"),
            missing_sales_amounts=0,
        )])
        result = get_sales_by_hour(
            session,
            RESTAURANT_ID,
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertEqual(result["data"], [{"hour": 16, "orders": 1, "net_sales": Decimal("6.25")}])
        statement = session.statements[1].compile(dialect=postgresql.dialect())
        self.assertIn("sum(sales_order.net)", str(statement))
        self.assertIn(["Charged", "Partial Charged", "Partial Void", "Refund", "Partial Refund"], statement.params.values())

    def test_missing_restaurant_raises_without_sales_query(self):
        session = _Session(timezone_name=None)

        with self.assertRaises(RestaurantNotFound):
            get_sales_by_hour(
                session,
                RESTAURANT_ID,
                "2026-04-02",
                coverage_check=lambda *_: CoverageStatus.COVERED,
            )

        self.assertEqual(len(session.statements), 1)


class SalesSummaryTests(unittest.TestCase):
    def test_groups_by_local_iso_weekday_and_returns_core_metrics(self):
        session = _Session(rows=[_sales_row(
            group_value=Decimal("3"), orders=5, gross_sales=Decimal("100.00"), discounts=Decimal("3.00"),
            refunds=Decimal("5.75"), net_sales=Decimal("91.25"), tax=Decimal("9.35"), tips=Decimal("12.00"),
        )])
        checked = []

        def coverage_check(_session, restaurant_id, start, end):
            checked.append((restaurant_id, start, end))
            return CoverageStatus.COVERED

        result = sales_summary(
            session,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            group_by="weekday",
            coverage_check=coverage_check,
            server_meta=SERVER_META,
        )

        self.assertEqual(set(result), {"ok", "data", "meta"})
        self.assertIs(result["ok"], True)
        self.assertEqual(
            result["data"],
            [{
                "period": "current", "group_value": 3, "weekday": "Wednesday", "orders": 5,
                "gross_sales": Decimal("100.00"), "discounts": Decimal("3.00"), "refunds": Decimal("5.75"),
                "net_sales": Decimal("91.25"), "tax": Decimal("9.35"), "tips": Decimal("12.00"),
                "average_order_value": Decimal("20.00"),  # gross / orders, as the POS
            }],
        )
        self.assertEqual(result["meta"]["period_start"], "2026-04-01")
        self.assertEqual(result["meta"]["period_end"], "2026-04-02")
        self.assertEqual(result["meta"]["group_by"], "weekday")
        self.assertEqual(result["meta"]["row_count"], 1)
        self.assertEqual(checked, [(
            RESTAURANT_ID,
            datetime(2026, 4, 1, 7, tzinfo=timezone.utc),
            datetime(2026, 4, 3, 7, tzinfo=timezone.utc),
        )])

        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("sales_order.restaurant_id", sql)
        self.assertIn("sales_order.status IN", sql)
        self.assertIn("sales_order.paid_at >=", sql)
        self.assertIn("sales_order.paid_at <", sql)
        self.assertIn("EXTRACT(isodow FROM timezone(", sql)
        self.assertIn("sum(sales_ledger.net)", sql)
        self.assertIn("FROM order_refund JOIN sales_order", sql)  # later refunds count on their own day

    def test_comparison_uses_equal_length_immediately_preceding_range(self):
        current = [_sales_row(group_value=None, orders=8, net_sales=Decimal("120.00"))]
        previous = [_sales_row(group_value=None, orders=6, net_sales=Decimal("90.00"))]
        session = _Session(query_rows=[current, previous])
        covered_periods = []

        def coverage_check(_session, restaurant_id, start, end):
            covered_periods.append((restaurant_id, start, end))
            return CoverageStatus.COVERED

        result = sales_summary(
            session,
            RESTAURANT_ID,
            "2026-04-08",
            "2026-04-09",
            compare_previous=True,
            coverage_check=coverage_check,
            server_meta=SERVER_META,
        )

        self.assertEqual(result["data"][0], {
            "period": "current", "group_value": None, "orders": 8, "gross_sales": None, "discounts": None, "refunds": None, "net_sales": Decimal("120.00"), "tax": None, "tips": None, "average_order_value": None
        })
        self.assertEqual(result["data"][1], {
            "period": "previous", "group_value": None, "orders": 6, "gross_sales": None, "discounts": None, "refunds": None, "net_sales": Decimal("90.00"), "tax": None, "tips": None, "average_order_value": None
        })
        self.assertEqual(result["meta"]["row_count"], 2)
        self.assertEqual(result["meta"]["comparison_period_start"], "2026-04-06")
        self.assertEqual(result["meta"]["comparison_period_end"], "2026-04-07")
        self.assertEqual(len(covered_periods), 2)
        self.assertEqual(covered_periods[1][1], datetime(2026, 4, 6, 7, tzinfo=timezone.utc))
        self.assertEqual(covered_periods[1][2], datetime(2026, 4, 8, 7, tzinfo=timezone.utc))
        self.assertEqual(len(session.statements), 3)  # timezone lookup and two aggregates

    def test_out_of_coverage_identifies_when_comparison_period_failed(self):
        checked_periods = []

        def coverage_check(_session, restaurant_id, start, end):
            checked_periods.append((start, end))
            return CoverageStatus.COVERED if len(checked_periods) == 1 else CoverageStatus.OUT_OF_COVERAGE

        session = _Session()
        result = sales_summary(
            session,
            RESTAURANT_ID,
            "2026-04-08",
            "2026-04-09",
            compare_previous=True,
            coverage_check=coverage_check,
        )

        self.assertEqual(result["ok"], False)
        self.assertEqual(result["error"]["code"], "OUT_OF_COVERAGE")
        self.assertIn("comparison period (2026-04-06 through 2026-04-07)", result["error"]["message"])
        self.assertEqual(result["meta"]["period_start"], "2026-04-08")
        self.assertEqual(result["meta"]["period_end"], "2026-04-09")
        self.assertEqual(result["meta"]["comparison_period_start"], "2026-04-06")
        self.assertEqual(result["meta"]["comparison_period_end"], "2026-04-07")
        self.assertEqual(len(checked_periods), 2)
        self.assertEqual(len(session.statements), 1)  # no aggregate after failed coverage

    def test_day_week_and_dining_option_grouping_use_sales_order_columns(self):
        cases = [
            ("day", datetime(2026, 4, 1), "date_trunc("),
            ("week", datetime(2026, 3, 30), "date_trunc("),
            ("dining_option", "delivery", "sales_order.dining_option"),
        ]
        for group_by, value, sql_fragment in cases:
            with self.subTest(group_by=group_by):
                session = _Session(rows=[_sales_row(group_value=value, orders=2, net_sales=Decimal("20.00"))])
                result = sales_summary(
                    session,
                    RESTAURANT_ID,
                    "2026-04-01",
                    "2026-04-02",
                    group_by=group_by,
                    coverage_check=lambda *_: CoverageStatus.COVERED,
                    server_meta=SERVER_META,
                )

                sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
                self.assertIn(sql_fragment, sql)
                self.assertEqual(result["data"][0]["group_value"], value.date().isoformat() if isinstance(value, datetime) else value)

    def test_no_data_uses_documented_failure_envelope(self):
        result = sales_summary(
            _Session(rows=[]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )

        self.assertEqual(result["ok"], False)
        self.assertEqual(result["error"]["code"], "NO_DATA")
        self.assertEqual(result["meta"]["row_count"], 0)

    def test_missing_paid_or_refunded_amount_is_not_treated_as_zero(self):
        result = sales_summary(
            _Session(rows=[_sales_row(
                group_value=None,
                orders=1,
                net_sales=None,
                missing_sales_amounts=1,
            )]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-01",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertIsNone(result["data"][0]["net_sales"])
        self.assertTrue(any("NULL amounts are not treated as zero" in item for item in result["meta"]["caveats"]))

    def test_out_of_coverage_includes_the_requested_period(self):
        result = sales_summary(
            _Session(),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-03",
            coverage_check=lambda *_: CoverageStatus.OUT_OF_COVERAGE,
        )

        self.assertEqual(result["ok"], False)
        self.assertEqual(result["error"]["code"], "OUT_OF_COVERAGE")
        self.assertEqual(result["meta"]["period_start"], "2026-04-01")
        self.assertEqual(result["meta"]["period_end"], "2026-04-03")
        self.assertEqual(result["meta"]["timezone"], "America/Los_Angeles")

    def test_rejects_invalid_range_and_group_by_with_bad_input(self):
        session = _Session()

        result = sales_summary(session, RESTAURANT_ID, "2026-04-10", "2026-04-09")

        self.assertEqual(result["ok"], False)
        self.assertEqual(result["error"]["code"], "BAD_INPUT")
        self.assertEqual(result["meta"], {})
        self.assertEqual(session.statements, [])

        result = sales_summary(session, RESTAURANT_ID, "2026-04-01", "2026-04-02", group_by=[])
        self.assertEqual(result["error"]["code"], "BAD_INPUT")
        self.assertEqual(session.statements, [])

    def test_caps_grouped_output_at_twenty_and_adds_a_caveat(self):
        rows = [
            _sales_row(group_value=f"option-{index:02d}", orders=1, net_sales=Decimal("1.00"))
            for index in range(21)
        ]
        session = _Session(rows=rows)

        result = sales_summary(
            session,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-30",
            group_by="dining_option",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertIn("Results are limited to 20 groups.", result["meta"]["caveats"])


class ItemSalesTests(unittest.TestCase):
    def test_aggregates_snapshots_keeps_nullable_menu_item_and_uses_dst_bounds(self):
        session = _Session(rows=[SimpleNamespace(
            menu_item_id=None,
            item_name_at_sale="Seasonal wrap",
            quantity=4,
            revenue=Decimal("47.00"),
        )])
        covered = []

        def coverage_check(_session, restaurant_id, start, end):
            covered.append((restaurant_id, start, end))
            return CoverageStatus.COVERED

        result = item_sales(
            session,
            RESTAURANT_ID,
            "2026-03-08",
            "2026-03-08",
            sort_by="revenue",
            direction="desc",
            coverage_check=coverage_check,
            server_meta=SERVER_META,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [{
            "menu_item_id": None,
            "item_name_at_sale": "Seasonal wrap",
            "quantity": 4,
            "revenue": Decimal("47.00"),
        }])
        self.assertEqual(result["meta"]["row_count"], 1)
        self.assertEqual(covered, [(
            RESTAURANT_ID,
            datetime(2026, 3, 8, 8, tzinfo=timezone.utc),
            datetime(2026, 3, 9, 7, tzinfo=timezone.utc),
        )])
        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("JOIN sales_order", sql)
        self.assertIn("order_item.sales_order_id = sales_order.id", sql)
        self.assertIn("LEFT OUTER JOIN menu_item", sql)
        self.assertIn("order_item.menu_item_id = menu_item.id", sql)
        self.assertIn("order_item.restaurant_id", sql)
        self.assertIn("sales_order.restaurant_id", sql)
        self.assertIn("sales_order.status IN", sql)
        self.assertIn("sales_order.paid_at >=", sql)
        self.assertIn("sales_order.paid_at <", sql)
        self.assertIn("order_item.quantity", sql)
        self.assertIn("order_item.unit_price * order_item.quantity", sql)
        self.assertIn("menu_item.restaurant_id", sql)
        self.assertIn("LIMIT ", sql)
        self.assertNotIn("menu_item.current_price", sql)
        self.assertNotIn("menu_item.name", sql)

    def test_linked_menu_item_does_not_replace_sale_time_name(self):
        menu_item_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        session = _Session(rows=[SimpleNamespace(
            menu_item_id=menu_item_id,
            item_name_at_sale="Old menu name",
            quantity=2,
            revenue=Decimal("18.00"),
        )])
        result = item_sales(
            session,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-01",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertEqual(result["data"][0]["menu_item_id"], str(menu_item_id))
        self.assertEqual(result["data"][0]["item_name_at_sale"], "Old menu name")

    def test_comparison_uses_prior_equal_length_period_and_preserves_decimal_values(self):
        session = _Session(rows=[SimpleNamespace(
            menu_item_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
            item_name_at_sale="Soup",
            quantity=3,
            revenue=Decimal("30.00"),
            previous_quantity=5,
            previous_revenue=Decimal("45.00"),
        )])
        periods = []

        def coverage_check(_session, restaurant_id, start, end):
            periods.append((restaurant_id, start, end))
            return CoverageStatus.COVERED

        result = item_sales(
            session,
            RESTAURANT_ID,
            "2026-04-08",
            "2026-04-09",
            compare_previous=True,
            coverage_check=coverage_check,
            server_meta=SERVER_META,
        )

        self.assertEqual(result["data"][0]["previous_quantity"], 5)
        self.assertEqual(result["data"][0]["previous_revenue"], Decimal("45.00"))
        self.assertNotIn("quantity_change", result["data"][0])
        self.assertNotIn("revenue_change", result["data"][0])
        self.assertEqual(result["meta"]["comparison_period_start"], "2026-04-06")
        self.assertEqual(result["meta"]["comparison_period_end"], "2026-04-07")
        self.assertEqual(len(periods), 2)
        self.assertEqual(periods[1][1], datetime(2026, 4, 6, 7, tzinfo=timezone.utc))
        self.assertEqual(periods[1][2], datetime(2026, 4, 8, 7, tzinfo=timezone.utc))
        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("sales_order.paid_at >=", sql)
        self.assertIn("sales_order.paid_at <", sql)
        self.assertIn("previous_quantity", sql)

    def test_rejects_invalid_dates_sort_direction_and_limit_before_query(self):
        for overrides in (
            {"start": "2026-04-03", "end": "2026-04-02"},
            {"sort_by": "popularity"},
            {"direction": []},
            {"limit": 201},
        ):
            with self.subTest(overrides=overrides):
                session = _Session()
                args = {"start": "2026-04-01", "end": "2026-04-02"}
                args.update(overrides)
                result = item_sales(session, RESTAURANT_ID, **args)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "BAD_INPUT")
                self.assertEqual(session.statements, [])

    def test_change_sort_is_held_until_its_metric_is_defined(self):
        session = _Session()
        with self.assertRaises(QueryPolicyNotConfigured):
            item_sales(
                session,
                RESTAURANT_ID,
                "2026-04-01",
                "2026-04-02",
                sort_by="change",
                compare_previous=True,
                coverage_check=lambda *_: CoverageStatus.COVERED,
            )
        self.assertEqual(session.statements, [])

    def test_uncovered_comparison_period_is_identified_and_prevents_aggregate(self):
        calls = []
        session = _Session()

        def coverage_check(_session, restaurant_id, start, end):
            calls.append((start, end))
            return CoverageStatus.COVERED if len(calls) == 1 else CoverageStatus.OUT_OF_COVERAGE

        result = item_sales(
            session,
            RESTAURANT_ID,
            "2026-04-08",
            "2026-04-09",
            compare_previous=True,
            coverage_check=coverage_check,
        )

        self.assertEqual(result["error"]["code"], "OUT_OF_COVERAGE")
        self.assertIn("comparison period (2026-04-06 through 2026-04-07)", result["error"]["message"])
        self.assertEqual(result["meta"]["comparison_period_start"], "2026-04-06")
        self.assertEqual(result["meta"]["comparison_period_end"], "2026-04-07")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(session.statements), 1)

    def test_no_data_and_limit_caveat_follow_the_query_contract(self):
        empty = item_sales(
            _Session(rows=[]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertFalse(empty["ok"])
        self.assertEqual(empty["error"]["code"], "NO_DATA")
        self.assertEqual(empty["meta"]["row_count"], 0)

        rows = [SimpleNamespace(
            menu_item_id=None,
            item_name_at_sale=f"Item {index:02d}",
            quantity=1,
            revenue=Decimal("1.00"),
        ) for index in range(21)]
        limited = item_sales(
            _Session(rows=rows),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertEqual(len(limited["data"]), 20)
        self.assertEqual(limited["meta"]["row_count"], 20)
        self.assertIn("Results are limited to 20 items.", limited["meta"]["caveats"])


class PromotionPerformanceTests(unittest.TestCase):
    def test_aggregates_orders_through_nullable_promotion_fk_with_tenant_scoping(self):
        session = _Session(rows=[SimpleNamespace(
            promotion_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
            code=None,
            title="Lunch special",
            orders=3,
            linked_order_gross=Decimal("75.00"),
            linked_order_net=Decimal("60.00"),
            orders_with_discount_recorded=2,
            linked_order_discount_total=Decimal("10.00"),
        )])
        coverage = []

        def coverage_check(_session, restaurant_id, start, end):
            coverage.append((restaurant_id, start, end))
            return CoverageStatus.COVERED

        result = promotion_performance(
            session,
            RESTAURANT_ID,
            "2026-03-08",
            "2026-03-08",
            coverage_check=coverage_check,
            server_meta=SERVER_META,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"][0]["code"], None)
        self.assertEqual(result["data"][0]["title"], "Lunch special")
        self.assertEqual(result["data"][0]["orders"], 3)
        self.assertEqual(result["data"][0]["linked_order_gross"], Decimal("75.00"))
        self.assertEqual(result["data"][0]["linked_order_net"], Decimal("60.00"))
        self.assertEqual(result["data"][0]["linked_order_discount_total"], Decimal("10.00"))
        self.assertEqual(result["data"][0]["orders_with_discount_recorded"], 2)
        self.assertEqual(result["meta"]["row_count"], 1)
        self.assertTrue(any("not necessarily caused" in caveat for caveat in result["meta"]["caveats"]))
        self.assertEqual(coverage, [(
            RESTAURANT_ID,
            datetime(2026, 3, 8, 8, tzinfo=timezone.utc),
            datetime(2026, 3, 9, 7, tzinfo=timezone.utc),
        )])

        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("JOIN sales_order", sql)
        self.assertIn("sales_order.promotion_id = promotion.id", sql)
        self.assertIn("sales_order.restaurant_id", sql)
        self.assertIn("promotion.restaurant_id", sql)
        self.assertIn("sales_order.status IN", sql)
        self.assertIn("sales_order.paid_at >=", sql)
        self.assertIn("sales_order.paid_at <", sql)
        self.assertIn("count(sales_order.id)", sql)
        self.assertIn("sum(sales_order.gross)", sql)
        self.assertIn("sum(sales_order.net)", sql)
        self.assertIn("sum(sales_order.discount)", sql)
        self.assertNotIn("sales_order.promotion_id IS NULL", sql)
        params = session.statements[1].compile(dialect=postgresql.dialect()).params
        self.assertIn(list(COMPLETED_SALES_STATUSES), params.values())

    def test_code_filter_is_optional_and_exact_when_provided(self):
        for code, expected_fragment in ((None, ""), ("LUNCH", "promotion.code =")):
            with self.subTest(code=code):
                session = _Session(rows=[SimpleNamespace(
                    promotion_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
                    code=code,
                    title="Lunch special",
                    orders=1,
                    linked_order_gross=Decimal("25.00"),
                    linked_order_net=Decimal("20.00"),
                    orders_with_discount_recorded=1,
                    linked_order_discount_total=Decimal("5.00"),
                )])
                result = promotion_performance(
                    session,
                    RESTAURANT_ID,
                    "2026-04-01",
                    "2026-04-02",
                    code=code,
                    coverage_check=lambda *_: CoverageStatus.COVERED,
                    server_meta=SERVER_META,
                )
                sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
                if expected_fragment:
                    self.assertIn(expected_fragment, sql)
                else:
                    self.assertNotIn("promotion.code =", sql)
                self.assertTrue(result["ok"])

    def test_missing_paid_or_refunded_amount_makes_linked_net_unavailable(self):
        row = SimpleNamespace(
            promotion_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
            code="SYNTH",
            title="Synthetic promotion",
            orders=1,
            linked_order_gross=Decimal("12.00"),
            linked_order_net=Decimal("0.00"),
            missing_sales_amounts=1,
            orders_with_discount_recorded=0,
            linked_order_discount_total=None,
        )
        result = promotion_performance(
            _Session(rows=[row]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-01",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertIsNone(result["data"][0]["linked_order_net"])
        self.assertTrue(any("NULL amounts are not treated as zero" in item for item in result["meta"]["caveats"]))

    def test_null_order_promotion_fk_cannot_be_mistaken_for_a_promotion_use(self):
        # A sales_order with promotion_id=NULL cannot match this inner join.
        session = _Session(rows=[])
        result = promotion_performance(
            session,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "NO_DATA")
        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("sales_order.promotion_id = promotion.id", sql)

    def test_bad_inputs_no_data_and_truncation(self):
        invalid = _Session()
        result = promotion_performance(
            invalid,
            RESTAURANT_ID,
            "2026-04-03",
            "2026-04-02",
            code="PROMO",
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "BAD_INPUT")
        self.assertEqual(invalid.statements, [])

        invalid_code = promotion_performance(
            invalid,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            code="  ",
        )
        self.assertEqual(invalid_code["error"]["code"], "BAD_INPUT")

        rows = [SimpleNamespace(
            promotion_id=UUID(int=index + 1),
            code=f"P{index}",
            title=f"Promo {index:02d}",
            orders=1,
            linked_order_gross=Decimal("10.00"),
            linked_order_net=Decimal("8.00"),
            orders_with_discount_recorded=0,
            linked_order_discount_total=None,
        ) for index in range(21)]
        result = promotion_performance(
            _Session(rows=rows),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("Results are limited to 20" in caveat for caveat in result["meta"]["caveats"]))
        self.assertEqual(result["data"][0]["orders_with_discount_recorded"], 0)
        self.assertIsNone(result["data"][0]["linked_order_discount_total"])

    def test_out_of_coverage_uses_documented_error_without_aggregate(self):
        session = _Session()
        result = promotion_performance(
            session,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-03",
            coverage_check=lambda *_: CoverageStatus.OUT_OF_COVERAGE,
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "OUT_OF_COVERAGE")
        self.assertEqual(result["meta"]["period_start"], "2026-04-01")
        self.assertEqual(result["meta"]["period_end"], "2026-04-03")
        self.assertEqual(result["meta"]["timezone"], "America/Los_Angeles")
        self.assertEqual(len(session.statements), 1)


class StaffHoursTests(unittest.TestCase):
    def test_staff_group_uses_recorded_hours_and_scopes_shift_staff_join(self):
        session = _Session(rows=[SimpleNamespace(
            staff_member_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
            staff_name="Alex",
            shifts=2,
            regular_hours=Decimal("14.00"),
            overtime_hours=Decimal("2.50"),
            regular_hour_records=2,
            overtime_hour_records=1,
        )])
        result = staff_hours(
            session,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            "staff",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"][0]["staff_name"], "Alex")
        self.assertEqual(result["data"][0]["regular_hours"], Decimal("14.00"))
        self.assertEqual(result["data"][0]["overtime_hours"], Decimal("2.50"))
        self.assertEqual(result["data"][0]["overtime_hour_records"], 1)
        self.assertEqual(len(session.statements), 2)  # timezone and shifts only
        sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        self.assertIn("JOIN staff_member", sql)
        self.assertIn("shift.staff_member_id = staff_member.id", sql)
        self.assertIn("shift.restaurant_id", sql)
        self.assertIn("staff_member.restaurant_id", sql)
        self.assertIn("shift.clock_in_at >=", sql)
        self.assertIn("shift.clock_in_at <", sql)
        self.assertIn("sum(shift.regular_hours)", sql)
        self.assertIn("sum(shift.overtime_hours)", sql)
        self.assertNotIn("sales_order", sql)

    def test_day_group_aligns_independent_daily_shift_and_sales_totals(self):
        shift_rows = [SimpleNamespace(
            day=date(2026, 4, 1), shifts=1,
            regular_hours=Decimal("8.00"), overtime_hours=None,
            regular_hour_records=1, overtime_hour_records=0,
        )]
        sales_rows = [SimpleNamespace(
            day=date(2026, 4, 2), orders=4, net_sales=Decimal("160.00"),
        )]
        session = _Session(query_rows=[shift_rows, sales_rows])
        result = staff_hours(
            session,
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-02",
            "day",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertEqual(result["data"], [
            {
                "day": "2026-04-01", "shifts": 1,
                "regular_hours": Decimal("8.00"), "overtime_hours": None,
                "regular_hour_records": 1, "overtime_hour_records": 0,
                "orders": 0, "net_sales": Decimal("0.00"),
            },
            {
                "day": "2026-04-02", "shifts": 0,
                "regular_hours": None, "overtime_hours": None,
                "regular_hour_records": 0, "overtime_hour_records": 0,
                "orders": 4, "net_sales": Decimal("160.00"),
            },
        ])
        self.assertTrue(any("not attributed to staff" in caveat for caveat in result["meta"]["caveats"]))
        shift_sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        sales_sql = str(session.statements[2].compile(dialect=postgresql.dialect()))
        self.assertIn("date(timezone(", shift_sql)
        self.assertIn("shift.restaurant_id", shift_sql)
        self.assertIn("date(timezone(", sales_sql)
        self.assertIn("sales_order.restaurant_id", sales_sql)
        self.assertIn("sales_order.status IN", sales_sql)
        self.assertIn("sales_order.paid_at >=", sales_sql)
        self.assertIn("sales_order.paid_at <", sales_sql)
        self.assertIn("sum(sales_ledger.net)", sales_sql)
        sales_params = session.statements[2].compile(dialect=postgresql.dialect()).params
        self.assertIn(list(COMPLETED_SALES_STATUSES), sales_params.values())

    def test_rejects_bad_range_or_group_and_reports_out_of_coverage(self):
        session = _Session()
        bad_range = staff_hours(
            session, RESTAURANT_ID, "2026-04-03", "2026-04-02", "staff",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )
        self.assertEqual(bad_range["error"]["code"], "BAD_INPUT")
        self.assertEqual(session.statements, [])

        bad_group = staff_hours(
            session, RESTAURANT_ID, "2026-04-01", "2026-04-02", "team",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )
        self.assertEqual(bad_group["error"]["code"], "BAD_INPUT")
        self.assertEqual(session.statements, [])

        uncovered = staff_hours(
            session, RESTAURANT_ID, "2026-04-01", "2026-04-02", "staff",
            coverage_check=lambda *_: CoverageStatus.OUT_OF_COVERAGE,
        )
        self.assertEqual(uncovered["error"]["code"], "OUT_OF_COVERAGE")
        self.assertEqual(uncovered["meta"]["period_end"], "2026-04-02")
        self.assertEqual(len(session.statements), 1)

    def test_day_group_uses_central_status_rule_and_no_data_is_documented(self):
        day_session = _Session(query_rows=[[], []])
        day_result = staff_hours(
            day_session, RESTAURANT_ID, "2026-04-01", "2026-04-01", "day",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )
        self.assertEqual(day_result["error"]["code"], "NO_DATA")
        sales_compiled = day_session.statements[2].compile(dialect=postgresql.dialect())
        self.assertIn("sum(sales_ledger.net)", str(sales_compiled))
        self.assertIn(list(COMPLETED_SALES_STATUSES), sales_compiled.params.values())

        staff_empty = staff_hours(
            _Session(rows=[]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-01",
            "staff",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )
        self.assertEqual(staff_empty["error"]["code"], "NO_DATA")
        self.assertEqual(staff_empty["error"]["message"], "No shifts were recorded in the requested period.")

        empty = staff_hours(
            _Session(query_rows=[[], []]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-01",
            "day",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )
        self.assertEqual(empty["error"]["code"], "NO_DATA")
        self.assertEqual(empty["meta"]["row_count"], 0)

    def test_day_group_does_not_treat_missing_order_amount_as_zero(self):
        result = staff_hours(
            _Session(query_rows=[[], [SimpleNamespace(
                day=date(2026, 4, 1),
                orders=1,
                net_sales=None,
                missing_sales_amounts=1,
            )]]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-01",
            "day",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertEqual(result["data"][0]["orders"], 1)
        self.assertIsNone(result["data"][0]["net_sales"])
        self.assertTrue(any("NULL amounts are not treated as zero" in item for item in result["meta"]["caveats"]))

    def test_staff_results_are_limited_to_twenty_and_marked_truncated(self):
        rows = [SimpleNamespace(
            staff_member_id=UUID(int=index + 1),
            staff_name=f"Staff {index:02d}",
            shifts=1,
            regular_hours=Decimal("8.00"),
            overtime_hours=Decimal(index),
            regular_hour_records=1,
            overtime_hour_records=1,
        ) for index in range(21)]
        result = staff_hours(
            _Session(rows=rows),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-04-30",
            "staff",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 rows" in caveat for caveat in result["meta"]["caveats"]))


class ReviewSummaryTests(unittest.TestCase):
    def test_keyword_pattern_escapes_postgresql_like_metacharacters(self):
        self.assertEqual(
            _review_keyword_pattern(r"50%_\off"),
            r"%50\%\_\\off%",
        )

    def test_review_rows_use_published_date_source_keyword_and_local_timezone(self):
        session = _Session(rows=[SimpleNamespace(
            source="google",
            published_at=datetime(2026, 3, 8, 17, tzinfo=timezone.utc),
            rating=Decimal("4.5"),
            text="Great service and fresh food",
        )])
        checked = []

        def coverage_check(_session, restaurant_id, start, end):
            checked.append((restaurant_id, start, end))
            return CoverageStatus.COVERED

        result = review_summary(
            session,
            RESTAURANT_ID,
            "2026-03-08",
            "2026-03-08",
            "google",
            r"50%_\off",
            "none",
            coverage_check=coverage_check,
            server_meta=SERVER_META,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [{
            "source": "google",
            "published_at": "2026-03-08T10:00:00-07:00",
            "rating": Decimal("4.5"),
            "text": "Great service and fresh food",
        }])
        self.assertEqual(result["meta"]["source_filter"], "google")
        self.assertEqual(checked, [(
            RESTAURANT_ID,
            datetime(2026, 3, 8, 8, tzinfo=timezone.utc),
            datetime(2026, 3, 9, 7, tzinfo=timezone.utc),
        )])
        compiled = session.statements[1].compile(dialect=postgresql.dialect())
        sql = str(compiled)
        self.assertIn("review.restaurant_id", sql)
        self.assertIn("review.source =", sql)
        self.assertIn("review.published_at >=", sql)
        self.assertIn("review.published_at <", sql)
        self.assertIn("review.text ILIKE", sql)
        self.assertIn("ESCAPE", sql)
        self.assertIn(r"%50\%\_\\off%", compiled.params.values())
        self.assertNotIn("reviewer_name", sql)
        self.assertNotIn("JOIN", sql)

    def test_month_group_averages_only_non_null_ratings(self):
        session = _Session(rows=[SimpleNamespace(
            month=datetime(2026, 3, 1),
            reviews=4,
            rated_reviews=3,
            average_rating=Decimal("4.2"),
        )])
        result = review_summary(
            session,
            RESTAURANT_ID,
            "2026-03-01",
            "2026-03-31",
            "yelp",
            "food",
            "month",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertEqual(result["data"], [{
            "month": "2026-03",
            "reviews": 4,
            "rated_reviews": 3,
            "average_rating": Decimal("4.2"),
        }])
        compiled = session.statements[1].compile(dialect=postgresql.dialect())
        sql = str(compiled)
        self.assertIn("date_trunc(", sql)
        self.assertIn("timezone(", sql)
        self.assertIn("month", compiled.params.values())
        self.assertIn("count(review.id)", sql)
        self.assertIn("count(review.rating)", sql)
        self.assertIn("avg(review.rating)", sql)

    def test_bad_inputs_no_data_coverage_and_limit(self):
        invalid = _Session()
        for values in (
            ("2026-04-03", "2026-04-02", "google", "food", "none"),
            ("2026-04-01", "2026-04-02", "amazon", "food", "none"),
            ("2026-04-01", "2026-04-02", "google", " ", "none"),
            ("2026-04-01", "2026-04-02", "google", "food", "year"),
        ):
            result = review_summary(invalid, RESTAURANT_ID, *values)
            self.assertEqual(result["error"]["code"], "BAD_INPUT")
            self.assertEqual(invalid.statements, [])

        uncovered = review_summary(
            invalid, RESTAURANT_ID, "2026-04-01", "2026-04-02", "google", "food", "none",
            coverage_check=lambda *_: CoverageStatus.OUT_OF_COVERAGE,
        )
        self.assertEqual(uncovered["error"]["code"], "OUT_OF_COVERAGE")
        self.assertEqual(len(invalid.statements), 1)

        empty = review_summary(
            _Session(rows=[]), RESTAURANT_ID, "2026-04-01", "2026-04-02", "google", "food", "none",
            coverage_check=lambda *_: CoverageStatus.COVERED,
        )
        self.assertEqual(empty["error"]["code"], "NO_DATA")
        self.assertEqual(empty["meta"]["row_count"], 0)

        rows = [SimpleNamespace(
            source="google",
            published_at=datetime(2026, 4, 1, index, tzinfo=timezone.utc),
            rating=None,
            text=f"Review {index}",
        ) for index in range(21)]
        limited = review_summary(
            _Session(rows=rows), RESTAURANT_ID, "2026-04-01", "2026-04-02", "google", "review", "none",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )
        self.assertEqual(len(limited["data"]), 20)
        self.assertEqual(limited["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 rows" in caveat for caveat in limited["meta"]["caveats"]))

    def test_day_result_cap_and_truncation_apply_after_merging_sources(self):
        first_day = date(2026, 4, 1)
        shift_rows = [SimpleNamespace(
            day=first_day + timedelta(days=2 * index),
            shifts=1,
            regular_hours=Decimal("8.00"),
            overtime_hours=Decimal("0.00"),
            regular_hour_records=1,
            overtime_hour_records=1,
        ) for index in range(21)]
        sales_rows = [SimpleNamespace(
            day=first_day + timedelta(days=2 * index + 1),
            orders=2,
            net_sales=Decimal("20.00"),
        ) for index in range(21)]
        result = staff_hours(
            _Session(query_rows=[shift_rows, sales_rows]),
            RESTAURANT_ID,
            "2026-04-01",
            "2026-05-12",
            "day",
            coverage_check=lambda *_: CoverageStatus.COVERED,
            server_meta=SERVER_META,
        )

        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["data"][0]["day"], "2026-04-01")
        self.assertEqual(result["data"][-1]["day"], "2026-04-20")
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 rows" in caveat for caveat in result["meta"]["caveats"]))


class CustomerPersonasTests(unittest.TestCase):
    class Session:
        def __init__(self, rows=()):
            self.rows = rows
            self.statements = []

        def execute(self, statement):
            self.statements.append(statement)
            return _Result(rows=self.rows)

    def test_returns_stored_estimates_scoped_to_restaurant_without_joins(self):
        generated_at = datetime(2026, 11, 20, 12, 30, tzinfo=timezone.utc)
        session = self.Session(rows=[SimpleNamespace(
            name="Weekend families",
            description="Groups visiting for weekend lunch",
            estimated_size=120,
            generated_at=generated_at,
        )])

        result = customer_personas(session, RESTAURANT_ID, server_meta=SERVER_META)

        self.assertEqual(result["ok"], True)
        self.assertNotIn("error", result)
        self.assertEqual(result["data"], [{
            "name": "Weekend families",
            "description": "Groups visiting for weekend lunch",
            "estimated_size": 120,
            "generated_at": generated_at.isoformat(),
        }])
        self.assertEqual(result["meta"]["row_count"], 1)
        self.assertEqual(result["meta"]["source"], SERVER_META["source"])
        self.assertEqual(result["meta"]["data_as_of"], SERVER_META["data_as_of"])
        self.assertEqual(result["meta"]["is_stale"], SERVER_META["is_stale"])
        self.assertIsInstance(result["meta"]["caveats"], list)
        self.assertIn("estimates", " ".join(result["meta"]["caveats"]))
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("customer_persona.restaurant_id", sql)
        self.assertIn("customer_persona.generated_at", sql)
        self.assertIn("customer_persona.size", sql)
        self.assertNotIn("customer_persona.rule", sql)
        self.assertNotIn("JOIN", sql)

    def test_null_estimated_size_is_preserved_and_empty_result_is_no_data(self):
        row = SimpleNamespace(
            name="New guests",
            description=None,
            estimated_size=None,
            generated_at=datetime(2026, 11, 20, tzinfo=timezone.utc),
        )
        result = customer_personas(self.Session(rows=[row]), RESTAURANT_ID, server_meta=SERVER_META)
        self.assertIsNone(result["data"][0]["description"])
        self.assertIsNone(result["data"][0]["estimated_size"])

        empty = customer_personas(self.Session(), RESTAURANT_ID)
        self.assertEqual(empty["error"]["code"], "NO_DATA")
        self.assertEqual(empty["meta"]["row_count"], 0)

    def test_invalid_tenant_and_result_limit(self):
        invalid = self.Session()
        with self.assertRaises(QueryInputError):
            customer_personas(invalid, "not-a-uuid")
        self.assertEqual(invalid.statements, [])

        rows = [SimpleNamespace(
            name=f"Persona {index:02d}",
            description=None,
            estimated_size=index,
            generated_at=datetime(2026, 11, 20, tzinfo=timezone.utc),
        ) for index in range(21)]
        session = self.Session(rows=rows)
        result = customer_personas(session, RESTAURANT_ID, server_meta=SERVER_META)
        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 rows" in caveat for caveat in result["meta"]["caveats"]))
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("LIMIT", sql)


class HoursAndClosuresTests(unittest.TestCase):
    def test_date_filters_weekday_hours_and_inclusive_closures_by_restaurant(self):
        session = _Session(query_rows=[
            [SimpleNamespace(weekday=6, service="dine_in", open_time=time(11), close_time=time(20))],
            [SimpleNamespace(
                start_date=date(2026, 3, 8),
                end_date=date(2026, 3, 10),
                reason="Private event",
            )],
        ])
        result = hours_and_closures(
            session,
            RESTAURANT_ID,
            "2026-03-08",
            weekday_number=lambda query_date: query_date.weekday(),
            server_meta=SERVER_META,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [{
            "date": "2026-03-08",
            "opening_hours": [{
                "weekday": 6,
                "service": "dine_in",
                "open_time": "11:00:00",
                "close_time": "20:00:00",
                "weekday_name": "Sunday",
            }],
            "closures": [{
                "start_date": "2026-03-08",
                "end_date": "2026-03-10",
                "reason": "Private event",
            }],
            "weekday_name": "Sunday",
            "has_scheduled_hours": True,
            "is_closed_by_recorded_closure": True,
        }])
        self.assertEqual(result["meta"]["timezone"], "America/Los_Angeles")
        self.assertEqual(result["meta"]["row_count"], 2)
        self.assertEqual(result["meta"]["source"], SERVER_META["source"])
        self.assertEqual(result["meta"]["data_as_of"], SERVER_META["data_as_of"])
        self.assertEqual(result["meta"]["is_stale"], SERVER_META["is_stale"])
        self.assertTrue(any("caller-supplied weekday-numbering" in note for note in result["meta"]["caveats"]))

        hours_sql = str(session.statements[1].compile(dialect=postgresql.dialect()))
        closure_sql = str(session.statements[2].compile(dialect=postgresql.dialect()))
        self.assertIn("opening_hours.restaurant_id", hours_sql)
        self.assertIn("opening_hours.weekday =", hours_sql)
        self.assertIn(6, session.statements[1].compile(dialect=postgresql.dialect()).params.values())
        self.assertNotIn("JOIN", hours_sql)
        self.assertIn("closure.restaurant_id", closure_sql)
        self.assertIn("closure.start_date <=", closure_sql)
        self.assertIn("closure.end_date >=", closure_sql)
        self.assertNotIn("JOIN", closure_sql)

    def test_optional_date_lists_schedules_and_closures_and_preserves_null_reason(self):
        session = _Session(query_rows=[
            [SimpleNamespace(weekday=0, service="pickup", open_time=time(9), close_time=time(17))],
            [SimpleNamespace(
                start_date=date(2026, 12, 25),
                end_date=date(2026, 12, 25),
                reason=None,
            )],
        ])
        result = hours_and_closures(session, RESTAURANT_ID, server_meta=SERVER_META)
        self.assertIsNone(result["data"][0]["date"])
        self.assertEqual(result["data"][0]["opening_hours"][0]["weekday"], 0)
        self.assertNotIn("weekday_name", result["data"][0]["opening_hours"][0])
        self.assertIsNone(result["data"][0]["closures"][0]["reason"])
        self.assertNotIn("has_scheduled_hours", result["data"][0])

    def test_dated_weekday_without_hours_is_closed_by_schedule(self):
        # 2026-03-09 is a Monday: no Monday hours, but the restaurant has hours on other days.
        session = _Session(query_rows=[[], [], [SimpleNamespace(id=1)]])
        result = hours_and_closures(
            session, RESTAURANT_ID, "2026-03-09",
            weekday_number=lambda query_date: query_date.weekday(), server_meta=SERVER_META,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [{
            "date": "2026-03-09",
            "opening_hours": [],
            "closures": [],
            "weekday_name": "Monday",
            "has_scheduled_hours": False,
            "is_closed_by_recorded_closure": False,
        }])
        self.assertEqual(result["meta"]["row_count"], 0)
        self.assertTrue(any("closed that day" in note for note in result["meta"]["caveats"]))
        exists_sql = str(session.statements[3].compile(dialect=postgresql.dialect()))
        self.assertIn("opening_hours.restaurant_id", exists_sql)
        self.assertNotIn("opening_hours.weekday =", exists_sql)
        self.assertIn("LIMIT", exists_sql)

    def test_dated_query_is_no_data_when_no_hours_are_recorded_at_all(self):
        session = _Session(query_rows=[[], [], []])
        result = hours_and_closures(
            session, RESTAURANT_ID, "2026-03-09",
            weekday_number=lambda query_date: query_date.weekday(), server_meta=SERVER_META,
        )
        self.assertEqual(result["error"]["code"], "NO_DATA")
        self.assertEqual(result["error"]["message"], "No opening hours are recorded for this restaurant.")

    def test_closure_on_a_closed_weekday_needs_no_extra_query(self):
        session = _Session(query_rows=[[], [SimpleNamespace(
            start_date=date(2026, 12, 28), end_date=date(2026, 12, 28), reason="Holiday",
        )]])
        result = hours_and_closures(
            session, RESTAURANT_ID, "2026-12-28",
            weekday_number=lambda query_date: query_date.weekday(), server_meta=SERVER_META,
        )
        self.assertTrue(result["ok"])
        self.assertFalse(result["data"][0]["has_scheduled_hours"])
        self.assertTrue(result["data"][0]["is_closed_by_recorded_closure"])
        self.assertEqual(len(session.statements), 3)  # timezone, hours, closures: no existence check

    def test_bad_date_no_data_and_limits(self):
        invalid = _Session()
        bad = hours_and_closures(invalid, RESTAURANT_ID, "2026-02-30")
        self.assertEqual(bad["error"]["code"], "BAD_INPUT")
        self.assertEqual(invalid.statements, [])

        with self.assertRaises(QueryPolicyNotConfigured):
            hours_and_closures(invalid, RESTAURANT_ID, "2026-03-08")
        self.assertEqual(invalid.statements, [])

        with self.assertRaises(QueryInputError):
            hours_and_closures(_Session(timezone_name="Not/AZone"), RESTAURANT_ID)

        no_data = hours_and_closures(_Session(query_rows=[[], []]), RESTAURANT_ID)
        self.assertEqual(no_data["error"]["code"], "NO_DATA")
        self.assertEqual(no_data["meta"]["row_count"], 0)

        hours = [SimpleNamespace(weekday=index % 7, service="dine_in", open_time=time(9), close_time=time(17)) for index in range(21)]
        closures = [SimpleNamespace(
            start_date=date(2026, 1, 1) + timedelta(days=index),
            end_date=date(2026, 1, 1) + timedelta(days=index),
            reason=None,
        ) for index in range(21)]
        limit_session = _Session(query_rows=[hours, closures])
        limited = hours_and_closures(limit_session, RESTAURANT_ID, server_meta=SERVER_META)
        self.assertEqual(len(limited["data"]), 1)
        self.assertEqual(len(limited["data"][0]["opening_hours"]), 10)
        self.assertEqual(len(limited["data"][0]["closures"]), 10)
        self.assertEqual(limited["meta"]["row_count"], 20)
        self.assertTrue(any("Combined opening-hours and closure records are limited to 20" in note for note in limited["meta"]["caveats"]))
        self.assertIn("LIMIT", str(limit_session.statements[1].compile(dialect=postgresql.dialect())))
        self.assertIn("LIMIT", str(limit_session.statements[2].compile(dialect=postgresql.dialect())))


class MenuLookupTests(unittest.TestCase):
    class Session:
        def __init__(self, rows=()):
            self.rows = rows
            self.statements = []

        def execute(self, statement):
            self.statements.append(statement)
            return _Result(rows=self.rows)

    def test_search_category_tenant_join_and_schema_fields(self):
        row = SimpleNamespace(
            name="Paneer Wrap",
            category="Mains",
            description=None,
            current_price=Decimal("12.50"),
            is_active=False,
            is_out_of_stock=True,
            available_on=None,
            is_alcohol=False,
            is_popular=True,
            is_upsell=False,
        )
        session = self.Session(rows=[row])
        result = menu_lookup(session, RESTAURANT_ID, "paneer", "mains", server_meta=SERVER_META)

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [{
            "name": "Paneer Wrap",
            "category": "Mains",
            "description": None,
            "current_price": Decimal("12.50"),
            "is_active": False,
            "is_out_of_stock": True,
            "available_on": None,
            "is_alcohol": False,
            "is_popular": True,
            "is_upsell": False,
        }])
        self.assertEqual(result["meta"]["row_count"], 1)
        self.assertEqual(result["meta"]["source"], SERVER_META["source"])
        sql_compiled = session.statements[0].compile(dialect=postgresql.dialect())
        sql = str(sql_compiled)
        self.assertIn("menu_item.menu_category_id = menu_category.id", sql)
        self.assertIn("menu_item.restaurant_id", sql)
        self.assertIn("menu_category.restaurant_id", sql)
        # Case and accents are folded on both sides, so "pho" finds "Phở".
        self.assertIn("translate(lower(menu_item.name)", sql)
        self.assertIn("translate(lower(menu_category.name)", sql)
        self.assertNotIn("JOIN sales_order", sql)
        self.assertIn("%paneer%", sql_compiled.params.values())
        self.assertIn("mains", sql_compiled.params.values())

    def test_literal_search_escaping_bad_inputs_and_no_data(self):
        row = SimpleNamespace(
            name="50%_\\ off",
            category=r"Spec%_\ials",
            description="",
            current_price=Decimal("4.00"),
            is_active=True,
            is_out_of_stock=False,
            available_on=["dine_in"],
            is_alcohol=False,
            is_popular=False,
            is_upsell=False,
        )
        session = self.Session(rows=[row])
        result = menu_lookup(
            session,
            RESTAURANT_ID,
            "50%_\\",
            category=r"Spec%_\ials",
            server_meta=SERVER_META,
        )
        self.assertEqual(result["data"][0]["available_on"], ["dine_in"])
        compiled = session.statements[0].compile(dialect=postgresql.dialect())
        self.assertIn("ESCAPE", str(compiled))
        self.assertIn(r"%50\%\_\\%", compiled.params.values())
        self.assertIn(r"spec%_\ials", compiled.params.values())  # exact name match: no LIKE escaping

        invalid = self.Session()
        with self.assertRaises(QueryInputError):
            menu_lookup(invalid, "not-a-uuid", "soup")
        for search, category in ((" ", None), ("soup", " "), (None, None)):
            response = menu_lookup(invalid, RESTAURANT_ID, search, category)
            self.assertEqual(response["error"]["code"], "BAD_INPUT")
        self.assertEqual(invalid.statements, [])

        empty = menu_lookup(self.Session(), RESTAURANT_ID, "missing")
        self.assertEqual(empty["error"]["code"], "NO_DATA")
        self.assertEqual(empty["meta"]["row_count"], 0)

    def test_result_limit_and_truncation_metadata(self):
        rows = [SimpleNamespace(
            name=f"Wrap {index:02d}",
            category="Mains",
            description=None,
            current_price=Decimal("1.00"),
            is_active=True,
            is_out_of_stock=False,
            available_on=None,
            is_alcohol=False,
            is_popular=False,
            is_upsell=False,
        ) for index in range(21)]
        session = self.Session(rows=rows)
        result = menu_lookup(session, RESTAURANT_ID, "wrap", server_meta=SERVER_META)
        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 rows" in caveat for caveat in result["meta"]["caveats"]))
        self.assertIn("LIMIT", str(session.statements[0].compile(dialect=postgresql.dialect())))


class StaffListTests(unittest.TestCase):
    class Session:
        def __init__(self, rows=()):
            self.rows = rows
            self.statements = []

        def execute(self, statement):
            self.statements.append(statement)
            return _Result(rows=self.rows)

    def test_counts_active_staff_per_role(self):
        session = self.Session(rows=[SimpleNamespace(group_value="EMPLOYEE", staff=19),
                                     SimpleNamespace(group_value="OWNER", staff=2)])
        result = staff_list(session, RESTAURANT_ID, server_meta=SERVER_META)
        self.assertEqual(result["data"], [{"role": "EMPLOYEE", "staff": 19}, {"role": "OWNER", "staff": 2}])
        self.assertEqual(result["meta"]["total_staff"], 21)
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("staff_member.restaurant_id =", sql)
        self.assertIn("staff_member.is_active IS true", sql)

    def test_lists_people_and_rejects_bad_input(self):
        session = self.Session(rows=[SimpleNamespace(name="A", role="MANAGER", position="Kitchen", is_active=True)])
        result = staff_list(session, RESTAURANT_ID, "none", include_inactive=True, server_meta=SERVER_META)
        self.assertEqual(result["data"], [{"name": "A", "role": "MANAGER", "position": "Kitchen", "is_active": True}])
        self.assertNotIn("is_active IS true", str(session.statements[0].compile(dialect=postgresql.dialect())))
        self.assertEqual(staff_list(session, RESTAURANT_ID, "team")["error"]["code"], "BAD_INPUT")
        self.assertEqual(staff_list(self.Session(), RESTAURANT_ID, server_meta=SERVER_META)["error"]["code"], "NO_DATA")


class FoldTextTests(unittest.TestCase):
    def test_vietnamese_accents_and_case_fold_to_plain_letters(self):
        self.assertEqual(fold_text("Phở Bò Đặc Biệt"), "pho bo dac biet")
        self.assertEqual(fold_text("Bánh Mì"), "banh mi")


class MenuPriceHistoryTests(unittest.TestCase):
    class Session:
        def __init__(self, rows=()):
            self.rows = rows
            self.statements = []

        def execute(self, statement):
            self.statements.append(statement)
            return _Result(rows=self.rows)

    def test_returns_stored_version_history_scoped_by_restaurant(self):
        menu_item_id = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        session = self.Session(rows=[
            SimpleNamespace(
                menu_item_id=menu_item_id,
                name="Paneer Wrap",
                price=Decimal("10.00"),
                effective_from=datetime(2025, 1, 1, tzinfo=timezone.utc),
                effective_to=datetime(2025, 6, 1, tzinfo=timezone.utc),
            ),
            SimpleNamespace(
                menu_item_id=menu_item_id,
                name="Spicy Paneer",
                price=Decimal("12.50"),
                effective_from=datetime(2025, 6, 1, tzinfo=timezone.utc),
                effective_to=None,
            ),
        ])

        result = menu_price_history(session, RESTAURANT_ID, "wrap", server_meta=SERVER_META)

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"][0]["menu_item_id"], menu_item_id)
        self.assertEqual(result["data"][0]["price"], Decimal("10.00"))
        self.assertEqual(result["data"][0]["effective_from"], "2025-01-01T00:00:00+00:00")
        self.assertEqual(result["data"][0]["effective_to"], "2025-06-01T00:00:00+00:00")
        self.assertEqual(result["data"][1]["name"], "Spicy Paneer")
        self.assertEqual(result["data"][1]["effective_to"], None)
        self.assertEqual(result["meta"]["row_count"], 2)
        self.assertEqual(result["meta"]["source"], SERVER_META["source"])

        compiled = session.statements[0].compile(dialect=postgresql.dialect())
        sql = str(compiled)
        tenant_predicate = "menu_item_version.restaurant_id ="
        subquery_start = sql.index("menu_item_version.menu_item_id IN (SELECT DISTINCT")
        self.assertEqual(sql.count(tenant_predicate), 2)
        tenant_positions = [index for index in range(len(sql)) if sql.startswith(tenant_predicate, index)]
        self.assertLess(tenant_positions[0], subquery_start)
        self.assertGreater(tenant_positions[1], subquery_start)
        self.assertIn("translate(lower(menu_item_version.name)", sql)
        self.assertEqual(sql.count("translate(lower(menu_item_version.name)"), 1)
        self.assertIn("menu_item_version.price", sql)
        self.assertIn("menu_item_version.effective_from", sql)
        self.assertIn("menu_item_version.effective_to", sql)
        self.assertIn("ORDER BY menu_item_version.menu_item_id ASC, menu_item_version.effective_from ASC", sql)
        self.assertNotIn("menu_item.current_price", sql)
        self.assertNotIn("JOIN", sql)
        self.assertIn("%wrap%", compiled.params.values())

    def test_item_search_escapes_like_wildcards_and_validation_no_data(self):
        session = self.Session(rows=[])
        missing = menu_price_history(session, RESTAURANT_ID, "50%_\\wrap", server_meta=SERVER_META)
        self.assertEqual(missing["error"]["code"], "NO_DATA")
        compiled = session.statements[0].compile(dialect=postgresql.dialect())
        self.assertIn("ESCAPE", str(compiled))
        self.assertIn(r"%50\%\_\\wrap%", compiled.params.values())

        invalid = self.Session()
        with self.assertRaises(QueryInputError):
            menu_price_history(invalid, "not-a-uuid", "wrap")
        for value in ("", "   ", 7):
            result = menu_price_history(invalid, RESTAURANT_ID, value)
            self.assertEqual(result["error"]["code"], "BAD_INPUT")
        self.assertEqual(invalid.statements, [])

    def test_without_a_search_only_changed_items_are_listed(self):
        session = self.Session(rows=[])
        result = menu_price_history(session, RESTAURANT_ID, server_meta=SERVER_META)
        self.assertEqual(result["error"]["code"], "NO_DATA")
        self.assertIn("since price tracking started", result["error"]["message"])
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("HAVING count(menu_item_version.id) >", sql)

    def test_limit_and_truncation_metadata(self):
        rows = [SimpleNamespace(
            menu_item_id=UUID(int=1),
            name=f"Wrap {index:02d}",
            price=Decimal(index).quantize(Decimal("0.01")),
            effective_from=datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(days=index),
            effective_to=None if index == 20 else datetime(2025, 1, 2, tzinfo=timezone.utc) + timedelta(days=index),
        ) for index in range(21)]
        session = self.Session(rows=rows)
        result = menu_price_history(session, RESTAURANT_ID, "wrap", server_meta=SERVER_META)
        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 version rows" in note for note in result["meta"]["caveats"]))
        self.assertIn("LIMIT", str(session.statements[0].compile(dialect=postgresql.dialect())))


class RestaurantFactsTests(unittest.TestCase):
    class Session:
        def __init__(self, rows=()):
            self.rows = rows
            self.statements = []

        def execute(self, statement):
            self.statements.append(statement)
            return _Result(rows=self.rows)

    def test_returns_only_caller_safe_fact_fields_scoped_to_restaurant(self):
        row = SimpleNamespace(
            key="parking",
            value="Free parking is available behind the restaurant.",
            source="owner",
            is_caller_safe=True,
            owner_note_id=UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc"),
        )
        session = self.Session(rows=[row])
        result = restaurant_facts(session, RESTAURANT_ID, server_meta=SERVER_META)

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [{
            "key": "parking",
            "value": "Free parking is available behind the restaurant.",
            "source": "owner",
        }])
        self.assertNotIn("owner_note_id", result["data"][0])
        self.assertEqual(result["meta"]["row_count"], 1)
        self.assertEqual(result["meta"]["source"], SERVER_META["source"])
        self.assertEqual(result["meta"]["data_as_of"], SERVER_META["data_as_of"])
        self.assertEqual(result["meta"]["is_stale"], SERVER_META["is_stale"])
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("restaurant_fact.restaurant_id", sql)
        self.assertIn("restaurant_fact.is_caller_safe IS true", sql)
        self.assertNotIn("owner_note", sql)
        self.assertNotIn("JOIN", sql)

    def test_optional_search_matches_key_or_value_and_escapes_like_chars(self):
        session = self.Session(rows=[])
        result = restaurant_facts(
            session,
            RESTAURANT_ID,
            search="park%_\\",
            server_meta=SERVER_META,
        )
        self.assertEqual(result["error"]["code"], "NO_DATA")
        compiled = session.statements[0].compile(dialect=postgresql.dialect())
        sql = str(compiled)
        self.assertIn("restaurant_fact.key ILIKE", sql)
        self.assertIn("restaurant_fact.value ILIKE", sql)
        self.assertIn(" OR ", sql)
        self.assertIn("ESCAPE", sql)
        self.assertEqual(list(compiled.params.values()).count(r"%park\%\_\\%"), 2)

    def test_invalid_inputs_and_result_limit(self):
        invalid = self.Session()
        with self.assertRaises(QueryInputError):
            restaurant_facts(invalid, "not-a-uuid")
        for search in ("", "  ", 42):
            response = restaurant_facts(invalid, RESTAURANT_ID, search)
            self.assertEqual(response["error"]["code"], "BAD_INPUT")
        self.assertEqual(invalid.statements, [])

        rows = [SimpleNamespace(key=f"fact-{index:02d}", value="stored", source="owner") for index in range(21)]
        session = self.Session(rows=rows)
        result = restaurant_facts(session, RESTAURANT_ID, server_meta=SERVER_META)
        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 facts" in note for note in result["meta"]["caveats"]))
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("ORDER BY restaurant_fact.key ASC", sql)
        self.assertIn("LIMIT", sql)


class DataCoverageTests(unittest.TestCase):
    class Session:
        def __init__(self, rows=()):
            self.rows = rows
            self.statements = []

        def execute(self, statement):
            self.statements.append(statement)
            return _Result(rows=self.rows)

    def test_returns_recorded_source_runs_and_raw_import_counts(self):
        started = datetime(2026, 11, 20, 10, tzinfo=timezone.utc)
        session = self.Session(rows=[
            SimpleNamespace(
                source_id="src-1", source_type="pos_api", source_name="POS",
                run_id="run-1", started_at=started, finished_at=None,
                range_from=None, range_to=None, status="loader-defined",
                rows_read=8, rows_inserted=6, rows_updated=1, rows_failed=None,
                entity="menu_item", raw_import_count=2,
            ),
            SimpleNamespace(
                source_id="src-1", source_type="pos_api", source_name="POS",
                run_id="run-1", started_at=started, finished_at=None,
                range_from=None, range_to=None, status="loader-defined",
                rows_read=8, rows_inserted=6, rows_updated=1, rows_failed=None,
                entity="order", raw_import_count=7,
            ),
            SimpleNamespace(
                source_id="src-1", source_type="pos_api", source_name="POS",
                run_id="run-2", started_at=started - timedelta(days=1), finished_at=started,
                range_from=None, range_to=None, status="loader-defined",
                rows_read=0, rows_inserted=0, rows_updated=0, rows_failed=0,
                entity=None, raw_import_count=0,
            ),
            SimpleNamespace(
                source_id="src-2", source_type="google", source_name="Reviews",
                run_id=None, started_at=None, finished_at=None,
                range_from=None, range_to=None, status=None, rows_read=None,
                rows_inserted=None, rows_updated=None, rows_failed=None,
                entity=None, raw_import_count=0,
            ),
        ])

        result = data_coverage(session, RESTAURANT_ID, server_meta=SERVER_META)

        self.assertTrue(result["ok"])
        self.assertEqual(result["data"], [
            {
                "type": "pos_api", "name": "POS", "runs": [
                    {
                        "started_at": started.isoformat(), "finished_at": None,
                        "range_from": None, "range_to": None, "status": "loader-defined",
                        "rows_read": 8, "rows_inserted": 6, "rows_updated": 1,
                        "rows_failed": None,
                        "raw_import_counts": [
                            {"entity": "menu_item", "record_count": 2},
                            {"entity": "order", "record_count": 7},
                        ],
                    },
                    {
                        "started_at": (started - timedelta(days=1)).isoformat(),
                        "finished_at": started.isoformat(), "range_from": None,
                        "range_to": None, "status": "loader-defined", "rows_read": 0,
                        "rows_inserted": 0, "rows_updated": 0, "rows_failed": 0,
                        "raw_import_counts": [],
                    },
                ],
            },
            {"type": "google", "name": "Reviews", "runs": []},
        ])
        self.assertEqual(result["meta"]["row_count"], 2)
        self.assertEqual(
            result["meta"]["definitions"]["raw_import_counts_v1"],
            "Count of raw_import rows grouped by ingestion run and entity",
        )
        self.assertTrue(any("does not establish complete date coverage" in c for c in result["meta"]["caveats"]))
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("data_source.restaurant_id", sql)
        self.assertIn("ingestion_run.restaurant_id", sql)
        self.assertIn("raw_import.restaurant_id", sql)
        self.assertIn("ingestion_run.data_source_id = data_source.id", sql)
        self.assertIn("AND ingestion_run.restaurant_id =", sql)
        self.assertIn("raw_import.ingestion_run_id = ingestion_run.id", sql)
        self.assertIn("AND raw_import.restaurant_id =", sql)
        self.assertIn("count(raw_import.id)", sql)
        self.assertIn("GROUP BY", sql)
        self.assertIn("raw_import.entity", sql)

    def test_empty_inventory_is_a_successful_empty_map_with_explanation(self):
        session = self.Session()
        result = data_coverage(session, RESTAURANT_ID, server_meta=SERVER_META)

        self.assertEqual(result["data"], [])
        self.assertEqual(result["meta"]["row_count"], 0)
        self.assertTrue(any("No data_source records" in note for note in result["meta"]["caveats"]))

    def test_caps_coverage_inventory_at_twenty_sources(self):
        rows = [
            SimpleNamespace(
                source_id=f"src-{index:02d}", source_type="google", source_name=f"Source {index:02d}",
                run_id=None, started_at=None, finished_at=None, range_from=None, range_to=None,
                status=None, rows_read=None, rows_inserted=None, rows_updated=None,
                rows_failed=None, entity=None, raw_import_count=0,
            )
            for index in range(21)
        ]
        session = self.Session(rows=rows)
        result = data_coverage(session, RESTAURANT_ID, server_meta=SERVER_META)

        self.assertTrue(result["ok"])
        self.assertEqual(len(result["data"]), 20)
        self.assertEqual(result["meta"]["row_count"], 20)
        self.assertTrue(any("limited to 20 data sources" in note for note in result["meta"]["caveats"]))
        sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
        self.assertIn("LIMIT", sql)
        self.assertIn("data_source.name ASC", sql)

    def test_invalid_restaurant_id_is_rejected_without_query(self):
        session = self.Session()
        with self.assertRaises(QueryInputError):
            data_coverage(session, "invalid", server_meta=SERVER_META)
        self.assertEqual(session.statements, [])


if __name__ == "__main__":
    unittest.main()
