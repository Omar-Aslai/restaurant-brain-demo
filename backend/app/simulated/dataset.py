"""A made-up restaurant ("Demo Taqueria") for testing the agent without a database.

EVERYTHING HERE IS SIMULATED. No real restaurant, customer, or employee data.

The data is generated at order level (individual orders, order lines, shifts,
reviews...) so every simulated query function can aggregate it the same way the
Memory team's SQL does. It is deterministic: the same dates always produce the
same orders, so tests and answers are repeatable.

The week of Tue 2026-11-24 through Sun 2026-11-29 is pinned to match
memory/sample_data/demo.json exactly (786 orders, $12,050.50). With the default
simulated "today" of 2026-12-03, that week is "last week", so the UI team's 10
test questions have known answers.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

RESTAURANT_ID = UUID("d3e0a7c0-0000-4000-8000-000000000001")
RESTAURANT_NAME = "Demo Taqueria"
TIMEZONE = "America/Los_Angeles"
TZ = ZoneInfo(TIMEZONE)

# What has been "loaded". Orders and shifts: Sep 1 through Dec 2. Reviews: through Nov 30.
ORDERS_FROM = date(2026, 9, 1)
ORDERS_THROUGH = date(2026, 12, 2)
REVIEWS_FROM = date(2026, 9, 1)
REVIEWS_THROUGH = date(2026, 11, 30)
ORDERS_AS_OF = datetime(2026, 12, 2, 23, 45, tzinfo=TZ)
REVIEWS_AS_OF = datetime(2026, 11, 30, 6, 0, tzinfo=TZ)
SETTINGS_AS_OF = datetime(2026, 12, 2, 23, 45, tzinfo=TZ)

# Default simulated "today" so that "last week" is the pinned demo week.
DEFAULT_TODAY = date(2026, 12, 3)

# Pinned week: date -> (eligible orders, net sales). Matches demo.json.
PINNED_DAYS: dict[date, tuple[int, Decimal]] = {
    date(2026, 11, 24): (82, Decimal("1240.00")),
    date(2026, 11, 25): (90, Decimal("1365.50")),
    date(2026, 11, 26): (105, Decimal("1602.00")),
    date(2026, 11, 27): (168, Decimal("2588.75")),
    date(2026, 11, 28): (201, Decimal("3104.00")),
    date(2026, 11, 29): (140, Decimal("2150.25")),
}

CENT = Decimal("0.01")


def _id(kind: str, key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"sim/{kind}/{key}")


def money(value: Decimal | float | int | str) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- menu ----

@dataclass(frozen=True)
class MenuCategory:
    id: UUID
    name: str
    sort_order: int


@dataclass(frozen=True)
class MenuItem:
    id: UUID
    name: str
    category: str
    description: str | None
    current_price: Decimal
    is_active: bool = True
    is_out_of_stock: bool = False
    available_on: tuple[str, ...] | None = ("dine_in", "pickup", "delivery")
    is_alcohol: bool = False
    is_popular: bool = False
    is_upsell: bool = False
    # Simulation knobs (not part of any query output)
    weight: float = 0.1
    qty: tuple[int, int] = (1, 1)


CATEGORIES = [
    MenuCategory(_id("category", "Tacos"), "Tacos", 1),
    MenuCategory(_id("category", "Burritos"), "Burritos", 2),
    MenuCategory(_id("category", "Plates"), "Plates", 3),
    MenuCategory(_id("category", "Sides"), "Sides", 4),
    MenuCategory(_id("category", "Drinks"), "Drinks", 5),
]


def _item(name: str, category: str, price: str, **kw) -> MenuItem:
    return MenuItem(id=_id("menu_item", name), name=name, category=category, current_price=money(price), **kw)


MENU: list[MenuItem] = [
    _item("Carne asada taco", "Tacos", "4.50", description="Grilled steak, onion, cilantro, salsa verde.",
          is_popular=True, weight=0.55, qty=(2, 3)),
    _item("Al pastor taco", "Tacos", "4.25", description="Marinated pork with pineapple.", weight=0.30, qty=(2, 3)),
    _item("Chicken taco", "Tacos", "4.00", description="Achiote chicken, pickled onion.", weight=0.20, qty=(2, 3)),
    _item("Fish taco", "Tacos", "4.75", description="Beer-battered cod, cabbage, crema.", is_out_of_stock=True,
          weight=0.08, qty=(2, 2)),
    _item("Chicken burrito", "Burritos", "11.00", description="Chicken, rice, beans, cheese, salsa.",
          is_popular=True, weight=0.25),
    _item("Carne asada burrito", "Burritos", "12.50", description="Steak, rice, beans, guacamole.", weight=0.15),
    _item("Veggie burrito", "Burritos", "10.00", description="Grilled vegetables, rice, black beans.", weight=0.08),
    _item("Cheese quesadilla", "Plates", "9.00", description="Flour tortilla, jack cheese, side salsa.", weight=0.10),
    _item("Nachos supreme", "Plates", "10.50", description="Seasonal special, retired Oct 31.", is_active=False,
          weight=0.0),
    _item("Chips and guacamole", "Sides", "6.50", description=None, is_upsell=True, weight=0.18),
    _item("Elote", "Sides", "5.00", description="Grilled street corn.", weight=0.08),
    _item("Horchata", "Drinks", "3.50", description=None, is_popular=True, weight=0.30),
    _item("Jarritos", "Drinks", "3.00", description="Assorted flavors.", weight=0.15),
    _item("Michelada", "Drinks", "8.00", description="Beer with lime and spices.", is_alcohol=True,
          available_on=("dine_in",), weight=0.04),
]
MENU_BY_NAME = {m.name: m for m in MENU}


@dataclass(frozen=True)
class MenuItemVersion:
    menu_item_id: UUID
    name: str
    price: Decimal
    effective_from: datetime
    effective_to: datetime | None


def _version(name: str, price: str, start: date, end: date | None) -> MenuItemVersion:
    return MenuItemVersion(
        menu_item_id=MENU_BY_NAME[name].id,
        name=name,
        price=money(price),
        effective_from=datetime.combine(start, time(4, 0), tzinfo=TZ),
        effective_to=datetime.combine(end, time(4, 0), tzinfo=TZ) if end else None,
    )


# Price changes: chicken burrito went from $10.50 to $11.00 on Oct 15; horchata $3.00 -> $3.50 on Sep 20.
MENU_VERSIONS: list[MenuItemVersion] = [
    _version("Chicken burrito", "10.50", date(2026, 3, 1), date(2026, 10, 15)),
    _version("Chicken burrito", "11.00", date(2026, 10, 15), None),
    _version("Horchata", "3.00", date(2026, 3, 1), date(2026, 9, 20)),
    _version("Horchata", "3.50", date(2026, 9, 20), None),
] + [
    _version(m.name, str(m.current_price), date(2026, 3, 1), date(2026, 10, 31) if m.name == "Nachos supreme" else None)
    for m in MENU
    if m.name not in ("Chicken burrito", "Horchata")
]


def price_on(item: MenuItem, day: date) -> Decimal:
    moment = datetime.combine(day, time(12, 0), tzinfo=TZ)
    for v in MENU_VERSIONS:
        if v.menu_item_id == item.id and v.effective_from <= moment and (v.effective_to is None or moment < v.effective_to):
            return v.price
    return item.current_price


# ---------------------------------------------------------- promotions ----

@dataclass(frozen=True)
class Promotion:
    id: UUID
    code: str | None
    title: str
    start_date: date
    end_date: date


PROMOTIONS = [
    Promotion(_id("promotion", "FALL10"), "FALL10", "Fall 10% off", date(2026, 10, 1), date(2026, 11, 30)),
    Promotion(_id("promotion", "TACOTUESDAY"), "TACOTUESDAY", "Taco Tuesday $1 off", date(2026, 1, 1), date(2026, 12, 31)),
    Promotion(_id("promotion", "HOLIDAY5"), "HOLIDAY5", "Holiday $5 off catering", date(2026, 12, 10), date(2026, 12, 31)),
]
PROMO_BY_CODE = {p.code: p for p in PROMOTIONS}


# -------------------------------------------------------------- orders ----

ELIGIBLE = ("Charged", "Partial Charged", "Partial Void", "Refund", "Partial Refund")
EXCLUDED = ("Cancelled", "Void", "Payment Declined", "Sent to Kitchen")

# Typical eligible orders per open weekday (Python weekday: Mon=0 is closed).
BASE_ORDERS = {1: 85, 2: 92, 3: 105, 4: 160, 5: 195, 6: 140}
OPEN_HOURS = list(range(11, 21))  # 11am through the 8pm hour; closes 9pm
HOUR_WEIGHTS = [6, 12, 11, 6, 4, 5, 9, 13, 12, 7]
DINING_OPTIONS = ["dine_in", "pickup", "delivery"]
DINING_WEIGHTS = [45, 35, 20]


@dataclass
class OrderLine:
    menu_item_id: UUID | None
    item_name_at_sale: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


@dataclass
class SalesOrder:
    id: UUID
    ordered_at: datetime  # timezone-aware, restaurant local
    local_date: date
    status: str
    dining_option: str | None
    gross: Decimal
    discount: Decimal | None
    amount_paid: Decimal | None
    amount_refunded: Decimal | None
    promotion_id: UUID | None
    lines: list[OrderLine] = field(default_factory=list)

    @property
    def net(self) -> Decimal | None:
        if self.amount_paid is None or self.amount_refunded is None:
            return None
        return self.amount_paid - self.amount_refunded


def is_open_day(day: date) -> bool:
    return day.weekday() != 0  # closed Mondays


def _weighted_items(rng: random.Random, count: int) -> list[MenuItem]:
    pool = [m for m in MENU if m.is_active and m.weight > 0]
    chosen: list[MenuItem] = []
    for _ in range(count):
        candidates = [m for m in pool if m not in chosen]
        chosen.append(rng.choices(candidates, weights=[m.weight for m in candidates])[0])
    return chosen


def _make_order(rng: random.Random, day: date, index: int, status: str) -> SalesOrder:
    hour = rng.choices(OPEN_HOURS, weights=HOUR_WEIGHTS)[0]
    ordered_at = datetime.combine(day, time(hour, rng.randrange(60), rng.randrange(60)), tzinfo=TZ)
    lines = []
    for item in _weighted_items(rng, rng.choices([1, 2, 3], weights=[45, 40, 15])[0]):
        qty = rng.randint(*item.qty)
        unit = price_on(item, day)
        lines.append(OrderLine(item.id, item.name, qty, unit, money(unit * qty)))
    gross = money(sum((line.line_total for line in lines), Decimal("0")))

    promotion_id = None
    discount: Decimal | None = Decimal("0.00")
    roll = rng.random()
    tacos_promo = PROMO_BY_CODE["TACOTUESDAY"]
    fall_promo = PROMO_BY_CODE["FALL10"]
    if day.weekday() == 1 and roll < 0.18:
        promotion_id, discount = tacos_promo.id, Decimal("1.00")
    elif fall_promo.start_date <= day <= fall_promo.end_date and roll > 0.95:
        promotion_id, discount = fall_promo.id, money(gross * Decimal("0.10"))
    elif roll < 0.02:
        discount = None  # discount not recorded

    paid = gross - (discount or Decimal("0"))
    refunded = Decimal("0.00")
    if status == "Partial Refund":
        refunded = min(paid, Decimal("3.50"))
    elif status == "Refund":
        refunded = paid
    elif status in EXCLUDED:
        paid = Decimal("0.00") if status != "Sent to Kitchen" else paid

    return SalesOrder(
        id=_id("order", f"{day.isoformat()}-{index}"),
        ordered_at=ordered_at,
        local_date=day,
        status=status,
        dining_option=rng.choices(DINING_OPTIONS, weights=DINING_WEIGHTS)[0],
        gross=gross,
        discount=discount,
        amount_paid=money(paid),
        amount_refunded=money(refunded),
        promotion_id=promotion_id,
        lines=lines,
    )


def _orders_for_day(day: date) -> list[SalesOrder]:
    if not is_open_day(day):
        return []
    rng = random.Random(f"orders-{day.isoformat()}")
    pinned = PINNED_DAYS.get(day)
    count = pinned[0] if pinned else max(40, round(BASE_ORDERS[day.weekday()] * rng.uniform(0.85, 1.15)))

    orders = []
    for i in range(count):
        roll = rng.random()
        status = "Partial Refund" if roll < 0.012 else "Refund" if roll < 0.016 else "Charged"
        orders.append(_make_order(rng, day, i, status))
    # Orders that never count as sales (cancelled, voided...), about 3%.
    for j in range(max(1, round(count * 0.03))):
        orders.append(_make_order(rng, day, count + j, rng.choice(EXCLUDED)))

    if pinned:
        _pin_net_sales(orders, pinned[1])
    orders.sort(key=lambda o: o.ordered_at)
    return orders


def _pin_net_sales(orders: list[SalesOrder], target: Decimal) -> None:
    """Scale 'Charged' order payments so the day's net sales equal the target exactly."""
    charged = [o for o in orders if o.status == "Charged"]
    other_net = sum((o.net for o in orders if o.status in ELIGIBLE and o.status != "Charged"), Decimal("0"))
    charged_total = sum((o.amount_paid for o in charged), Decimal("0"))
    factor = (target - other_net) / charged_total
    for o in charged:
        o.amount_paid = money(o.amount_paid * factor)
    residual = target - other_net - sum((o.amount_paid for o in charged), Decimal("0"))
    biggest = max(charged, key=lambda o: o.amount_paid)
    biggest.amount_paid += residual


