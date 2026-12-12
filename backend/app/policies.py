"""Server-side policies the Memory team's query functions need from us.

Their spec (FUNCTION_SPEC.md, sections 1.1 to 1.5) leaves three things to the server:
  1. server_meta: source, data_as_of, is_stale, caveats for every successful answer
  2. coverage_check: is every date in the requested period actually loaded?
  3. weekday_number: which 0..6 code opening_hours uses for a given date

Simulated mode answers all three from the simulated dataset. Database mode reads the
POS loader's run log (ingestion_run): every loader job is one run with an entity
("orders", "shifts", "menu", "hours", "staff", "reviews"), a status and, for orders and
shifts, the [range_from, range_to) part of a local day it loaded.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from memory.queries import CoverageStatus

from .config import get_settings
from .simulated import dataset as ds

STALE_AFTER = timedelta(hours=48)  # simulated mode

# The loader entities each function reads. Functions with none read data the loader
# doesn't load yet (customer personas, restaurant facts) or the run log itself.
ENTITIES: dict[str, tuple[str, ...]] = {
    "get_sales_by_hour": ("orders",),
    "sales_summary": ("orders",),
    "item_sales": ("orders",),
    "promotion_performance": ("orders",),
    "staff_hours": ("shifts", "orders"),  # group_by='day' puts each day's orders next to the hours
    "staff_list": ("staff",),
    "review_summary": ("reviews",),
    "hours_and_closures": ("hours",),
    "menu_lookup": ("menu",),
    "menu_price_history": ("menu",),
    "customer_personas": (),
    "restaurant_facts": (),
    "data_coverage": (),
}

# Orders and shifts are loaded one local day at a time; the rest are whole snapshots.
DAILY_ENTITIES = frozenset({"orders", "shifts"})

# Stale after two missed pulls: orders and shifts are pulled every 15 minutes, the rest hourly
# (memory/loader/schedule.py).
STALE_AFTER_BY_ENTITY = {"orders": timedelta(minutes=30), "shifts": timedelta(minutes=30)}
STALE_AFTER_DEFAULT = timedelta(hours=2)

SOURCE_NAMES = {
    "orders": "POS orders", "shifts": "POS timesheet", "reviews": "POS reviews (Google)",
    "hours": "POS opening hours", "menu": "POS menu", "staff": "POS employee list",
}

# Simulated mode only: which simulated dataset each function reads.
DATA_KIND = {
    "get_sales_by_hour": "orders",
    "sales_summary": "orders",
    "item_sales": "orders",
    "promotion_performance": "orders",
    "staff_hours": "orders",
    "staff_list": "settings",
    "review_summary": "reviews",
    "customer_personas": "settings",
    "hours_and_closures": "settings",
    "menu_lookup": "settings",
    "menu_price_history": "settings",
    "restaurant_facts": "settings",
    "data_coverage": "settings",
}


# ------------------------------------------------------------ weekday ----

def weekday_number(day: date) -> int:
    """Monday=0 ... Sunday=6: the code the POS loader stores in opening_hours.weekday
    (memory/loader/convert.py _WEEKDAYS; a test keeps the two in step)."""
    return day.weekday()


# -------------------------------------------------------- server_meta ----

def loaded_by_day(function_name: str) -> bool:
    """True when every input of the function is loaded one whole local day at a time."""
    entities = ENTITIES.get(function_name, ())
    return bool(entities) and all(entity in DAILY_ENTITIES for entity in entities)


def server_meta(function_name: str, now: datetime, session: Any = None, restaurant_id: UUID | str | None = None) -> dict[str, Any]:
    if get_settings().data_backend == "simulated":
        return _simulated_meta(function_name, now)
    return _db_meta(function_name, now, session, restaurant_id)


def _simulated_meta(function_name: str, now: datetime) -> dict[str, Any]:
    kind = DATA_KIND.get(function_name, "settings")
    source, as_of = {
        "orders": ("POS orders (simulated test data)", ds.ORDERS_AS_OF),
        "reviews": ("Google, Yelp and POS reviews (simulated test data)", ds.REVIEWS_AS_OF),
        "settings": ("POS restaurant settings (simulated test data)", ds.SETTINGS_AS_OF),
    }[kind]
    return {
        "source": source,
        "data_as_of": as_of.isoformat(),
        "is_stale": now - as_of > STALE_AFTER,
        "caveats": [],
    }


def _loaded_until(session: Any, restaurant_id: UUID | str, entity: str) -> datetime | None:
    """How far a successful run has loaded this entity: the end of the latest loaded part of a
    day for orders and shifts, the finish time of the latest snapshot for the rest."""
    from memory.models import IngestionRun

    column = IngestionRun.range_to if entity in DAILY_ENTITIES else IngestionRun.finished_at
    return session.execute(
        select(func.max(column)).where(
            IngestionRun.restaurant_id == restaurant_id,
            IngestionRun.entity == entity,
            IngestionRun.status == "success",
        )
    ).scalar_one()


def _db_meta(function_name: str, now: datetime, session: Any, restaurant_id: UUID | str | None) -> dict[str, Any]:
    entities = ENTITIES.get(function_name, ())
    now_utc = now.astimezone(timezone.utc)
    if not entities:
        return {
            "source": "Restaurant records" if function_name != "data_coverage" else "POS loader run log",
            "data_as_of": now_utc.isoformat(),
            "is_stale": False,
            "caveats": [] if function_name == "data_coverage" else ["The POS loader does not load this data yet."],
        }
    if session is None or restaurant_id is None:
        raise ValueError("database server_meta needs the session and restaurant")

    loaded = {entity: _loaded_until(session, restaurant_id, entity) for entity in entities}
    caveats = [f"{SOURCE_NAMES[e]} have never been loaded." for e, at in loaded.items() if at is None]
    known = [at for at in loaded.values() if at is not None]
    # The answer is only as fresh as its oldest input.
    as_of = min(known) if known else now_utc
    is_stale = bool(caveats) or any(
        now_utc - at > STALE_AFTER_BY_ENTITY.get(entity, STALE_AFTER_DEFAULT)
        for entity, at in loaded.items() if at is not None
    )
    return {
        "source": " and ".join(SOURCE_NAMES[e] for e in entities),
        "data_as_of": as_of.astimezone(timezone.utc).isoformat(),
        "is_stale": is_stale,
        "caveats": caveats,
    }


# ------------------------------------------------------ coverage_check ----

CoverageCheck = Callable[[Any, UUID, datetime, datetime], CoverageStatus]


def coverage_check_for(function_name: str, now: datetime | None = None) -> CoverageCheck:
    settings = get_settings()
    if settings.data_backend == "simulated":
        kind = DATA_KIND.get(function_name, "orders")
        first, last = (ds.REVIEWS_FROM, ds.REVIEWS_THROUGH) if kind == "reviews" else (ds.ORDERS_FROM, ds.ORDERS_THROUGH)
        return _range_check(first, last)
    if settings.coverage_policy == "assume_covered":
        # Local testing only: treat every period as loaded.
        return lambda session, restaurant_id, start_utc, end_utc: CoverageStatus.COVERED
    entities = ENTITIES.get(function_name, ())
    zone = ZoneInfo(settings.restaurant_timezone)
    return _run_log_check(entities, zone, now)


def _local_days(start_utc: datetime, end_utc: datetime, zone: ZoneInfo) -> list[date]:
    """The local dates the half-open UTC interval [start_utc, end_utc) touches."""
    first = start_utc.astimezone(zone).date()
    last = (end_utc.astimezone(zone) - timedelta(microseconds=1)).date()
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _day_bounds(day: date, zone: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    return start, end


def day_is_covered(day_start: datetime, day_end: datetime, now: datetime, runs: list[tuple[datetime, datetime]]) -> bool:
    """Spec 1.5 for one local day, given the [range_from, range_to) of its entity's successful runs.

    A finished day needs one run that loaded all of it. Today needs one run that loaded it from
    midnight on (data_as_of and is_stale say how far). A future day is never covered. Failed
    runs are not passed in, so a day with only failed runs is uncovered; overlapping
    successful runs only prove the day exists once.
    """
    if day_start >= now:
        return False
    needed_end = day_end if day_end <= now else None
    for range_from, range_to in runs:
        if range_from <= day_start and (range_to >= needed_end if needed_end is not None else range_to > day_start):
            return True
    return False


def _run_log_check(entities: tuple[str, ...], zone: ZoneInfo, now: datetime | None) -> CoverageCheck:
    from memory.models import IngestionRun

    def check(session: Any, restaurant_id: UUID, start_utc: datetime, end_utc: datetime) -> CoverageStatus:
        if not entities:
            return CoverageStatus.UNKNOWN  # no loader data behind this function: can't tell
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        for entity in entities:
            successful = (
                IngestionRun.restaurant_id == restaurant_id,
                IngestionRun.entity == entity,
                IngestionRun.status == "success",
            )
            if entity not in DAILY_ENTITIES:
                # A snapshot (reviews): covered once a full load has run, for periods that have started.
                loaded = session.execute(select(func.max(IngestionRun.finished_at)).where(*successful)).scalar_one()
                if loaded is None or start_utc >= current:
                    return CoverageStatus.OUT_OF_COVERAGE
                continue
            runs = session.execute(
                select(IngestionRun.range_from, IngestionRun.range_to).where(
                    *successful,
                    IngestionRun.range_from < end_utc,
                    IngestionRun.range_to > start_utc,
                )
            ).all()
            for day in _local_days(start_utc, end_utc, zone):
                if not day_is_covered(*_day_bounds(day, zone), current, runs):
                    return CoverageStatus.OUT_OF_COVERAGE
        return CoverageStatus.COVERED

    return check


def _range_check(first: date, last: date) -> CoverageCheck:
    def check(session: Any, restaurant_id: UUID, start_utc: datetime, end_utc: datetime) -> CoverageStatus:
        start_local = start_utc.astimezone(ds.TZ).date()
        end_local = (end_utc.astimezone(ds.TZ) - timedelta(microseconds=1)).date()
        return CoverageStatus.COVERED if first <= start_local and end_local <= last else CoverageStatus.OUT_OF_COVERAGE

    return check
