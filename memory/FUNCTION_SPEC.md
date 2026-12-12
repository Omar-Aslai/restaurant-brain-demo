# Brain Query Functions — Revised Function Specification

**Version:** 0.1 implementation-aligned revision
**Status:** Proposed specification for review. It documents the current query behavior and separates it from server/tool responsibilities. The tool definitions are proposals only; this document does not register tools.

This document consolidates the original eight-page Function Spec format and the current implementation in `memory/queries.py`, its unit and PostgreSQL integration tests, the confirmed sales rules, and the decisions recorded during implementation. No separate complete 12-function spec was present in the repository before this document was saved. The original spec remains authoritative for its explicit shared contract and access restrictions.

## 1. Shared contract

### 1.1 Read-only queries and trusted context

All query functions accept an injected SQLAlchemy session and execute read-only queries. They do not create an engine, load environment variables, or commit transactions.

`restaurant_id` is an internal required scope value derived from trusted server/request context. **It must never be supplied by Claude as a tool argument.** The server supplies the session, restaurant scope, `server_meta`, and internal callbacks such as `coverage_check` or `weekday_number`.

**Access:** `get_sales_by_hour` is restricted to **owner and `platform_internal`**, not the phone agent. `staff_hours` includes staff names and is owner-only. The query functions themselves do not authorize callers. The server/tool registration layer must enforce these restrictions and return `NOT_ALLOWED` when access is denied.

### 1.2 Response envelope and metadata

Success:

```json
{"ok":true,"data":[],"meta":{"row_count":0}}
```

Failure:

```json
{"ok":false,"error":{"code":"NO_DATA","message":"..."},"meta":{}}
```

Every successful query response requires server-supplied metadata:

- `source`: nonempty string describing the source used.
- `data_as_of`: ISO 8601 timestamp with timezone offset.
- `is_stale`: boolean. Staleness is metadata, not an error.
- `caveats`: list of strings.

The function adds metadata it can determine, such as the requested local period, timezone, definitions, filters, grouping, comparison bounds, row count, and truncation caveats. It must not fabricate server-owned values. Failure responses may contain partial metadata.

Query-layer money values are Python `Decimal`. The **server-side** response formatter must represent money as USD with exactly two decimal places and follow the tool transport's numeric-money contract, without converting through binary float. The wrapper must also serialize UUIDs and date/datetime values into the response format accepted by the caller.

### 1.3 Six standard error codes

The shared standard error vocabulary remains exactly:

| Code | Meaning | Current implementation boundary |
|---|---|---|
| `NO_DATA` | No matching records are available. | Returned by applicable query functions. `data_coverage` returns an empty successful list when there are no sources. |
| `OUT_OF_COVERAGE` | Requested period contains dates not covered by qualifying ingestion. | Returned only when an injected coverage evaluator reports `OUT_OF_COVERAGE`. |
| `NOT_COLLECTED` | The requested data has not been collected. | Not returned by the query layer. The server must distinguish this from `NO_DATA` using authoritative collection state. |
| `BAD_INPUT` | Invalid supported input. | Returned for many invalid arguments. Invalid UUIDs/timezones can instead raise `QueryInputError`. |
| `NOT_ALLOWED` | Caller is not authorized for the function or data. | Not returned by the query layer. Server authorization must enforce access rules and return it. |
| `TIMEOUT` | Function exceeded its execution time budget. | Not implemented in the query layer. The server/tool runtime must enforce the original **three-second timeout** and return it. |

The query layer may raise `QueryInputError`, `RestaurantNotFound`, `QueryMetadataNotConfigured`, `QueryPolicyNotConfigured`, `CoveragePolicyUnresolved`, or `TypeError`. A server wrapper must map applicable raised conditions to the six standard response codes. These exception names are not additional tool-facing error codes.

### 1.4 Dates, limits, and serialization

Dates use `YYYY-MM-DD` restaurant-local calendar dates. Date ranges are inclusive. Date/time filtering converts restaurant-local day boundaries to UTC and queries a half-open UTC interval, respecting daylight-saving changes.

Most functions return at most 20 rows. `item_sales` defaults to 20 and permits 1–200. `sales_summary` comparison returns at most 20 combined rows (10 per period). `hours_and_closures` caps the combined hour and closure records at 20. `data_coverage` caps source rows at 20; nested runs and import counts are not separately capped.

### 1.5 Coverage evaluator contract and dependency

Coverage is injected as `coverage_check(session, restaurant_uuid, start_utc, end_utc)`, returning `CoverageStatus.COVERED`, `OUT_OF_COVERAGE`, or `UNKNOWN`. The evaluator must:

