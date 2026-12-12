"""Read-only SQLAlchemy query functions for restaurant data.

Query functions receive their session and restaurant scope from the caller. They
must not create engines, load environment variables, or commit transactions.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date as Date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, case, extract, func, literal, null, or_, select, union_all
from sqlalchemy.orm import Session

from memory.models import Closure, CustomerPersona, DataSource, IngestionRun, MenuCategory, MenuItem, MenuItemVersion, OpeningHours, OrderItem, OrderRefund, Promotion, RawImport, Restaurant, RestaurantFact, Review, SalesOrder, Shift, StaffMember


class CoverageStatus(str, Enum):
    """The coverage evaluator's result, kept explicit until policy is settled."""

    COVERED = "covered"
    OUT_OF_COVERAGE = "out_of_coverage"
    UNKNOWN = "unknown"


CoverageCheck = Callable[[Session, UUID, datetime, datetime], CoverageStatus]
# Caller contract for CoverageCheck: the [start, end) UTC interval spans the
# full requested local-date period. Return COVERED only if every date in that
# period has at least one successful ingestion run for all source/entity data
# needed by the requested query. Treat overlapping successful runs as an
# existence check; do not join runs into result rows or count a run more than
# once. A date with only failed runs is uncovered, so any requested period
# containing such a date returns OUT_OF_COVERAGE. UNKNOWN means the evaluator
# cannot decide and is surfaced as CoveragePolicyUnresolved. This module cannot
# implement the evaluator until success-status and per-function source/entity
# mappings are defined in the repository.

# The only POS order statuses included in sales.
# "Partial Charged": a split bill with some parts still unpaid; POS counts the paid parts.
COMPLETED_SALES_STATUSES = ("Charged", "Partial Charged", "Partial Void", "Refund", "Partial Refund")
_ORDER_STATUS_DEFINITION = (
    "Include only sales_order rows with status Charged, Partial Charged, Partial Void, Refund, or Partial Refund; "
    "exclude Sent to Kitchen, Payment Declined, Cancelled, and Void."
)
_PAID_TIME_DEFINITION = (
    "Orders are placed in time by sales_order.paid_at (restaurant-local), as the POS's Sales Summary "
    "does; unpaid orders are not sales."
)
_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_CENT = Decimal("0.01")
_NET_SALES_DEFINITION = (
    "Sum of sales_order.net: POS Net Sales per order "
    "(gross minus discounts minus refunds; excludes tax, tip and fees)"
)


# Folds Vietnamese and other accented letters to plain ones, so a search for "pho" finds "Phở"
# and "bo" finds "Bò". Plain SQL translate() keeps it working on any Postgres (no extension).
_ACCENTED = "àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđç"
_PLAIN = "aaaaaaaaaaaaaaaaaeeeeeeeeeeeiiiiiooooooooooooooooouuuuuuuuuuuyyyyydc"
assert len(_ACCENTED) == len(_PLAIN)
_FOLD_TABLE = str.maketrans(_ACCENTED, _PLAIN)


def fold_text(value: str) -> str:
    """The Python side of _folded(): lower case without accents."""
    return value.lower().translate(_FOLD_TABLE)


def _folded(column: Any) -> Any:
    return func.translate(func.lower(column), _ACCENTED, _PLAIN)


def _folded_contains(column: Any, search: str) -> Any:
    """Case- and accent-insensitive literal substring match."""
    escaped = fold_text(search).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return _folded(column).like(f"%{escaped}%", escape="\\")


def _money(value: Any) -> Decimal | None:
    return None if value is None else Decimal(value)


def _average_order_value(gross: Decimal | None, orders: int) -> Decimal | None:
    """the POS's Average Order Value: Gross Sales / orders, to the cent."""
    if gross is None or orders == 0:
        return None
    return (Decimal(gross) / orders).quantize(_CENT, rounding=ROUND_HALF_UP)


def _sales_amount_expression() -> Any:
    """Return the order's POS Net Sales.

    "Sales" and "revenue" follow the POS
    dashboard's Net Sales: Gross Sales - Discounts - Refunds, before tax, tip
    and fees. The loader stores that per order in sales_order.net, so summing
    it matches the dashboard's Sales Summary. amount_paid - amount_refunded
    is the POS's Amount Collected (it includes tax and tip) and is not used here.
    """
    return SalesOrder.net


def _sales_ledger(restaurant_uuid: UUID, start_utc: datetime, end_utc: datetime) -> Any:
    """Sales as the POS's Sales Summary counts them, one row per order or later refund.

    A paid order counts at its paid time with its paid-day figures. A refund made on a later
    day (order_refund) counts at the time it was made, as a negative row: Net Sales drops by
    the refunded food less its discount, Discounts by that discount, tax and tips by theirs,
    and it adds no order. Refunds = gross - discount - net holds for both kinds of row.
    """
    orders = select(
        SalesOrder.id.label("order_id"),
        SalesOrder.paid_at.label("at"),
        SalesOrder.dining_option.label("dining_option"),
        SalesOrder.gross.label("gross"),
        SalesOrder.discount.label("discount"),
        SalesOrder.net.label("net"),
        SalesOrder.tax.label("tax"),
        SalesOrder.tip.label("tip"),
    ).where(
        SalesOrder.restaurant_id == restaurant_uuid,
        SalesOrder.status.in_(COMPLETED_SALES_STATUSES),
        SalesOrder.paid_at >= start_utc,
        SalesOrder.paid_at < end_utc,
    )
    later_refunds = select(
        null().label("order_id"),
        OrderRefund.refunded_at.label("at"),
        SalesOrder.dining_option.label("dining_option"),
        literal(Decimal("0")).label("gross"),
        (-OrderRefund.discount).label("discount"),
        (OrderRefund.discount - OrderRefund.food).label("net"),
        (-OrderRefund.tax).label("tax"),
        (-OrderRefund.tip).label("tip"),
    ).join(SalesOrder, SalesOrder.id == OrderRefund.sales_order_id).where(
        OrderRefund.restaurant_id == restaurant_uuid,
        SalesOrder.status.in_(COMPLETED_SALES_STATUSES),
        OrderRefund.refunded_at >= start_utc,
        OrderRefund.refunded_at < end_utc,
    )
    return union_all(orders, later_refunds).subquery("sales_ledger")


def _missing_sales_amount_count() -> Any:
    """Count orders with no net value, without guessing zero.

    sales_order.net is NOT NULL in the schema, so this is normally 0; it is
    kept so a NULL can never be silently reported as a real amount.
    """
    return func.count(case((SalesOrder.net.is_(None), 1))).label("missing_sales_amounts")


class QueryPolicyNotConfigured(RuntimeError):
    """Raised until required business-policy inputs are supplied by the caller."""


class CoveragePolicyUnresolved(RuntimeError):
    """Raised when the coverage policy cannot determine the requested period."""


class QueryMetadataNotConfigured(RuntimeError):
    """Raised rather than returning a success response with incomplete metadata."""


class QueryInputError(ValueError):
    """Raised when a query argument or restaurant timezone is invalid."""


class RestaurantNotFound(LookupError):
    """Raised when the requested restaurant scope does not exist."""


_MAX_SALES_BY_HOUR_ROWS = 20