@lru_cache(maxsize=1)
def all_orders() -> tuple[SalesOrder, ...]:
    out: list[SalesOrder] = []
    day = ORDERS_FROM
    while day <= ORDERS_THROUGH:
        out.extend(_orders_for_day(day))
        day += timedelta(days=1)
    return tuple(out)


# --------------------------------------------------------------- staff ----

@dataclass(frozen=True)
class StaffMember:
    id: UUID
    name: str
    position: str
    is_active: bool = True
    role: str = "EMPLOYEE"


STAFF = [
    StaffMember(_id("staff", "cook-1"), "Ana Ruiz", "Cook"),
    StaffMember(_id("staff", "cook-2"), "Luis Romero", "Cook"),
    StaffMember(_id("staff", "cook-3"), "Marco Diaz", "Cook"),
    StaffMember(_id("staff", "cashier-1"), "Jenna Park", "Cashier"),
    StaffMember(_id("staff", "cashier-2"), "Sam Lee", "Cashier"),
]


@dataclass(frozen=True)
class Shift:
    staff_member_id: UUID
    clock_in_at: datetime
    clock_out_at: datetime
    break_minutes: int
    regular_hours: Decimal | None
    overtime_hours: Decimal | None


@lru_cache(maxsize=1)
def all_shifts() -> tuple[Shift, ...]:
    cooks = [s for s in STAFF if s.position == "Cook"]
    cashiers = [s for s in STAFF if s.position == "Cashier"]
    shifts: list[Shift] = []
    day = ORDERS_FROM
    while day <= ORDERS_THROUGH:
        if is_open_day(day):
            busy = day.weekday() in (4, 5)  # Fri, Sat
            n = day.toordinal()
            working = (cooks if busy else [cooks[n % 3], cooks[(n + 1) % 3]]) + (cashiers if busy else [cashiers[n % 2]])
            for person in working:
                overtime = Decimal("1.50") if busy and person is cooks[0] else Decimal("0.00")
                clock_in = datetime.combine(day, time(10, 30), tzinfo=TZ)
                hours = Decimal("8.00") + overtime
                shifts.append(Shift(
                    staff_member_id=person.id,
                    clock_in_at=clock_in,
                    clock_out_at=clock_in + timedelta(hours=float(hours), minutes=30),
                    break_minutes=30,
                    regular_hours=Decimal("8.00"),
                    overtime_hours=overtime,
                ))
        day += timedelta(days=1)
    return tuple(shifts)


