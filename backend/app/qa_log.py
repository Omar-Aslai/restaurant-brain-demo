"""Logs every question and answer, one JSON object per line.

Fields mirror the Memory team's qa_log table (asked_at, asked_by, channel, question,
answer, functions_called, is_correct) plus debugging details. Writing to the
database table can replace this once the database is live.
TODO: insert into qa_log when DATA_BACKEND=db (needs a writable session).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any

from .config import get_settings
from .contracts import AgentRun, AskResponse, RequestContext
from .jsonutil import dumps

log = logging.getLogger("brain.qa_log")
_lock = threading.Lock()


def record(ctx: RequestContext, question: str, response: AskResponse, run: AgentRun | None, latency_ms: int,
           model: str, *, history_turns: int = 0) -> None:
    entry: dict[str, Any] = {
        "asked_at": datetime.now(timezone.utc).isoformat(),
        "asked_by": ctx.role,
        "channel": "dashboard",
        "restaurant_id": ctx.restaurant_id,
        "question": question,
        "history_turns": history_turns,  # earlier chat messages sent with this question
        "answer": response.answer,
        "functions_called": response.functions_called,
        "is_correct": None,
        "status": response.status,
        "code": response.code,
        "request_id": ctx.request_id,
        "data_backend": ctx.data_backend,
        "model": model,
        "latency_ms": latency_ms,
        "used_placeholder": response.used_placeholder,
    }
    if run is not None:
        entry.update({
            "stop": run.stop,
            "steps": run.steps,
            "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens,
            "error": run.error,
            "calls": [{"name": c.name, "input": c.input, "ok": c.ok, "code": c.code, "ms": c.elapsed_ms,
                       "internal_error": c.internal_error} for c in run.calls],
        })
    try:
        path = get_settings().qa_log_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock, path.open("a", encoding="utf-8") as f:
            f.write(dumps(entry) + "\n")
    except OSError:
        log.exception("could not write the question log")
