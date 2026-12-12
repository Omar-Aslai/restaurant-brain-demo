"""Opt-in PostgreSQL integration tests for read-only query functions.

These tests never read DATABASE_URL or import memory.db. Set TEST_DATABASE_URL
explicitly to the disposable local test database to enable them.
"""

from datetime import date, datetime, time, timezone
from decimal import Decimal
import os
import unittest
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from memory.models import Closure, CustomerPersona, DataSource, Event, IngestionRun, MenuCategory, MenuItem, MenuItemVersion, OpeningHours, OrderItem, Organization, Promotion, RawImport, Restaurant, RestaurantFact, Review, SalesOrder, Shift, StaffMember
from memory.queries import CoverageStatus, customer_personas, data_coverage, get_sales_by_hour, hours_and_closures, item_sales, menu_lookup, menu_price_history, promotion_performance, restaurant_facts, review_summary, sales_summary, staff_hours


HEAD_REVISION = "0004_order_refund"  # the newest migration; update it with each new one


TEST_SERVER_META = {
    "source": "synthetic PostgreSQL integration fixture",
    "data_as_of": "2026-01-01T00:00:00+00:00",
    "is_stale": False,
    "caveats": [],
}


class DisposablePostgresTestCase(unittest.TestCase):
    """Connects to the disposable test database after checking it really is that database."""

    @classmethod
    def setUpClass(cls):
        raw_url = os.environ.get("TEST_DATABASE_URL")
        if not raw_url:
            raise unittest.SkipTest(
                "Set TEST_DATABASE_URL to the disposable local PostgreSQL test database to run integration tests"
            )

        try:
            url = make_url(raw_url)
        except Exception:
            raise RuntimeError("TEST_DATABASE_URL is not a valid SQLAlchemy URL") from None

        expected_target = (
            "postgresql+psycopg",
            "127.0.0.1",
            55432,
            "restaurant_brain_test",
            "brain_test",
        )
        actual_target = (url.drivername, url.host, url.port, url.database, url.username)
        if actual_target != expected_target or url.query:
            raise RuntimeError(
                "TEST_DATABASE_URL must target postgresql+psycopg at "
                "127.0.0.1:55432/restaurant_brain_test as brain_test, without URL options"
            )

        cls.engine = create_engine(url, connect_args={"connect_timeout": 5})
        cls.connection = cls.engine.connect()
        try:
            database, user, version = cls.connection.execute(text(
                "SELECT current_database(), current_user, current_setting('server_version_num')::integer"
            )).one()
            if (database, user) != ("restaurant_brain_test", "brain_test"):
                raise RuntimeError("Connected database identity does not match the disposable test target")
            if version < 150000:
                raise RuntimeError("The integration database must be PostgreSQL 15 or newer")

            revisions = cls.connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalars().all()
            if revisions != [HEAD_REVISION]:
                raise RuntimeError(f"The integration database must be at Alembic revision {HEAD_REVISION}")

            restaurant_count = cls.connection.execute(
                text("SELECT count(*) FROM restaurant")
            ).scalar_one()
            if restaurant_count != 0:
                raise RuntimeError("The disposable integration database must contain no pre-existing restaurants")
        except Exception:
            cls.connection.close()
            cls.engine.dispose()
            raise
        finally:
            # End the read-only preflight transaction before test transactions begin.
            if not cls.connection.closed:
                cls.connection.rollback()

    @classmethod
    def tearDownClass(cls):
        connection = getattr(cls, "connection", None)
        if connection is not None and not connection.closed:
            connection.close()
        engine = getattr(cls, "engine", None)
        if engine is not None:
            engine.dispose()


