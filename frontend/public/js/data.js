/*
  Mock /ask data. Mirrors memory/sample_data/demo.json in the restaurant-brain repo exactly,
  so the mock gives the same facts the real /ask answers from today, and the run-through
  can be graded against the LLM Team Guide's expected answers. Made-up data, never real
  restaurant data. Live mode replaces all of it.

  Every response follows the shape the brief describes:
    { status: "ok" | "no_data" | "error",
      code:   NO_DATA | OUT_OF_COVERAGE | NOT_COLLECTED | NOT_ALLOWED | TIMEOUT (when not ok),
      answer: short plain-language text written from the function result,
      fn:     the query function that produced it,
      view:   how the screen should draw `data` (optional),
      data:   rows or values (optional, <= 20 rows),
      meta:   { period, source, as_of, stale, note } }

  The screen shows these values exactly as returned. It never rounds or fills in numbers.
*/
window.BRAIN_DATA = (function () {
  const RESTAURANT = {
    id: "demo",            // backend loads memory/sample_data/<id>.json
    name: "Sample restaurant",
    initials: "SR",
    timezone: "America/Los_Angeles",
  };

  const COVERAGE = [
    { label: "Orders and sales", range: "Last week, Tue to Sun", ok: true },
    { label: "Menu and prices", range: "3 items", ok: true },
    { label: "Hours", range: "Current schedule", ok: true },
    { label: "Staff", range: "Headcount by role", ok: true },
    { label: "Reviews", range: "2 recent reviews", ok: true },
    { label: "Calls and texts", range: "Not collected yet", ok: false },
  ];

  /* The 10 Milestone 1 test questions, from the team's LLM guide.
     `expect` is the guide's correct answer for the sample data, shown in the run-through
     console so graders can check each answer. Pass rule: numbers must match (cents of
     rounding ok on 7), 10 must mention both the praise and the Saturday wait, and any
     made-up information is a fail even if the answer happens to be right. */
  const TEST_QUESTIONS = [
    { id: "q1", group: "ops", text: "What are our opening hours? Are we open on Mondays?", expect: "Tuesday to Sunday, 11am to 9pm. Closed Mondays." },
    { id: "q2", group: "menu", text: "How much does the chicken burrito cost?", expect: "$11.00" },
    { id: "q3", group: "sales", text: "How many orders did we get last week?", expect: "786" },
    { id: "q4", group: "sales", text: "What was our total revenue last week?", expect: "$12,050.50" },
    { id: "q5", group: "sales", text: "What was our busiest day last week?", expect: "Saturday: 201 orders, $3,104.00" },
    { id: "q6", group: "sales", text: "What was our slowest day last week?", expect: "Tuesday: 82 orders, $1,240.00" },
    { id: "q7", group: "sales", text: "What was our average amount per order last week?", expect: "About $15.33" },
    { id: "q8", group: "menu", text: "What was our best-selling item last week?", expect: "Top seller in the sample data (Carne asada taco)" },
    { id: "q9", group: "ops", text: "How many staff do we have, and in what roles?", expect: "5 total: 3 cooks, 2 cashiers" },
    { id: "q10", group: "guests", text: "What are customers saying in recent reviews?", expect: "Average 4.0. Praise for the tacos, one complaint about a long Saturday wait." },
  ];

  /* Edge cases the screen must handle. Reachable from the test panel. */
  const EDGE_QUESTIONS = [
    { id: "e1", code: "NOT_COLLECTED", text: "How many calls did we miss this week?" },
    { id: "e2", code: "OUT_OF_COVERAGE", text: "What were sales in January 2025?" },
    { id: "e3", code: "NO_DATA", text: "How many orders did we get last Monday?" },
    { id: "e4", code: "NOT_ALLOWED", text: "Who worked the most overtime?", role: "manager" },
    { id: "e5", code: "TIMEOUT", text: "What were my busiest hours last Friday?", simulate: "timeout" },
    { id: "e6", code: "UNKNOWN", text: "Should I open a second location?" },
  ];

  const GROUPS = {
    sales: { label: "Sales", color: "var(--c-sales)" },
    menu: { label: "Menu", color: "var(--c-menu)" },
    ops: { label: "Team and hours", color: "var(--c-ops)" },
    guests: { label: "Guests", color: "var(--c-guests)" },
    coverage: { label: "Your data", color: "var(--c-coverage)" },
  };

  const SRC_POS = "POS sales";
  const AS_OF = "Sample data";
  const WEEK = [
    { day: "Tue", orders: 82, net_sales: 1240.0 },
    { day: "Wed", orders: 90, net_sales: 1365.5 },
    { day: "Thu", orders: 105, net_sales: 1602.0 },
    { day: "Fri", orders: 168, net_sales: 2588.75 },
    { day: "Sat", orders: 201, net_sales: 3104.0 },
    { day: "Sun", orders: 140, net_sales: 2150.25 },
  ];
  const weekTable = (hl) => WEEK.map((d) => Object.assign({}, d, { highlight: d.day === hl }));
  const WEEK_COLS = [
    { key: "day", label: "Day" },
    { key: "orders", label: "Orders", num: true },
    { key: "net_sales", label: "Revenue", num: true, money: true, strong: true },
  ];
  const meta = (period, source) => ({ period, source, as_of: AS_OF });

  /* fn -> response. `match` is a deliberately simple keyword router standing in for
     Claude's function choice. The real /ask replaces all of this. Order matters:
     the first match wins, so specific questions come before general ones. */
  const ROUTES = [
    {
      fn: "get_restaurant_info",
      group: "ops",
      match: /open|close|opening|hours (on|for)|what time|monday/i,
      steps: ["Checking your hours"],
      respond: () => ({
        status: "ok",
        answer: "You're open Tuesday to Sunday, 11am to 9pm. You're closed on Mondays.",
        view: "week",
        data: [
          { day: "Mon", hours: "Closed", highlight: true },
          { day: "Tue", hours: "11am to 9pm" },
          { day: "Wed", hours: "11am to 9pm" },
          { day: "Thu", hours: "11am to 9pm" },
          { day: "Fri", hours: "11am to 9pm" },
          { day: "Sat", hours: "11am to 9pm" },
          { day: "Sun", hours: "11am to 9pm" },
        ],
        meta: meta("Current schedule", "Restaurant info"),
        followups: ["What was our busiest day last week?"],
      }),
    },
    {
      fn: "get_menu",
      group: "menu",
      match: /how much (is|are|does)|price of|cost\b|what does .* cost/i,
      steps: ["Looking up the menu"],
      respond: () => ({
        status: "ok",
        answer: "The chicken burrito is $11.00.",
        view: "fact",
        data: { value: 11.0, unit: "money", label: "Chicken burrito" },
        meta: meta("Current menu", "Menu and prices"),
        followups: ["What was our best-selling item last week?"],
      }),
    },
    {
      fn: "get_top_sellers",
      group: "menu",
      match: /(top|best|popular|most).*(dish|item|seller|selling)|best.?sell/i,
      steps: ["Ranking items"],
      respond: () => ({
        status: "ok",
        answer: "The carne asada taco was your best seller last week, followed by the chicken burrito and horchata.",
        view: "table",
        columns: [{ key: "rank", label: "#", num: true }, { key: "item", label: "Item" }],
        data: [
          { rank: 1, item: "Carne asada taco" },
          { rank: 2, item: "Chicken burrito" },
          { rank: 3, item: "Horchata" },
        ],
        meta: Object.assign(meta("Last week", SRC_POS), { note: "Ranked by the POS, no quantities in sample data" }),
        followups: ["How much does the chicken burrito cost?"],
      }),
    },
    {
      fn: "get_weekly_sales",
      group: "sales",
      match: /busiest/i,
      steps: ["Checking last week's sales"],
      respond: () => ({
        status: "ok",
        answer: "Saturday was your busiest day last week, with 201 orders and $3,104.00 in revenue.",
        view: "table", columns: WEEK_COLS, data: weekTable("Sat"),
        meta: Object.assign(meta("Tue to Sun", SRC_POS), { note: "Busiest means most orders" }),
        followups: ["What was our slowest day last week?"],
      }),
    },
    {
      fn: "get_weekly_sales",
      group: "sales",
      match: /slowest|quietest/i,
      steps: ["Checking last week's sales"],
      respond: () => ({
        status: "ok",
        answer: "Tuesday was your slowest day last week, with 82 orders and $1,240.00 in revenue.",
        view: "table", columns: WEEK_COLS, data: weekTable("Tue"),
        meta: meta("Last week, Tue to Sun", SRC_POS),
        followups: ["What was our busiest day last week?"],
      }),
    },
    {
      fn: "get_weekly_sales",
      group: "sales",
      match: /average|per order|aov/i,
      steps: ["Checking last week's sales"],
      respond: () => ({
        status: "ok",
        answer: "Your average order last week was $15.33.",
        view: "fact",
        data: { value: 15.33, unit: "money", label: "Average per order", sub: "$12,050.50 across 786 orders" },
        meta: meta("Last week, Tue to Sun", SRC_POS),
        followups: ["What was our total revenue last week?"],
      }),
    },
    {
      fn: "get_weekly_sales",
      group: "sales",
      match: /how many orders|number of orders|orders did/i,
      steps: ["Checking last week's sales"],
      respond: () => ({
        status: "ok",
        answer: "You got 786 orders last week.",
        view: "fact",
        data: { value: "786", label: "Orders last week", sub: "Tuesday to Sunday" },
        meta: meta("Last week, Tue to Sun", SRC_POS),
        followups: ["What was our total revenue last week?"],
      }),
    },
    {
      fn: "get_weekly_sales",
      group: "sales",
      match: /revenue|sales|how much did (we|i) (make|sell)/i,
      steps: ["Checking last week's sales"],
      respond: () => ({
        status: "ok",
        answer: "Your total revenue last week was $12,050.50.",
        view: "fact",
        data: { value: 12050.5, unit: "money", label: "Revenue last week", sub: "786 orders, Tuesday to Sunday" },
        meta: meta("Last week, Tue to Sun", SRC_POS),
        followups: ["What was our average amount per order last week?"],
      }),
    },
    {
      fn: "staff_hours",
      group: "ops",
      ownerOnly: true,
      match: /overtime|hours worked|labor/i,
      steps: ["Adding up shifts"],
      respond: () => ({
        status: "no_data",
        code: "NOT_COLLECTED",
        answer: "I don't have shift hours yet.",
        detail: "The sample data only has headcount by role.",
        meta: meta("Staff", "Staff list"),
        followups: ["How many staff do we have, and in what roles?"],
      }),
    },
    {
      fn: "get_staff",
      group: "ops",
      match: /staff|employees|team|roles|who works/i,
      steps: ["Checking your staff list"],
      respond: () => ({
        status: "ok",
        answer: "You have 5 staff: 3 cooks and 2 cashiers.",
        view: "table",
        columns: [{ key: "role", label: "Role" }, { key: "count", label: "People", num: true, strong: true }],
        data: [{ role: "Cook", count: 3 }, { role: "Cashier", count: 2 }],
        meta: meta("Current", "Staff list"),
        followups: ["What are our opening hours? Are we open on Mondays?"],
      }),
    },
    {
      fn: "get_recent_reviews",
      group: "guests",
      match: /review|complain|feedback|rating|customers (are )?saying|people (say|saying)/i,
      steps: ["Reading recent reviews"],
      respond: () => ({
        status: "ok",
        answer: "Your recent reviews average 4.0. One calls yours the best tacos in the neighborhood, and one says the wait on Saturday was long.",
        view: "table",
        columns: [{ key: "rating", label: "Stars", num: true, strong: true }, { key: "text", label: "Review" }],
        data: [
          { rating: 5, text: "Best tacos in the neighborhood." },
          { rating: 3, text: "Good food but the wait on Saturday was long." },
        ],
        meta: meta("2 recent reviews", "Reviews"),
        followups: ["What was our busiest day last week?"],
      }),
    },
    {
      fn: "data_coverage",
      group: "coverage",
      match: /what do you know|what data|what can you|coverage/i,
      steps: ["Checking what's loaded"],
      respond: () => ({
        status: "ok",
        answer: "Here's everything I have for this restaurant right now.",
        view: "coverage",
        data: COVERAGE,
        meta: meta("All sources", "Data loads"),
      }),
    },
    /* Edge cases. Flagged `edge` so the router checks them first. */
    {
      fn: null,
      edge: true,
      group: "coverage",
      match: /should i|second location|expand|is it worth|predict|will .* next/i,
      steps: ["Looking for data that answers this"],
      respond: () => ({
        status: "no_data",
        code: "UNKNOWN",
        answer: "I can't answer that from your data, so I won't guess.",
        detail: "I've noted the question. Someone from the support team will follow up to confirm.",
        meta: { period: "No matching data", source: "None", as_of: AS_OF },
        followups: ["What do you know about my restaurant?"],
      }),
    },
    {
      fn: "data_coverage",
      edge: true,
      group: "coverage",
      match: /call|phone|text message|voicemail/i,
      steps: ["Checking what's loaded"],
      respond: () => ({
        status: "no_data",
        code: "NOT_COLLECTED",
        answer: "I don't have call data yet.",
        detail: "Calls and texts come in a later version. I can answer questions about sales, menu, hours, staff and reviews.",
        meta: { period: "Calls and texts", source: "Data loads", as_of: AS_OF },
        followups: ["What do you know about my restaurant?"],
      }),
    },
    {
      fn: "sales_summary",
      edge: true,
      group: "sales",
      match: /2025|january|jan\b|last year|july/i,
      steps: ["Totaling sales"],
      respond: () => ({
        status: "no_data",
        code: "OUT_OF_COVERAGE",
        answer: "I only have orders from last week.",
        detail: "January 2025 is before your data starts.",
        coverage: { start: "Last Tue", end: "Sun" },
        meta: { period: "Orders", source: SRC_POS, as_of: AS_OF },
        followups: ["What was our total revenue last week?"],
      }),
    },
    {
      fn: "sales_summary",
      edge: true,
      group: "sales",
      match: /last monday/i,
      steps: ["Totaling orders"],
      respond: () => ({
        status: "no_data",
        code: "NO_DATA",
        answer: "No orders were recorded last Monday.",
        detail: "You're closed on Mondays.",
        meta: { period: "Last Monday", source: "Restaurant info", as_of: AS_OF },
      }),
    },
  ];

  return { RESTAURANT, COVERAGE, TEST_QUESTIONS, EDGE_QUESTIONS, GROUPS, ROUTES };
})();
