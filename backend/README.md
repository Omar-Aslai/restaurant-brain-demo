# Backend: the /ask agent loop

The chat screen sends a question to `POST /ask`. Claude reads it, calls the Memory team's query functions as tools, and writes the answer. The backend sends the answer back with the table, source line and error code the chat screen knows how to draw.

## Run it

From the repo root, once:

```bash
cp .env.example .env            # then paste your ANTHROPIC_API_KEY into .env
cd backend
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Then:

```bash
uvicorn app.main:app --reload --port 8000     # THIS COMMAND STARTS THE SERVER
python -m unittest discover -s tests -t .     # tests (no API key or database needed)
python -m app.eval                            # the test questions against real Claude, graded
```

`GET http://localhost:8000/health` shows the mode, the model, and whether a key is set. Without a key, `/ask` returns a placeholder answer.

## Database mode (optional)

This public copy runs on simulated data only and ships with no database or data loader. `DATA_BACKEND=db` reads a PostgreSQL database built from `memory/schema.sql`, if you set one up yourself with `DATABASE_URL`. Set `RESTAURANT_ID` and `RESTAURANT_NAME`; `COVERAGE_POLICY=run_log` (the default) treats a day as loaded only when a loader run for it succeeded, so a question about a day that isn't loaded gets `OUT_OF_COVERAGE` instead of a wrong zero. The default model is Claude Haiku (the phone agent's model); answers are capped at `MAX_ANSWER_TOKENS` (1500). The limits (`AGENT_DEADLINE_SECONDS`, `AGENT_MAX_STEPS`, `TOOL_TIMEOUT_SECONDS`, `MAX_ANSWER_TOKENS`) are constants in `app/config.py`, not `.env` settings.

`python -m app.eval` asks the Demo Taqueria questions in `app/eval.py`. Each lists the figures the answer must contain, so the run prints PASS or FAIL per question.

## Simulated data

`DATA_BACKEND=simulated` (the default) uses a made-up restaurant, **Demo Taqueria**, in `app/simulated/`: about 10,000 orders from Sep 1 to Dec 2, 2026, plus shifts, reviews, menu, hours and facts. The 13 functions in `app/simulated/queries.py` have the same names, inputs, outputs and errors as the Memory team's `memory/queries.py`, so switching to the real database is one setting: `DATA_BACKEND=db`.

"Today" is pinned to Thu Dec 3, 2026 (`SIMULATED_TODAY`), so "last week" is Nov 23 to 29, which matches `memory/sample_data/demo.json` exactly: 786 orders, $12,050.50, busiest Saturday (201 orders, $3,104.00), slowest Tuesday (82 orders, $1,240.00). The best seller is the Carne asada taco. Closed Mondays return `NO_DATA`; anything before Sep 1 returns `OUT_OF_COVERAGE`.

The simulation returns the same fields as the real functions (average order value, tips, weekday names, staff roles, review totals), so a prompt or tool change can be tested here first.

## How a question flows

| File | Job |
|---|---|
| `main.py` | `POST /ask` and `GET /health`, CORS, stops early if the user cancels |
| `brain.py` | Builds the request context (restaurant, role, today), runs the loop, shapes the response, logs it |
| `agent.py` | The loop: Claude ⇄ tools, up to `AGENT_MAX_STEPS` calls within `AGENT_DEADLINE_SECONDS` |
| `prompts.py` | The system prompt (the LLM team's prompt plus dates, error codes and metadata rules) |
| `tools.py` | The 13 tool definitions Claude sees: schemas from `memory/FUNCTION_SPEC.md`, descriptions by the LLM team, roles, UI hints |
| `executor.py` | Runs one tool safely: input validation, owner-only checks, hidden arguments, 3 s timeout, error codes, review redaction |
| `policies.py` | `server_meta`, `coverage_check`, `weekday_number` (simulated rules; database rules are still TODO) |
| `ui.py` | Turns a tool result into the chat screen's `view`, `data`, `columns` and `meta` |
| `qa_log.py` | Appends every question and answer to `backend/logs/qa_log.jsonl` (git-ignored) |
| `eval.py` | Runs the test questions and saves a report |

## What /ask returns

```json
{
  "status": "ok | no_data | error",
  "code": null,
  "answer": "You had 786 orders last week (Nov 23 to 29).",
  "fn": "sales_summary",
  "group": "sales",
  "view": "table",
  "data": [{"group": "Total", "orders": 786, "net_sales": 12050.50}],
  "columns": [{"key": "orders", "label": "Orders", "num": true}],
  "meta": {"period": "Nov 23 to Nov 29", "source": "POS orders (simulated test data)", "as_of": "Dec 2", "stale": false, "note": null},
  "used_placeholder": false,
  "functions_called": ["sales_summary"],
  "request_id": "a1b2c3d4e5f6"
}
```

`code` is one of `NO_DATA`, `OUT_OF_COVERAGE`, `NOT_COLLECTED`, `NOT_ALLOWED`, `TIMEOUT` (the spec's codes), plus `UNKNOWN` (nothing could answer it), `ERROR` (the AI service failed) and `CANCELLED`.

## Open items

- **Memory team:** coverage rule, data freshness rule and weekday numbering for `DATA_BACKEND=db` (`policies.py`); average order value (Q7); staff roles (Q9); `hours_and_closures` returns `NO_DATA` instead of "closed" for days with no hours; `review_summary` can't summarize all reviews in one call.
- **UI team:** raise the 8 second timeout; use the real function names in the mock.
- **LLM team:** write `qa_log` rows to the database once it's live; grade `python -m app.eval` runs.