class CustomerPersonasPostgresIntegrationTests(DisposablePostgresTestCase):
    """Exercise one real PostgreSQL query with two synthetic tenants."""

    def setUp(self):
        self.transaction = self.connection.begin()
        self.session = Session(
            bind=self.connection,
            join_transaction_mode="create_savepoint",
        )

        organization_id = uuid4()
        self.restaurant_one_id = uuid4()
        self.restaurant_two_id = uuid4()
        generated_at = datetime(2026, 1, 1, tzinfo=timezone.utc)

        self.session.add(Organization(id=organization_id, name="Synthetic Test Organization"))
        self.session.flush()
        self.session.add_all([
            Restaurant(
                id=self.restaurant_one_id,
                organization_id=organization_id,
                name="Fictional Cafe North",
                timezone="UTC",
                status="active",
            ),
            Restaurant(
                id=self.restaurant_two_id,
                organization_id=organization_id,
                name="Fictional Cafe South",
                timezone="UTC",
                status="active",
            ),
        ])
        self.session.flush()
        self.session.add_all([
            CustomerPersona(
                restaurant_id=self.restaurant_one_id,
                name="Synthetic weekday regulars",
                description="Persona belonging only to the first fictional restaurant.",
                size=12,
                generated_at=generated_at,
            ),
            CustomerPersona(
                restaurant_id=self.restaurant_two_id,
                name="Synthetic weekend visitors",
                description="Persona belonging only to the second fictional restaurant.",
                size=8,
                generated_at=generated_at,
            ),
        ])
        self.session.flush()

    def tearDown(self):
        try:
            self.session.close()
        finally:
            if self.transaction.is_active:
                self.transaction.rollback()

    def test_customer_personas_returns_only_the_requested_restaurants_rows(self):
        response = customer_personas(
            self.session,
            self.restaurant_one_id,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            [persona["name"] for persona in response["data"]],
            ["Synthetic weekday regulars"],
        )
        self.assertNotIn(
            "Synthetic weekend visitors",
            [persona["name"] for persona in response["data"]],
        )
        self.assertEqual(response["meta"]["row_count"], 1)

    def test_restaurant_facts_returns_only_safe_facts_for_requested_restaurant(self):
        self.session.add_all([
            RestaurantFact(
                restaurant_id=self.restaurant_one_id,
                key="synthetic_parking",
                value="Synthetic parking detail for the first fictional restaurant.",
                is_caller_safe=True,
                source="owner",
            ),
            RestaurantFact(
                restaurant_id=self.restaurant_one_id,
                key="synthetic_internal_note",
                value="Synthetic private detail that must not be returned.",
                is_caller_safe=False,
                source="owner",
            ),
            RestaurantFact(
                restaurant_id=self.restaurant_two_id,
                key="synthetic_other_restaurant",
                value="Synthetic fact for the second fictional restaurant.",
                is_caller_safe=True,
                source="owner",
            ),
        ])
        self.session.flush()

        response = restaurant_facts(
            self.session,
            self.restaurant_one_id,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [{
                "key": "synthetic_parking",
                "value": "Synthetic parking detail for the first fictional restaurant.",
                "source": "owner",
            }],
        )
        self.assertEqual(response["meta"]["row_count"], 1)

    def test_menu_lookup_searches_category_and_scopes_both_tenants(self):
        first_category = MenuCategory(
            restaurant_id=self.restaurant_one_id,
            name="Synthetic Lunch",
            sort_order=1,
            is_active=True,
        )
        second_category = MenuCategory(
            restaurant_id=self.restaurant_two_id,
            name="Synthetic Lunch",
            sort_order=1,
            is_active=True,
        )
        self.session.add_all([first_category, second_category])
        self.session.flush()

        self.session.add_all([
            MenuItem(
                restaurant_id=self.restaurant_one_id,
                menu_category_id=first_category.id,
                name="Synthetic Tomato Soup",
                description="A fictional soup for the first test restaurant.",
                current_price=Decimal("8.25"),
                is_active=True,
                is_out_of_stock=False,
                available_on=["dine_in"],
                is_alcohol=False,
                is_popular=True,
                is_upsell=False,
            ),
            MenuItem(
                restaurant_id=self.restaurant_two_id,
                menu_category_id=second_category.id,
                name="Synthetic Tomato Soup",
                description="A fictional soup for the second test restaurant.",
                current_price=Decimal("99.99"),
                is_active=True,
                is_out_of_stock=False,
                available_on=["dine_in"],
                is_alcohol=False,
                is_popular=True,
                is_upsell=False,
            ),
        ])
        self.session.flush()

        response = menu_lookup(
            self.session,
            self.restaurant_one_id,
            search="TOMATO",
            category="synthetic lunch",
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [{
                "name": "Synthetic Tomato Soup",
                "category": "Synthetic Lunch",
                "description": "A fictional soup for the first test restaurant.",
                "current_price": Decimal("8.25"),
                "is_active": True,
                "is_out_of_stock": False,
                "available_on": ["dine_in"],
                "is_alcohol": False,
                "is_popular": True,
                "is_upsell": False,
            }],
        )
        self.assertEqual(response["meta"]["row_count"], 1)

    def test_menu_lookup_returns_item_without_category(self):
        # Some POS items (add-ons) are in no category; they must still be found.
        self.session.add(
            MenuItem(
                restaurant_id=self.restaurant_one_id,
                menu_category_id=None,
                name="Synthetic Side Rice",
                current_price=Decimal("3.00"),
                is_active=True,
            )
        )
        self.session.flush()

        response = menu_lookup(self.session, self.restaurant_one_id, search="side rice", server_meta=TEST_SERVER_META)

        self.assertTrue(response["ok"])
        self.assertEqual([(row["name"], row["category"]) for row in response["data"]], [("Synthetic Side Rice", None)])

        with_category = menu_lookup(
            self.session, self.restaurant_one_id, search="side rice", category="Synthetic Lunch", server_meta=TEST_SERVER_META
        )
        self.assertFalse(with_category["ok"])  # a category filter never matches an item without one

    def test_menu_price_history_returns_all_matching_item_versions_for_one_tenant(self):
        first_category = MenuCategory(
            restaurant_id=self.restaurant_one_id,
            name="Synthetic History Category",
            sort_order=1,
            is_active=True,
        )
        second_category = MenuCategory(
            restaurant_id=self.restaurant_two_id,
            name="Synthetic History Category",
            sort_order=1,
            is_active=True,
        )
        self.session.add_all([first_category, second_category])
        self.session.flush()

        first_item = MenuItem(
            restaurant_id=self.restaurant_one_id,
            menu_category_id=first_category.id,
            name="Synthetic Tomato Soup",
            current_price=Decimal("9.25"),
        )
        second_item = MenuItem(
            restaurant_id=self.restaurant_two_id,
            menu_category_id=second_category.id,
            name="Synthetic Tomato Soup",
            current_price=Decimal("99.99"),
        )
        self.session.add_all([first_item, second_item])
        self.session.flush()

        first_effective_from = datetime(2025, 1, 1, tzinfo=timezone.utc)
        second_effective_from = datetime(2025, 2, 1, tzinfo=timezone.utc)
        second_effective_to = datetime(2025, 3, 1, tzinfo=timezone.utc)
        self.session.add_all([
            MenuItemVersion(
                restaurant_id=self.restaurant_one_id,
                menu_item_id=first_item.id,
                name="Synthetic Tomato Soup",
                price=Decimal("8.00"),
                effective_from=first_effective_from,
                effective_to=second_effective_from,
            ),
            MenuItemVersion(
                restaurant_id=self.restaurant_one_id,
                menu_item_id=first_item.id,
                name="Synthetic Hearty Soup",
                price=Decimal("9.25"),
                effective_from=second_effective_from,
                effective_to=None,
            ),
            MenuItemVersion(
                restaurant_id=self.restaurant_two_id,
                menu_item_id=second_item.id,
                name="Synthetic Tomato Soup",
                price=Decimal("99.99"),
                effective_from=first_effective_from,
                effective_to=None,
            ),
        ])
        self.session.flush()

        response = menu_price_history(
            self.session,
            self.restaurant_one_id,
            item_search="TOMATO",
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [
                {
                    "menu_item_id": first_item.id,
                    "name": "Synthetic Tomato Soup",
                    "price": Decimal("8.00"),
                    "effective_from": first_effective_from.isoformat(),
                    "effective_to": second_effective_from.isoformat(),
                },
                {
                    "menu_item_id": first_item.id,
                    "name": "Synthetic Hearty Soup",
                    "price": Decimal("9.25"),
                    "effective_from": second_effective_from.isoformat(),
                    "effective_to": None,
                },
            ],
        )
        self.assertEqual(response["meta"]["row_count"], 2)

    def test_hours_and_closures_returns_only_requested_restaurant_records(self):
        self.session.add_all([
            OpeningHours(
                restaurant_id=self.restaurant_one_id,
                service="dine_in",
                weekday=2,
                open_time=time(9, 0),
                close_time=time(17, 0),
            ),
            OpeningHours(
                restaurant_id=self.restaurant_two_id,
                service="dine_in",
                weekday=5,
                open_time=time(10, 0),
                close_time=time(18, 0),
            ),
            Closure(
                restaurant_id=self.restaurant_one_id,
                start_date=date(2026, 2, 1),
                end_date=date(2026, 2, 3),
                reason="Synthetic maintenance closure for the first fictional restaurant.",
            ),
            Closure(
                restaurant_id=self.restaurant_two_id,
                start_date=date(2026, 3, 10),
                end_date=date(2026, 3, 11),
                reason="Synthetic private event closure for the second fictional restaurant.",
            ),
        ])
        self.session.flush()

        response = hours_and_closures(
            self.session,
            self.restaurant_one_id,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [{
                "date": None,
                "opening_hours": [{
                    "weekday": 2,
                    "service": "dine_in",
                    "open_time": "09:00:00",
                    "close_time": "17:00:00",
                }],
                "closures": [{
                    "start_date": "2026-02-01",
                    "end_date": "2026-02-03",
                    "reason": "Synthetic maintenance closure for the first fictional restaurant.",
                }],
            }],
        )
        self.assertEqual(response["meta"]["row_count"], 2)

    def test_hours_and_closures_dated_closed_weekday_is_a_success(self):
        # Restaurant one has hours only on weekday code 2 (Wednesday); restaurant two has none.
        self.session.add(OpeningHours(
            restaurant_id=self.restaurant_one_id,
            service="pickup",
            weekday=2,
            open_time=time(9, 0),
            close_time=time(17, 0),
        ))
        self.session.flush()

        monday = hours_and_closures(
            self.session, self.restaurant_one_id, "2026-02-09",
            weekday_number=lambda query_date: query_date.weekday(), server_meta=TEST_SERVER_META,
        )
        self.assertTrue(monday["ok"])
        self.assertEqual(monday["data"][0]["weekday_name"], "Monday")
        self.assertFalse(monday["data"][0]["has_scheduled_hours"])
        self.assertEqual(monday["data"][0]["opening_hours"], [])

        nothing_recorded = hours_and_closures(
            self.session, self.restaurant_two_id, "2026-02-09",
            weekday_number=lambda query_date: query_date.weekday(), server_meta=TEST_SERVER_META,
        )
        self.assertEqual(nothing_recorded["error"]["code"], "NO_DATA")

    def test_review_summary_filters_reviews_and_scopes_to_requested_restaurant(self):
        fetched_at = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
        self.session.add_all([
            Review(
                restaurant_id=self.restaurant_one_id,
                source="google",
                source_review_id="synthetic-review-one-match",
                rating=Decimal("4.5"),
                text="Synthetic note: sparkling tea was delightful.",
                published_at=datetime(2026, 4, 15, 12, 30, tzinfo=timezone.utc),
                fetched_at=fetched_at,
            ),
            Review(
                restaurant_id=self.restaurant_one_id,
                source="google",
                source_review_id="synthetic-review-one-no-keyword",
                rating=Decimal("3.0"),
                text="Synthetic note: the apple tart was delightful.",
                published_at=datetime(2026, 4, 15, 13, 0, tzinfo=timezone.utc),
                fetched_at=fetched_at,
            ),
            Review(
                restaurant_id=self.restaurant_one_id,
                source="google",
                source_review_id="synthetic-review-one-outside-date",
                rating=Decimal("5.0"),
                text="Synthetic note: sparkling tea was delightful.",
                published_at=datetime(2026, 4, 16, 0, 0, tzinfo=timezone.utc),
                fetched_at=fetched_at,
            ),
            Review(
                restaurant_id=self.restaurant_one_id,
                source="yelp",
                source_review_id="synthetic-review-one-other-source",
                rating=Decimal("4.0"),
                text="Synthetic note: sparkling tea was delightful.",
                published_at=datetime(2026, 4, 15, 14, 0, tzinfo=timezone.utc),
                fetched_at=fetched_at,
            ),
            Review(
                restaurant_id=self.restaurant_two_id,
                source="google",
                source_review_id="synthetic-review-two-match",
                rating=Decimal("4.0"),
                text="Synthetic note: sparkling tea was delightful.",
                published_at=datetime(2026, 4, 15, 15, 0, tzinfo=timezone.utc),
                fetched_at=fetched_at,
            ),
        ])
        self.session.flush()

        coverage_calls = []

        def covered_for_this_test(session, restaurant_id, start_utc, end_utc):
            coverage_calls.append((restaurant_id, start_utc, end_utc))
            return CoverageStatus.COVERED

        response = review_summary(
            self.session,
            self.restaurant_one_id,
            start="2026-04-15",
            end="2026-04-15",
            source="google",
            keyword="SPARKLING TEA",
            group_by="none",
            coverage_check=covered_for_this_test,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [{
                "source": "google",
                "published_at": "2026-04-15T12:30:00+00:00",
                "rating": Decimal("4.5"),
                "text": "Synthetic note: sparkling tea was delightful.",
            }],
        )
        self.assertEqual(response["meta"]["row_count"], 1)
        self.assertEqual(response["meta"]["source_filter"], "google")
        self.assertEqual(response["meta"]["keyword"], "SPARKLING TEA")
        self.assertEqual(response["meta"]["group_by"], "none")
        self.assertEqual(
            coverage_calls,
            [(
                self.restaurant_one_id,
                datetime(2026, 4, 15, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 4, 16, 0, 0, tzinfo=timezone.utc),
            )],
        )

    def test_get_sales_by_hour_aggregates_requested_restaurant_and_local_day(self):
        order_specs = [
            # Net sales = sales_order.net (POS Net Sales). amount_paid holds a
            # 999.00 decoy on included rows to prove paid/refunded are not used.
            # The start boundary is included in the requested local date.
            (self.restaurant_one_id, datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc), "Charged", Decimal("5.00"), Decimal("999.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 9, 10, tzinfo=timezone.utc), "Charged", Decimal("12.50"), Decimal("999.00"), Decimal("0.00")),
            # Partial Void net already excludes voided items.
            (self.restaurant_one_id, datetime(2026, 5, 10, 9, 45, tzinfo=timezone.utc), "Partial Void", Decimal("7.50"), Decimal("999.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 14, 0, tzinfo=timezone.utc), "Refund", Decimal("4.25"), Decimal("999.00"), Decimal("3.75")),
            # Fully refunded orders remain in the order count with zero net sales.
            (self.restaurant_one_id, datetime(2026, 5, 10, 14, 15, tzinfo=timezone.utc), "Refund", Decimal("0.00"), Decimal("999.00"), Decimal("5.00")),
            # A partial refund contributes only its remaining net.
            (self.restaurant_one_id, datetime(2026, 5, 10, 16, 0, tzinfo=timezone.utc), "Partial Refund", Decimal("6.25"), Decimal("999.00"), Decimal("3.75")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 10, 15, tzinfo=timezone.utc), "Sent to Kitchen", Decimal("100.00"), Decimal("100.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 10, 20, tzinfo=timezone.utc), "Payment Declined", Decimal("100.00"), Decimal("100.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 10, 25, tzinfo=timezone.utc), "Cancelled", Decimal("100.00"), Decimal("100.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 10, 30, tzinfo=timezone.utc), "Void", Decimal("100.00"), Decimal("100.00"), Decimal("0.00")),
            # The next-day midnight is the exclusive end boundary.
            (self.restaurant_one_id, datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc), "Charged", Decimal("50.00"), Decimal("50.00"), Decimal("0.00")),
            (self.restaurant_two_id, datetime(2026, 5, 10, 9, 5, tzinfo=timezone.utc), "Charged", Decimal("999.00"), Decimal("999.00"), Decimal("0.00")),
        ]
        events = [
            Event(
                restaurant_id=restaurant_id,
                channel="pos",
                type="order",
                occurred_at=ordered_at,
            )
            for restaurant_id, ordered_at, _status, _net, _paid, _refunded in order_specs
        ]
        self.session.add_all(events)
        self.session.flush()
        self.session.add_all([
            SalesOrder(
                restaurant_id=restaurant_id,
                event_id=event.id,
                status=status,
                ordered_at=ordered_at,
                paid_at=ordered_at,  # paid when ordered: sales count by paid time
                gross=net,
                net=net,
                amount_paid=paid,
                amount_refunded=refunded,
            )
            for event, (restaurant_id, ordered_at, status, net, paid, refunded) in zip(events, order_specs)
        ])
        self.session.flush()

        coverage_calls = []

        def covered_for_this_test(session, restaurant_id, start_utc, end_utc):
            coverage_calls.append((restaurant_id, start_utc, end_utc))
            return CoverageStatus.COVERED

        response = get_sales_by_hour(
            self.session,
            self.restaurant_one_id,
            date="2026-05-10",
            coverage_check=covered_for_this_test,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [
                {"hour": 9, "orders": 2, "net_sales": Decimal("20.00")},
                {"hour": 14, "orders": 2, "net_sales": Decimal("4.25")},
                {"hour": 0, "orders": 1, "net_sales": Decimal("5.00")},
                {"hour": 16, "orders": 1, "net_sales": Decimal("6.25")},
            ],
        )
        self.assertEqual(response["meta"]["row_count"], 4)
        self.assertEqual(response["meta"]["period_start"], "2026-05-10")
        self.assertEqual(response["meta"]["period_end"], "2026-05-10")
        self.assertEqual(response["meta"]["timezone"], "UTC")
        self.assertEqual(response["meta"]["definitions"]["orders_v1"], "Include only sales_order rows with status Charged, Partial Charged, Partial Void, Refund, or Partial Refund; exclude Sent to Kitchen, Payment Declined, Cancelled, and Void. Counted once, on the day it was paid, in the hour it was created (as the POS's Sales Trend).")
        self.assertEqual(
            coverage_calls,
            [(
                self.restaurant_one_id,
                datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
            )],
        )


    def test_sales_summary_returns_scoped_ungrouped_total_for_local_date_range(self):
        order_specs = [
            # net is POS Net Sales; amount_paid is a 999.00 decoy that must not be summed.
            (self.restaurant_one_id, datetime(2026, 5, 10, 9, 0, tzinfo=timezone.utc), "Charged", Decimal("10.25"), Decimal("999.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc), "Partial Void", Decimal("4.75"), Decimal("999.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 13, 0, tzinfo=timezone.utc), "Refund", Decimal("0.00"), Decimal("999.00"), Decimal("5.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 13, 10, tzinfo=timezone.utc), "Sent to Kitchen", Decimal("100.00"), Decimal("100.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 9, 23, 59, tzinfo=timezone.utc), "Charged", Decimal("8.00"), Decimal("8.00"), Decimal("0.00")),
            # The end date is inclusive by local calendar date, so next midnight is excluded.
            (self.restaurant_one_id, datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc), "Charged", Decimal("50.00"), Decimal("50.00"), Decimal("0.00")),
            (self.restaurant_two_id, datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc), "Charged", Decimal("999.00"), Decimal("999.00"), Decimal("0.00")),
        ]
        events = [
            Event(
                restaurant_id=restaurant_id,
                channel="pos",
                type="order",
                occurred_at=ordered_at,
            )
            for restaurant_id, ordered_at, _status, _net, _paid, _refunded in order_specs
        ]
        self.session.add_all(events)
        self.session.flush()
        self.session.add_all([
            SalesOrder(
                restaurant_id=restaurant_id,
                event_id=event.id,
                status=status,
                ordered_at=ordered_at,
                paid_at=ordered_at,  # paid when ordered: sales count by paid time
                gross=net,
                net=net,
                amount_paid=paid,
                amount_refunded=refunded,
            )
            for event, (restaurant_id, ordered_at, status, net, paid, refunded) in zip(events, order_specs)
        ])
        self.session.flush()

        coverage_calls = []

        def covered_for_this_test(session, restaurant_id, start_utc, end_utc):
            coverage_calls.append((restaurant_id, start_utc, end_utc))
            return CoverageStatus.COVERED

        response = sales_summary(
            self.session,
            self.restaurant_one_id,
            start="2026-05-10",
            end="2026-05-10",
            coverage_check=covered_for_this_test,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [{
                "period": "current",
                "group_value": None,
                "orders": 3,
                "net_sales": Decimal("15.00"),
            }],
        )
        self.assertEqual(response["meta"]["row_count"], 1)
        self.assertEqual(response["meta"]["period_start"], "2026-05-10")
        self.assertEqual(response["meta"]["period_end"], "2026-05-10")
        self.assertEqual(response["meta"]["timezone"], "UTC")
        self.assertIsNone(response["meta"]["group_by"])
        self.assertEqual(
            response["meta"]["definitions"]["grouping_v1"],
            "One total for the requested inclusive local-date range",
        )
        self.assertEqual(
            coverage_calls,
            [(
                self.restaurant_one_id,
                datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
            )],
        )

    def test_item_sales_aggregates_sale_time_items_and_scopes_tenant(self):
        first_category = MenuCategory(
            restaurant_id=self.restaurant_one_id,
            name="Synthetic Item Sales Category North",
            sort_order=1,
            is_active=True,
        )
        second_category = MenuCategory(
            restaurant_id=self.restaurant_two_id,
            name="Synthetic Item Sales Category South",
            sort_order=1,
            is_active=True,
        )
        self.session.add_all([first_category, second_category])
        self.session.flush()

        first_menu_item = MenuItem(
            restaurant_id=self.restaurant_one_id,
            menu_category_id=first_category.id,
            name="Synthetic Updated Bowl Name",
            current_price=Decimal("99.00"),
            is_active=True,
            is_out_of_stock=False,
            available_on=["dine_in"],
            is_alcohol=False,
            is_popular=False,
            is_upsell=False,
        )
        second_menu_item = MenuItem(
            restaurant_id=self.restaurant_two_id,
            menu_category_id=second_category.id,
            name="Synthetic South Bowl",
            current_price=Decimal("999.00"),
            is_active=True,
            is_out_of_stock=False,
            available_on=["dine_in"],
            is_alcohol=False,
            is_popular=False,
            is_upsell=False,
        )
        self.session.add_all([first_menu_item, second_menu_item])
        self.session.flush()

        order_specs = [
            (self.restaurant_one_id, datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc), "Charged", Decimal("21.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 11, 0, tzinfo=timezone.utc), "Charged", Decimal("8.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc), "Sent to Kitchen", Decimal("100.00")),
            (self.restaurant_one_id, datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc), "Charged", Decimal("40.00")),
            (self.restaurant_two_id, datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc), "Charged", Decimal("999.00")),
        ]
        events = [
            Event(
                restaurant_id=restaurant_id,
                channel="pos",
                type="order",
                occurred_at=ordered_at,
            )
            for restaurant_id, ordered_at, _status, _net in order_specs
        ]
        self.session.add_all(events)
        self.session.flush()
        orders = [
            SalesOrder(
                restaurant_id=restaurant_id,
                event_id=event.id,
                status=status,
                ordered_at=ordered_at,
                paid_at=ordered_at,  # paid when ordered: sales count by paid time
                gross=net,
                net=net,
            )
            for event, (restaurant_id, ordered_at, status, net) in zip(events, order_specs)
        ]
        self.session.add_all(orders)
        self.session.flush()

        self.session.add_all([
            OrderItem(
                restaurant_id=self.restaurant_one_id,
                sales_order_id=orders[0].id,
                menu_item_id=first_menu_item.id,
                item_name_at_sale="Synthetic Bowl at Sale",
                quantity=2,
                unit_price=Decimal("8.00"),
                line_total=Decimal("16.00"),
            ),
            OrderItem(
                restaurant_id=self.restaurant_one_id,
                sales_order_id=orders[0].id,
                menu_item_id=None,
                item_name_at_sale="Synthetic Unlinked Tea",
                quantity=1,
                unit_price=Decimal("5.00"),
                line_total=Decimal("5.00"),
            ),
            OrderItem(
                restaurant_id=self.restaurant_one_id,
                sales_order_id=orders[1].id,
                menu_item_id=first_menu_item.id,
                item_name_at_sale="Synthetic Bowl at Sale",
                quantity=1,
                unit_price=Decimal("8.00"),
                line_total=Decimal("8.00"),
            ),
            OrderItem(
                restaurant_id=self.restaurant_one_id,
                sales_order_id=orders[2].id,
                menu_item_id=first_menu_item.id,
                item_name_at_sale="Synthetic Bowl at Sale",
                quantity=10,
                unit_price=Decimal("10.00"),
                line_total=Decimal("100.00"),
            ),
            OrderItem(
                restaurant_id=self.restaurant_one_id,
                sales_order_id=orders[3].id,
                menu_item_id=first_menu_item.id,
                item_name_at_sale="Synthetic Bowl at Sale",
                quantity=4,
                unit_price=Decimal("10.00"),
                line_total=Decimal("40.00"),
            ),
            OrderItem(
                restaurant_id=self.restaurant_two_id,
                sales_order_id=orders[4].id,
                menu_item_id=second_menu_item.id,
                item_name_at_sale="Synthetic South Bowl at Sale",
                quantity=20,
                unit_price=Decimal("49.95"),
                line_total=Decimal("999.00"),
            ),
        ])
        self.session.flush()

        coverage_calls = []

        def covered_for_this_test(session, restaurant_id, start_utc, end_utc):
            coverage_calls.append((restaurant_id, start_utc, end_utc))
            return CoverageStatus.COVERED

        response = item_sales(
            self.session,
            self.restaurant_one_id,
            start="2026-05-10",
            end="2026-05-10",
            sort_by="revenue",
            direction="desc",
            coverage_check=covered_for_this_test,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [
                {
                    "menu_item_id": str(first_menu_item.id),
                    "item_name_at_sale": "Synthetic Bowl at Sale",
                    "quantity": 3,
                    "revenue": Decimal("24.00"),
                },
                {
                    "menu_item_id": None,
                    "item_name_at_sale": "Synthetic Unlinked Tea",
                    "quantity": 1,
                    "revenue": Decimal("5.00"),
                },
            ],
        )
        self.assertEqual(response["meta"]["row_count"], 2)
        self.assertEqual(response["meta"]["period_start"], "2026-05-10")
        self.assertEqual(response["meta"]["period_end"], "2026-05-10")
        self.assertEqual(response["meta"]["timezone"], "UTC")
        self.assertEqual(response["meta"]["sort_by"], "revenue")
        self.assertEqual(response["meta"]["direction"], "desc")
        self.assertIn(
            "Some item lines have no current menu_item link and are identified by their sale-time name.",
            response["meta"]["caveats"],
        )
        self.assertEqual(
            coverage_calls,
            [(
                self.restaurant_one_id,
                datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
            )],
        )

    def test_promotion_performance_filters_code_and_scopes_tenant(self):
        first_promotion = Promotion(
            restaurant_id=self.restaurant_one_id,
            kind="discount",
            title="Synthetic North Promotion",
            code="SYNTH10",
            discount_type="percentage",
            discount_value=Decimal("10.00"),
        )
        second_promotion = Promotion(
            restaurant_id=self.restaurant_two_id,
            kind="discount",
            title="Synthetic South Promotion",
            code="SYNTH10",
            discount_type="percentage",
            discount_value=Decimal("10.00"),
        )
        self.session.add_all([first_promotion, second_promotion])
        self.session.flush()

        order_specs = [
            (self.restaurant_one_id, datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc), "Charged", Decimal("50.00"), Decimal("40.00"), Decimal("10.00"), first_promotion.id, Decimal("50.00"), Decimal("10.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 11, 0, tzinfo=timezone.utc), "Charged", Decimal("30.00"), Decimal("25.00"), None, first_promotion.id, Decimal("30.00"), Decimal("5.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 11, 30, tzinfo=timezone.utc), "Refund", Decimal("10.00"), Decimal("0.00"), None, first_promotion.id, Decimal("999.00"), Decimal("10.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc), "Sent to Kitchen", Decimal("100.00"), Decimal("90.00"), Decimal("10.00"), first_promotion.id, Decimal("100.00"), Decimal("0.00")),
            (self.restaurant_one_id, datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc), "Charged", Decimal("60.00"), Decimal("50.00"), Decimal("10.00"), first_promotion.id, Decimal("60.00"), Decimal("10.00")),
            (self.restaurant_one_id, datetime(2026, 5, 10, 10, 30, tzinfo=timezone.utc), "Charged", Decimal("200.00"), Decimal("180.00"), Decimal("20.00"), None, Decimal("200.00"), Decimal("20.00")),
            (self.restaurant_two_id, datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc), "Charged", Decimal("999.00"), Decimal("900.00"), Decimal("99.00"), second_promotion.id, Decimal("999.00"), Decimal("99.00")),
        ]
        events = [
            Event(
                restaurant_id=restaurant_id,
                channel="pos",
                type="order",
                occurred_at=ordered_at,
            )
            for restaurant_id, ordered_at, _status, _gross, _net, _discount, _promotion_id, _paid, _refunded in order_specs
        ]
        self.session.add_all(events)
        self.session.flush()
        self.session.add_all([
            SalesOrder(
                restaurant_id=restaurant_id,
                event_id=event.id,
                promotion_id=promotion_id,
                status=status,
                ordered_at=ordered_at,
                paid_at=ordered_at,  # paid when ordered: sales count by paid time
                gross=gross,
                net=net,
                amount_paid=paid,
                amount_refunded=refunded,
                discount=discount,
            )
            for event, (restaurant_id, ordered_at, status, gross, net, discount, promotion_id, paid, refunded)
            in zip(events, order_specs)
        ])
        self.session.flush()

        coverage_calls = []

        def covered_for_this_test(session, restaurant_id, start_utc, end_utc):
            coverage_calls.append((restaurant_id, start_utc, end_utc))
            return CoverageStatus.COVERED

        response = promotion_performance(
            self.session,
            self.restaurant_one_id,
            start="2026-05-10",
            end="2026-05-10",
            code="SYNTH10",
            coverage_check=covered_for_this_test,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [{
                "promotion_id": str(first_promotion.id),
                "code": "SYNTH10",
                "title": "Synthetic North Promotion",
                "orders": 3,
                "linked_order_gross": Decimal("90.00"),
                "linked_order_net": Decimal("65.00"),
                "orders_with_discount_recorded": 1,
                "linked_order_discount_total": Decimal("10.00"),
            }],
        )
        self.assertEqual(response["meta"]["row_count"], 1)
        self.assertEqual(response["meta"]["period_start"], "2026-05-10")
        self.assertEqual(response["meta"]["period_end"], "2026-05-10")
        self.assertEqual(response["meta"]["timezone"], "UTC")
        self.assertIn(
            "Order discount is nullable; linked_order_discount_total sums only recorded non-null values.",
            response["meta"]["caveats"],
        )
        self.assertEqual(
            coverage_calls,
            [(
                self.restaurant_one_id,
                datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
            )],
        )

    def test_staff_hours_aggregates_recorded_hours_for_requested_restaurant(self):
        first_staff = StaffMember(
            restaurant_id=self.restaurant_one_id,
            name="Synthetic North Alex",
            is_active=True,
        )
        second_staff = StaffMember(
            restaurant_id=self.restaurant_one_id,
            name="Synthetic North Blair",
            is_active=True,
        )
        other_restaurant_staff = StaffMember(
            restaurant_id=self.restaurant_two_id,
            name="Synthetic South Casey",
            is_active=True,
        )
        self.session.add_all([first_staff, second_staff, other_restaurant_staff])
        self.session.flush()

        self.session.add_all([
            Shift(
                restaurant_id=self.restaurant_one_id,
                staff_member_id=first_staff.id,
                clock_in_at=datetime(2026, 5, 10, 9, 0, tzinfo=timezone.utc),
                regular_hours=Decimal("7.50"),
                overtime_hours=Decimal("1.25"),
            ),
            Shift(
                restaurant_id=self.restaurant_one_id,
                staff_member_id=first_staff.id,
                clock_in_at=datetime(2026, 5, 10, 16, 0, tzinfo=timezone.utc),
                regular_hours=Decimal("6.50"),
                overtime_hours=None,
            ),
            # The next-day clock-in is outside the requested local date.
            Shift(
                restaurant_id=self.restaurant_one_id,
                staff_member_id=first_staff.id,
                clock_in_at=datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
                regular_hours=Decimal("99.00"),
                overtime_hours=Decimal("99.00"),
            ),
            Shift(
                restaurant_id=self.restaurant_one_id,
                staff_member_id=second_staff.id,
                clock_in_at=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
                regular_hours=None,
                overtime_hours=None,
            ),
            Shift(
                restaurant_id=self.restaurant_two_id,
                staff_member_id=other_restaurant_staff.id,
                clock_in_at=datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc),
                regular_hours=Decimal("100.00"),
                overtime_hours=Decimal("100.00"),
            ),
        ])
        self.session.flush()

        coverage_calls = []

        def covered_for_this_test(session, restaurant_id, start_utc, end_utc):
            coverage_calls.append((restaurant_id, start_utc, end_utc))
            return CoverageStatus.COVERED

        response = staff_hours(
            self.session,
            self.restaurant_one_id,
            start="2026-05-10",
            end="2026-05-10",
            group_by="staff",
            coverage_check=covered_for_this_test,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [
                {
                    "staff_member_id": str(first_staff.id),
                    "staff_name": "Synthetic North Alex",
                    "shifts": 2,
                    "regular_hours": Decimal("14.00"),
                    "overtime_hours": Decimal("1.25"),
                    "regular_hour_records": 2,
                    "overtime_hour_records": 1,
                },
                {
                    "staff_member_id": str(second_staff.id),
                    "staff_name": "Synthetic North Blair",
                    "shifts": 1,
                    "regular_hours": None,
                    "overtime_hours": None,
                    "regular_hour_records": 0,
                    "overtime_hour_records": 0,
                },
            ],
        )
        self.assertEqual(response["meta"]["row_count"], 2)
        self.assertEqual(response["meta"]["period_start"], "2026-05-10")
        self.assertEqual(response["meta"]["period_end"], "2026-05-10")
        self.assertEqual(response["meta"]["timezone"], "UTC")
        self.assertEqual(response["meta"]["group_by"], "staff")
        self.assertEqual(
            coverage_calls,
            [(
                self.restaurant_one_id,
                datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
            )],
        )

        sales_specs = [
            # (restaurant, status, net, paid decoy, refunded): net is what gets summed.
            (self.restaurant_one_id, "Charged", Decimal("20.00"), Decimal("999.00"), Decimal("0.00")),
            (self.restaurant_one_id, "Refund", Decimal("0.00"), Decimal("999.00"), Decimal("5.00")),
            (self.restaurant_one_id, "Cancelled", Decimal("999.00"), Decimal("999.00"), Decimal("0.00")),
            (self.restaurant_two_id, "Charged", Decimal("999.00"), Decimal("999.00"), Decimal("0.00")),
        ]
        sales_events = [
            Event(
                restaurant_id=restaurant_id,
                channel="pos",
                type="order",
                occurred_at=datetime(2026, 5, 10, 18, index, tzinfo=timezone.utc),
            )
            for index, (restaurant_id, _status, _net, _paid, _refunded) in enumerate(sales_specs)
        ]
        self.session.add_all(sales_events)
        self.session.flush()
        self.session.add_all([
            SalesOrder(
                restaurant_id=restaurant_id,
                event_id=event.id,
                status=status,
                ordered_at=event.occurred_at,
                paid_at=event.occurred_at,
                gross=net,
                net=net,
                amount_paid=paid,
                amount_refunded=refunded,
            )
            for event, (restaurant_id, status, net, paid, refunded) in zip(sales_events, sales_specs)
        ])
        self.session.flush()

        day_response = staff_hours(
            self.session,
            self.restaurant_one_id,
            start="2026-05-10",
            end="2026-05-10",
            group_by="day",
            coverage_check=covered_for_this_test,
            server_meta=TEST_SERVER_META,
        )
        self.assertEqual(day_response["data"], [{
            "day": "2026-05-10",
            "shifts": 3,
            "regular_hours": Decimal("14.00"),
            "overtime_hours": Decimal("1.25"),
            "regular_hour_records": 2,
            "overtime_hour_records": 1,
            "orders": 2,
            "net_sales": Decimal("20.00"),
        }])
        self.assertEqual(day_response["meta"]["row_count"], 1)

    def test_data_coverage_reports_synthetic_sources_runs_and_entity_counts_for_one_tenant(self):
        north_export = DataSource(
            restaurant_id=self.restaurant_one_id,
            type="pos_export",
            name="Synthetic North Export",
        )
        north_reviews = DataSource(
            restaurant_id=self.restaurant_one_id,
            type="google",
            name="Synthetic North Reviews",
        )
        south_export = DataSource(
            restaurant_id=self.restaurant_two_id,
            type="pos_export",
            name="Synthetic South Export",
        )
        self.session.add_all([north_export, north_reviews, south_export])
        self.session.flush()

        run_with_imports = IngestionRun(
            restaurant_id=self.restaurant_one_id,
            data_source_id=north_export.id,
            started_at=datetime(2026, 5, 12, 10, 0, tzinfo=timezone.utc),
            finished_at=datetime(2026, 5, 12, 10, 5, tzinfo=timezone.utc),
            range_from=datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc),
            range_to=datetime(2026, 5, 10, 23, 59, tzinfo=timezone.utc),
            status="synthetic_finished",
            rows_read=3,
            rows_inserted=3,
            rows_updated=0,
            rows_failed=0,
        )
        run_without_imports = IngestionRun(
            restaurant_id=self.restaurant_one_id,
            data_source_id=north_export.id,
            started_at=datetime(2026, 5, 14, 10, 0, tzinfo=timezone.utc),
            finished_at=None,
            range_from=None,
            range_to=None,
            status="synthetic_in_progress",
            rows_read=0,
            rows_inserted=0,
            rows_updated=0,
            rows_failed=None,
        )
        south_run = IngestionRun(
            restaurant_id=self.restaurant_two_id,
            data_source_id=south_export.id,
            started_at=datetime(2026, 5, 12, 10, 0, tzinfo=timezone.utc),
            finished_at=datetime(2026, 5, 12, 10, 5, tzinfo=timezone.utc),
            range_from=None,
            range_to=None,
            status="synthetic_finished",
            rows_read=1,
            rows_inserted=1,
            rows_updated=0,
            rows_failed=0,
        )
        self.session.add_all([run_with_imports, run_without_imports, south_run])
        self.session.flush()

        self.session.add_all([
            RawImport(
                restaurant_id=self.restaurant_one_id,
                ingestion_run_id=run_with_imports.id,
                entity="sales_order",
                pos_id="synthetic-north-order-1",
                payload={"fixture": "synthetic order one"},
                received_at=datetime(2026, 5, 12, 10, 1, tzinfo=timezone.utc),
            ),
            RawImport(
                restaurant_id=self.restaurant_one_id,
                ingestion_run_id=run_with_imports.id,
                entity="sales_order",
                pos_id="synthetic-north-order-2",
                payload={"fixture": "synthetic order two"},
                received_at=datetime(2026, 5, 12, 10, 2, tzinfo=timezone.utc),
            ),
            RawImport(
                restaurant_id=self.restaurant_one_id,
                ingestion_run_id=run_with_imports.id,
                entity="menu_item",
                pos_id="synthetic-north-menu-item-1",
                payload={"fixture": "synthetic menu item"},
                received_at=datetime(2026, 5, 12, 10, 3, tzinfo=timezone.utc),
            ),
            RawImport(
                restaurant_id=self.restaurant_two_id,
                ingestion_run_id=south_run.id,
                entity="sales_order",
                pos_id="synthetic-south-order-1",
                payload={"fixture": "second tenant synthetic order"},
                received_at=datetime(2026, 5, 12, 10, 1, tzinfo=timezone.utc),
            ),
        ])
        self.session.flush()

        response = data_coverage(
            self.session,
            self.restaurant_one_id,
            server_meta=TEST_SERVER_META,
        )

        self.assertTrue(response["ok"])
        self.assertEqual(
            response["data"],
            [
                    {
                        "type": "pos_export",
                        "name": "Synthetic North Export",
                        "runs": [
                            {
                                "started_at": "2026-05-14T10:00:00+00:00",
                                "finished_at": None,
                                "range_from": None,
                                "range_to": None,
                                "status": "synthetic_in_progress",
                                "rows_read": 0,
                                "rows_inserted": 0,
                                "rows_updated": 0,
                                "rows_failed": None,
                                "raw_import_counts": [],
                            },
                            {
                                "started_at": "2026-05-12T10:00:00+00:00",
                                "finished_at": "2026-05-12T10:05:00+00:00",
                                "range_from": "2026-05-01T00:00:00+00:00",
                                "range_to": "2026-05-10T23:59:00+00:00",
                                "status": "synthetic_finished",
                                "rows_read": 3,
                                "rows_inserted": 3,
                                "rows_updated": 0,
                                "rows_failed": 0,
                                "raw_import_counts": [
                                    {"entity": "menu_item", "record_count": 1},
                                    {"entity": "sales_order", "record_count": 2},
                                ],
                            },
                        ],
                    },
                    {
                        "type": "google",
                        "name": "Synthetic North Reviews",
                        "runs": [],
                    },
            ],
        )
        self.assertEqual(response["meta"]["row_count"], 2)
        self.assertIn(
            "This is a record of configured sources, ingestion runs, and raw imports; it does not establish complete date coverage or successful ingestion.",
            response["meta"]["caveats"],
        )


if __name__ == "__main__":
    unittest.main()