def _response(
    *,
    data: Any,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """Build the Function Spec success response."""
    return {"ok": True, "data": data, "meta": meta}


def _failure(code: str, message: str, meta: dict[str, Any]) -> dict[str, Any]:
    """Build the Function Spec failure response."""
    return {"ok": False, "error": {"code": code, "message": message}, "meta": meta}


def _meta(
    query_date: Date | None,
    timezone_name: str | None,
    *,
    row_count: int | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build function-known metadata and add operational fields from the caller."""
    meta: dict[str, Any] = {}
    if query_date is not None:
        meta["period_start"] = query_date.isoformat()
        meta["period_end"] = query_date.isoformat()
    if timezone_name is not None:
        meta["timezone"] = timezone_name
    if server_meta:
        # These values depend on ingestion/server state and cannot be derived
        # from the sales aggregate itself. The spec's source value is an
        # example, so it must also come from the actual loaded source.
        for key in ("source", "data_as_of", "is_stale", "caveats"):
            if key in server_meta:
                meta[key] = server_meta[key]
    if row_count is not None:
        meta["row_count"] = row_count
    return meta


def _required_server_meta(server_meta: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate operational metadata required for a successful tool response."""
    required = ("source", "data_as_of", "is_stale", "caveats")
    if server_meta is None or any(key not in server_meta for key in required):
        raise QueryMetadataNotConfigured(
            "Successful responses require source, data_as_of, is_stale, and caveats from the caller"
        )

    source = server_meta["source"]
    if not isinstance(source, str) or not source.strip():
        raise QueryMetadataNotConfigured("server_meta.source must be a non-empty string")

    as_of = server_meta["data_as_of"]
    if isinstance(as_of, datetime):
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise QueryMetadataNotConfigured("server_meta.data_as_of must include a timezone offset")
        as_of = as_of.isoformat()
    if not isinstance(as_of, str):
        raise QueryMetadataNotConfigured("server_meta.data_as_of must be an ISO 8601 datetime with offset")
    try:
        parsed_as_of = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    except ValueError:
        raise QueryMetadataNotConfigured("server_meta.data_as_of must be an ISO 8601 datetime with offset") from None
    if parsed_as_of.tzinfo is None or parsed_as_of.utcoffset() is None:
        raise QueryMetadataNotConfigured("server_meta.data_as_of must include a timezone offset")

    is_stale = server_meta["is_stale"]
    caveats = server_meta["caveats"]
    if not isinstance(is_stale, bool):
        raise QueryMetadataNotConfigured("server_meta.is_stale must be a boolean")
    if not isinstance(caveats, (list, tuple)) or any(not isinstance(item, str) for item in caveats):
        raise QueryMetadataNotConfigured("server_meta.caveats must be a list of strings")

    return {
        "source": source,
        "data_as_of": as_of,
        "is_stale": is_stale,
        "caveats": list(caveats),
    }


def get_sales_by_hour(
    session: Session,
    restaurant_id: UUID | str,
    date: Date | str,
    *,
    coverage_check: CoverageCheck | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return eligible order count and paid-minus-refunded sales by local hour.

    The completed sales statuses are centralized in
    ``COMPLETED_SALES_STATUSES``. ``coverage_check`` remains an injected policy
    because successful-ingestion status and source/entity mappings are not
    established in this repository. It receives the local-day bounds as
    UTC instants and must return a ``CoverageStatus``. UNKNOWN stays distinct
    from OUT_OF_COVERAGE so missing coverage evidence is not misreported.
    ``server_meta`` may supply the loaded source and freshness fields maintained
    outside this function (``source``, ``data_as_of``, ``is_stale``, and
    ``caveats``).
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    if isinstance(date, str):
        try:
            query_date = Date.fromisoformat(date)
        except ValueError:
            return _failure("BAD_INPUT", "date must use YYYY-MM-DD format", _meta(None, None, server_meta=server_meta))
        if query_date.isoformat() != date:
            return _failure("BAD_INPUT", "date must use YYYY-MM-DD format", _meta(None, None, server_meta=server_meta))
    elif isinstance(date, datetime):
        return _failure("BAD_INPUT", "date must be a calendar date, not a datetime", _meta(None, None, server_meta=server_meta))
    elif isinstance(date, Date):
        query_date = date
    else:
        return _failure("BAD_INPUT", "date must use YYYY-MM-DD format", _meta(None, None, server_meta=server_meta))

    if coverage_check is None:
        raise QueryPolicyNotConfigured("Sales data coverage policy has not been configured")

    timezone_name = session.execute(
        select(Restaurant.timezone).where(Restaurant.id == restaurant_uuid)
    ).scalar_one_or_none()
    if timezone_name is None:
        raise RestaurantNotFound("Restaurant was not found")

    base_meta = {**_meta(query_date, timezone_name, server_meta=server_meta),
                 "weekday": _WEEKDAY_NAMES[query_date.weekday()]}

    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        raise QueryInputError("Restaurant timezone is not a valid IANA timezone") from None

    local_start = datetime.combine(query_date, time.min, tzinfo=zone)
    local_end = datetime.combine(query_date + timedelta(days=1), time.min, tzinfo=zone)
    # Compare timestamp-with-time-zone values using instants that respect DST.
    start_utc = local_start.astimezone(timezone.utc)
    end_utc = local_end.astimezone(timezone.utc)

    coverage = coverage_check(session, restaurant_uuid, start_utc, end_utc)
    if coverage is CoverageStatus.UNKNOWN:
        raise CoveragePolicyUnresolved("Sales data coverage could not be established")
    if coverage is CoverageStatus.OUT_OF_COVERAGE:
        return _failure("OUT_OF_COVERAGE", "The requested date is outside the data loaded.", base_meta)
    if coverage is not CoverageStatus.COVERED:
        raise TypeError("coverage_check must return a CoverageStatus value")

    # As the POS's hourly Sales Trend: the day is the day the order was paid, the hour is the hour it
    # was created (checked on 2026-12-05, every hour matches).
    local_hour = extract("hour", func.timezone(timezone_name, SalesOrder.ordered_at)).label("hour")
    order_count = func.count(SalesOrder.id).label("orders")
    statement = (
        select(
            local_hour,
            order_count,
            func.sum(_sales_amount_expression()).label("net_sales"),
            _missing_sales_amount_count(),
        )
        .where(
            SalesOrder.restaurant_id == restaurant_uuid,
            SalesOrder.status.in_(COMPLETED_SALES_STATUSES),
            SalesOrder.paid_at >= start_utc,
            SalesOrder.paid_at < end_utc,
        )
        .group_by(local_hour)
        .order_by(order_count.desc(), local_hour.asc())
        .limit(_MAX_SALES_BY_HOUR_ROWS + 1)
    )

    rows = session.execute(statement).all()
    truncated = len(rows) > _MAX_SALES_BY_HOUR_ROWS
    data = [
        {
            "hour": int(row.hour),
            "orders": int(row.orders),
            # Retain exact Numeric values here; the tool/server serializer must
            # encode Decimal as a JSON number with the documented scale.
            "net_sales": (
                None if getattr(row, "missing_sales_amounts", 0)
                else Decimal(row.net_sales) if row.net_sales is not None
                else None
            ),
        }
        for row in rows[:_MAX_SALES_BY_HOUR_ROWS]
    ]
    if not data:
        return _failure("NO_DATA", "No orders were recorded that day.", {**base_meta, "row_count": 0})

    success_meta = _required_server_meta(server_meta)
    if any(getattr(row, "missing_sales_amounts", 0) for row in rows[:_MAX_SALES_BY_HOUR_ROWS]):
        success_meta["caveats"] = [
            *success_meta["caveats"],
            "Net sales is unavailable for an hour if any included order has a NULL net; NULL amounts are not treated as zero.",
        ]
    if truncated:
        success_meta["caveats"] = [
            *success_meta["caveats"],
            f"Results are limited to {_MAX_SALES_BY_HOUR_ROWS} hourly rows, ordered by order count descending.",
        ]

    return _response(
        data=data,
        meta={
            **base_meta,
            **success_meta,
            "definitions": {
                "orders_v1": f"{_ORDER_STATUS_DEFINITION} Counted once, on the day it was paid, in the hour it was created (as the POS's Sales Trend).",
                "net_sales_v1": f"{_NET_SALES_DEFINITION}; a refund made on a later day is not taken off any hour (sales_summary counts it on the day it was made)",
                "busiest_v1": "Ranked by order count",
            },
            "row_count": len(data),
        },
    )


_SALES_SUMMARY_GROUPS = {"day", "week", "weekday", "dining_option"}
_MAX_SUMMARY_ROWS = 20


def _parse_summary_date(value: Date | str, field_name: str) -> Date:
    if isinstance(value, datetime):
        raise QueryInputError(f"{field_name} must be a calendar date, not a datetime")
    if isinstance(value, Date):
        return value
    if not isinstance(value, str):
        raise QueryInputError(f"{field_name} must use YYYY-MM-DD format")
    try:
        parsed = Date.fromisoformat(value)
    except ValueError:
        raise QueryInputError(f"{field_name} must use YYYY-MM-DD format") from None
    if parsed.isoformat() != value:
        raise QueryInputError(f"{field_name} must use YYYY-MM-DD format")
    return parsed


def _summary_bucket(group_by: str | None, timezone_name: str, ledger: Any) -> Any:
    local_paid_at = func.timezone(timezone_name, ledger.c.at)
    if group_by == "day":
        return func.date_trunc("day", local_paid_at)
    if group_by == "week":
        # PostgreSQL date_trunc('week') uses ISO weeks beginning Monday.
        return func.date_trunc("week", local_paid_at)
    if group_by == "weekday":
        # ISO weekday numbering is stable and Monday-first: Monday=1, Sunday=7.
        return extract("isodow", local_paid_at)
    if group_by == "dining_option":
        return ledger.c.dining_option
    return literal(None)


def _summary_query(
    restaurant_uuid: UUID,
    timezone_name: str,
    start_utc: datetime,
    end_utc: datetime,
    group_by: str | None,
    row_limit: int,
):
    ledger = _sales_ledger(restaurant_uuid, start_utc, end_utc)
    bucket = _summary_bucket(group_by, timezone_name, ledger).label("group_value")
    orders = func.count(ledger.c.order_id).label("orders")
    statement = select(
        bucket,
        orders,
        func.sum(ledger.c.gross).label("gross_sales"),
        func.sum(ledger.c.discount).label("discounts"),
        # POS "Refunds": refunded items at full price. The loader stores net after them.
        func.sum(ledger.c.gross - ledger.c.discount - ledger.c.net).label("refunds"),
        func.sum(ledger.c.net).label("net_sales"),
        func.sum(ledger.c.tax).label("tax"),
        func.sum(ledger.c.tip).label("tips"),
        func.count(case((ledger.c.net.is_(None), 1))).label("missing_sales_amounts"),
    )
    if group_by is not None:
        statement = statement.group_by(bucket)
    return statement.order_by(bucket.asc().nulls_last()).limit(row_limit + 1)


def _run_summary(
    session: Session,
    statement: Any,
    group_by: str | None,
    row_limit: int,
) -> tuple[list[dict[str, Any]], bool, bool]:
    rows = session.execute(statement).all()
    truncated = len(rows) > row_limit
    results: list[dict[str, Any]] = []
    missing_amounts = False
    for row in rows[:row_limit]:
        value = row.group_value
        weekday = None
        if isinstance(value, datetime):
            weekday = _WEEKDAY_NAMES[value.weekday()] if group_by == "day" else None
            value = value.date().isoformat()
        elif group_by == "weekday" and value is not None:
            value = int(value)
            weekday = _WEEKDAY_NAMES[value - 1]
        row_has_missing_amounts = bool(getattr(row, "missing_sales_amounts", 0))
        missing_amounts = missing_amounts or row_has_missing_amounts
        orders = int(row.orders)
        result = {"group_value": value}
        if weekday is not None:
            # Named here so the model never works out a weekday itself.
            result["weekday"] = weekday
        result.update({
            "orders": orders,
            "gross_sales": _money(row.gross_sales),
            "discounts": _money(row.discounts),
            "refunds": _money(row.refunds),
            "net_sales": None if row_has_missing_amounts else _money(row.net_sales),
            "tax": _money(row.tax),
            "tips": _money(row.tips),
            "average_order_value": _average_order_value(row.gross_sales, orders),
        })
        results.append(result)
    return results, truncated, missing_amounts


def sales_summary(
    session: Session,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    *,
    group_by: str | None = None,
    compare_previous: bool = False,
    coverage_check: CoverageCheck | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize eligible order counts and paid-minus-refunded sales by date.

    Draft-contract choices are exposed in metadata: date ranges include both
    endpoints; omitted ``group_by`` means one overall total; ``week`` is
    Monday-start ISO week; and ``compare_previous`` uses the immediately
    preceding range of equal calendar-day length. Each row carries the POS's
    Sales Summary figures (gross, discounts, refunds, net, tax, tips) and its
    Average Order Value; orders are placed in time by when they were paid.

    Completed statuses use ``COMPLETED_SALES_STATUSES``. The injected coverage
    evaluator must verify every requested date, and both periods independently
    when comparison is enabled. The repository does not define successful-run
    statuses or the required source/entity mappings.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    try:
        start_date = _parse_summary_date(start, "start")
        end_date = _parse_summary_date(end, "end")
    except QueryInputError as exc:
        return _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
    if end_date < start_date:
        return _failure("BAD_INPUT", "end must be on or after start", _meta(None, None, server_meta=server_meta))
    if group_by is not None and (not isinstance(group_by, str) or group_by not in _SALES_SUMMARY_GROUPS):
        return _failure("BAD_INPUT", "group_by must be day, week, weekday, or dining_option", _meta(None, None, server_meta=server_meta))
    if not isinstance(compare_previous, bool):
        return _failure("BAD_INPUT", "compare_previous must be a boolean", _meta(None, None, server_meta=server_meta))
    if coverage_check is None:
        raise QueryPolicyNotConfigured("Sales data coverage policy has not been configured")

    timezone_name = session.execute(
        select(Restaurant.timezone).where(Restaurant.id == restaurant_uuid)
    ).scalar_one_or_none()
    if timezone_name is None:
        raise RestaurantNotFound("Restaurant was not found")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        raise QueryInputError("Restaurant timezone is not a valid IANA timezone") from None

    def utc_bounds(period_start: Date, period_end: Date) -> tuple[datetime, datetime]:
        start_local = datetime.combine(period_start, time.min, tzinfo=zone)
        end_local = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=zone)
        return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)

    start_utc, end_utc = utc_bounds(start_date, end_date)
    periods = [(start_date, end_date, start_utc, end_utc)]
    previous_start: Date | None = None
    previous_end: Date | None = None
    if compare_previous:
        period_days = (end_date - start_date).days + 1
        previous_end = start_date - timedelta(days=1)
        previous_start = previous_end - timedelta(days=period_days - 1)
        previous_start_utc, previous_end_utc = utc_bounds(previous_start, previous_end)
        periods.append((previous_start, previous_end, previous_start_utc, previous_end_utc))

    for period_index, (period_start, period_end, period_start_utc, period_end_utc) in enumerate(periods):
        coverage = coverage_check(session, restaurant_uuid, period_start_utc, period_end_utc)
        if coverage is CoverageStatus.UNKNOWN:
            raise CoveragePolicyUnresolved("Sales data coverage could not be established")
        if coverage is CoverageStatus.OUT_OF_COVERAGE:
            meta = _meta(start_date, timezone_name, server_meta=server_meta)
            meta["period_end"] = end_date.isoformat()
            if compare_previous and previous_start is not None and previous_end is not None:
                meta["comparison_period_start"] = previous_start.isoformat()
                meta["comparison_period_end"] = previous_end.isoformat()
            failed_kind = "comparison period" if period_index == 1 else "requested period"
            message = (
                f"The {failed_kind} ({period_start.isoformat()} through {period_end.isoformat()}) "
                "is outside the data loaded."
            )
            return _failure("OUT_OF_COVERAGE", message, meta)
        if coverage is not CoverageStatus.COVERED:
            raise TypeError("coverage_check must return a CoverageStatus value")

    per_period_limit = _MAX_SUMMARY_ROWS // 2 if compare_previous else _MAX_SUMMARY_ROWS
    current_statement = _summary_query(
        restaurant_uuid, timezone_name, start_utc, end_utc, group_by, per_period_limit
    )
    current_rows, current_truncated, current_missing_amounts = _run_summary(session, current_statement, group_by, per_period_limit)
    if not current_rows or (group_by is None and current_rows[0]["orders"] == 0):
        return _failure(
            "NO_DATA",
            "No orders were recorded in the requested period.",
            {**_meta(start_date, timezone_name, server_meta=server_meta), "period_end": end_date.isoformat(), "row_count": 0},
        )

    previous_rows = None
    previous_truncated = False
    previous_missing_amounts = False
    if compare_previous and previous_start is not None and previous_end is not None:
        previous_rows, previous_truncated, previous_missing_amounts = _run_summary(
            session,
            _summary_query(
                restaurant_uuid,
                timezone_name,
                previous_start_utc,
                previous_end_utc,
                group_by,
                per_period_limit,
            ),
            group_by,
            per_period_limit,
        )

    data = [{"period": "current", **row} for row in current_rows]
    if previous_rows is not None:
        data.extend({"period": "previous", **row} for row in previous_rows)

    success_meta = _required_server_meta(server_meta)
    grouping_definitions = {
        None: "One total for the requested inclusive local-date range",
        "day": "Restaurant-local calendar day",
        "week": "ISO week beginning Monday in restaurant-local time",
        "weekday": "ISO weekday in restaurant-local time; Monday=1 through Sunday=7",
        "dining_option": "sales_order.dining_option; null values remain a separate group",
    }
    definitions: dict[str, str] = {
        "orders_v1": f"{_ORDER_STATUS_DEFINITION} Counted once per sales_order (POS Total Orders). {_PAID_TIME_DEFINITION}",
        "gross_sales_v1": "Sum of sales_order.gross: item prices before discounts and refunds (POS Gross Sales)",
        "discounts_v1": "Sum of sales_order.discount (POS Discounts)",
        "refunds_v1": "Refunded items at full price: gross - discounts - net (POS Refunds). A refund made on a later day than its order was paid counts on the day it was made, as POS does",
        "net_sales_v1": f"{_NET_SALES_DEFINITION}, less refunds made in the period on orders paid earlier (order_refund)",
        "tax_v1": "Sum of sales_order.tax after refunds, less later refunds' tax (POS Tax)",
        "tips_v1": "Sum of sales_order.tip after refunds, less later refunds' tips (POS Tip)",
        "average_order_value_v1": "gross_sales / orders, rounded to the cent (POS Average Order Value)",
        "grouping_v1": grouping_definitions[group_by],
    }
    if compare_previous and previous_start is not None and previous_end is not None:
        definitions["comparison_v1"] = "Immediately preceding date range with the same number of calendar days"

    caveats = list(success_meta["caveats"])
    if current_missing_amounts or previous_missing_amounts:
        caveats.append(
            "Net sales is unavailable for a group if any included order has a NULL net; NULL amounts are not treated as zero."
        )
    if current_truncated or previous_truncated:
        if compare_previous:
            caveats.append(f"Compared results are limited to {per_period_limit} groups per period ({_MAX_SUMMARY_ROWS} rows total).")
        else:
            caveats.append(f"Results are limited to {_MAX_SUMMARY_ROWS} groups.")
    success_meta["caveats"] = caveats

    meta = {
        **_meta(start_date, timezone_name, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "period_start_weekday": _WEEKDAY_NAMES[start_date.weekday()],
        "period_end_weekday": _WEEKDAY_NAMES[end_date.weekday()],
        "definitions": definitions,
        "group_by": group_by,
        "row_count": len(data),
    }
    if compare_previous and previous_start is not None and previous_end is not None:
        meta["comparison_period_start"] = previous_start.isoformat()
        meta["comparison_period_end"] = previous_end.isoformat()

    return _response(
        data=data,
        meta=meta,
    )


_ITEM_SALES_SORTS = {"quantity", "revenue", "change"}
_MAX_ITEM_SALES_LIMIT = 200


def _item_sales_statement(
    restaurant_uuid: UUID,
    current_start_utc: datetime,
    current_end_utc: datetime,
    sort_by: str,
    direction: str,
    limit: int,
    previous_start_utc: datetime | None = None,
    item_search: str | None = None,
    category: str | None = None,
) -> Any:
    """Build one tenant-scoped aggregate over current and optional prior dates."""
    current_period = and_(
        SalesOrder.paid_at >= current_start_utc,
        SalesOrder.paid_at < current_end_utc,
    )
    current_quantity = func.sum(
        case((current_period, OrderItem.quantity), else_=0)
    ).label("quantity")
    # the POS's item sales: the item's price times quantity, without add-ons and before order
    # discounts (2026-12-05: 84 of 85 items equal; the other is the same $5.50 named CUSTOM_ITEM).
    item_sales_amount = OrderItem.unit_price * OrderItem.quantity
    current_revenue = func.sum(
        case((current_period, item_sales_amount), else_=0)
    ).label("revenue")

    columns = [
        MenuItem.id.label("menu_item_id"),
        OrderItem.item_name_at_sale.label("item_name_at_sale"),
        current_quantity,
        current_revenue,
    ]
    if previous_start_utc is not None:
        previous_period = and_(
            SalesOrder.paid_at >= previous_start_utc,
            SalesOrder.paid_at < current_start_utc,
        )
        columns.extend((
            func.sum(case((previous_period, OrderItem.quantity), else_=0)).label("previous_quantity"),
            func.sum(case((previous_period, item_sales_amount), else_=0)).label("previous_revenue"),
        ))

    statement = (
        select(*columns)
        .select_from(OrderItem)
        .join(
            SalesOrder,
            and_(
                OrderItem.sales_order_id == SalesOrder.id,
                SalesOrder.restaurant_id == restaurant_uuid,
            ),
        )
        .outerjoin(
            MenuItem,
            and_(
                OrderItem.menu_item_id == MenuItem.id,
                MenuItem.restaurant_id == restaurant_uuid,
            ),
        )
        .where(
            OrderItem.restaurant_id == restaurant_uuid,
            SalesOrder.status.in_(COMPLETED_SALES_STATUSES),
            SalesOrder.paid_at >= (previous_start_utc or current_start_utc),
            SalesOrder.paid_at < current_end_utc,
        )
        .group_by(MenuItem.id, OrderItem.item_name_at_sale)
    )
    if item_search is not None:
        statement = statement.where(_folded_contains(OrderItem.item_name_at_sale, item_search))
    if category is not None:
        statement = statement.join(
            MenuCategory,
            and_(MenuCategory.id == MenuItem.menu_category_id, MenuCategory.restaurant_id == restaurant_uuid),
        ).where(_folded(MenuCategory.name) == fold_text(category.strip()))
    sort_column = current_quantity if sort_by == "quantity" else current_revenue
    ordering = sort_column.desc() if direction == "desc" else sort_column.asc()
    return statement.order_by(
        ordering,
        OrderItem.item_name_at_sale.asc(),
        MenuItem.id.asc().nulls_last(),
    ).limit(limit + 1)


def item_sales(
    session: Session,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    *,
    sort_by: str | None = None,
    direction: str | None = None,
    limit: int = 20,
    compare_previous: bool = False,
    item_search: str | None = None,
    category: str | None = None,
    coverage_check: CoverageCheck | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate item quantity and line totals over restaurant-local dates.

    ``item_search`` keeps items whose sale-time name contains it (case and accents
    ignored, so "pho" finds "Phở"); ``category`` keeps items whose current main menu
    category has exactly that name (case and accents ignored).

    Sale-time item names and line totals are used so later menu edits do not
    rewrite historical reporting. ``menu_item_id`` is optional and is only
    returned when it resolves to a menu item in this restaurant. ``change``
    ordering remains unavailable until the comparison metric is specified.
    Revenue-descending is a provisional default because the draft gives no
    default sort, and comparison uses an equal-length immediately prior range.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    try:
        start_date = _parse_summary_date(start, "start")
        end_date = _parse_summary_date(end, "end")
    except QueryInputError as exc:
        return _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
    if end_date < start_date:
        return _failure("BAD_INPUT", "end must be on or after start", _meta(None, None, server_meta=server_meta))
    used_default_sort = sort_by is None
    if sort_by is None:
        sort_by = "revenue"
    if not isinstance(sort_by, str) or sort_by not in _ITEM_SALES_SORTS:
        return _failure("BAD_INPUT", "sort_by must be quantity, revenue, or change", _meta(None, None, server_meta=server_meta))
    used_default_direction = direction is None
    if direction is None:
        direction = "desc"
    if not isinstance(direction, str) or direction not in {"asc", "desc"}:
        return _failure("BAD_INPUT", "direction must be asc or desc", _meta(None, None, server_meta=server_meta))
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= _MAX_ITEM_SALES_LIMIT:
        return _failure("BAD_INPUT", "limit must be an integer from 1 to 200", _meta(None, None, server_meta=server_meta))
    if not isinstance(compare_previous, bool):
        return _failure("BAD_INPUT", "compare_previous must be a boolean", _meta(None, None, server_meta=server_meta))
    for name, value in (("item_search", item_search), ("category", category)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            return _failure("BAD_INPUT", f"{name} must be a non-empty string", _meta(None, None, server_meta=server_meta))
    if sort_by == "change":
        if not compare_previous:
            return _failure("BAD_INPUT", "sort_by=change requires compare_previous=true", _meta(None, None, server_meta=server_meta))
        raise QueryPolicyNotConfigured("The item_sales change metric has not been defined")
    if coverage_check is None:
        raise QueryPolicyNotConfigured("Sales data coverage policy has not been configured")

    timezone_name = session.execute(
        select(Restaurant.timezone).where(Restaurant.id == restaurant_uuid)
    ).scalar_one_or_none()
    if timezone_name is None:
        raise RestaurantNotFound("Restaurant was not found")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        raise QueryInputError("Restaurant timezone is not a valid IANA timezone") from None

    def utc_bounds(period_start: Date, period_end: Date) -> tuple[datetime, datetime]:
        local_start = datetime.combine(period_start, time.min, tzinfo=zone)
        local_end = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=zone)
        return local_start.astimezone(timezone.utc), local_end.astimezone(timezone.utc)

    current_start_utc, current_end_utc = utc_bounds(start_date, end_date)
    previous_start: Date | None = None
    previous_end: Date | None = None
    previous_start_utc: datetime | None = None
    if compare_previous:
        period_days = (end_date - start_date).days + 1
        previous_end = start_date - timedelta(days=1)
        previous_start = previous_end - timedelta(days=period_days - 1)
        previous_start_utc, previous_end_utc = utc_bounds(previous_start, previous_end)

    coverage_periods = [(start_date, end_date, current_start_utc, current_end_utc)]
    if previous_start is not None and previous_end is not None and previous_start_utc is not None and previous_end_utc is not None:
        coverage_periods.append((previous_start, previous_end, previous_start_utc, previous_end_utc))
    for period_start, period_end, period_start_utc, period_end_utc in coverage_periods:
        coverage = coverage_check(session, restaurant_uuid, period_start_utc, period_end_utc)
        if coverage is CoverageStatus.UNKNOWN:
            raise CoveragePolicyUnresolved("Sales data coverage could not be established")
        if coverage is CoverageStatus.OUT_OF_COVERAGE:
            meta = _meta(start_date, timezone_name, server_meta=server_meta)
            meta["period_end"] = end_date.isoformat()
            if previous_start is not None and previous_end is not None:
                meta["comparison_period_start"] = previous_start.isoformat()
                meta["comparison_period_end"] = previous_end.isoformat()
            period_kind = "comparison period" if period_start == previous_start else "requested period"
            return _failure(
                "OUT_OF_COVERAGE",
                f"The {period_kind} ({period_start.isoformat()} through {period_end.isoformat()}) is outside the data loaded.",
                meta,
            )
        if coverage is not CoverageStatus.COVERED:
            raise TypeError("coverage_check must return a CoverageStatus value")

    statement = _item_sales_statement(
        restaurant_uuid,
        current_start_utc,
        current_end_utc,
        sort_by,
        direction,
        limit,
        previous_start_utc,
        item_search,
        category,
    )
    rows = session.execute(statement).all()
    truncated = len(rows) > limit
    data: list[dict[str, Any]] = []
    for row in rows[:limit]:
        item = {
            "menu_item_id": str(row.menu_item_id) if row.menu_item_id is not None else None,
            "item_name_at_sale": row.item_name_at_sale,
            "quantity": int(row.quantity or 0),
            "revenue": Decimal(row.revenue or 0),
        }
        if compare_previous:
            previous_quantity = int(row.previous_quantity or 0)
            previous_revenue = Decimal(row.previous_revenue or 0)
            item.update({
                "previous_quantity": previous_quantity,
                "previous_revenue": previous_revenue,
            })
        data.append(item)

    if not data:
        return _failure(
            "NO_DATA",
            "No item sales were recorded in the requested period"
            + (f" for items matching {item_search!r}" if item_search else "")
            + (f" in the {category!r} category" if category else "") + ".",
            {
                **_meta(start_date, timezone_name, server_meta=server_meta),
                "period_end": end_date.isoformat(),
                "row_count": 0,
            },
        )

    success_meta = _required_server_meta(server_meta)
    definitions = {
        "quantity_v1": f"Sum of order_item.quantity for sales_order rows whose status is one of {', '.join(COMPLETED_SALES_STATUSES)}",
        "revenue_v1": "Sum of order_item.unit_price * quantity: the item's sale-time price without add-ons, before order discounts (POS item sales)",
        "sort_v1": f"Ordered by {sort_by} in {direction} order",
        "grouping_v1": "Menu item ID and sale-time item name; unlinked items are grouped by sale-time name",
        "period_v1": _PAID_TIME_DEFINITION,
    }
    caveats = list(success_meta["caveats"])
    if used_default_sort or used_default_direction:
        caveats.append("The draft does not specify sorting defaults; omitted sort fields default to revenue descending.")
    if compare_previous:
        definitions["comparison_v1"] = "Immediately preceding inclusive date range with the same number of calendar days"
        caveats.append("The draft does not define comparison-period semantics; this uses an immediately preceding equal-length range.")
    caveats.append("Different sale-time names for the same menu item can appear as separate rows to preserve historical names.")
    caveats.append("Item revenue is price times quantity without add-ons, as the POS's item report; order-level discounts and refunds are not allocated across items.")
    if any(row.menu_item_id is None for row in rows[:limit]):
        caveats.append("Some item lines have no current menu_item link and are identified by their sale-time name.")
    if truncated:
        caveats.append(f"Results are limited to {limit} items.")
    success_meta["caveats"] = caveats
    meta = {
        **_meta(start_date, timezone_name, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "definitions": definitions,
        "sort_by": sort_by,
        "direction": direction,
        "item_search": item_search,
        "category_filter": category,
        "row_count": len(data),
    }
    if previous_start is not None and previous_end is not None:
        meta["comparison_period_start"] = previous_start.isoformat()
        meta["comparison_period_end"] = previous_end.isoformat()
    return _response(data=data, meta=meta)


_MAX_PROMOTION_ROWS = 20


def _promotion_performance_statement(
    restaurant_uuid: UUID,
    start_utc: datetime,
    end_utc: datetime,
    code: str | None,
) -> Any:
    statement = (
        select(
            Promotion.id.label("promotion_id"),
            Promotion.code.label("code"),
            Promotion.title.label("title"),
            func.count(SalesOrder.id).label("orders"),
            func.sum(SalesOrder.gross).label("linked_order_gross"),
            func.sum(_sales_amount_expression()).label("linked_order_net"),
            _missing_sales_amount_count(),
            func.count(SalesOrder.discount).label("orders_with_discount_recorded"),
            func.sum(SalesOrder.discount).label("linked_order_discount_total"),
        )
        .select_from(Promotion)
        .join(
            SalesOrder,
            and_(
                SalesOrder.promotion_id == Promotion.id,
                SalesOrder.restaurant_id == restaurant_uuid,
                SalesOrder.status.in_(COMPLETED_SALES_STATUSES),
                SalesOrder.paid_at >= start_utc,
                SalesOrder.paid_at < end_utc,
            ),
        )
        .where(Promotion.restaurant_id == restaurant_uuid)
        .group_by(Promotion.id, Promotion.code, Promotion.title)
        .order_by(Promotion.title.asc(), Promotion.id.asc())
        .limit(_MAX_PROMOTION_ROWS + 1)
    )
    if code is not None:
        statement = statement.where(Promotion.code == code)
    return statement


def promotion_performance(
    session: Session,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    *,
    code: str | None = None,
    coverage_check: CoverageCheck | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize completed orders explicitly linked to promotions.

    Order totals are reported as recorded on the linked sales orders. The
    nullable order-level discount is not asserted to be caused by the
    promotion, and this function does not calculate promotion cost or ROI.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    try:
        start_date = _parse_summary_date(start, "start")
        end_date = _parse_summary_date(end, "end")
    except QueryInputError as exc:
        return _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
    if end_date < start_date:
        return _failure("BAD_INPUT", "end must be on or after start", _meta(None, None, server_meta=server_meta))
    if code is not None and (not isinstance(code, str) or not code.strip()):
        return _failure("BAD_INPUT", "code must be a non-empty string when provided", _meta(None, None, server_meta=server_meta))
    if coverage_check is None:
        raise QueryPolicyNotConfigured("Sales data coverage policy has not been configured")

    timezone_name = session.execute(
        select(Restaurant.timezone).where(Restaurant.id == restaurant_uuid)
    ).scalar_one_or_none()
    if timezone_name is None:
        raise RestaurantNotFound("Restaurant was not found")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        raise QueryInputError("Restaurant timezone is not a valid IANA timezone") from None

    local_start = datetime.combine(start_date, time.min, tzinfo=zone)
    local_end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=zone)
    start_utc = local_start.astimezone(timezone.utc)
    end_utc = local_end.astimezone(timezone.utc)
    coverage = coverage_check(session, restaurant_uuid, start_utc, end_utc)
    if coverage is CoverageStatus.UNKNOWN:
        raise CoveragePolicyUnresolved("Sales data coverage could not be established")
    if coverage is CoverageStatus.OUT_OF_COVERAGE:
        meta = _meta(start_date, timezone_name, server_meta=server_meta)
        meta["period_end"] = end_date.isoformat()
        return _failure(
            "OUT_OF_COVERAGE",
            f"The requested period ({start_date.isoformat()} through {end_date.isoformat()}) is outside the data loaded.",
            meta,
        )
    if coverage is not CoverageStatus.COVERED:
        raise TypeError("coverage_check must return a CoverageStatus value")

    rows = session.execute(
        _promotion_performance_statement(restaurant_uuid, start_utc, end_utc, code)
    ).all()
    truncated = len(rows) > _MAX_PROMOTION_ROWS
    data = []
    for row in rows[:_MAX_PROMOTION_ROWS]:
        data.append({
            "promotion_id": str(row.promotion_id),
            "code": row.code,
            "title": row.title,
            "orders": int(row.orders),
            "linked_order_gross": Decimal(row.linked_order_gross or 0),
            "linked_order_net": (
                None if getattr(row, "missing_sales_amounts", 0)
                else Decimal(row.linked_order_net or 0)
            ),
            "orders_with_discount_recorded": int(row.orders_with_discount_recorded),
            "linked_order_discount_total": (
                Decimal(row.linked_order_discount_total)
                if row.linked_order_discount_total is not None
                else None
            ),
        })

    if not data:
        return _failure(
            "NO_DATA",
            "No completed orders linked to a promotion were recorded in the requested period.",
            {
                **_meta(start_date, timezone_name, server_meta=server_meta),
                "period_end": end_date.isoformat(),
                "row_count": 0,
            },
        )

    success_meta = _required_server_meta(server_meta)
    definitions = {
        "orders_v1": f"Count of linked sales_order rows whose status is one of {', '.join(COMPLETED_SALES_STATUSES)}",
        "linked_order_gross_v1": "Sum of sales_order.gross for those linked orders",
        "linked_order_net_v1": f"{_NET_SALES_DEFINITION} for those linked orders",
        "linked_order_discount_v1": "Sum of recorded non-null sales_order.discount for those linked orders; not promotion-attributed cost",
        "row_order_v1": "Promotion title ascending, then promotion ID",
    }
    caveats = list(success_meta["caveats"])
    if any(getattr(row, "missing_sales_amounts", 0) for row in rows[:_MAX_PROMOTION_ROWS]):
        caveats.append(
            "Linked-order net sales is unavailable for a promotion if any included order has a NULL net; NULL amounts are not treated as zero."
        )
    if any(row.orders_with_discount_recorded < row.orders for row in rows[:_MAX_PROMOTION_ROWS]):
        caveats.append("Order discount is nullable; linked_order_discount_total sums only recorded non-null values.")
    caveats.append("Order-level discounts are not necessarily caused by the linked promotion; no promotion cost or ROI is inferred.")
    caveats.append("Promotion code and title are current values; the schema has no promotion-name snapshot on sales orders.")
    caveats.append("Orders whose promotion_id was set to NULL after promotion deletion cannot be attributed to a current promotion row.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_PROMOTION_ROWS} promotions, ordered by title.")
    success_meta["caveats"] = caveats
    meta = {
        **_meta(start_date, timezone_name, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "definitions": definitions,
        "row_count": len(data),
    }
    return _response(data=data, meta=meta)


_STAFF_HOURS_GROUPS = {"staff", "day"}
_MAX_STAFF_HOURS_ROWS = 20


def _staff_hours_statement(
    restaurant_uuid: UUID,
    start_utc: datetime,
    end_utc: datetime,
    group_by: str,
    timezone_name: str,
) -> Any:
    if group_by == "staff":
        overtime = func.sum(Shift.overtime_hours).label("overtime_hours")
        return (
            select(
                StaffMember.id.label("staff_member_id"),
                StaffMember.name.label("staff_name"),
                func.count(Shift.id).label("shifts"),
                func.sum(Shift.regular_hours).label("regular_hours"),
                overtime,
                func.count(Shift.regular_hours).label("regular_hour_records"),
                func.count(Shift.overtime_hours).label("overtime_hour_records"),
            )
            .select_from(Shift)
            .join(
                StaffMember,
                and_(
                    Shift.staff_member_id == StaffMember.id,
                    StaffMember.restaurant_id == restaurant_uuid,
                ),
            )
            .where(
                Shift.restaurant_id == restaurant_uuid,
                Shift.clock_in_at >= start_utc,
                Shift.clock_in_at < end_utc,
            )
            .group_by(StaffMember.id, StaffMember.name)
            .order_by(overtime.desc().nulls_last(), StaffMember.name.asc(), StaffMember.id.asc())
            .limit(_MAX_STAFF_HOURS_ROWS + 1)
        )

    local_day = func.date(func.timezone(timezone_name, Shift.clock_in_at)).label("day")
    return (
        select(
            local_day,
            func.count(Shift.id).label("shifts"),
            func.sum(Shift.regular_hours).label("regular_hours"),
            func.sum(Shift.overtime_hours).label("overtime_hours"),
            func.count(Shift.regular_hours).label("regular_hour_records"),
            func.count(Shift.overtime_hours).label("overtime_hour_records"),
        )
        .where(
            Shift.restaurant_id == restaurant_uuid,
            Shift.clock_in_at >= start_utc,
            Shift.clock_in_at < end_utc,
        )
        .group_by(local_day)
        .order_by(local_day.asc())
        .limit(_MAX_STAFF_HOURS_ROWS + 1)
    )


def _sales_by_day_statement(
    restaurant_uuid: UUID,
    timezone_name: str,
    start_utc: datetime,
    end_utc: datetime,
) -> Any:
    ledger = _sales_ledger(restaurant_uuid, start_utc, end_utc)
    local_day = func.date(func.timezone(timezone_name, ledger.c.at)).label("day")
    return (
        select(
            local_day,
            func.count(ledger.c.order_id).label("orders"),
            func.sum(ledger.c.net).label("net_sales"),
            func.count(case((ledger.c.net.is_(None), 1))).label("missing_sales_amounts"),
        )
        .group_by(local_day)
        .order_by(local_day.asc())
        .limit(_MAX_STAFF_HOURS_ROWS + 1)
    )


def staff_hours(
    session: Session,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    group_by: str,
    *,
    coverage_check: CoverageCheck | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize recorded shift hours by staff member or restaurant-local day.

    Shifts are assigned to the local calendar date of ``clock_in_at``. Recorded
    regular/overtime hour fields are aggregated as stored; clock timestamps and
    break minutes are not used to recalculate hours. For ``group_by='day'``,
    restaurant-wide sales are queried independently and aligned by date, never
    attributed to staff. The injected coverage evaluator must verify each
    requested date for all needed data: shift records for either grouping, and
    sales-order records as well for ``group_by='day'``. Successful-run status
    and entity mappings are not defined in this repository.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    try:
        start_date = _parse_summary_date(start, "start")
        end_date = _parse_summary_date(end, "end")
    except QueryInputError as exc:
        return _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
    if end_date < start_date:
        return _failure("BAD_INPUT", "end must be on or after start", _meta(None, None, server_meta=server_meta))
    if not isinstance(group_by, str) or group_by not in _STAFF_HOURS_GROUPS:
        return _failure("BAD_INPUT", "group_by must be staff or day", _meta(None, None, server_meta=server_meta))
    if not isinstance(coverage_check, Callable):
        raise QueryPolicyNotConfigured("Staff/sales data coverage policy has not been configured")
    timezone_name = session.execute(
        select(Restaurant.timezone).where(Restaurant.id == restaurant_uuid)
    ).scalar_one_or_none()
    if timezone_name is None:
        raise RestaurantNotFound("Restaurant was not found")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        raise QueryInputError("Restaurant timezone is not a valid IANA timezone") from None

    local_start = datetime.combine(start_date, time.min, tzinfo=zone)
    local_end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=zone)
    start_utc = local_start.astimezone(timezone.utc)
    end_utc = local_end.astimezone(timezone.utc)
    coverage = coverage_check(session, restaurant_uuid, start_utc, end_utc)
    if coverage is CoverageStatus.UNKNOWN:
        raise CoveragePolicyUnresolved("Staff/sales data coverage could not be established")
    if coverage is CoverageStatus.OUT_OF_COVERAGE:
        meta = _meta(start_date, timezone_name, server_meta=server_meta)
        meta["period_end"] = end_date.isoformat()
        return _failure(
            "OUT_OF_COVERAGE",
            f"The requested period ({start_date.isoformat()} through {end_date.isoformat()}) is outside the data loaded.",
            meta,
        )
    if coverage is not CoverageStatus.COVERED:
        raise TypeError("coverage_check must return a CoverageStatus value")

    shift_rows = session.execute(
        _staff_hours_statement(restaurant_uuid, start_utc, end_utc, group_by, timezone_name)
    ).all()
    shift_truncated = len(shift_rows) > _MAX_STAFF_HOURS_ROWS
    shift_rows = shift_rows[:_MAX_STAFF_HOURS_ROWS]

    if group_by == "staff":
        data = [{
            "staff_member_id": str(row.staff_member_id),
            "staff_name": row.staff_name,
            "shifts": int(row.shifts),
            "regular_hours": Decimal(row.regular_hours) if row.regular_hours is not None else None,
            "overtime_hours": Decimal(row.overtime_hours) if row.overtime_hours is not None else None,
            "regular_hour_records": int(row.regular_hour_records),
            "overtime_hour_records": int(row.overtime_hour_records),
        } for row in shift_rows]
        truncated = shift_truncated
    else:
        sales_rows = session.execute(
            _sales_by_day_statement(restaurant_uuid, timezone_name, start_utc, end_utc)
        ).all()
        sales_truncated = len(sales_rows) > _MAX_STAFF_HOURS_ROWS
        sales_rows = sales_rows[:_MAX_STAFF_HOURS_ROWS]
        shift_by_day = {row.day.isoformat(): row for row in shift_rows}
        sales_by_day = {row.day.isoformat(): row for row in sales_rows}
        days = sorted(set(shift_by_day) | set(sales_by_day))
        data = []
        for day in days[:_MAX_STAFF_HOURS_ROWS]:
            shift = shift_by_day.get(day)
            sales = sales_by_day.get(day)
            data.append({
                "day": day,
                "shifts": int(shift.shifts) if shift is not None else 0,
                "regular_hours": Decimal(shift.regular_hours) if shift is not None and shift.regular_hours is not None else None,
                "overtime_hours": Decimal(shift.overtime_hours) if shift is not None and shift.overtime_hours is not None else None,
                "regular_hour_records": int(shift.regular_hour_records) if shift is not None else 0,
                "overtime_hour_records": int(shift.overtime_hour_records) if shift is not None else 0,
                "orders": int(sales.orders) if sales is not None else 0,
                "net_sales": (
                    None
                    if sales is not None and getattr(sales, "missing_sales_amounts", 0)
                    else Decimal(sales.net_sales) if sales is not None and sales.net_sales is not None
                    else Decimal("0.00")
                ),
            })
        truncated = shift_truncated or sales_truncated or len(days) > _MAX_STAFF_HOURS_ROWS

    if not data:
        no_data_message = (
            "No shifts were recorded in the requested period."
            if group_by == "staff"
            else "No shift or sales records were recorded in the requested period."
        )
        return _failure(
            "NO_DATA",
            no_data_message,
            {
                **_meta(start_date, timezone_name, server_meta=server_meta),
                "period_end": end_date.isoformat(),
                "row_count": 0,
            },
        )

    success_meta = _required_server_meta(server_meta)
    definitions = {
        "regular_hours_v1": "Sum of recorded shift.regular_hours values",
        "overtime_hours_v1": "Sum of recorded shift.overtime_hours values",
        "shift_date_v1": "Restaurant-local date of shift.clock_in_at",
        "row_order_v1": "Staff: overtime hours descending; day: local date ascending",
    }
    caveats = list(success_meta["caveats"])
    caveats.append("The draft does not define row ordering; staff rows sort by recorded overtime descending and day rows by date ascending.")
    if group_by == "day":
        definitions["orders_v1"] = f"{_ORDER_STATUS_DEFINITION} Counted by restaurant-local paid date."
        definitions["net_sales_v1"] = f"{_NET_SALES_DEFINITION}, by restaurant-local paid date"
        caveats.append("Daily sales are restaurant-wide totals aligned by date; they are not attributed to staff or shifts.")
        if any(getattr(row, "missing_sales_amounts", 0) for row in sales_rows):
            caveats.append(
                "Daily net sales is unavailable if any included order has a NULL net; NULL amounts are not treated as zero."
            )
    else:
        caveats.append("Staff names are current staff_member values; the shift schema has no name-at-shift snapshot.")
    caveats.append("Shift coverage depends on the caller's coverage policy; dates are assigned by clock-in and shifts are not split across days.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_STAFF_HOURS_ROWS} rows.")
    success_meta["caveats"] = caveats
    meta = {
        **_meta(start_date, timezone_name, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "group_by": group_by,
        "definitions": definitions,
        "row_count": len(data),
    }
    return _response(data=data, meta=meta)


_STAFF_LIST_GROUPS = {"role", "position", "none"}
_MAX_STAFF_LIST_ROWS = 50


def staff_list(
    session: Session,
    restaurant_id: UUID | str,
    group_by: str = "role",
    *,
    include_inactive: bool = False,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The restaurant's staff from the POS's employee list.

    ``group_by='role'`` counts staff per POS role (OWNER, ADMIN, MANAGER, EMPLOYEE),
    ``'position'`` per job position, and ``'none'`` lists each person's name, role and
    position. Only active staff count unless ``include_inactive`` is true. Names are staff
    personal data: the server must keep this function owner-only.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None
    if not isinstance(group_by, str) or group_by not in _STAFF_LIST_GROUPS:
        return _failure("BAD_INPUT", "group_by must be role, position, or none", _meta(None, None, server_meta=server_meta))
    if not isinstance(include_inactive, bool):
        return _failure("BAD_INPUT", "include_inactive must be a boolean", _meta(None, None, server_meta=server_meta))

    filters = [StaffMember.restaurant_id == restaurant_uuid]
    if not include_inactive:
        filters.append(StaffMember.is_active.is_(True))
    if group_by == "none":
        statement = (
            select(StaffMember.name, StaffMember.role, StaffMember.position, StaffMember.is_active)
            .where(*filters)
            .order_by(StaffMember.name.asc(), StaffMember.id.asc())
            .limit(_MAX_STAFF_LIST_ROWS + 1)
        )
        rows = session.execute(statement).all()
        data = [{"name": r.name, "role": r.role, "position": r.position, "is_active": r.is_active}
                for r in rows[:_MAX_STAFF_LIST_ROWS]]
    else:
        column = StaffMember.role if group_by == "role" else StaffMember.position
        count = func.count(StaffMember.id).label("staff")
        statement = (
            select(column.label("group_value"), count)
            .where(*filters)
            .group_by(column)
            .order_by(count.desc(), column.asc().nulls_last())
            .limit(_MAX_STAFF_LIST_ROWS + 1)
        )
        rows = session.execute(statement).all()
        data = [{group_by: r.group_value, "staff": int(r.staff)} for r in rows[:_MAX_STAFF_LIST_ROWS]]
    truncated = len(rows) > _MAX_STAFF_LIST_ROWS

    if not data:
        return _failure("NO_DATA", "No staff are recorded.", {**_meta(None, None, server_meta=server_meta), "row_count": 0})

    success_meta = _required_server_meta(server_meta)
    caveats = list(success_meta["caveats"])
    if any(row.get(group_by) is None for row in data if group_by != "none"):
        caveats.append(f"Staff with no {group_by} recorded are grouped as null.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_STAFF_LIST_ROWS} rows.")
    success_meta["caveats"] = caveats
    total = sum(row["staff"] for row in data) if group_by != "none" else len(data)
    return _response(data=data, meta={
        **_meta(None, None, server_meta=success_meta),
        "group_by": group_by,
        "include_inactive": include_inactive,
        "total_staff": total,
        "definitions": {
            "role_v1": "POS role: OWNER, ADMIN, MANAGER or EMPLOYEE",
            "position_v1": "POS employee position, such as Kitchen",
            "active_v1": "staff_member.is_active (POS employee enabled)",
        },
        "row_count": len(data),
    })


_REVIEW_SOURCES = {"google", "yelp", "pos"}
_REVIEW_GROUPS = {"none", "month", "total"}
_MAX_REVIEW_ROWS = 20


def _rating(value: Any) -> Decimal | None:
    return None if value is None else Decimal(value).quantize(_CENT, rounding=ROUND_HALF_UP)


def _review_keyword_pattern(keyword: str) -> str:
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _review_summary_statement(
    restaurant_uuid: UUID,
    start_utc: datetime,
    end_utc: datetime,
    source: str | None,
    keyword: str | None,
    group_by: str,
    timezone_name: str,
) -> Any:
    filters = [
        Review.restaurant_id == restaurant_uuid,
        Review.published_at >= start_utc,
        Review.published_at < end_utc,
    ]
    if source is not None:
        filters.append(Review.source == source)
    if keyword is not None:
        filters.append(Review.text.ilike(_review_keyword_pattern(keyword), escape="\\"))
    if group_by == "total":
        return select(
            func.count(Review.id).label("reviews"),
            func.count(Review.rating).label("rated_reviews"),
            func.avg(Review.rating).label("average_rating"),
        ).where(*filters)
    if group_by == "month":
        local_month = func.date_trunc(
            "month", func.timezone(timezone_name, Review.published_at)
        ).label("month")
        return (
            select(
                local_month,
                func.count(Review.id).label("reviews"),
                func.count(Review.rating).label("rated_reviews"),
                func.avg(Review.rating).label("average_rating"),
            )
            .where(*filters)
            .group_by(local_month)
            .order_by(local_month.asc())
            .limit(_MAX_REVIEW_ROWS + 1)
        )

    return (
        select(
            Review.source.label("source"),
            Review.published_at.label("published_at"),
            Review.rating.label("rating"),
            Review.text.label("text"),
        )
        .where(*filters)
        .order_by(Review.published_at.desc(), Review.id.desc())
        .limit(_MAX_REVIEW_ROWS + 1)
    )


def review_summary(
    session: Session,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    source: str | None = None,
    keyword: str | None = None,
    group_by: str = "none",
    *,
    coverage_check: CoverageCheck | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Search reviews, or summarize matching ratings by restaurant-local month or in total.

    ``source`` and ``keyword`` are optional: without them every source and every
    review in the period counts. ``group_by='total'`` gives one count and average
    rating for the whole period. Keyword matching is a case-insensitive literal
    substring of ``review.text``.
    This function returns stored review content/rating only; it does not infer
    sentiment, themes, or causes. Reviews with NULL ``published_at`` are not
    included because they cannot be assigned to the requested date range.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    try:
        start_date = _parse_summary_date(start, "start")
        end_date = _parse_summary_date(end, "end")
    except QueryInputError as exc:
        return _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
    if end_date < start_date:
        return _failure("BAD_INPUT", "end must be on or after start", _meta(None, None, server_meta=server_meta))
    if source is not None and (not isinstance(source, str) or source not in _REVIEW_SOURCES):
        return _failure("BAD_INPUT", "source must be google, yelp, or pos", _meta(None, None, server_meta=server_meta))
    if keyword is not None and (not isinstance(keyword, str) or not keyword.strip()):
        return _failure("BAD_INPUT", "keyword must be a non-empty string", _meta(None, None, server_meta=server_meta))
    if not isinstance(group_by, str) or group_by not in _REVIEW_GROUPS:
        return _failure("BAD_INPUT", "group_by must be none, month, or total", _meta(None, None, server_meta=server_meta))
    if not isinstance(coverage_check, Callable):
        raise QueryPolicyNotConfigured("Review data coverage policy has not been configured")

    timezone_name = session.execute(
        select(Restaurant.timezone).where(Restaurant.id == restaurant_uuid)
    ).scalar_one_or_none()
    if timezone_name is None:
        raise RestaurantNotFound("Restaurant was not found")
    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        raise QueryInputError("Restaurant timezone is not a valid IANA timezone") from None

    local_start = datetime.combine(start_date, time.min, tzinfo=zone)
    local_end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=zone)
    start_utc = local_start.astimezone(timezone.utc)
    end_utc = local_end.astimezone(timezone.utc)
    coverage = coverage_check(session, restaurant_uuid, start_utc, end_utc)
    if coverage is CoverageStatus.UNKNOWN:
        raise CoveragePolicyUnresolved("Review data coverage could not be established")
    if coverage is CoverageStatus.OUT_OF_COVERAGE:
        meta = _meta(start_date, timezone_name, server_meta=server_meta)
        meta["period_end"] = end_date.isoformat()
        return _failure(
            "OUT_OF_COVERAGE",
            f"The requested period ({start_date.isoformat()} through {end_date.isoformat()}) is outside the data loaded.",
            meta,
        )
    if coverage is not CoverageStatus.COVERED:
        raise TypeError("coverage_check must return a CoverageStatus value")

    rows = session.execute(
        _review_summary_statement(
            restaurant_uuid, start_utc, end_utc, source, keyword, group_by, timezone_name
        )
    ).all()
    truncated = len(rows) > _MAX_REVIEW_ROWS
    data = []
    if group_by == "total":
        row = rows[0]
        if row.reviews:
            data.append({
                "reviews": int(row.reviews),
                "rated_reviews": int(row.rated_reviews),
                "average_rating": _rating(row.average_rating),
            })
    elif group_by == "month":
        for row in rows[:_MAX_REVIEW_ROWS]:
            month_start = row.month.date() if isinstance(row.month, datetime) else row.month
            data.append({
                "month": month_start.strftime("%Y-%m"),
                "reviews": int(row.reviews),
                "rated_reviews": int(row.rated_reviews),
                "average_rating": _rating(row.average_rating),
            })
    else:
        for row in rows[:_MAX_REVIEW_ROWS]:
            published_at = row.published_at.astimezone(zone)
            data.append({
                "source": row.source,
                "published_at": published_at.isoformat(),
                "rating": Decimal(row.rating) if row.rating is not None else None,
                "text": row.text,
            })

    if not data:
        return _failure(
            "NO_DATA",
            "No matching reviews were recorded in the requested period.",
            {
                **_meta(start_date, timezone_name, server_meta=server_meta),
                "period_end": end_date.isoformat(),
                "row_count": 0,
            },
        )

    success_meta = _required_server_meta(server_meta)
    definitions = {
        "review_match_v1": "Case-insensitive literal substring match against review.text",
        "review_date_v1": "Date range applies to review.published_at in restaurant-local time",
    }
    caveats = list(success_meta["caveats"])
    caveats.append("Reviews with NULL published_at are excluded because they cannot be placed in the requested period.")
    caveats.append("Review rows are ordered newest first; monthly rows are ordered oldest first.")
    if group_by in ("month", "total"):
        definitions["rating_v1"] = (
            "Average of non-NULL review.rating values, rounded to 2 decimals; rated_reviews is the denominator"
        )
    if truncated:
        caveats.append(f"Results are limited to {_MAX_REVIEW_ROWS} rows.")
    success_meta["caveats"] = caveats
    meta = {
        **_meta(start_date, timezone_name, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "source_filter": source,
        "keyword": keyword,
        "group_by": group_by,
        "definitions": definitions,
        "row_count": len(data),
    }
    return _response(data=data, meta=meta)


_MAX_CUSTOMER_PERSONA_ROWS = 20


def customer_personas(
    session: Session,
    restaurant_id: UUID | str,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the restaurant's stored compiled customer persona estimates.

    The query reads only customer_persona. It does not infer or join individual
    customers, sales, or reviews. The unstructured ``rule`` field is omitted
    because the draft function contract does not define it as tool output.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    statement = (
        select(
            CustomerPersona.name.label("name"),
            CustomerPersona.description.label("description"),
            CustomerPersona.size.label("estimated_size"),
            CustomerPersona.generated_at.label("generated_at"),
        )
        .where(CustomerPersona.restaurant_id == restaurant_uuid)
        .order_by(CustomerPersona.name.asc(), CustomerPersona.id.asc())
        .limit(_MAX_CUSTOMER_PERSONA_ROWS + 1)
    )
    rows = session.execute(statement).all()
    truncated = len(rows) > _MAX_CUSTOMER_PERSONA_ROWS
    data = [
        {
            "name": row.name,
            "description": row.description,
            "estimated_size": int(row.estimated_size) if row.estimated_size is not None else None,
            "generated_at": row.generated_at.isoformat(),
        }
        for row in rows[:_MAX_CUSTOMER_PERSONA_ROWS]
    ]

    if not data:
        return _failure(
            "NO_DATA",
            "No customer persona estimates are available for this restaurant.",
            {**_meta(None, None, server_meta=server_meta), "row_count": 0},
        )

    success_meta = _required_server_meta(server_meta)
    caveats = list(success_meta["caveats"])
    caveats.append("Persona sizes are stored estimates; they are not linked to individual customer records by this query.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_CUSTOMER_PERSONA_ROWS} rows, ordered by persona name.")
    success_meta["caveats"] = caveats
    meta = {
        **_meta(None, None, server_meta=success_meta),
        "definitions": {
            "estimated_size_v1": "Stored customer_persona.size estimate; NULL means no size estimate is stored",
        },
        "row_count": len(data),
    }
    return _response(data=data, meta=meta)


_MAX_HOURS_ROWS = 20


def hours_and_closures(
    session: Session,
    restaurant_id: UUID | str,
    date: Date | str | None = None,
    *,
    weekday_number: Callable[[Date], int] | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return recurring service hours and recorded date-specific closures.

    A supplied date is treated as a restaurant-local calendar date. The schema
    constrains ``opening_hours.weekday`` to 0..6 but project
    references do not define its weekday numbering. Date-specific schedule
    lookup therefore requires an internal caller-supplied ``weekday_number``
    policy. Without a date, raw weekday codes are returned. This reports
    recorded schedule/closure data, not whether the restaurant is open now.

    With a date whose weekday has no hours, the answer is a success with
    ``has_scheduled_hours`` false (closed that day by its schedule) as long as
    the restaurant has hours recorded for some weekday. Only a restaurant with
    no hours recorded at all, and no closure covering the date, is NO_DATA.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    if date is None:
        query_date = None
    else:
        try:
            query_date = _parse_summary_date(date, "date")
        except QueryInputError as exc:
            return _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
    weekday_value = None
    if query_date is not None:
        if not callable(weekday_number):
            raise QueryPolicyNotConfigured("Opening-hours weekday numbering has not been configured")
        weekday_value = weekday_number(query_date)
        if isinstance(weekday_value, bool) or not isinstance(weekday_value, int) or not 0 <= weekday_value <= 6:
            raise QueryPolicyNotConfigured("weekday_number must map the requested date to an integer from 0 through 6")

    timezone_name = session.execute(
        select(Restaurant.timezone).where(Restaurant.id == restaurant_uuid)
    ).scalar_one_or_none()
    if timezone_name is None:
        raise RestaurantNotFound("Restaurant was not found")
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError):
        raise QueryInputError("Restaurant timezone is not a valid IANA timezone") from None

    hours_statement = select(
        OpeningHours.weekday.label("weekday"),
        OpeningHours.service.label("service"),
        OpeningHours.open_time.label("open_time"),
        OpeningHours.close_time.label("close_time"),
    ).where(OpeningHours.restaurant_id == restaurant_uuid)
    if query_date is not None:
        hours_statement = hours_statement.where(OpeningHours.weekday == weekday_value)
    hours_statement = (
        hours_statement
        .order_by(OpeningHours.weekday.asc(), OpeningHours.service.asc(), OpeningHours.open_time.asc(), OpeningHours.id.asc())
        .limit(_MAX_HOURS_ROWS + 1)
    )

    closures_statement = select(
        Closure.start_date.label("start_date"),
        Closure.end_date.label("end_date"),
        Closure.reason.label("reason"),
    ).where(Closure.restaurant_id == restaurant_uuid)
    if query_date is not None:
        closures_statement = closures_statement.where(
            Closure.start_date <= query_date,
            Closure.end_date >= query_date,
        )
    closures_statement = (
        closures_statement
        .order_by(Closure.start_date.asc(), Closure.end_date.asc(), Closure.id.asc())
        .limit(_MAX_HOURS_ROWS + 1)
    )

    hour_rows = session.execute(hours_statement).all()
    closure_rows = session.execute(closures_statement).all()
    hour_candidates = hour_rows[:_MAX_HOURS_ROWS]
    closure_candidates = closure_rows[:_MAX_HOURS_ROWS]
    selected_hours = []
    selected_closures = []
    for index in range(max(len(hour_candidates), len(closure_candidates))):
        if index < len(hour_candidates) and len(selected_hours) + len(selected_closures) < _MAX_HOURS_ROWS:
            selected_hours.append(hour_candidates[index])
        if index < len(closure_candidates) and len(selected_hours) + len(selected_closures) < _MAX_HOURS_ROWS:
            selected_closures.append(closure_candidates[index])
        if len(selected_hours) + len(selected_closures) >= _MAX_HOURS_ROWS:
            break
    hours_truncated = len(hour_rows) > len(selected_hours)
    closures_truncated = len(closure_rows) > len(selected_closures)
    opening_hours = []
    for row in selected_hours:
        hour = {
            "weekday": int(row.weekday),
            "service": row.service,
            "open_time": row.open_time.isoformat(),
            "close_time": row.close_time.isoformat(),
        }
        if query_date is not None:
            hour["weekday_name"] = query_date.strftime("%A")
        opening_hours.append(hour)
    closures = [
        {
            "start_date": row.start_date.isoformat(),
            "end_date": row.end_date.isoformat(),
            "reason": row.reason,
        }
        for row in selected_closures
    ]
    # A dated weekday with no hours: if any other weekday has hours, the schedule has the
    # restaurant closed that day (a success with has_scheduled_hours false), not "no data".
    closed_by_schedule = False
    if query_date is not None and not hour_rows and not closures:
        closed_by_schedule = bool(session.execute(
            select(OpeningHours.id).where(OpeningHours.restaurant_id == restaurant_uuid).limit(1)
        ).all())
    if not opening_hours and not closures and not closed_by_schedule:
        meta = _meta(query_date, timezone_name, server_meta=server_meta)
        if query_date is not None:
            meta["period_end"] = query_date.isoformat()
        meta["row_count"] = 0
        message = ("No opening hours are recorded for this restaurant." if query_date is not None
                   else "No opening hours or closures are recorded for the requested scope.")
        return _failure("NO_DATA", message, meta)

    success_meta = _required_server_meta(server_meta)
    caveats = list(success_meta["caveats"])
    caveats.append("Opening hours are recurring schedule records; closures are inclusive date ranges and do not imply current open/closed status.")
    if query_date is None:
        caveats.append("Opening-hours weekday values are raw schema codes (0..6); their weekday names are not defined by the project references.")
    else:
        caveats.append("Date-specific schedule filtering uses the caller-supplied weekday-numbering policy.")
    if closed_by_schedule:
        caveats.append(
            f"No opening hours are recorded for {query_date.strftime('%A')} while other weekdays have hours, "
            "so the recorded schedule has the restaurant closed that day."
        )
    if hours_truncated or closures_truncated:
        caveats.append(
            f"Combined opening-hours and closure records are limited to {_MAX_HOURS_ROWS}; "
            "when both are present, records are selected alternately in each query's existing order."
        )
    success_meta["caveats"] = caveats
    data: dict[str, Any] = {
        "date": query_date.isoformat() if query_date is not None else None,
        "opening_hours": opening_hours,
        "closures": closures,
    }
    if query_date is not None:
        data["weekday_name"] = query_date.strftime("%A")
        data["has_scheduled_hours"] = bool(opening_hours)
        data["is_closed_by_recorded_closure"] = bool(closures)
    meta = {
        **_meta(query_date, timezone_name, server_meta=success_meta),
        **({"period_end": query_date.isoformat()} if query_date is not None else {}),
        "definitions": {
            "weekday_v1": "Caller-supplied mapping from the requested date to opening_hours.weekday; raw codes are returned when no date is supplied",
            "closure_v1": "A closure applies when start_date <= date <= end_date",
            "has_scheduled_hours_v1": "True if any opening_hours row exists for the date's weekday; false when other weekdays have hours but this one has none (closed by schedule)",
        },
        "row_count": len(opening_hours) + len(closures),
    }
    return _response(data=[data], meta=meta)


_MAX_MENU_LOOKUP_ROWS = 20


def menu_lookup(
    session: Session,
    restaurant_id: UUID | str,
    search: str,
    category: str | None = None,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Search stored menu item names, optionally within one category.

    Matching is a literal, case-insensitive substring of the item name. An
    optional category is an exact, case-insensitive category-name match.
    These matching/output choices are provisional because the draft specifies
    the inputs and tables but not detailed matching semantics or result shape.
    Inactive and out-of-stock rows are returned with their stored flags rather
    than silently filtered.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    if not isinstance(search, str) or not search.strip():
        return _failure("BAD_INPUT", "search must be a non-empty string", _meta(None, None, server_meta=server_meta))
    search_value = search.strip()
    if category is not None:
        if not isinstance(category, str) or not category.strip():
            return _failure("BAD_INPUT", "category must be a non-empty string when provided", _meta(None, None, server_meta=server_meta))
        category_value = category.strip()
    else:
        category_value = None

    statement = (
        select(
            MenuItem.name.label("name"),
            MenuCategory.name.label("category"),
            MenuItem.description.label("description"),
            MenuItem.current_price.label("current_price"),
            MenuItem.is_active.label("is_active"),
            MenuItem.is_out_of_stock.label("is_out_of_stock"),
            MenuItem.available_on.label("available_on"),
            MenuItem.is_alcohol.label("is_alcohol"),
            MenuItem.is_popular.label("is_popular"),
            MenuItem.is_upsell.label("is_upsell"),
        )
        # Outer join: an item may have no category in the POS; its category is then None.
        .outerjoin(
            MenuCategory,
            and_(
                MenuItem.menu_category_id == MenuCategory.id,
                MenuCategory.restaurant_id == restaurant_uuid,
            ),
        )
        .where(
            MenuItem.restaurant_id == restaurant_uuid,
            _folded_contains(MenuItem.name, search_value),
        )
    )
    if category_value is not None:
        statement = statement.where(
            _folded(MenuCategory.name) == fold_text(category_value)
        )
    statement = (
        statement
        .order_by(
            MenuCategory.sort_order.asc().nulls_last(),
            MenuCategory.name.asc(),
            MenuItem.name.asc(),
            MenuItem.id.asc(),
        )
        .limit(_MAX_MENU_LOOKUP_ROWS + 1)
    )

    rows = session.execute(statement).all()
    truncated = len(rows) > _MAX_MENU_LOOKUP_ROWS
    data = [
        {
            "name": row.name,
            "category": row.category,
            "description": row.description,
            "current_price": row.current_price,
            "is_active": row.is_active,
            "is_out_of_stock": row.is_out_of_stock,
            "available_on": list(row.available_on) if row.available_on is not None else None,
            "is_alcohol": row.is_alcohol,
            "is_popular": row.is_popular,
            "is_upsell": row.is_upsell,
        }
        for row in rows[:_MAX_MENU_LOOKUP_ROWS]
    ]
    if not data:
        return _failure(
            "NO_DATA",
            "No menu items matched the requested search and category.",
            {**_meta(None, None, server_meta=server_meta), "row_count": 0},
        )

    success_meta = _required_server_meta(server_meta)
    caveats = list(success_meta["caveats"])
    caveats.append("Search matches a literal, case-insensitive substring of menu_item.name; category matching is exact and case-insensitive.")
    caveats.append("Inactive and out-of-stock items are included and identified by their stored flags.")
    caveats.append("current_price is the current loaded menu value; historical prices are not queried.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_MENU_LOOKUP_ROWS} rows, ordered by category sort order then item name.")
    success_meta["caveats"] = caveats
    return _response(
        data=data,
        meta={
            **_meta(None, None, server_meta=success_meta),
            "search": search_value,
            "category_filter": category_value,
            "definitions": {
                "search_v1": "Literal case-insensitive substring of menu_item.name",
                "category_v1": "Exact case-insensitive match of menu_category.name",
                "current_price_v1": "menu_item.current_price, maintained by the menu loader alongside menu_item_version",
            },
            "row_count": len(data),
        },
    )


_MAX_MENU_PRICE_HISTORY_ROWS = 20


def menu_price_history(
    session: Session,
    restaurant_id: UUID | str,
    item_search: str | None = None,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return stored name/price versions for matching restaurant menu items.

    A literal search against historical version names (case and accents
    ignored) identifies item IDs; all stored versions for those IDs are then
    returned in chronological order. Without ``item_search`` only items that
    changed (more than one version) are returned. ``effective_from`` is the stored version
    start, which is not guaranteed by the sources to represent a price-only
    change.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    if item_search is not None and (not isinstance(item_search, str) or not item_search.strip()):
        return _failure("BAD_INPUT", "item_search must be a non-empty string", _meta(None, None, server_meta=server_meta))
    search_value = item_search.strip() if item_search is not None else None
    if search_value is not None:
        matching_items = (
            select(MenuItemVersion.menu_item_id)
            .where(
                MenuItemVersion.restaurant_id == restaurant_uuid,
                _folded_contains(MenuItemVersion.name, search_value),
            )
            .distinct()
        )
    else:
        matching_items = (
            select(MenuItemVersion.menu_item_id)
            .where(MenuItemVersion.restaurant_id == restaurant_uuid)
            .group_by(MenuItemVersion.menu_item_id)
            .having(func.count(MenuItemVersion.id) > 1)
        )
    statement = (
        select(
            MenuItemVersion.menu_item_id.label("menu_item_id"),
            MenuItemVersion.name.label("name"),
            MenuItemVersion.price.label("price"),
            MenuItemVersion.effective_from.label("effective_from"),
            MenuItemVersion.effective_to.label("effective_to"),
        )
        .where(
            MenuItemVersion.restaurant_id == restaurant_uuid,
            MenuItemVersion.menu_item_id.in_(matching_items),
        )
        .order_by(
            MenuItemVersion.menu_item_id.asc(),
            MenuItemVersion.effective_from.asc(),
            MenuItemVersion.id.asc(),
        )
        .limit(_MAX_MENU_PRICE_HISTORY_ROWS + 1)
    )
    rows = session.execute(statement).all()
    truncated = len(rows) > _MAX_MENU_PRICE_HISTORY_ROWS
    data = [
        {
            "menu_item_id": row.menu_item_id,
            "name": row.name,
            "price": row.price,
            "effective_from": row.effective_from.isoformat(),
            "effective_to": row.effective_to.isoformat() if row.effective_to is not None else None,
        }
        for row in rows[:_MAX_MENU_PRICE_HISTORY_ROWS]
    ]
    if not data:
        return _failure(
            "NO_DATA",
            "No menu price history matched the requested item search." if search_value is not None
            else "No menu item has changed name or price since price tracking started.",
            {**_meta(None, None, server_meta=server_meta), "row_count": 0},
        )

    tracked_since = session.execute(
        select(func.min(MenuItemVersion.effective_from)).where(MenuItemVersion.restaurant_id == restaurant_uuid)
    ).scalar_one()
    success_meta = _required_server_meta(server_meta)
    caveats = list(success_meta["caveats"])
    caveats.append("Price history starts when the loader first saw each item; POS keeps no earlier history.")
    if search_value is not None:
        caveats.append("Search identifies items by a literal substring of any stored menu_item_version.name (case and accents ignored); all versions for matching item IDs are returned.")
    caveats.append("effective_from marks a stored version start; the project does not establish that every version row represents a price-only change.")
    caveats.append("NULL effective_to marks an open-ended version interval; historical prices are taken from menu_item_version.price, not menu_item.current_price.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_MENU_PRICE_HISTORY_ROWS} version rows, ordered by menu_item_id and effective_from.")
    success_meta["caveats"] = caveats
    return _response(
        data=data,
        meta={
            **_meta(None, None, server_meta=success_meta),
            "item_search": search_value,
            "tracked_since": tracked_since.isoformat() if tracked_since is not None else None,
            "definitions": {
                "search_v1": "Literal substring match against stored version names, ignoring case and accents",
                "price_v1": "Stored menu_item_version.price numeric value",
                "effective_from_v1": "Beginning timestamp recorded for this menu item version",
                "effective_to_v1": "Ending timestamp recorded for this version; NULL means open-ended",
            },
            "row_count": len(data),
        },
    )


_MAX_RESTAURANT_FACT_ROWS = 20
_MAX_DATA_COVERAGE_SOURCES = 20


def _restaurant_fact_search_pattern(search: str) -> str:
    escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def restaurant_facts(
    session: Session,
    restaurant_id: UUID | str,
    search: str | None = None,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return explicitly caller-safe stored facts for one restaurant.

    Optional search is a literal, case-insensitive substring match against the
    fact key or value. The linked owner note is not queried or returned.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    if search is not None and (not isinstance(search, str) or not search.strip()):
        return _failure("BAD_INPUT", "search must be a non-empty string when provided", _meta(None, None, server_meta=server_meta))
    search_value = search.strip() if search is not None else None

    statement = (
        select(
            RestaurantFact.key.label("key"),
            RestaurantFact.value.label("value"),
            RestaurantFact.source.label("source"),
        )
        .where(
            RestaurantFact.restaurant_id == restaurant_uuid,
            RestaurantFact.is_caller_safe.is_(True),
        )
    )
    if search_value is not None:
        pattern = _restaurant_fact_search_pattern(search_value)
        statement = statement.where(
            or_(
                RestaurantFact.key.ilike(pattern, escape="\\"),
                RestaurantFact.value.ilike(pattern, escape="\\"),
            )
        )
    statement = statement.order_by(RestaurantFact.key.asc()).limit(_MAX_RESTAURANT_FACT_ROWS + 1)

    rows = session.execute(statement).all()
    truncated = len(rows) > _MAX_RESTAURANT_FACT_ROWS
    data = [
        {"key": row.key, "value": row.value, "source": row.source}
        for row in rows[:_MAX_RESTAURANT_FACT_ROWS]
    ]
    if not data:
        return _failure(
            "NO_DATA",
            "No caller-safe restaurant facts matched the requested search.",
            {**_meta(None, None, server_meta=server_meta), "row_count": 0},
        )

    success_meta = _required_server_meta(server_meta)
    caveats = list(success_meta["caveats"])
    caveats.append("Only restaurant_fact rows explicitly marked is_caller_safe are returned; linked owner-note text is not included.")
    caveats.append("Search is a literal, case-insensitive substring match against fact key or value.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_RESTAURANT_FACT_ROWS} facts, ordered by key.")
    success_meta["caveats"] = caveats
    return _response(
        data=data,
        meta={
            **_meta(None, None, server_meta=success_meta),
            "search": search_value,
            "definitions": {
                "caller_safe_v1": "restaurant_fact.is_caller_safe = true",
                "search_v1": "Literal case-insensitive substring match against restaurant_fact.key or restaurant_fact.value",
            },
            "row_count": len(data),
        },
    )


def _coverage_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def data_coverage(
    session: Session,
    restaurant_id: UUID | str,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the recorded data-source and ingestion inventory for a restaurant.

    This reports stored ingestion metadata and raw-import counts only. It does
    not interpret status values or claim that recorded ranges are complete
    coverage, since neither policy is defined by the schema/specification.
    """
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None

    max_sources_plus_sentinel = _MAX_DATA_COVERAGE_SOURCES + 1
    source_ids = (
        select(DataSource.id)
        .where(DataSource.restaurant_id == restaurant_uuid)
        .order_by(DataSource.name.asc(), DataSource.id.asc())
        .limit(max_sources_plus_sentinel)
    )

    run_join = and_(
        IngestionRun.data_source_id == DataSource.id,
        IngestionRun.restaurant_id == restaurant_uuid,
    )
    import_join = and_(
        RawImport.ingestion_run_id == IngestionRun.id,
        RawImport.restaurant_id == restaurant_uuid,
    )
    statement = (
        select(
            DataSource.id.label("source_id"),
            DataSource.type.label("source_type"),
            DataSource.name.label("source_name"),
            IngestionRun.id.label("run_id"),
            IngestionRun.started_at.label("started_at"),
            IngestionRun.finished_at.label("finished_at"),
            IngestionRun.range_from.label("range_from"),
            IngestionRun.range_to.label("range_to"),
            IngestionRun.status.label("status"),
            IngestionRun.rows_read.label("rows_read"),
            IngestionRun.rows_inserted.label("rows_inserted"),
            IngestionRun.rows_updated.label("rows_updated"),
            IngestionRun.rows_failed.label("rows_failed"),
            RawImport.entity.label("entity"),
            func.count(RawImport.id).label("raw_import_count"),
        )
        .select_from(DataSource)
        .outerjoin(IngestionRun, run_join)
        .outerjoin(RawImport, import_join)
        .where(
            DataSource.restaurant_id == restaurant_uuid,
            DataSource.id.in_(source_ids),
        )
        .group_by(
            DataSource.id,
            DataSource.type,
            DataSource.name,
            IngestionRun.id,
            IngestionRun.started_at,
            IngestionRun.finished_at,
            IngestionRun.range_from,
            IngestionRun.range_to,
            IngestionRun.status,
            IngestionRun.rows_read,
            IngestionRun.rows_inserted,
            IngestionRun.rows_updated,
            IngestionRun.rows_failed,
            RawImport.entity,
        )
        .order_by(DataSource.name.asc(), IngestionRun.started_at.desc(), RawImport.entity.asc())
    )
    rows = session.execute(statement).all()

    sources: dict[Any, dict[str, Any]] = {}
    run_index: dict[tuple[Any, Any], dict[str, Any]] = {}
    for row in rows:
        source = sources.setdefault(
            row.source_id,
            {"type": row.source_type, "name": row.source_name, "runs": []},
        )
        if row.run_id is None:
            continue
        run_key = (row.source_id, row.run_id)
        run = run_index.get(run_key)
        if run is None:
            run = {
                "started_at": _coverage_datetime(row.started_at),
                "finished_at": _coverage_datetime(row.finished_at),
                "range_from": _coverage_datetime(row.range_from),
                "range_to": _coverage_datetime(row.range_to),
                "status": row.status,
                "rows_read": row.rows_read,
                "rows_inserted": row.rows_inserted,
                "rows_updated": row.rows_updated,
                "rows_failed": row.rows_failed,
                "raw_import_counts": [],
            }
            source["runs"].append(run)
            run_index[run_key] = run
        if row.entity is not None:
            run["raw_import_counts"].append(
                {"entity": row.entity, "record_count": int(row.raw_import_count)}
            )

    success_meta = _required_server_meta(server_meta)
    caveats = list(success_meta["caveats"])
    caveats.append(
        "This is a record of configured sources, ingestion runs, and raw imports; it does not establish complete date coverage or successful ingestion."
    )
    success_meta["caveats"] = caveats
    all_source_data = list(sources.values())
    truncated = len(all_source_data) > max_sources_plus_sentinel - 1
    source_data = all_source_data[:_MAX_DATA_COVERAGE_SOURCES]
    if truncated:
        caveats.append(
            f"Results are limited to {_MAX_DATA_COVERAGE_SOURCES} data sources, ordered by source name."
        )
    if not source_data:
        caveats.append("No data_source records are configured for this restaurant.")
    return _response(
        data=source_data,
        meta={
            **_meta(None, None, server_meta=success_meta),
            "definitions": {
                "raw_import_counts_v1": "Count of raw_import rows grouped by ingestion run and entity",
                "ingestion_ranges_v1": "Stored ingestion_run.range_from and range_to values; they do not establish complete date coverage",
            },
            "row_count": len(source_data),
        },
    )
