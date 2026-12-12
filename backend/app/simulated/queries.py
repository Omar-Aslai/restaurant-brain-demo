"""Simulated versions of the Memory team's 12 query functions (memory/queries.py).

Same names, same signatures, same validation, same {ok, data, meta} envelopes and
metadata keys, but backed by the made-up data in dataset.py instead of PostgreSQL.
The agent code cannot tell the difference, which is the point: when the real
database is ready, set DATA_BACKEND=db and nothing else changes.

Where the real functions have gaps (no staff roster, raw weekday codes in
opening hours), the simulation keeps those gaps on purpose, so testing shows the
same problems the real data will. The simulated orders record no tax or tips, so
those fields are null ("not recorded") here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import date as Date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from memory.queries import (
    COMPLETED_SALES_STATUSES,
    CoveragePolicyUnresolved,
    CoverageStatus,
    QueryInputError,
    QueryPolicyNotConfigured,
    RestaurantNotFound,
    _NET_SALES_DEFINITION,
    _ORDER_STATUS_DEFINITION,
    _WEEKDAY_NAMES,
    _average_order_value,
    _failure,
    fold_text,
    _meta,
    _parse_summary_date,
    _required_server_meta,
    _response,
)

from . import dataset as ds

_MAX_ROWS = 20
_ZERO = Decimal("0")


# ------------------------------------------------------------- helpers ----

def _scope(restaurant_id: UUID | str) -> UUID:
    try:
        restaurant_uuid = restaurant_id if isinstance(restaurant_id, UUID) else UUID(restaurant_id)
    except (TypeError, ValueError, AttributeError):
        raise QueryInputError("restaurant_id must be a UUID") from None
    if restaurant_uuid != ds.RESTAURANT_ID:
        raise RestaurantNotFound("Restaurant was not found")
    return restaurant_uuid


def _utc_bounds(start: Date, end: Date) -> tuple[datetime, datetime]:
    start_local = datetime.combine(start, time.min, tzinfo=ds.TZ)
    end_local = datetime.combine(end + timedelta(days=1), time.min, tzinfo=ds.TZ)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def _parse_range(start: Any, end: Any, server_meta: Mapping[str, Any] | None):
    """Returns (start, end, None) or (None, None, failure_response)."""
    try:
        start_date = _parse_summary_date(start, "start")
        end_date = _parse_summary_date(end, "end")
    except QueryInputError as exc:
        return None, None, _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
    if end_date < start_date:
        return None, None, _failure("BAD_INPUT", "end must be on or after start", _meta(None, None, server_meta=server_meta))
    return start_date, end_date, None


def _check_coverage(
    coverage_check: Callable | None,
    restaurant_uuid: UUID,
    periods: list[tuple[Date, Date]],
    meta: dict[str, Any],
    policy_name: str,
    *,
    period_labels: tuple[str, str] = ("requested period", "comparison period"),
) -> dict[str, Any] | None:
    if coverage_check is None:
        raise QueryPolicyNotConfigured(f"{policy_name} coverage policy has not been configured")
    for index, (period_start, period_end) in enumerate(periods):
        status = coverage_check(None, restaurant_uuid, *_utc_bounds(period_start, period_end))
        if status is CoverageStatus.UNKNOWN:
            raise CoveragePolicyUnresolved(f"{policy_name} coverage could not be established")
        if status is CoverageStatus.OUT_OF_COVERAGE:
            label = period_labels[min(index, 1)]
            return _failure(
                "OUT_OF_COVERAGE",
                f"The {label} ({period_start.isoformat()} through {period_end.isoformat()}) is outside the data loaded.",
                meta,
            )
        if status is not CoverageStatus.COVERED:
            raise TypeError("coverage_check must return a CoverageStatus value")
    return None


def _eligible(start: Date, end: Date) -> list[ds.SalesOrder]:
    return [o for o in ds.all_orders() if start <= o.local_date <= end and o.status in COMPLETED_SALES_STATUSES]


def _sum_net(orders: list[ds.SalesOrder]) -> tuple[Decimal | None, bool]:
    if any(o.net is None for o in orders):
        return None, True
    return sum((o.net for o in orders), _ZERO), False


_NULL_MONEY_CAVEAT = (
    "Net sales is unavailable for a group if any included order has NULL amount_paid or amount_refunded; "
    "NULL amounts are not treated as zero."
)


# ----------------------------------------------- 1. get_sales_by_hour ----

def get_sales_by_hour(
    session: Any,
    restaurant_id: UUID | str,
    date: Date | str,
    *,
    coverage_check: Callable | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    restaurant_uuid = _scope(restaurant_id)
    if isinstance(date, datetime):
        return _failure("BAD_INPUT", "date must be a calendar date, not a datetime", _meta(None, None, server_meta=server_meta))
    try:
        query_date = _parse_summary_date(date, "date")
    except QueryInputError:
        return _failure("BAD_INPUT", "date must use YYYY-MM-DD format", _meta(None, None, server_meta=server_meta))

    base_meta = _meta(query_date, ds.TIMEZONE, server_meta=server_meta)
    failure = _check_coverage(coverage_check, restaurant_uuid, [(query_date, query_date)], base_meta, "Sales data")
    if failure:
        failure["error"]["message"] = "The requested date is outside the data loaded."
        return failure

    groups: dict[int, list[ds.SalesOrder]] = defaultdict(list)
    for order in _eligible(query_date, query_date):
        groups[order.ordered_at.hour].append(order)
    rows = []
    for hour, orders in groups.items():
        net, missing = _sum_net(orders)
        rows.append({"hour": hour, "orders": len(orders), "net_sales": net, "_missing": missing})
    rows.sort(key=lambda r: (-r["orders"], r["hour"]))
    truncated = len(rows) > _MAX_ROWS
    rows = rows[:_MAX_ROWS]
    if not rows:
        return _failure("NO_DATA", "No orders were recorded that day.", {**base_meta, "row_count": 0})

    success_meta = _required_server_meta(server_meta)
    if any(r["_missing"] for r in rows):
        success_meta["caveats"].append(_NULL_MONEY_CAVEAT)
    if truncated:
        success_meta["caveats"].append(f"Results are limited to {_MAX_ROWS} hourly rows, ordered by order count descending.")
    data = [{k: v for k, v in r.items() if k != "_missing"} for r in rows]
    return _response(data=data, meta={
        **base_meta,
        **success_meta,
        "definitions": {
            "orders_v1": f"{_ORDER_STATUS_DEFINITION} Counted once and bucketed by order time.",
            "net_sales_v1": _NET_SALES_DEFINITION,
            "busiest_v1": "Ranked by order count",
        },
        "row_count": len(data),
    })


# ---------------------------------------------------- 2. sales_summary ----

_SUMMARY_GROUPS = {"day", "week", "weekday", "dining_option"}


def _bucket(order: ds.SalesOrder, group_by: str | None) -> Any:
    if group_by == "day":
        return order.local_date.isoformat()
    if group_by == "week":
        return (order.local_date - timedelta(days=order.local_date.weekday())).isoformat()
    if group_by == "weekday":
        return order.local_date.isoweekday()
    if group_by == "dining_option":
        return order.dining_option
    return None


def _summary_row(key: Any, group_by: str | None, orders: list[ds.SalesOrder]) -> tuple[dict, bool]:
    """One row with the same fields as memory.queries.sales_summary."""
    net, missing = _sum_net(orders)
    gross = sum((o.gross for o in orders), _ZERO) if orders else None
    row: dict[str, Any] = {"group_value": key}
    if group_by == "day":
        row["weekday"] = _WEEKDAY_NAMES[Date.fromisoformat(key).weekday()]
    elif group_by == "weekday":
        row["weekday"] = _WEEKDAY_NAMES[key - 1]
    row.update({
        "orders": len(orders),
        "gross_sales": gross,
        "discounts": sum((o.discount or _ZERO for o in orders), _ZERO) if orders else None,
        "refunds": sum((o.amount_refunded or _ZERO for o in orders), _ZERO) if orders else None,
        "net_sales": net if orders else None,
        "tax": None,   # not in the simulated data
        "tips": None,  # not in the simulated data
        "average_order_value": _average_order_value(gross, len(orders)),
    })
    return row, missing


def _summary_rows(start: Date, end: Date, group_by: str | None, limit: int) -> tuple[list[dict], bool, bool]:
    orders = _eligible(start, end)
    if group_by is None:
        row, missing = _summary_row(None, None, orders)
        return [row], False, missing
    groups: dict[Any, list[ds.SalesOrder]] = defaultdict(list)
    for order in orders:
        groups[_bucket(order, group_by)].append(order)
    keys = sorted(groups, key=lambda k: (k is None, k if k is not None else 0))
    rows, any_missing = [], False
    for key in keys:
        row, missing = _summary_row(key, group_by, groups[key])
        any_missing = any_missing or missing
        rows.append(row)
    return rows[:limit], len(rows) > limit, any_missing


def sales_summary(
    session: Any,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    *,
    group_by: str | None = None,
    compare_previous: bool = False,
    coverage_check: Callable | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    restaurant_uuid = _scope(restaurant_id)
    start_date, end_date, failure = _parse_range(start, end, server_meta)
    if failure:
        return failure
    if group_by is not None and (not isinstance(group_by, str) or group_by not in _SUMMARY_GROUPS):
        return _failure("BAD_INPUT", "group_by must be day, week, weekday, or dining_option", _meta(None, None, server_meta=server_meta))
    if not isinstance(compare_previous, bool):
        return _failure("BAD_INPUT", "compare_previous must be a boolean", _meta(None, None, server_meta=server_meta))

    periods = [(start_date, end_date)]
    previous_start = previous_end = None
    if compare_previous:
        days = (end_date - start_date).days + 1
        previous_end = start_date - timedelta(days=1)
        previous_start = previous_end - timedelta(days=days - 1)
        periods.append((previous_start, previous_end))

    fail_meta = _meta(start_date, ds.TIMEZONE, server_meta=server_meta)
    fail_meta["period_end"] = end_date.isoformat()
    if compare_previous:
        fail_meta["comparison_period_start"] = previous_start.isoformat()
        fail_meta["comparison_period_end"] = previous_end.isoformat()
    failure = _check_coverage(coverage_check, restaurant_uuid, periods, fail_meta, "Sales data")
    if failure:
        return failure

    per_period = _MAX_ROWS // 2 if compare_previous else _MAX_ROWS
    current, current_truncated, current_missing = _summary_rows(start_date, end_date, group_by, per_period)
    if not current or (group_by is None and current[0]["orders"] == 0):
        return _failure("NO_DATA", "No orders were recorded in the requested period.", {
            **_meta(start_date, ds.TIMEZONE, server_meta=server_meta), "period_end": end_date.isoformat(), "row_count": 0,
        })
    data = [{"period": "current", **row} for row in current]
    previous_truncated = previous_missing = False
    if compare_previous:
        previous, previous_truncated, previous_missing = _summary_rows(previous_start, previous_end, group_by, per_period)
        if group_by is None and previous and previous[0]["orders"] == 0:
            previous[0]["net_sales"] = Decimal("0.00")
        data.extend({"period": "previous", **row} for row in previous)

    success_meta = _required_server_meta(server_meta)
    grouping = {
        None: "One total for the requested inclusive local-date range",
        "day": "Restaurant-local calendar day",
        "week": "ISO week beginning Monday in restaurant-local time",
        "weekday": "ISO weekday in restaurant-local time; Monday=1 through Sunday=7",
        "dining_option": "sales_order.dining_option; null values remain a separate group",
    }
    definitions = {
        "orders_v1": f"{_ORDER_STATUS_DEFINITION} Counted once per sales_order.",
        "net_sales_v1": _NET_SALES_DEFINITION,
        "grouping_v1": grouping[group_by],
    }
    if compare_previous:
        definitions["comparison_v1"] = "Immediately preceding date range with the same number of calendar days"
    if current_missing or previous_missing:
        success_meta["caveats"].append(_NULL_MONEY_CAVEAT)
    if current_truncated or previous_truncated:
        success_meta["caveats"].append(
            f"Compared results are limited to {per_period} groups per period ({_MAX_ROWS} rows total)."
            if compare_previous else f"Results are limited to {_MAX_ROWS} groups."
        )
    meta = {
        **_meta(start_date, ds.TIMEZONE, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "period_start_weekday": _WEEKDAY_NAMES[start_date.weekday()],
        "period_end_weekday": _WEEKDAY_NAMES[end_date.weekday()],
        "definitions": definitions,
        "group_by": group_by,
        "row_count": len(data),
    }
    if compare_previous:
        meta["comparison_period_start"] = previous_start.isoformat()
        meta["comparison_period_end"] = previous_end.isoformat()
    return _response(data=data, meta=meta)


# ------------------------------------------------------- 3. item_sales ----

def _item_totals(start: Date, end: Date) -> dict[tuple, list]:
    totals: dict[tuple, list] = defaultdict(lambda: [0, Decimal("0.00")])
    for order in _eligible(start, end):
        for line in order.lines:
            key = (str(line.menu_item_id) if line.menu_item_id else None, line.item_name_at_sale)
            totals[key][0] += line.quantity
            totals[key][1] += line.line_total
    return totals


def item_sales(
    session: Any,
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
    coverage_check: Callable | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    restaurant_uuid = _scope(restaurant_id)
    start_date, end_date, failure = _parse_range(start, end, server_meta)
    if failure:
        return failure
    for name, value in (("item_search", item_search), ("category", category)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            return _failure("BAD_INPUT", f"{name} must be a non-empty string", _meta(None, None, server_meta=server_meta))
    used_default_sort, used_default_direction = sort_by is None, direction is None
    sort_by = sort_by or "revenue"
    direction = direction or "desc"
    if sort_by not in ("quantity", "revenue", "change"):
        return _failure("BAD_INPUT", "sort_by must be quantity, revenue, or change", _meta(None, None, server_meta=server_meta))
    if direction not in ("asc", "desc"):
        return _failure("BAD_INPUT", "direction must be asc or desc", _meta(None, None, server_meta=server_meta))
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        return _failure("BAD_INPUT", "limit must be an integer from 1 to 200", _meta(None, None, server_meta=server_meta))
    if not isinstance(compare_previous, bool):
        return _failure("BAD_INPUT", "compare_previous must be a boolean", _meta(None, None, server_meta=server_meta))
    if sort_by == "change":
        if not compare_previous:
            return _failure("BAD_INPUT", "sort_by=change requires compare_previous=true", _meta(None, None, server_meta=server_meta))
        raise QueryPolicyNotConfigured("The item_sales change metric has not been defined")

    periods = [(start_date, end_date)]
    previous_start = previous_end = None
    if compare_previous:
        days = (end_date - start_date).days + 1
        previous_end = start_date - timedelta(days=1)
        previous_start = previous_end - timedelta(days=days - 1)
        periods.append((previous_start, previous_end))
    fail_meta = _meta(start_date, ds.TIMEZONE, server_meta=server_meta)
    fail_meta["period_end"] = end_date.isoformat()
    if compare_previous:
        fail_meta["comparison_period_start"] = previous_start.isoformat()
        fail_meta["comparison_period_end"] = previous_end.isoformat()
    failure = _check_coverage(coverage_check, restaurant_uuid, periods, fail_meta, "Sales data")
    if failure:
        return failure

    current = _item_totals(start_date, end_date)
    previous = _item_totals(previous_start, previous_end) if compare_previous else {}
    keys = set(current) | set(previous) if compare_previous else set(current)
    rows = []
    for key in keys:
        qty, rev = current.get(key, [0, Decimal("0.00")])
        row = {"menu_item_id": key[0], "item_name_at_sale": key[1], "quantity": qty, "revenue": rev}
        if compare_previous:
            p_qty, p_rev = previous.get(key, [0, Decimal("0.00")])
            row.update({"previous_quantity": p_qty, "previous_revenue": p_rev})
        rows.append(row)
    if item_search is not None:
        rows = [r for r in rows if fold_text(item_search) in fold_text(r["item_name_at_sale"])]
    if category is not None:
        in_category = {str(m.id) for m in ds.MENU if fold_text(m.category) == fold_text(category.strip())}
        rows = [r for r in rows if r["menu_item_id"] in in_category]
    rows.sort(key=lambda r: r["item_name_at_sale"])
    rows.sort(key=lambda r: r[sort_by], reverse=(direction == "desc"))
    truncated = len(rows) > limit
    data = rows[:limit]
    if not data:
        message = ("No item sales were recorded in the requested period"
                   + (f" for items matching {item_search!r}" if item_search else "")
                   + (f" in the {category!r} category" if category else "") + ".")
        return _failure("NO_DATA", message, {
            **_meta(start_date, ds.TIMEZONE, server_meta=server_meta), "period_end": end_date.isoformat(), "row_count": 0,
        })

    success_meta = _required_server_meta(server_meta)
    definitions = {
        "quantity_v1": f"Sum of order_item.quantity for sales_order rows whose status is one of {', '.join(COMPLETED_SALES_STATUSES)}",
        "revenue_v1": "Sum of order_item.unit_price * quantity: the item's sale-time price without add-ons, before order discounts (POS item sales)",
        "sort_v1": f"Ordered by {sort_by} in {direction} order",
        "grouping_v1": "Menu item ID and sale-time item name; unlinked items are grouped by sale-time name",
    }
    caveats = success_meta["caveats"]
    if used_default_sort or used_default_direction:
        caveats.append("The draft does not specify sorting defaults; omitted sort fields default to revenue descending.")
    if compare_previous:
        definitions["comparison_v1"] = "Immediately preceding inclusive date range with the same number of calendar days"
        caveats.append("The draft does not define comparison-period semantics; this uses an immediately preceding equal-length range.")
    caveats.append("Different sale-time names for the same menu item can appear as separate rows to preserve historical names.")
    caveats.append("Item revenue is price times quantity without add-ons, as the POS's item report; order-level discounts and refunds are not allocated across items.")
    if truncated:
        caveats.append(f"Results are limited to {limit} items.")
    meta = {
        **_meta(start_date, ds.TIMEZONE, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "definitions": definitions,
        "sort_by": sort_by,
        "direction": direction,
        "item_search": item_search,
        "category_filter": category,
        "row_count": len(data),
    }
    if compare_previous:
        meta["comparison_period_start"] = previous_start.isoformat()
        meta["comparison_period_end"] = previous_end.isoformat()
    return _response(data=data, meta=meta)


# -------------------------------------------- 4. promotion_performance ----

def promotion_performance(
    session: Any,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    *,
    code: str | None = None,
    coverage_check: Callable | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    restaurant_uuid = _scope(restaurant_id)
    start_date, end_date, failure = _parse_range(start, end, server_meta)
    if failure:
        return failure
    if code is not None and (not isinstance(code, str) or not code.strip()):
        return _failure("BAD_INPUT", "code must be a non-empty string when provided", _meta(None, None, server_meta=server_meta))
    fail_meta = {**_meta(start_date, ds.TIMEZONE, server_meta=server_meta), "period_end": end_date.isoformat()}
    failure = _check_coverage(coverage_check, restaurant_uuid, [(start_date, end_date)], fail_meta, "Sales data")
    if failure:
        return failure

    promos = {p.id: p for p in ds.PROMOTIONS if code is None or p.code == code}
    groups: dict[UUID, list[ds.SalesOrder]] = defaultdict(list)
    for order in _eligible(start_date, end_date):
        if order.promotion_id in promos:
            groups[order.promotion_id].append(order)
    data = []
    any_missing = any_null_discount = False
    for promo_id, orders in groups.items():
        promo = promos[promo_id]
        net, missing = _sum_net(orders)
        any_missing = any_missing or missing
        discounts = [o.discount for o in orders if o.discount is not None]
        any_null_discount = any_null_discount or len(discounts) < len(orders)
        data.append({
            "promotion_id": str(promo.id),
            "code": promo.code,
            "title": promo.title,
            "orders": len(orders),
            "linked_order_gross": sum((o.gross for o in orders), Decimal("0.00")),
            "linked_order_net": net,
            "orders_with_discount_recorded": len(discounts),
            "linked_order_discount_total": sum(discounts, Decimal("0.00")) if discounts else None,
        })
    data.sort(key=lambda r: (r["title"], r["promotion_id"]))
    data = data[:_MAX_ROWS]
    if not data:
        return _failure("NO_DATA", "No eligible orders linked to promotions were recorded in the requested period.",
                        {**fail_meta, "row_count": 0})

    success_meta = _required_server_meta(server_meta)
    caveats = success_meta["caveats"]
    if any_missing:
        caveats.append(_NULL_MONEY_CAVEAT)
    if any_null_discount:
        caveats.append("Order discount is nullable; linked_order_discount_total sums only recorded non-null values.")
    caveats.append("Order-level discounts are not necessarily caused by the linked promotion; no promotion cost or ROI is inferred.")
    caveats.append("Promotion code and title are current values; the schema has no promotion-name snapshot on sales orders.")
    return _response(data=data, meta={
        **_meta(start_date, ds.TIMEZONE, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "row_count": len(data),
    })


# ------------------------------------------------------ 5. staff_hours ----

def staff_hours(
    session: Any,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    group_by: str,
    *,
    coverage_check: Callable | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    restaurant_uuid = _scope(restaurant_id)
    start_date, end_date, failure = _parse_range(start, end, server_meta)
    if failure:
        return failure
    if group_by not in ("staff", "day"):
        return _failure("BAD_INPUT", "group_by must be staff or day", _meta(None, None, server_meta=server_meta))
    fail_meta = {**_meta(start_date, ds.TIMEZONE, server_meta=server_meta), "period_end": end_date.isoformat()}
    failure = _check_coverage(coverage_check, restaurant_uuid, [(start_date, end_date)], fail_meta, "Staff/sales data")
    if failure:
        return failure

    shifts = [s for s in ds.all_shifts() if start_date <= s.clock_in_at.date() <= end_date]
    staff_by_id = {s.id: s for s in ds.STAFF}

    def hour_totals(items: list[ds.Shift]) -> dict[str, Any]:
        reg = [s.regular_hours for s in items if s.regular_hours is not None]
        ot = [s.overtime_hours for s in items if s.overtime_hours is not None]
        return {
            "shifts": len(items),
            "regular_hours": sum(reg, Decimal("0.00")) if reg else None,
            "overtime_hours": sum(ot, Decimal("0.00")) if ot else None,
            "regular_hour_records": len(reg),
            "overtime_hour_records": len(ot),
        }

    if group_by == "staff":
        by_staff: dict[UUID, list[ds.Shift]] = defaultdict(list)
        for s in shifts:
            by_staff[s.staff_member_id].append(s)
        data = [{"staff_member_id": str(sid), "staff_name": staff_by_id[sid].name, **hour_totals(items)}
                for sid, items in by_staff.items()]
        data.sort(key=lambda r: (-(r["overtime_hours"] or 0), r["staff_name"]))
    else:
        by_day: dict[str, list[ds.Shift]] = defaultdict(list)
        for s in shifts:
            by_day[s.clock_in_at.date().isoformat()].append(s)
        sales_by_day: dict[str, list[ds.SalesOrder]] = defaultdict(list)
        for o in _eligible(start_date, end_date):
            sales_by_day[o.local_date.isoformat()].append(o)
        data = []
        for day in sorted(set(by_day) | set(sales_by_day)):
            net, _ = _sum_net(sales_by_day.get(day, []))
            totals = hour_totals(by_day.get(day, []))
            if not by_day.get(day):
                totals.update(regular_hours=None, overtime_hours=None)
            data.append({"day": day, **totals, "orders": len(sales_by_day.get(day, [])),
                         "net_sales": net if sales_by_day.get(day) else Decimal("0.00")})
    truncated = len(data) > _MAX_ROWS
    data = data[:_MAX_ROWS]
    if not data:
        message = ("No shifts were recorded in the requested period." if group_by == "staff"
                   else "No shift or sales records were recorded in the requested period.")
        return _failure("NO_DATA", message, {**fail_meta, "row_count": 0})

    success_meta = _required_server_meta(server_meta)
    definitions = {
        "regular_hours_v1": "Sum of recorded shift.regular_hours values",
        "overtime_hours_v1": "Sum of recorded shift.overtime_hours values",
        "shift_date_v1": "Restaurant-local date of shift.clock_in_at",
        "row_order_v1": "Staff: overtime hours descending; day: local date ascending",
    }
    caveats = success_meta["caveats"]
    caveats.append("The draft does not define row ordering; staff rows sort by recorded overtime descending and day rows by date ascending.")
    if group_by == "day":
        definitions["orders_v1"] = f"{_ORDER_STATUS_DEFINITION} Counted by restaurant-local paid date."
        definitions["net_sales_v1"] = f"{_NET_SALES_DEFINITION}, by restaurant-local paid date"
        caveats.append("Daily sales are restaurant-wide totals aligned by date; they are not attributed to staff or shifts.")
    else:
        caveats.append("Staff names are current staff_member values; the shift schema has no name-at-shift snapshot.")
    caveats.append("Shift coverage depends on the caller's coverage policy; dates are assigned by clock-in and shifts are not split across days.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_ROWS} rows.")
    return _response(data=data, meta={
        **_meta(start_date, ds.TIMEZONE, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "group_by": group_by,
        "definitions": definitions,
        "row_count": len(data),
    })


# --------------------------------------------------- 6. review_summary ----

def review_summary(
    session: Any,
    restaurant_id: UUID | str,
    start: Date | str,
    end: Date | str,
    source: str | None = None,
    keyword: str | None = None,
    group_by: str = "none",
    *,
    coverage_check: Callable | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    restaurant_uuid = _scope(restaurant_id)
    start_date, end_date, failure = _parse_range(start, end, server_meta)
    if failure:
        return failure
    if source is not None and source not in ("google", "yelp", "pos"):
        return _failure("BAD_INPUT", "source must be google, yelp, or pos", _meta(None, None, server_meta=server_meta))
    if keyword is not None and (not isinstance(keyword, str) or not keyword.strip()):
        return _failure("BAD_INPUT", "keyword must be a non-empty string", _meta(None, None, server_meta=server_meta))
    if group_by not in ("none", "month", "total"):
        return _failure("BAD_INPUT", "group_by must be none, month, or total", _meta(None, None, server_meta=server_meta))
    fail_meta = {**_meta(start_date, ds.TIMEZONE, server_meta=server_meta), "period_end": end_date.isoformat()}
    failure = _check_coverage(coverage_check, restaurant_uuid, [(start_date, end_date)], fail_meta, "Review data")
    if failure:
        return failure

    needle = keyword.lower() if keyword is not None else None
    matches = [
        r for r in ds.REVIEWS
        if (source is None or r.source == source) and r.published_at is not None
        and start_date <= r.published_at.date() <= end_date
        and (needle is None or (r.text is not None and needle in r.text.lower()))
    ]

    def average(ratings: list[Decimal]) -> Decimal | None:
        return (sum(ratings, _ZERO) / len(ratings)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if ratings else None

    if group_by == "total":
        rated = [r.rating for r in matches if r.rating is not None]
        rows = [{"reviews": len(matches), "rated_reviews": len(rated), "average_rating": average(rated)}] if matches else []
    elif group_by == "month":
        months: dict[str, list[ds.Review]] = defaultdict(list)
        for r in matches:
            months[r.published_at.strftime("%Y-%m")].append(r)
        rows = []
        for month in sorted(months):
            rated = [r.rating for r in months[month] if r.rating is not None]
            rows.append({"month": month, "reviews": len(months[month]), "rated_reviews": len(rated), "average_rating": average(rated)})
    else:
        matches.sort(key=lambda r: r.published_at, reverse=True)
        rows = [{"source": r.source, "published_at": r.published_at.isoformat(), "rating": r.rating, "text": r.text}
                for r in matches]
    truncated = len(rows) > _MAX_ROWS
    data = rows[:_MAX_ROWS]
    if not data:
        return _failure("NO_DATA", "No matching reviews were recorded in the requested period.", {**fail_meta, "row_count": 0})

    success_meta = _required_server_meta(server_meta)
    definitions = {
        "review_match_v1": "Case-insensitive literal substring match against review.text",
        "review_date_v1": "Date range applies to review.published_at in restaurant-local time",
    }
    caveats = success_meta["caveats"]
    caveats.append("Reviews with NULL published_at are excluded because they cannot be placed in the requested period.")
    caveats.append("Review rows are ordered newest first; monthly rows are ordered oldest first.")
    if group_by in ("month", "total"):
        definitions["rating_v1"] = "Average of non-NULL review.rating values, rounded to 2 decimals; rated_reviews is the denominator"
    if truncated:
        caveats.append(f"Results are limited to {_MAX_ROWS} rows.")
    return _response(data=data, meta={
        **_meta(start_date, ds.TIMEZONE, server_meta=success_meta),
        "period_end": end_date.isoformat(),
        "source_filter": source,
        "keyword": keyword,
        "group_by": group_by,
        "definitions": definitions,
        "row_count": len(data),
    })


# ------------------------------------------------ 7. customer_personas ----

def customer_personas(
    session: Any,
    restaurant_id: UUID | str,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _scope(restaurant_id)
    personas = sorted(ds.PERSONAS, key=lambda p: p.name)[:_MAX_ROWS]
    if not personas:
        return _failure("NO_DATA", "No customer personas are recorded for this restaurant.", _meta(None, None, server_meta=server_meta))
    success_meta = _required_server_meta(server_meta)
    success_meta["caveats"].append(
        "Persona sizes are stored estimates; they are not linked to individual customer records by this query."
    )
    data = [{"name": p.name, "description": p.description, "estimated_size": p.estimated_size,
             "generated_at": p.generated_at.isoformat()} for p in personas]
    return _response(data=data, meta={**_meta(None, None, server_meta=success_meta), "row_count": len(data)})


# ----------------------------------------------- 8. hours_and_closures ----

def hours_and_closures(
    session: Any,
    restaurant_id: UUID | str,
    date: Date | str | None = None,
    *,
    weekday_number: Callable[[Date], int] | None = None,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _scope(restaurant_id)
    query_date = None
    weekday_value = None
    if date is not None:
        try:
            query_date = _parse_summary_date(date, "date")
        except QueryInputError as exc:
            return _failure("BAD_INPUT", str(exc), _meta(None, None, server_meta=server_meta))
        if weekday_number is None:
            raise QueryPolicyNotConfigured("Opening-hours weekday numbering has not been configured")
        weekday_value = weekday_number(query_date)
        if isinstance(weekday_value, bool) or not isinstance(weekday_value, int) or not 0 <= weekday_value <= 6:
            raise QueryPolicyNotConfigured("weekday_number must map the requested date to an integer from 0 through 6")

    hours = [h for h in ds.OPENING_HOURS if weekday_value is None or h.weekday == weekday_value]
    hours.sort(key=lambda h: (h.weekday, h.service, h.open_time))
    closures = [c for c in ds.CLOSURES if query_date is None or c.start_date <= query_date <= c.end_date]
    closures.sort(key=lambda c: (c.start_date, c.end_date))

    selected_hours, selected_closures = [], []
    for index in range(max(len(hours), len(closures))):
        if index < len(hours) and len(selected_hours) + len(selected_closures) < _MAX_ROWS:
            selected_hours.append(hours[index])
        if index < len(closures) and len(selected_hours) + len(selected_closures) < _MAX_ROWS:
            selected_closures.append(closures[index])
        if len(selected_hours) + len(selected_closures) >= _MAX_ROWS:
            break
    truncated = len(hours) > len(selected_hours) or len(closures) > len(selected_closures)

    opening_hours = []
    for h in selected_hours:
        row = {"weekday": h.weekday, "service": h.service, "open_time": h.open_time.isoformat(),
               "close_time": h.close_time.isoformat()}
        if query_date is not None:
            row["weekday_name"] = query_date.strftime("%A")
        opening_hours.append(row)
    closure_rows = [{"start_date": c.start_date.isoformat(), "end_date": c.end_date.isoformat(), "reason": c.reason}
                    for c in selected_closures]
    # Same rule as memory/queries.py: a dated weekday with no hours is "closed by schedule"
    # when other weekdays have hours; NO_DATA only if no hours are recorded at all.
    closed_by_schedule = query_date is not None and not hours and not closures and bool(ds.OPENING_HOURS)
    if not opening_hours and not closure_rows and not closed_by_schedule:
        meta = _meta(query_date, ds.TIMEZONE, server_meta=server_meta)
        if query_date is not None:
            meta["period_end"] = query_date.isoformat()
        meta["row_count"] = 0
        message = ("No opening hours are recorded for this restaurant." if query_date is not None
                   else "No opening hours or closures are recorded for the requested scope.")
        return _failure("NO_DATA", message, meta)

    success_meta = _required_server_meta(server_meta)
    caveats = success_meta["caveats"]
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
    if truncated:
        caveats.append(
            f"Combined opening-hours and closure records are limited to {_MAX_ROWS}; "
            "when both are present, records are selected alternately in each query's existing order."
        )
    data: dict[str, Any] = {
        "date": query_date.isoformat() if query_date is not None else None,
        "opening_hours": opening_hours,
        "closures": closure_rows,
    }
    if query_date is not None:
        data["weekday_name"] = query_date.strftime("%A")
        data["has_scheduled_hours"] = bool(opening_hours)
        data["is_closed_by_recorded_closure"] = bool(closure_rows)
    return _response(data=[data], meta={
        **_meta(query_date, ds.TIMEZONE, server_meta=success_meta),
        **({"period_end": query_date.isoformat()} if query_date is not None else {}),
        "definitions": {
            "weekday_v1": "Caller-supplied mapping from the requested date to opening_hours.weekday; raw codes are returned when no date is supplied",
            "closure_v1": "A closure applies when start_date <= date <= end_date",
            "has_scheduled_hours_v1": "True if any opening_hours row exists for the date's weekday; false when other weekdays have hours but this one has none (closed by schedule)",
        },
        "row_count": len(opening_hours) + len(closure_rows),
    })


# ------------------------------------------------------ 9. menu_lookup ----

def menu_lookup(
    session: Any,
    restaurant_id: UUID | str,
    search: str,
    category: str | None = None,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _scope(restaurant_id)
    if not isinstance(search, str) or not search.strip():
        return _failure("BAD_INPUT", "search must be a non-empty string", _meta(None, None, server_meta=server_meta))
    if category is not None and (not isinstance(category, str) or not category.strip()):
        return _failure("BAD_INPUT", "category must be a non-empty string when provided", _meta(None, None, server_meta=server_meta))
    order = {c.name: c.sort_order for c in ds.CATEGORIES}
    items = [m for m in ds.MENU if search.lower() in m.name.lower()
             and (category is None or m.category.lower() == category.lower())]
    items.sort(key=lambda m: (order[m.category], m.name))
    truncated = len(items) > _MAX_ROWS
    items = items[:_MAX_ROWS]
    meta_extra = {"search": search, "category_filter": category}
    if not items:
        return _failure("NO_DATA", "No menu items match the search.", {**_meta(None, None, server_meta=server_meta), **meta_extra, "row_count": 0})
    success_meta = _required_server_meta(server_meta)
    caveats = success_meta["caveats"]
    caveats.append("Search matches a literal, case-insensitive substring of menu_item.name; category matching is exact and case-insensitive.")
    caveats.append("Inactive and out-of-stock items are included and identified by their stored flags.")
    caveats.append("current_price is the current loaded menu value; historical prices are not queried.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_ROWS} rows, ordered by category sort order then item name.")
    data = [{
        "name": m.name, "category": m.category, "description": m.description, "current_price": m.current_price,
        "is_active": m.is_active, "is_out_of_stock": m.is_out_of_stock,
        "available_on": list(m.available_on) if m.available_on is not None else None,
        "is_alcohol": m.is_alcohol, "is_popular": m.is_popular, "is_upsell": m.is_upsell,
    } for m in items]
    return _response(data=data, meta={**_meta(None, None, server_meta=success_meta), **meta_extra, "row_count": len(data)})


# ----------------------------------------------- 10. menu_price_history ----

def menu_price_history(
    session: Any,
    restaurant_id: UUID | str,
    item_search: str | None = None,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _scope(restaurant_id)
    if item_search is not None and (not isinstance(item_search, str) or not item_search.strip()):
        return _failure("BAD_INPUT", "item_search must be a non-empty string", _meta(None, None, server_meta=server_meta))
    if item_search is not None:
        ids = {v.menu_item_id for v in ds.MENU_VERSIONS if fold_text(item_search.strip()) in fold_text(v.name)}
    else:  # only items that changed
        counts: dict[UUID, int] = defaultdict(int)
        for v in ds.MENU_VERSIONS:
            counts[v.menu_item_id] += 1
        ids = {item_id for item_id, n in counts.items() if n > 1}
    versions = sorted((v for v in ds.MENU_VERSIONS if v.menu_item_id in ids),
                      key=lambda v: (str(v.menu_item_id), v.effective_from))
    truncated = len(versions) > _MAX_ROWS
    versions = versions[:_MAX_ROWS]
    if not versions:
        return _failure("NO_DATA", "No menu item versions match the search.",
                        {**_meta(None, None, server_meta=server_meta), "item_search": item_search, "row_count": 0})
    success_meta = _required_server_meta(server_meta)
    caveats = success_meta["caveats"]
    caveats.append("Search identifies items by a literal, case-insensitive substring of any stored menu_item_version.name; all versions for matching item IDs are returned.")
    caveats.append("effective_from marks a stored version start; the project does not establish that every version row represents a price-only change.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_ROWS} version rows, ordered by menu_item_id and effective_from.")
    data = [{"menu_item_id": str(v.menu_item_id), "name": v.name, "price": v.price,
             "effective_from": v.effective_from.isoformat(),
             "effective_to": v.effective_to.isoformat() if v.effective_to else None} for v in versions]
    tracked_since = min(v.effective_from for v in ds.MENU_VERSIONS)
    return _response(data=data, meta={**_meta(None, None, server_meta=success_meta), "item_search": item_search,
                                      "tracked_since": tracked_since.isoformat(), "row_count": len(data)})


# -------------------------------------------------- 11. restaurant_facts ----

def restaurant_facts(
    session: Any,
    restaurant_id: UUID | str,
    search: str | None = None,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _scope(restaurant_id)
    if search is not None and (not isinstance(search, str) or not search.strip()):
        return _failure("BAD_INPUT", "search must be a non-empty string when provided", _meta(None, None, server_meta=server_meta))
    needle = search.lower() if search else None
    facts = sorted((f for f in ds.FACTS if f.is_caller_safe
                    and (needle is None or needle in f.key.lower() or needle in f.value.lower())), key=lambda f: f.key)
    truncated = len(facts) > _MAX_ROWS
    facts = facts[:_MAX_ROWS]
    if not facts:
        return _failure("NO_DATA", "No caller-safe facts match the search.",
                        {**_meta(None, None, server_meta=server_meta), "search": search, "row_count": 0})
    success_meta = _required_server_meta(server_meta)
    caveats = success_meta["caveats"]
    caveats.append("Only restaurant_fact rows explicitly marked is_caller_safe are returned; linked owner-note text is not included.")
    caveats.append("Search is a literal, case-insensitive substring match against fact key or value.")
    if truncated:
        caveats.append(f"Results are limited to {_MAX_ROWS} facts, ordered by key.")
    data = [{"key": f.key, "value": f.value, "source": f.source} for f in facts]
    return _response(data=data, meta={**_meta(None, None, server_meta=success_meta), "search": search,
                                      "row_count": len(data)})


# ----------------------------------------------------- 12. data_coverage ----

def staff_list(
    session: Any,
    restaurant_id: UUID | str,
    group_by: str = "role",
    *,
    include_inactive: bool = False,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _scope(restaurant_id)
    if group_by not in ("role", "position", "none"):
        return _failure("BAD_INPUT", "group_by must be role, position, or none", _meta(None, None, server_meta=server_meta))
    if not isinstance(include_inactive, bool):
        return _failure("BAD_INPUT", "include_inactive must be a boolean", _meta(None, None, server_meta=server_meta))
    staff = [m for m in ds.STAFF if include_inactive or m.is_active]
    if group_by == "none":
        data = [{"name": m.name, "role": m.role, "position": m.position, "is_active": m.is_active}
                for m in sorted(staff, key=lambda m: m.name)]
    else:
        counts: dict[Any, int] = defaultdict(int)
        for m in staff:
            counts[getattr(m, group_by)] += 1
        data = [{group_by: key, "staff": n} for key, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0] or ""))]
    if not data:
        return _failure("NO_DATA", "No staff are recorded.", {**_meta(None, None, server_meta=server_meta), "row_count": 0})
    success_meta = _required_server_meta(server_meta)
    return _response(data=data, meta={
        **_meta(None, None, server_meta=success_meta),
        "group_by": group_by,
        "include_inactive": include_inactive,
        "total_staff": len(staff),
        "row_count": len(data),
    })


def data_coverage(
    session: Any,
    restaurant_id: UUID | str,
    *,
    server_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    _scope(restaurant_id)

    def iso(value: datetime | None) -> str | None:
        return value.isoformat() if value is not None else None

    sources = []
    for src in sorted(ds.DATA_SOURCES, key=lambda s: s["name"])[:_MAX_ROWS]:
        runs = [{**run, **{k: iso(run[k]) for k in ("started_at", "finished_at", "range_from", "range_to")}}
                for run in sorted(src["runs"], key=lambda r: r["started_at"], reverse=True)]
        sources.append({"type": src["type"], "name": src["name"], "runs": runs})
    success_meta = _required_server_meta(server_meta)
    success_meta["caveats"].append(
        "This is a record of configured sources, ingestion runs, and raw imports; it does not establish complete date coverage or successful ingestion."
    )
    return _response(data=sources, meta={
        **_meta(None, None, server_meta=success_meta),
        "definitions": {
            "raw_import_counts_v1": "Count of raw_import rows grouped by ingestion run and entity",
            "ingestion_ranges_v1": "Stored ingestion_run.range_from and range_to values; they do not establish complete date coverage",
        },
        "row_count": len(sources),
    })