# ------------------------------------------------------------- reviews ----

@dataclass(frozen=True)
class Review:
    source: str
    published_at: datetime | None
    rating: Decimal | None
    text: str | None
    reviewer_name: str  # stored but never returned by review_summary


def _review(source: str, day: date, hour: int, rating: int | None, text: str | None, who: str) -> Review:
    return Review(source, datetime.combine(day, time(hour, 15), tzinfo=TZ),
                  Decimal(rating) if rating is not None else None, text, who)


REVIEWS: list[Review] = [
    _review("google", date(2026, 11, 28), 20, 5, "Best tacos in the neighborhood.", "R. M."),
    _review("yelp", date(2026, 11, 29), 19, 3, "Good food but the wait on Saturday was long.", "J. T."),
    _review("google", date(2026, 11, 22), 13, 5, "Carne asada tacos are amazing and the horchata is perfect.", "P. S."),
    _review("yelp", date(2026, 11, 20), 21, 4, "Great burritos, a little pricey since they raised prices.", "K. L."),
    _review("pos", date(2026, 11, 18), 12, 5, "Fast pickup, order was ready on time.", "D. W."),
    _review("google", date(2026, 11, 14), 19, 2, "Long wait on a Saturday night and my order was cold.", "T. N."),
    _review("yelp", date(2026, 11, 8), 18, 4,
            "Ordered catering for 20 people. Call Maria at 510-555-0142 or email maria.catering@example.com, she was great.",
            "A. B."),
    _review("google", date(2026, 11, 2), 14, 5, "Friendly staff and the tacos are the best in town.", "C. D."),
    _review("pos", date(2026, 10, 27), 12, 4, "Chicken burrito was huge. Delivery took a while.", "E. F."),
    _review("google", date(2026, 10, 19), 20, 3, "Tacos were good but the wait was long and parking is hard.", "G. H."),
    _review("yelp", date(2026, 10, 10), 13, 5, "Al pastor tacos are incredible.", "I. J."),
    _review("google", date(2026, 10, 3), 19, 4, "Solid tacos, good salsa bar.", "K. M."),
    _review("pos", date(2026, 9, 26), 18, None, "Wish you had more vegetarian options.", "L. N."),
    _review("yelp", date(2026, 9, 19), 12, 4, "Good lunch spot, quick service.", "O. P."),
    _review("google", date(2026, 9, 12), 13, 5, "Love the fish tacos.", "Q. R."),
    Review("google", None, Decimal(4), "Imported without a date.", "S. T."),
]


