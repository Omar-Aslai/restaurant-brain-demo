"""The simulated data layer must behave like the Memory team's real query functions."""

from __future__ import annotations

import inspect
import unittest
from decimal import Decimal

from . import __name__ as _setup  # noqa: F401  (pins test settings)
from app.policies import coverage_check_for, server_meta, weekday_number
from app.simulated import dataset as ds
from app.simulated import queries as sim

import memory.queries as real

RID = str(ds.RESTAURANT_ID)
NOW = ds.ORDERS_AS_OF


def call(name: str, *args, **kwargs):
    fn = getattr(sim, name)
    params = inspect.signature(fn).parameters
    hidden = {"server_meta": server_meta(name, NOW)}
    if "coverage_check" in params:
        hidden["coverage_check"] = coverage_check_for(name)
    if "weekday_number" in params:
        hidden["weekday_number"] = weekday_number
    return fn(None, RID, *args, **kwargs, **hidden)


class SameSignatures(unittest.TestCase):
    def test_every_real_function_has_a_simulated_twin_with_the_same_parameters(self):
        names = ["get_sales_by_hour", "sales_summary", "item_sales", "promotion_performance", "staff_hours",
                 "review_summary", "customer_personas", "hours_and_closures", "menu_lookup", "menu_price_history",
                 "restaurant_facts", "data_coverage", "staff_list"]
        for name in names:
            real_params = [(p.name, p.kind) for p in inspect.signature(getattr(real, name)).parameters.values()]
            sim_params = [(p.name, p.kind) for p in inspect.signature(getattr(sim, name)).parameters.values()]
            self.assertEqual(real_params, sim_params, name)


class PinnedWeekMatchesDemoJson(unittest.TestCase):
    def test_last_week_totals(self):
        r = call("sales_summary", "2026-11-23", "2026-11-29")
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"][0]["orders"], 786)
        self.assertEqual(r["data"][0]["net_sales"], Decimal("12050.50"))

    def test_busiest_and_slowest_day(self):
        rows = call("sales_summary", "2026-11-23", "2026-11-29", group_by="day")["data"]
        by_day = {row["group_value"]: (row["orders"], row["net_sales"]) for row in rows}
        self.assertEqual(by_day["2026-11-28"], (201, Decimal("3104.00")))
        self.assertEqual(by_day["2026-11-24"], (82, Decimal("1240.00")))
        self.assertNotIn("2026-11-23", by_day)  # closed Monday

    def test_best_seller_is_carne_asada_taco(self):
        for sort_by in ("quantity", "revenue"):
            rows = call("item_sales", "2026-11-23", "2026-11-29", sort_by=sort_by, limit=1)["data"]
            self.assertEqual(rows[0]["item_name_at_sale"], "Carne asada taco", sort_by)

    def test_chicken_burrito_costs_11(self):
        rows = call("menu_lookup", "chicken burrito")["data"]
        self.assertEqual(rows[0]["current_price"], Decimal("11.00"))


class NewAnswers(unittest.TestCase):
    """Average order, weekday names, item filters, review totals and staff counts."""

    def test_average_order_is_gross_over_orders(self):
        row = call("sales_summary", "2026-11-23", "2026-11-29")["data"][0]
        self.assertEqual(row["average_order_value"], (row["gross_sales"] / row["orders"]).quantize(Decimal("0.01")))

    def test_item_search_ignores_case_and_accents(self):
        rows = call("item_sales", "2026-11-23", "2026-11-29", item_search="BURRÍTO")["data"]
        self.assertTrue(rows)
        self.assertTrue(all("burrito" in r["item_name_at_sale"].lower() for r in rows))

    def test_review_total_without_source_or_keyword(self):
        r = call("review_summary", "2026-11-01", "2026-11-30", group_by="total")
        self.assertTrue(r["ok"])
        self.assertGreater(r["data"][0]["reviews"], 0)

    def test_price_history_without_search_lists_changed_items_only(self):
        r = call("menu_price_history")
        self.assertTrue(r["ok"])
        ids = [row["menu_item_id"] for row in r["data"]]
        self.assertTrue(all(ids.count(i) > 1 for i in ids))

    def test_staff_counts(self):
        r = call("staff_list")
        self.assertEqual(r["meta"]["total_staff"], 5)
        self.assertEqual(call("staff_list", "position")["data"][0], {"position": "Cook", "staff": 3})


class ErrorsLikeTheRealFunctions(unittest.TestCase):
    def test_closed_monday_is_no_data(self):
        self.assertEqual(call("sales_summary", "2026-11-23", "2026-11-23")["error"]["code"], "NO_DATA")
        self.assertEqual(call("get_sales_by_hour", "2026-11-23")["error"]["code"], "NO_DATA")

    def test_unloaded_period_is_out_of_coverage(self):
        self.assertEqual(call("sales_summary", "2025-01-01", "2025-01-31")["error"]["code"], "OUT_OF_COVERAGE")
        self.assertEqual(call("sales_summary", "2026-12-03", "2026-12-03")["error"]["code"], "OUT_OF_COVERAGE")

    def test_bad_inputs(self):
        self.assertEqual(call("sales_summary", "2026-11-29", "2026-11-23")["error"]["code"], "BAD_INPUT")
        self.assertEqual(call("sales_summary", "2026-11-23", "2026-11-29", group_by="month")["error"]["code"], "BAD_INPUT")
        self.assertEqual(call("review_summary", "2026-11-01", "2026-11-30", "google", "", "none")["error"]["code"], "BAD_INPUT")

    def test_change_sort_raises_like_the_real_one(self):
        with self.assertRaises(real.QueryPolicyNotConfigured):
            call("item_sales", "2026-11-23", "2026-11-29", sort_by="change", compare_previous=True)

    def test_missing_server_meta_raises(self):
        with self.assertRaises(real.QueryMetadataNotConfigured):
            sim.menu_lookup(None, RID, "taco")

    def test_wrong_restaurant(self):
        with self.assertRaises(real.RestaurantNotFound):
            sim.menu_lookup(None, "00000000-0000-4000-8000-000000000000", "taco", server_meta=server_meta("menu_lookup", NOW))


class Envelopes(unittest.TestCase):
    def test_success_meta_has_server_fields(self):
        meta = call("sales_summary", "2026-11-23", "2026-11-29")["meta"]
        for key in ("period_start", "period_end", "timezone", "source", "data_as_of", "is_stale", "caveats", "row_count"):
            self.assertIn(key, meta)

    def test_reviews_are_stale_on_dec_3(self):
        meta = call("review_summary", "2026-11-01", "2026-11-30", "yelp", "wait", "none")["meta"]
        self.assertTrue(meta["is_stale"])

    def test_hours_for_a_dated_tuesday(self):
        data = call("hours_and_closures", "2026-11-24")["data"][0]
        self.assertTrue(data["has_scheduled_hours"])
        self.assertEqual({h["weekday_name"] for h in data["opening_hours"]}, {"Tuesday"})

    def test_closed_monday_is_a_success_not_no_data(self):
        result = call("hours_and_closures", "2026-11-23")  # a Monday; the restaurant is closed Mondays
        self.assertTrue(result["ok"])
        data = result["data"][0]
        self.assertEqual((data["weekday_name"], data["has_scheduled_hours"], data["opening_hours"]), ("Monday", False, []))
        self.assertTrue(any("closed that day" in note for note in result["meta"]["caveats"]))

    def test_caller_unsafe_facts_are_hidden(self):
        keys = {row["key"] for row in call("restaurant_facts")["data"]}
        self.assertNotIn("staff_discount", keys)


if __name__ == "__main__":
    unittest.main()
