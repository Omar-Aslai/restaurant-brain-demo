"""Turns a tool result into what the chat screen draws (frontend/public/js/render.js).

The screen draws `data` according to `view`:
  - "hours": rows of {hour, orders, net_sales}  (get_sales_by_hour already matches)
  - "coverage": rows of {label, range, ok, stale}
  - "table": any rows; `columns` picks and labels them ({key, label, num, money})
Everything else here is just choosing readable columns.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .contracts import AnswerMeta

Columns = list[dict[str, Any]]


def _col(key: str, label: str, *, num: bool = False, money: bool = False, strong: bool = False) -> dict[str, Any]:
    return {"key": key, "label": label, "num": num or money, "money": money, "strong": strong}


def month_day(d: date) -> str:
    return f"{d:%b} {d.day}"          # "Nov 24" (portable; %-d fails on Windows)


def weekday_month_day(d: date) -> str:
    return f"{d:%a}, {d:%b} {d.day}"  # "Tue, Nov 24"


def _short_date(value: str | None) -> str:
    if not value:
        return ""
    try:
        return weekday_month_day(date.fromisoformat(value[:10]))
    except ValueError:
        return value


def _hhmm(value: str) -> str:
    try:
        t = datetime.strptime(value[:5], "%H:%M")
    except ValueError:
        return value
    hour = t.hour % 12 or 12
    return f"{hour} {t:%p}" if t.minute == 0 else f"{hour}:{t:%M} {t:%p}"


_ISO_WEEKDAYS = {1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday", 7: "Sunday"}


def table_for(name: str, call_input: dict[str, Any], data: Any) -> tuple[str | None, list[dict[str, Any]] | None, Columns | None]:
    """Returns (view, rows, columns) for the chat screen, or (None, None, None) if there is nothing to draw."""
    if not data:
        return None, None, None
    rows = data if isinstance(data, list) else [data]

    if name == "get_sales_by_hour":
        return "hours", sorted(rows, key=lambda r: r["hour"]), None

    if name == "sales_summary":
        group_by = call_input.get("group_by")
        compare = any("period" in r and r["period"] == "previous" for r in rows)
        out = []
        for r in rows:
            g = r.get("group_value")
            label = (
                "Total" if group_by is None
                else _short_date(g) if group_by == "day"
                else f"Week of {_short_date(g)}" if group_by == "week"
                else _ISO_WEEKDAYS.get(g, str(g)) if group_by == "weekday"
                else (g or "Not recorded").replace("_", " ")
            )
            out.append({"period": r.get("period"), "group": label, "orders": r["orders"], "net_sales": r["net_sales"],
                        "tips": r.get("tips"), "average_order_value": r.get("average_order_value")})
        cols = ([_col("period", "Period")] if compare else []) + [
            _col("group", "Day" if group_by in ("day", "weekday") else "Group" if group_by else "", strong=True),
            _col("orders", "Orders", num=True), _col("net_sales", "Net sales", money=True),
            _col("average_order_value", "Avg order", money=True), _col("tips", "Tips", money=True)]
        return "table", out, cols

    if name == "item_sales":
        out = [{"item": r["item_name_at_sale"], "quantity": r["quantity"], "revenue": r["revenue"],
                **({"previous_quantity": r["previous_quantity"]} if "previous_quantity" in r else {})} for r in rows]
        cols = [_col("item", "Item", strong=True), _col("quantity", "Sold", num=True), _col("revenue", "Revenue", money=True)]
        if out and "previous_quantity" in out[0]:
            cols.append(_col("previous_quantity", "Previous", num=True))
        return "table", out, cols

    if name == "promotion_performance":
        return "table", rows, [_col("code", "Code", strong=True), _col("title", "Promotion"),
                               _col("orders", "Orders", num=True), _col("linked_order_net", "Net sales", money=True)]

    if name == "staff_hours":
        if call_input.get("group_by") == "day":
            out = [{**r, "day": _short_date(r["day"])} for r in rows]
            return "table", out, [_col("day", "Day", strong=True), _col("shifts", "Shifts", num=True),
                                  _col("regular_hours", "Regular hrs", num=True), _col("overtime_hours", "Overtime hrs", num=True),
                                  _col("orders", "Orders", num=True), _col("net_sales", "Net sales", money=True)]
        return "table", rows, [_col("staff_name", "Staff", strong=True), _col("shifts", "Shifts", num=True),
                               _col("regular_hours", "Regular hrs", num=True), _col("overtime_hours", "Overtime hrs", num=True)]

    if name == "staff_list":
        group_by = call_input.get("group_by") or "role"
        if group_by == "none":
            return "table", rows, [_col("name", "Name", strong=True), _col("role", "Role"), _col("position", "Position")]
        out = [{"group": (r.get(group_by) or "Not recorded").title(), "staff": r["staff"]} for r in rows]
        return "table", out, [_col("group", group_by.title(), strong=True), _col("staff", "Staff", num=True)]

    if name == "review_summary":
        if call_input.get("group_by") == "total":
            return "table", rows, [_col("reviews", "Reviews", num=True), _col("average_rating", "Avg rating", num=True)]
        if call_input.get("group_by") == "month":
            return "table", rows, [_col("month", "Month", strong=True), _col("reviews", "Reviews", num=True),
                                   _col("average_rating", "Avg rating", num=True)]
        out = [{**r, "published": _short_date(r.get("published_at"))} for r in rows]
        return "table", out, [_col("published", "Date"), _col("source", "Source"), _col("rating", "Rating", num=True),
                              _col("text", "Review")]

    if name == "customer_personas":
        return "table", rows, [_col("name", "Group", strong=True), _col("estimated_size", "Est. size", num=True),
                               _col("description", "Description")]

    if name == "hours_and_closures":
        return _hours_table(rows[0])

    if name == "menu_lookup":
        out = [{"name": r["name"], "category": r["category"], "price": r["current_price"],
                "status": "Not on menu" if not r["is_active"] else "Out of stock" if r["is_out_of_stock"] else "Available"}
               for r in rows]
        return "table", out, [_col("name", "Item", strong=True), _col("category", "Category"),
                              _col("price", "Price", money=True), _col("status", "Status")]

    if name == "menu_price_history":
        out = [{"name": r["name"], "price": r["price"], "from": _short_date(r["effective_from"]),
                "to": _short_date(r["effective_to"]) or "Now"} for r in rows]
        return "table", out, [_col("name", "Item", strong=True), _col("price", "Price", money=True),
                              _col("from", "From"), _col("to", "To")]

    if name == "restaurant_facts":
        return "table", [{"fact": r["key"].replace("_", " ").capitalize(), "value": r["value"]} for r in rows], \
            [_col("fact", "Topic", strong=True), _col("value", "Details")]

    if name == "data_coverage":
        out = []
        for src in rows:
            finished = [r["finished_at"] for r in src.get("runs", []) if r.get("finished_at")]
            out.append({"label": src["name"], "ok": bool(finished),
                        "range": f"Last updated {_short_date(max(finished))}" if finished else "Not collected yet"})
        return "coverage", out, None

    return "table", rows, None


def _period_is_over(meta: dict[str, Any]) -> bool:
    """True when the period ended before the day the data runs to, in the restaurant's time zone.

    A finished period was loaded in full (coverage checks that), so the freshness of today's
    load says nothing about it and no out-of-date warning is shown.
    """
    end, as_of, zone = meta.get("period_end"), meta.get("data_as_of"), meta.get("timezone")
    if not (end and as_of and zone):
        return False
    try:
        as_of_day = datetime.fromisoformat(as_of.replace("Z", "+00:00")).astimezone(ZoneInfo(zone)).date()
        return date.fromisoformat(end) < as_of_day
    except (ValueError, KeyError):
        return False


def meta_for(result: dict[str, Any], server_caveats: list[str] | None = None, *,
             loaded_by_day: bool = False) -> AnswerMeta | None:
    """The small print under an answer: period, source, 'data as of', stale flag.

    `loaded_by_day`: the answer comes only from data loaded one whole day at a time (orders,
    shifts), so a period that is already over was loaded in full and needs no stale warning.
    """
    meta = result.get("meta") or {}
    if not meta:
        return None
    start, end = meta.get("period_start"), meta.get("period_end")
    period = ""
    if start and end:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
        period = weekday_month_day(s) if s == e else f"{month_day(s)} to {month_day(e)}"
        cs, ce = meta.get("comparison_period_start"), meta.get("comparison_period_end")
        if cs and ce:
            period += f" vs {month_day(date.fromisoformat(cs))} to {month_day(date.fromisoformat(ce))}"
    as_of = ""
    if meta.get("data_as_of"):
        try:
            as_of = month_day(datetime.fromisoformat(meta["data_as_of"].replace("Z", "+00:00")))
        except ValueError:
            as_of = meta["data_as_of"]
    notes = [c for c in (meta.get("caveats") or []) if c in (server_caveats or []) or "removed" in c]
    return AnswerMeta(
        period=period,
        source=meta.get("source", ""),
        as_of=as_of,
        stale="This data may be out of date."
        if meta.get("is_stale") and not (loaded_by_day and _period_is_over(meta)) else False,
        note="; ".join(notes) or None,
    )


# The opening_hours weekday code -> name, built from the same policy the executor uses
# to turn a date into a code (policies.weekday_number), so the two can never disagree.
_REF_MONDAY = date(2024, 1, 1)  # any Monday
_DAY_ORDER = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _weekday_names() -> dict[int, str]:
    from .policies import weekday_number
    return {weekday_number(_REF_MONDAY + timedelta(days=i)): _DAY_ORDER[i] for i in range(7)}


def _hours_table(block: dict[str, Any]) -> tuple[str, list[dict[str, Any]], Columns]:
    """Opening hours as one row per day the owner would recognise.

    - Day names instead of raw weekday codes.
    - One row per day: dine-in's hours, plus any service (pickup, delivery) that differs.
    - For the full week, days with no hours rows show as "Closed", so "are we open on
      Mondays?" can be read straight off the table.
    - Recorded closures (holidays) follow as their own rows.
    """
    names = _weekday_names()
    by_day: dict[str, list[dict[str, Any]]] = {}
    for h in block.get("opening_hours", []):
        day = h.get("weekday_name") or names.get(h["weekday"], f"Day {h['weekday']}")
        by_day.setdefault(day, []).append(h)

    def span(h: dict[str, Any]) -> str:
        return f"{_hhmm(h['open_time'])} to {_hhmm(h['close_time'])}"

    def service(h: dict[str, Any]) -> str:
        return h["service"].replace("_", " ")

    full_week = not block.get("date")
    days = _DAY_ORDER if full_week else list(by_day)
    out: list[dict[str, Any]] = []
    for day in days:
        hs = by_day.get(day)
        if not hs:
            if full_week:
                out.append({"day": day, "hours": "Closed", "highlight": True})
            continue
        spans = {span(h) for h in hs}
        if len(spans) == 1:
            out.append({"day": day, "hours": spans.pop()})
        else:
            # Lead with dine-in's hours (or the most common span), then only the services that differ:
            # "11 AM to 9 PM (delivery 11:30 AM to 8:30 PM)".
            main = next((span(h) for h in hs if h["service"] == "dine_in"), None) \
                or max(spans, key=lambda x: sum(span(h) == x for h in hs))
            odd = sorted((h for h in hs if span(h) != main), key=lambda h: h["service"])
            out.append({"day": day, "hours": f"{main} (" + ", ".join(f"{service(h)} {span(h)}" for h in odd) + ")"})

    for c in block.get("closures", []):
        when = _short_date(c["start_date"]) + ("" if c["start_date"] == c["end_date"] else f" to {_short_date(c['end_date'])}")
        out.append({"day": when, "hours": "Closed" + (f" ({c['reason']})" if c.get("reason") else "")})

    if not out and block.get("date"):
        out = [{"day": _short_date(block["date"]), "hours": "Closed, no hours scheduled", "highlight": True}]
    return "table", out, [_col("day", "Day", strong=True), _col("hours", "Hours")]