# ------------------------------------------------------------ personas ----

@dataclass(frozen=True)
class Persona:
    name: str
    description: str | None
    estimated_size: int | None
    generated_at: datetime


PERSONAS = [
    Persona("Weekday lunch regulars", "Nearby office workers ordering tacos and drinks between 12 and 2pm, mostly pickup.",
            310, datetime(2026, 11, 30, 3, 0, tzinfo=TZ)),
    Persona("Weekend families", "Groups of 3 to 5 dining in on Friday and Saturday evenings; burritos and sides.",
            180, datetime(2026, 11, 30, 3, 0, tzinfo=TZ)),
    Persona("Late delivery orders", "Delivery orders after 7pm, often single burritos.", 120,
            datetime(2026, 11, 30, 3, 0, tzinfo=TZ)),
]


# ------------------------------------------------------- hours & facts ----

@dataclass(frozen=True)
class OpeningHours:
    weekday: int  # raw schema code 0..6 (simulation uses Python's Monday=0)
    service: str
    open_time: time
    close_time: time


OPENING_HOURS: list[OpeningHours] = [
    OpeningHours(code, service, open_t, close_t)
    for code in range(1, 7)  # Tuesday..Sunday; no Monday rows (closed)
    for service, open_t, close_t in (
        ("delivery", time(11, 30), time(20, 30)),
        ("dine_in", time(11, 0), time(21, 0)),
        ("pickup", time(11, 0), time(21, 0)),
    )
]