1. Check the **entire** requested local-date period represented by the UTC half-open interval.
2. Return `COVERED` only when every date has at least one successful ingestion run for all data source/entity combinations needed by that query.
3. Treat overlapping successful runs as existence evidence only. They must not duplicate query rows or count a date more than once.
4. Treat dates with failed runs only as uncovered; any requested period containing an uncovered date returns `OUT_OF_COVERAGE`.
5. Preserve `UNKNOWN` when coverage cannot be determined; never report it as zero sales or as known uncovered.

The evaluator lives on the server (`backend/app/policies.py`) and reads the POS loader's run log: `ingestion_run.status` is `running`, `success` or `failed`; orders and shifts runs cover `[range_from, range_to)` of one local day; menu, hours, staff and reviews runs are snapshots. A finished day is covered when one successful run of every entity the function needs loaded all of it; today is covered once a successful run loaded it from midnight (`data_as_of` and `is_stale` say how far); future dates are never covered. Entities per function: sales functions → orders; `staff_hours` → shifts and orders; `review_summary` → reviews; `hours_and_closures` → hours; menu functions → menu; `staff_list` → staff. `data_coverage` reports recorded inventory only.

### 1.6 Examples

**Every example response below is synthetic and illustrative.** Values do not represent real restaurants, orders, customers, reviews, or employees. Numeric money examples illustrate USD with two decimal places; query functions return `Decimal` objects before server serialization.

## 2. Function 1 — `get_sales_by_hour`

**Purpose:** Count eligible orders and summarize paid-minus-refunded sales by restaurant-local order hour. **Access:** owner and `platform_internal`; not the phone agent.

**Python signature**

```python
get_sales_by_hour(session: Session, restaurant_id: UUID | str, date: Date | str, *, coverage_check: CoverageCheck | None = None, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `restaurant` (timezone), `sales_order`.

**Inputs:** Required local calendar `date` in `YYYY-MM-DD` form.

**Business rules:** Include `Charged`, `Partial Charged` (a split bill partly paid; its paid parts count, as in the POS), `Partial Void`, `Refund`, and `Partial Refund`. Exclude `Sent to Kitchen`, `Payment Declined`, `Cancelled`, and `Void`. Net sales follows the POS dashboard's **Net Sales**: each order's `sales_order.net` = gross − discounts − refunds, before tax, tip and fees, so partial voids and partial refunds contribute only what remains and a full refund remains an included order with zero net sales. The implemented calculation is `sum(sales_order.net)`. A NULL `net` remains unknown, not zero; the affected hour's `net_sales` is null. An order belongs to the local day it was **paid** (`paid_at`) and to the local hour it was **created** (`ordered_at`), exactly as the POS's hourly Sales Trend. Omit zero-order hours and sort by orders descending then hour ascending. Busiest hour means highest order count. Metadata names the date's `weekday`.

**Output row:** `hour` integer; `orders` integer; `net_sales` Decimal/null (a refund made on a later day is not taken off any hour; the POS's hourly report shows orders and gross only, and those match). Metadata includes period, timezone, status and metric definitions, row count, and server metadata.

**Limit:** 20 rows.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`, or `OUT_OF_COVERAGE` as applicable. Missing/unknown coverage, invalid scope/timezone, missing restaurant/metadata, unauthorized access, and timeout follow §§1.3–1.5; the server maps them to standard responses.

**Proposed Claude tool definition** (server supplies session, restaurant scope, authorization, coverage, and metadata):

```json
{"name":"get_sales_by_hour","description":"Summarize eligible orders and net sales by local hour for a date.","input_schema":{"type":"object","properties":{"date":{"type":"string","format":"date"}},"required":["date"],"additionalProperties":false}}
```

**Example request:** `{"date":"2026-05-14"}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"hour":18,"orders":3,"net_sales":72.50}],"meta":{"period_start":"2026-05-14","period_end":"2026-05-14","timezone":"America/Los_Angeles","source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":[],"definitions":{"orders_v1":"Includes Charged, Partial Void, Refund, and Partial Refund; excludes Sent to Kitchen, Payment Declined, Cancelled, and Void.","net_sales_v1":"Amount paid minus amount refunded when both are recorded","busiest_v1":"Ranked by order count"},"row_count":1}}
```

## 3. Function 2 — `sales_summary`

**Purpose:** Summarize eligible order counts and net sales over an inclusive local-date range, with optional grouping and prior-period comparison.

**Python signature**

