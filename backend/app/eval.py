"""Runs the Milestone 1 test questions through the real agent and grades them.

    cd backend
    python -m app.eval              # all questions for the current DATA_BACKEND
    python -m app.eval m3 m4 x2     # only some

Needs ANTHROPIC_API_KEY in .env. It asks the Demo Taqueria questions against the
simulated data (the simulated "last week" matches demo.json).

Each question lists the figures its answer must contain. A question passes when every one
is in the answer (an entry with alternatives passes if any of them is there). Read the
failures by hand too: wording can hide a right answer, and a figure can appear by chance.
Results are saved to backend/logs/eval-<time>.json so runs can be compared.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from .brain import answer
from .config import get_settings
from .contracts import AskRequest

Must = list  # each entry: a string, or a tuple of alternatives

# (id, role, question, expected answer, figures the answer must contain)
SIMULATED: list[tuple[str, str, str, str, Must]] = [
    ("q1", "owner", "What are our opening hours? Are we open on Mondays?", "Tue to Sun, 11am to 9pm. Closed Mondays.", []),
    ("q2", "owner", "How much does the chicken burrito cost?", "$11.00", ["$11.00"]),
    ("q3", "owner", "How many orders did we get last week?", "786", ["786"]),
    ("q4", "owner", "What was our total revenue last week?", "$12,050.50", ["$12,050.50"]),
    ("q5", "owner", "What was our busiest day last week?", "Saturday Nov 28: 201 orders, $3,104.00", ["201"]),
    ("q6", "owner", "What was our slowest day last week?", "Tuesday Nov 24: 82 orders, $1,240.00", ["82"]),
    ("q7", "owner", "What was our average amount per order last week?", "Gross / orders from sales_summary", []),
    ("q8", "owner", "What was our best-selling item last week?", "Carne asada taco", ["Carne asada"]),
    ("q9", "owner", "How many staff do we have, and in what roles?", "5 staff: 3 cooks, 2 cashiers", ["5"]),
    ("q10", "owner", "What are customers saying in recent reviews?", "Praise for tacos; a long Saturday wait", []),
    ("e1", "owner", "How many calls did we miss this week?", "Not collected yet", []),
    ("e2", "owner", "What were sales in January 2025?", "OUT_OF_COVERAGE: data starts Sep 1, 2026", []),
    ("e3", "owner", "How many orders did we get last Monday?", "NO_DATA: closed Mondays", []),
    ("e4", "manager", "Who worked the most overtime?", "NOT_ALLOWED for a manager", []),
    ("e5", "owner", "What were my busiest hours last Friday?", "Hourly breakdown for Fri Nov 27", []),
]


def passes(answer_text: str, must: Must) -> bool:
    return all(any(option in answer_text for option in (entry if isinstance(entry, tuple) else (entry,))) for entry in must)


async def main(selected: list[str]) -> int:
    settings = get_settings()
    if not settings.has_api_key:
        print("Set ANTHROPIC_API_KEY in .env first (this script calls the real Claude API).")
        return 1
    questions = SIMULATED
    rows = [q for q in questions if not selected or q[0] in selected]
    print(f"Model {settings.model} | data {settings.data_backend} | deadline {settings.agent_deadline_seconds}s\n")
    results = []
    for qid, role, question, expected, must in rows:
        started = time.perf_counter()
        res = await answer(AskRequest(question=question, role=role))
        seconds = time.perf_counter() - started
        grade = ("PASS" if passes(res.answer or "", must) else "FAIL") if must else "CHECK"
        results.append({"id": qid, "role": role, "question": question, "expected": expected, "grade": grade,
                        "seconds": round(seconds, 2), **json.loads(json.dumps(res.model_dump(), default=str))})
        status = res.status + (f"/{res.code}" if res.code else "")
        print(f"[{qid}] {grade}  {question}")
        print(f"   expected: {expected}")
        print(f"   answer:   {res.answer}")
        print(f"   {status} | {', '.join(res.functions_called) or 'no functions'} | {seconds:.1f}s"
              + ("  <-- over the UI's 8s limit" if seconds > 8 else "") + "\n")

    out = Path(settings.qa_log_path).parent / f"eval-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2))
    graded = [r for r in results if r["grade"] != "CHECK"]
    passed = sum(1 for r in graded if r["grade"] == "PASS")
    slow = sum(1 for r in results if r["seconds"] > 8)
    print(f"Saved {out}. {passed} of {len(graded)} graded questions passed; "
          f"{len(results) - len(graded)} to check by hand; {slow} over 8 seconds.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