@dataclass(frozen=True)
class Closure:
    start_date: date
    end_date: date
    reason: str | None


CLOSURES = [
    Closure(date(2026, 12, 24), date(2026, 12, 25), "Christmas Eve and Christmas Day"),
    Closure(date(2027, 1, 1), date(2027, 1, 1), "New Year's Day"),
]


@dataclass(frozen=True)
class RestaurantFact:
    key: str
    value: str
    source: str
    is_caller_safe: bool = True


FACTS = [
    RestaurantFact("parking", "Free street parking on Shattuck Ave; small lot behind the building after 5pm.", "owner"),
    RestaurantFact("payment_methods", "Cash, all major cards, Apple Pay and Google Pay.", "pos"),
    RestaurantFact("catering", "Catering for 10 to 60 people with 48 hours notice.", "owner"),
    RestaurantFact("wifi", "Free wifi for dine-in customers.", "owner"),
    RestaurantFact("dietary", "Vegetarian options available; tortillas are not certified gluten-free.", "owner"),
    RestaurantFact("staff_discount", "Staff eat free on shift.", "owner", is_caller_safe=False),
]


# ------------------------------------------------------- data coverage ----

DATA_SOURCES = [
    {
        "type": "pos_api",
        "name": "POS order export",
        "runs": [
            {"started_at": datetime(2026, 12, 2, 23, 40, tzinfo=TZ), "finished_at": datetime(2026, 12, 2, 23, 45, tzinfo=TZ),
             "range_from": datetime(2026, 12, 2, 0, 0, tzinfo=TZ), "range_to": datetime(2026, 12, 3, 0, 0, tzinfo=TZ),
             "status": "succeeded", "rows_read": 152, "rows_inserted": 152, "rows_updated": 0, "rows_failed": 0,
             "raw_import_counts": [{"entity": "sales_order", "record_count": 152}]},
            {"started_at": datetime(2026, 11, 15, 2, 0, tzinfo=TZ), "finished_at": datetime(2026, 11, 15, 2, 9, tzinfo=TZ),
             "range_from": datetime(2026, 9, 1, 0, 0, tzinfo=TZ), "range_to": datetime(2026, 11, 15, 0, 0, tzinfo=TZ),
             "status": "succeeded", "rows_read": 9120, "rows_inserted": 9120, "rows_updated": 0, "rows_failed": 0,
             "raw_import_counts": [{"entity": "sales_order", "record_count": 9120}, {"entity": "shift", "record_count": 214}]},
        ],
    },
    {
        "type": "reviews",
        "name": "Google and Yelp reviews",
        "runs": [
            {"started_at": datetime(2026, 11, 30, 5, 55, tzinfo=TZ), "finished_at": datetime(2026, 11, 30, 6, 0, tzinfo=TZ),
             "range_from": datetime(2026, 9, 1, 0, 0, tzinfo=TZ), "range_to": datetime(2026, 12, 1, 0, 0, tzinfo=TZ),
             "status": "succeeded", "rows_read": 16, "rows_inserted": 16, "rows_updated": 0, "rows_failed": 0,
             "raw_import_counts": [{"entity": "review", "record_count": 16}]},
        ],
    },
    {"type": "phone_agent", "name": "Calls and texts", "runs": []},
]