```python
sales_summary(session: Session, restaurant_id: UUID | str, start: Date | str, end: Date | str, *, group_by: str | None = None, compare_previous: bool = False, coverage_check: CoverageCheck | None = None, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `restaurant`, `sales_order`.

**Inputs/defaults:** Required `start`, `end`; `group_by=None`; `compare_previous=False`. Group choices: `day`, `week`, `weekday`, `dining_option`.

**Business rules:** Uses the Function 1 status set and the POS's Sales Summary definitions; an order counts on the local day it was **paid** (`paid_at`), as POS does, so unpaid orders are never sales. NULL money makes the affected group's `net_sales` null. No grouping gives one total. `day` is local calendar day; `week` is ISO week starting Monday; `weekday` is ISO Monday=1 through Sunday=7; NULL dining option is retained as a group. Comparison uses the immediately preceding inclusive range of equal calendar-day length; both periods require independent coverage checks. Every row carries the POS's Sales Summary figures: `gross_sales`, `discounts`, `refunds` (refunded items at full price = gross − discounts − net), `net_sales`, `tax`, `tips` (all after refunds) and `average_order_value` = gross ÷ orders to the cent (the POS's definition). `orders` is the POS's **Total Orders** (one per order; the Sales Summary page's Transactions count a split card-and-cash bill twice). A refund made on a later day than its order was paid (table `order_refund`, migration 0004) counts on the day it was made, as POS does: that day's `refunds` rise and `net_sales`, `discounts`, `tax` and `tips` fall by its parts, with no extra order (2026-11-23 order paid in full, $10.00 + $1.03 tax refunded 2026-11-29). The SQL sums a ledger of paid orders (at `paid_at`) and later refunds (at `refunded_at`). Verified against POS for every day 2026-11-01 to 12-07: 33 days equal; 4 days (Nov 1, 7, 29, Dec 2) are 1–2 cents above the POS, each a day with a bill split by amount, which POS divides across the payments and rounds; our figures equal the bill.

**Output row:** `{group_value, weekday?, orders, gross_sales, discounts, refunds, net_sales, tax, tips, average_order_value}`; `weekday` (a name such as `Sunday`) is present for `day` and `weekday` groupings so the model never works it out. With comparison, each row also has `period` (`current` or `previous`). `group_value` is a local date string, ISO weekday integer, dining-option string/null, or null for ungrouped total. Metadata adds `period_start_weekday` and `period_end_weekday`. Dining options are the POS's order types: Dine In, Take Out, Pickup, Delivery, Scheduled.

**Limit:** 20 total rows; comparison allows up to 10 per period.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`, or `OUT_OF_COVERAGE`; other policy, restaurant, timezone, metadata, and timeout conditions follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"sales_summary","description":"Summarize eligible sales over a restaurant-local date range.","input_schema":{"type":"object","properties":{"start":{"type":"string","format":"date"},"end":{"type":"string","format":"date"},"group_by":{"type":"string","enum":["day","week","weekday","dining_option"]},"compare_previous":{"type":"boolean","default":false}},"required":["start","end"],"additionalProperties":false}}
```

**Example request:** `{"start":"2026-05-01","end":"2026-05-07","group_by":"day","compare_previous":true}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"period":"current","group_value":"2026-05-01","orders":4,"net_sales":120.00},{"period":"previous","group_value":"2026-04-24","orders":2,"net_sales":60.00}],"meta":{"period_start":"2026-05-01","period_end":"2026-05-07","comparison_period_start":"2026-04-24","comparison_period_end":"2026-04-30","timezone":"America/Los_Angeles","source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":[],"group_by":"day","row_count":2}}
```

## 4. Function 3 — `item_sales`

**Purpose:** Summarize sold item quantities and sale-time line revenue; does not allocate order-level refunds or voids to item lines.

**Python signature**

```python
item_sales(session: Session, restaurant_id: UUID | str, start: Date | str, end: Date | str, *, sort_by: str | None = None, direction: str | None = None, limit: int = 20, compare_previous: bool = False, coverage_check: CoverageCheck | None = None, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `restaurant`, `sales_order`, `order_item`, `menu_item` (same-restaurant menu link).

**Inputs/defaults:** Required dates; `sort_by=None` defaults to `revenue`; `direction=None` defaults to `desc`; `limit=20`; `compare_previous=False`; optional `item_search` (item name contains it, ignoring case and accents, so `pho` finds `Phở`) and optional `category` (exact current main category name, ignoring case and accents). **Supported sorting is quantity or revenue. Change sorting is not implemented.**

**Business rules:** Inclusive restaurant-local dates and the shared eligible status set. Group by menu item ID and sale-time item name; retain NULL menu IDs. Quantity is sum of `order_item.quantity`; revenue is sum of `order_item.unit_price × quantity`: the sale-time price without add-ons, before order discounts, which is the POS's item report (verified 2026-12-05: 84 of 85 items equal; the 85th is the same $5.50 that POS labels CUSTOM_ITEM). Orders count on the day they were paid. Comparison uses the immediately preceding equal-length date range and adds previous quantity/revenue. The source item report distinguishes parent menu items from modifiers and displays item quantities/prices, modifier amounts, taxes, and gross sales; parent-item gross and modifier revenue are separate at item level. The loader mapping from `order_item.line_total` to the report's gross-sales definition is unverified. Combining parent and modifier amounts without matching the source definitions could double-count. Order-level refunds and discounts are not allocated to item lines by this function.

**Output row:** `menu_item_id` string/null, `item_name_at_sale` string, `quantity` integer, `revenue` Decimal; comparison adds `previous_quantity` integer and `previous_revenue` Decimal.

**Limit:** 1–200; default 20.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`, `OUT_OF_COVERAGE`. `sort_by="change"` without comparison returns `BAD_INPUT`; with comparison it raises `QueryPolicyNotConfigured`. Other policy and metadata issues follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"item_sales","description":"Summarize item quantities and sale-time line revenue for a date range.","input_schema":{"type":"object","properties":{"start":{"type":"string","format":"date"},"end":{"type":"string","format":"date"},"sort_by":{"type":"string","enum":["quantity","revenue"],"default":"revenue"},"direction":{"type":"string","enum":["asc","desc"],"default":"desc"},"limit":{"type":"integer","minimum":1,"maximum":200,"default":20},"compare_previous":{"type":"boolean","default":false}},"required":["start","end"],"additionalProperties":false}}
```

**Example request:** `{"start":"2026-05-01","end":"2026-05-07","sort_by":"revenue","limit":20}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"menu_item_id":"00000000-0000-4000-8000-000000000001","item_name_at_sale":"Sample Bowl","quantity":5,"revenue":65.00}],"meta":{"period_start":"2026-05-01","period_end":"2026-05-07","timezone":"America/Los_Angeles","source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":[],"sort_by":"revenue","direction":"desc","row_count":1}}
```

## 5. Function 4 — `promotion_performance`

**Purpose:** Summarize eligible orders explicitly linked to promotions.

**Python signature**

```python
promotion_performance(session: Session, restaurant_id: UUID | str, start: Date | str, end: Date | str, *, code: str | None = None, coverage_check: CoverageCheck | None = None, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `restaurant`, `promotion`, `sales_order`.

**Inputs:** Required dates; optional exact `code`.

**Output row:** `promotion_id` string, `code` string/null, `title` string, `orders` integer, `linked_order_gross` Decimal, `linked_order_net` Decimal/null, `orders_with_discount_recorded` integer, `linked_order_discount_total` Decimal/null.

**Business rules/limitations:** Only eligible statuses and currently linked promotions, counted on the day the order was paid. Net is POS Net Sales (`sales_order.net`); a NULL net makes the group net null. Discount count/sum use recorded non-NULL `sales_order.discount`; discounts are not necessarily caused by the promotion. No promotion attribution, cost, or ROI is inferred. Current promotion code/title are returned; no order-time promotion-name snapshot is used.

**Limit:** 20 promotions, title then ID order.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`, `OUT_OF_COVERAGE`; other policy/metadata failures follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"promotion_performance","description":"Summarize eligible orders linked to promotions.","input_schema":{"type":"object","properties":{"start":{"type":"string","format":"date"},"end":{"type":"string","format":"date"},"code":{"type":"string","minLength":1}},"required":["start","end"],"additionalProperties":false}}
```

**Example request:** `{"start":"2026-05-01","end":"2026-05-31","code":"MAY-SPECIAL"}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"promotion_id":"00000000-0000-4000-8000-000000000002","code":"MAY-SPECIAL","title":"Sample promotion","orders":6,"linked_order_gross":180.00,"linked_order_net":150.00,"orders_with_discount_recorded":4,"linked_order_discount_total":20.00}],"meta":{"period_start":"2026-05-01","period_end":"2026-05-31","timezone":"America/Los_Angeles","source":"synthetic example","data_as_of":"2026-06-01T12:00:00+00:00","is_stale":false,"caveats":[],"row_count":1}}
```

## 6. Function 5 — `staff_hours`

**Purpose:** Summarize recorded shift hours by staff or local date. **Access:** owner-only; server must enforce before tool use.

**Python signature**

```python
staff_hours(session: Session, restaurant_id: UUID | str, start: Date | str, end: Date | str, group_by: str, *, coverage_check: CoverageCheck | None = None, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `restaurant`, `shift`, `staff_member`; day mode additionally reads `sales_order`.

**Inputs:** Required dates and `group_by` (`staff` or `day`).

**Output:** Staff rows: `staff_member_id` string, `staff_name` string, `shifts` integer, `regular_hours` Decimal/null, `overtime_hours` Decimal/null, `regular_hour_records` integer, `overtime_hour_records` integer. Day rows: `day` string, `shifts`, `regular_hours`, `overtime_hours`, the two hour-record counts, `orders` integer, `net_sales` Decimal/null.

**Business rules/limitations:** Shift date is restaurant-local `clock_in_at`; shifts are not split across dates. Hours are sums of stored `regular_hours` and `overtime_hours`; timestamps/breaks do not recalculate them. Day-mode shifts and sales are aggregated independently and aligned by date; sales are restaurant-wide and never attributed to staff. If a shift date has no sales row, output is zero orders and `0.00` net sales; a sales group with missing paid/refunded values has null net sales. Current staff names are used; no historical name snapshot exists. Coverage requires shifts for either grouping and sales orders additionally for day grouping.

**Limit:** 20 rows.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`, `OUT_OF_COVERAGE`. Owner access denial is `NOT_ALLOWED` at the server layer. Coverage and metadata errors follow §1.3.

**Proposed Claude tool definition (do not register until owner-only restriction is enforced):**

```json
{"name":"staff_hours","description":"Owner-only summary of recorded shift hours by staff or local day.","input_schema":{"type":"object","properties":{"start":{"type":"string","format":"date"},"end":{"type":"string","format":"date"},"group_by":{"type":"string","enum":["staff","day"]}},"required":["start","end","group_by"],"additionalProperties":false}}
```

**Example request:** `{"start":"2026-05-01","end":"2026-05-07","group_by":"staff"}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"staff_member_id":"00000000-0000-4000-8000-000000000003","staff_name":"Synthetic Staff","shifts":3,"regular_hours":21.00,"overtime_hours":1.50,"regular_hour_records":3,"overtime_hour_records":2}],"meta":{"period_start":"2026-05-01","period_end":"2026-05-07","timezone":"America/Los_Angeles","source":"synthetic example","data_as_of":"2026-05-08T12:00:00+00:00","is_stale":false,"caveats":[],"group_by":"staff","row_count":1}}
```

## 7. Function 6 — `review_summary`

**Purpose:** Search matching reviews or aggregate ratings by local month.

**Python signature**

```python
review_summary(session: Session, restaurant_id: UUID | str, start: Date | str, end: Date | str, source: str, keyword: str, group_by: str, *, coverage_check: CoverageCheck | None = None, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `restaurant`, `review`.

**Inputs:** Required dates; optional `source` (`google`, `yelp`, `pos`) and optional nonempty `keyword` (leave them out for every review); `group_by` (`none`, `month` or `total`, default `none`). `total` gives one count and average rating (rounded to 2 decimals) for the period.

**Output:** `none`: `source` string, local ISO `published_at`, `rating` Decimal/null, `text` string/null. `month`: `month` (`YYYY-MM`), `reviews` integer, `rated_reviews` integer, `average_rating` Decimal/null.

**Business rules/limitations:** Case-insensitive literal substring search in stored text; source and restaurant-local publication-date filter. NULL `published_at` rows are excluded. Monthly averages use non-NULL ratings; `rated_reviews` is the denominator. No sentiment, theme, customer identity, or causal inference. **Stored review text has not undergone verified contact-detail redaction.** The function returns raw stored text; safe exposure requires a confirmed policy and server enforcement. It is not verified that names, phone numbers, email addresses, or other contact details have been redacted.

**Limit:** 20 rows; raw reviews newest first; month aggregates oldest first.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`, `OUT_OF_COVERAGE`; coverage and metadata exceptions follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"review_summary","description":"Find matching stored reviews or summarize matching ratings by month.","input_schema":{"type":"object","properties":{"start":{"type":"string","format":"date"},"end":{"type":"string","format":"date"},"source":{"type":"string","enum":["google","yelp","pos"]},"keyword":{"type":"string","minLength":1},"group_by":{"type":"string","enum":["none","month"]}},"required":["start","end","source","keyword","group_by"],"additionalProperties":false}}
```

**Example request:** `{"start":"2026-05-01","end":"2026-05-31","source":"google","keyword":"service","group_by":"month"}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"month":"2026-05","reviews":4,"rated_reviews":3,"average_rating":4.33}],"meta":{"period_start":"2026-05-01","period_end":"2026-05-31","timezone":"America/Los_Angeles","source":"synthetic example","data_as_of":"2026-06-01T12:00:00+00:00","is_stale":false,"caveats":["Synthetic only; contact-detail redaction is unverified."],"source_filter":"google","keyword":"service","group_by":"month","row_count":1}}
```

## 8. Function 7 — `customer_personas`

**Purpose:** Return stored compiled persona estimates. Does not infer relationships to individual customers, sales, or reviews.

**Python signature**

```python
customer_personas(session: Session, restaurant_id: UUID | str, *, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Table:** `customer_persona`.

**Inputs:** No Claude-facing inputs.

**Output row:** `name` string, `description` string/null, `estimated_size` integer/null, `generated_at` ISO datetime string. `rule` is omitted.

**Limit:** 20 rows, persona name order.

**Errors:** Returns `NO_DATA`; invalid restaurant scope and missing metadata raise the §1.3 exceptions. No coverage callback is used.

**Proposed Claude tool definition:**

```json
{"name":"customer_personas","description":"Return stored customer persona estimates for the restaurant.","input_schema":{"type":"object","properties":{},"additionalProperties":false}}
```

**Example request:** `{}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"name":"Sample regulars","description":"Synthetic persona description","estimated_size":120,"generated_at":"2026-05-01T12:00:00+00:00"}],"meta":{"source":"synthetic example","data_as_of":"2026-05-02T12:00:00+00:00","is_stale":false,"caveats":[],"row_count":1}}
```

## 9. Function 8 — `hours_and_closures`

**Purpose:** Return recurring opening-hour rows and recorded date-range closures.

**Python signature**

```python
hours_and_closures(session: Session, restaurant_id: UUID | str, date: Date | str | None = None, *, weekday_number: Callable[[Date], int] | None = None, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `restaurant`, `opening_hours`, `closure`.

**Inputs/defaults:** Optional `date=None`. A dated query requires an internal `weekday_number` callback returning a weekday code 0–6 for that date. The weekday numbering is Monday=0 … Sunday=6: the loader stores the POS's MON…SUN that way and the server's `weekday_number` uses the same codes (a test keeps them in step).

**Output:** `data` is a one-element list with `{date: string | null, opening_hours: array, closures: array}`. A dated response also has `weekday_name` (for example `Monday`) and the `has_scheduled_hours` and `is_closed_by_recorded_closure` booleans. Opening-hours entries have `weekday` integer, `service`, `open_time`, `close_time`; dated entries also include `weekday_name`. Closure entries have `start_date`, `end_date`, nullable `reason`.

**Business rules/limitations:** Closures apply inclusively (`start_date <= date <= end_date`). Flags reflect recorded schedule/closure rows only; they do not mean currently open or closed. Without a date, raw weekday codes are returned. Any weekday number shown in examples is **illustrative only**, not a project-defined mapping. POS maintains pickup and delivery schedules that may vary by weekday and allow multiple intervals; explicit closed-day configurations are separate. The interface also supports stopping order acceptance before scheduled closing using a preparation-time buffer. Scheduled closing and last order acceptance are distinct. This function does not determine whether an order can currently be accepted. POS records only the online pickup and delivery schedules (no separate dine-in hours); the loader stores both, so a missing `dine_in` row means not recorded, not closed.

**Closed weekdays (dated queries):** if the date's weekday has no hours rows for any service but other weekdays do, the response is a **success** with `opening_hours: []`, `has_scheduled_hours: false` and a caveat, meaning the recorded schedule has the restaurant closed that day (for example closed every Monday). This replaces the earlier `NO_DATA`, which the model could not tell apart from "nothing recorded" and kept retrying. One extra `LIMIT 1` query checks whether the restaurant has any hours at all; it only runs when the weekday has no hours and no closure covers the date.

**Limit:** 20 combined rows.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`. `NO_DATA` means no hours and no closures are recorded for the requested scope; with a date, only when the restaurant has no opening hours recorded for any weekday. Missing/invalid weekday policy, invalid restaurant/timezone, and metadata conditions follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"hours_and_closures","description":"Return recorded recurring hours and closures for an optional local date.","input_schema":{"type":"object","properties":{"date":{"type":"string","format":"date"}},"additionalProperties":false}}
```

**Example request:** `{"date":"2026-05-14"}`

**Synthetic example response (weekday code is illustrative only):**

```json
{"ok":true,"data":[{"date":"2026-05-14","opening_hours":[{"weekday":4,"service":"dine_in","open_time":"09:00:00","close_time":"17:00:00","weekday_name":"Thursday"}],"closures":[],"has_scheduled_hours":true,"is_closed_by_recorded_closure":false}],"meta":{"period_start":"2026-05-14","period_end":"2026-05-14","timezone":"America/Los_Angeles","source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":["Illustrative weekday code; not a documented mapping."],"row_count":1}}
```

## 10. Function 9 — `menu_lookup`

**Purpose:** Search current menu items by name and optional category.

**Python signature**

```python
menu_lookup(session: Session, restaurant_id: UUID | str, search: str, category: str | None = None, *, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `menu_item`, `menu_category`.

**Inputs:** Required nonempty `search`; optional nonempty `category`.

**Output row:** `name` string, `category` string/null (null when the item has no category in the POS), `description` string/null, `current_price` Decimal, booleans `is_active`, `is_out_of_stock`, `is_alcohol`, `is_popular`, `is_upsell`, and nullable `available_on` list.

**Business rules/limitations:** Literal substring search on item name, ignoring case and accents (`pho` finds `Phở`). Category match is exact, ignoring case and accents. The query joins and scopes both tables to the restaurant. Inactive and out-of-stock items are included with their flags. Price is current loaded price; this function does not query history. The main POS catalog exposes base and current price, categories, modifier groups, active/stock state, alcohol flags, and ordering-channel availability. Multiple catalog entries can share a name while differing in category, price, modifiers, or channel; names are not unique identifiers. Active status alone does not establish availability on a particular channel. An alcohol flag may be incomplete or inconsistent with description, so `is_alcohol=false` is not definitive evidence that an item is alcohol-free. The query is a catalog lookup, not a complete channel-specific price or ordering-eligibility result.

**Limit:** 20 rows.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`; scope and metadata issues follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"menu_lookup","description":"Search current menu items by name and optional category.","input_schema":{"type":"object","properties":{"search":{"type":"string","minLength":1},"category":{"type":"string","minLength":1}},"required":["search"],"additionalProperties":false}}
```

**Example request:** `{"search":"soup","category":"Mains"}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"name":"Sample Soup","category":"Mains","description":null,"current_price":9.25,"is_active":true,"is_out_of_stock":false,"available_on":["dine_in"],"is_alcohol":false,"is_popular":false,"is_upsell":false}],"meta":{"source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":[],"search":"soup","category_filter":"Mains","row_count":1}}
```

## 11. Function 10 — `menu_price_history`

**Purpose:** Return stored name and price versions matching a historical item-name search.

**Python signature**

```python
menu_price_history(session: Session, restaurant_id: UUID | str, item_search: str, *, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Table:** `menu_item_version`; no join to current menu items.

**Input:** Optional nonempty `item_search`. Without it, only items with more than one version (a name or price change) are returned.

**Output row:** `menu_item_id` UUID, `name` string, `price` Decimal, `effective_from` ISO datetime string, `effective_to` ISO datetime string/null.

**Business rules/limitations:** POS keeps no price history, so the loader starts it: each menu load opens a version for a new item or when an item's name or price changed (closing the old one). Metadata `tracked_since` is the first version's start. Literal substring search (ignoring case and accents) against stored version names identifies item IDs; all versions for those IDs are returned in chronological order. The schema's check constraint and partial unique index support interpreting NULL `effective_to` as the single open version interval. `effective_from` marks a version start; not every version row is established as a price-only change. Historical values come from this table, not current menu price.

**Limit:** 20 version rows.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`; scope and metadata issues follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"menu_price_history","description":"Return stored historical item names and prices matching a search.","input_schema":{"type":"object","properties":{"item_search":{"type":"string","minLength":1}},"required":["item_search"],"additionalProperties":false}}
```

**Example request:** `{"item_search":"sample soup"}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"menu_item_id":"00000000-0000-4000-8000-000000000004","name":"Sample Soup","price":8.00,"effective_from":"2026-01-01T00:00:00+00:00","effective_to":null}],"meta":{"source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":[],"item_search":"sample soup","row_count":1}}
```

## 12. Function 11 — `restaurant_facts`

**Purpose:** Return explicitly caller-safe restaurant facts.

**Python signature**

```python
restaurant_facts(session: Session, restaurant_id: UUID | str, search: str | None = None, *, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Table:** `restaurant_fact`.

**Inputs/defaults:** Optional `search=None`; when present it must be nonempty.

**Output row:** `key`, `value`, and `source`, all strings.

**Business rules/limitations:** Always filter `is_caller_safe=true`. Optional search is a literal case-insensitive substring match against key or value. Linked owner-note text is neither queried nor returned.

**Limit:** 20 rows, key order.

**Errors:** Returns `BAD_INPUT`, `NO_DATA`; scope and metadata issues follow §1.3.

**Proposed Claude tool definition:**

```json
{"name":"restaurant_facts","description":"Return caller-safe facts recorded for the restaurant.","input_schema":{"type":"object","properties":{"search":{"type":"string","minLength":1}},"additionalProperties":false}}
```

**Example request:** `{"search":"parking"}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"key":"parking","value":"Synthetic sample fact","source":"synthetic"}],"meta":{"source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":[],"search":"parking","row_count":1}}
```

## 13. Function 12 — `data_coverage`

**Purpose:** Report stored data-source, ingestion-run, and raw-import inventory. It does not evaluate successful ingestion or date completeness.

**Python signature**

```python
data_coverage(session: Session, restaurant_id: UUID | str, *, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Tables:** `data_source`, `ingestion_run`, `raw_import`.

**Inputs:** No Claude-facing filters.

**Output:** Each source has `type`, `name`, `runs`. A run has `started_at`, `finished_at`, `range_from`, `range_to`, `status`, `rows_read`, `rows_inserted`, `rows_updated`, `rows_failed`, and `raw_import_counts`. Each import count has `entity` and integer `record_count`. Stored nullable values stay null. Sources with no runs have `runs=[]`; runs with no imports have `raw_import_counts=[]`. Empty inventory returns an empty successful `data` list.

**Limit:** 20 source rows; nested run and import-count lists are not separately capped.

**Errors:** Invalid restaurant UUID or missing success metadata raises the §1.3 exceptions. Empty inventory is not `NO_DATA`; this function does not return `OUT_OF_COVERAGE`.

**Proposed Claude tool definition:**

```json
{"name":"data_coverage","description":"Show recorded data sources, ingestion runs, and raw import counts; this is not a completeness determination.","input_schema":{"type":"object","properties":{},"additionalProperties":false}}
```

**Example request:** `{}`

**Synthetic example response:**

```json
{"ok":true,"data":[{"type":"pos_api","name":"Synthetic source","runs":[{"started_at":"2026-05-15T10:00:00+00:00","finished_at":"2026-05-15T10:01:00+00:00","range_from":null,"range_to":null,"status":"synthetic loader status","rows_read":5,"rows_inserted":5,"rows_updated":0,"rows_failed":0,"raw_import_counts":[{"entity":"synthetic entity","record_count":5}]}]}],"meta":{"source":"synthetic example","data_as_of":"2026-05-15T12:00:00+00:00","is_stale":false,"caveats":["Inventory only; does not establish successful ingestion or complete coverage."],"row_count":1}}
```

## 13a. Function 13 — `staff_list`

**Purpose:** Head count and roles of the restaurant's staff, from the POS's employee list.

**Python signature**

```python
staff_list(session: Session, restaurant_id: UUID | str, group_by: str = "role", *, include_inactive: bool = False, server_meta: Mapping[str, Any] | None = None) -> dict[str, Any]
```

**Table:** `staff_member`.

**Inputs:** `group_by` = `role` (default; POS role OWNER, ADMIN, MANAGER, EMPLOYEE), `position` (job position such as Kitchen) or `none` (each person's name, role, position); `include_inactive=False`.

**Output row:** `{role|position, staff}` counts, or `{name, role, position, is_active}`. Metadata `total_staff` is the head count.

**Access:** Owner-only, like `staff_hours`, because it can return staff names.

**Limit:** 50 rows.

## 14. Sales calculation

The centralized eligible statuses are `Charged`, `Partial Charged`, `Partial Void`, `Refund`, and `Partial Refund`; the other statuses `Sent to Kitchen`, `Payment Declined`, `Cancelled`, and `Void` are excluded. Applicable order-level sales queries use the shared status constant.

The response field `net_sales` is `sum(sales_order.net)`: each order's net sales (Gross Sales − Discounts − Refunds; excludes tax, tip, service/convenience/delivery fees). `amount_paid` and `amount_refunded` are stored but are not used for sales, because they include tax and tip. A NULL `net` makes the affected aggregate group `null`; it is not assumed to be zero.

## 15. Verification status and outstanding dependencies

Latest verified run: **77 tests passed** (65 unit tests and 12 PostgreSQL integration tests), with zero failures, errors, or skips. Terminal output reported `Ran 77 tests in 0.334s` and `OK`; the `Partial Refund` regression passed. The PostgreSQL tests use synthetic fixtures against the disposable local database initialized using the existing Alembic migration. These results validate tested queries against that local schema and synthetic rows; they do not verify production loader mappings or live database parity.

Outstanding items:

- Production coverage evaluation still needs authoritative success-status values, failed-row treatment if applicable, range semantics, and per-function source/entity mappings.
- The loader must fill `sales_order.net` with each order's POS Net Sales.
- The server wrapper must enforce the three-second timeout, derive restaurant scope, supply metadata and policies, enforce owner/platform-internal restrictions, produce `NOT_ALLOWED` as needed, serialize money as USD to two decimals without float conversion, and map raised query exceptions into the six standard error codes.
- Contact-detail redaction for raw review text is unverified. Do not expose raw review output until the relevant policy is confirmed and enforced.
- The tool definitions in this document are proposals only. Do not expose `restaurant_id`, internal callbacks, or sessions as Claude arguments. Do not register `staff_hours` until owner-only authorization is enforced.
