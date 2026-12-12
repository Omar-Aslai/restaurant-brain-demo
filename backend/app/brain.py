"""The brain: one owner question in, one structured answer out.

    answer(request) -> builds the request context (restaurant, role, today)
                    -> runs the agent loop (agent.py)
                    -> shapes the result for the chat screen (ui.py)
                    -> logs it (qa_log.py)

Without an ANTHROPIC_API_KEY it returns a placeholder answer, so the frontend can
still be tested end to end.
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import policies, qa_log, ui
from .agent import TOO_LONG, CancelCheck, run_agent
from .config import get_settings
from .contracts import AgentRun, AskRequest, AskResponse, RequestContext
from .simulated import dataset as ds
from .tools import TOOLS_BY_NAME

ROLES = ("owner", "manager", "platform_internal")
NO_DATA_CODES = ("NO_DATA", "OUT_OF_COVERAGE", "NOT_COLLECTED")

_client: Any = None


def get_client() -> Any:
    """One shared Anthropic client for the whole server."""
    global _client
    if _client is None:
        from anthropic import AsyncAnthropic

        _client = AsyncAnthropic(api_key=get_settings().anthropic_api_key, max_retries=1)
    return _client


class ConfigError(RuntimeError):
    pass


def build_context(role: str) -> RequestContext:
    settings = get_settings()
    role = role if role in ROLES else "manager"  # unknown roles get the least access
    if settings.data_backend == "simulated":
        tz = ds.TZ
        now = datetime.now(tz)
        if settings.simulated_today is not None:
            now = datetime.combine(settings.simulated_today, now.timetz())
        return RequestContext(
            request_id=uuid.uuid4().hex[:12], restaurant_id=str(ds.RESTAURANT_ID), restaurant_name=ds.RESTAURANT_NAME,
            timezone=ds.TIMEZONE, today=now.date(), now=now, role=role, data_backend="simulated",
        )
    if not settings.restaurant_id:
        raise ConfigError("RESTAURANT_ID must be set in .env when DATA_BACKEND=db")
    now = datetime.now(ZoneInfo(settings.restaurant_timezone))
    return RequestContext(
        request_id=uuid.uuid4().hex[:12], restaurant_id=settings.restaurant_id, restaurant_name=settings.restaurant_name,
        timezone=settings.restaurant_timezone, today=now.date(), now=now, role=role, data_backend="db",
    )


def build_response(ctx: RequestContext, run: AgentRun) -> AskResponse:
    names = [c.name for c in run.calls]
    base = {"answer": run.answer, "functions_called": names, "request_id": ctx.request_id}

    if run.stop in ("deadline", "max_steps"):
        return AskResponse(status="error", code="TIMEOUT", detail="The brain took too long to answer.", **base)
    if run.stop == "max_tokens":
        # The answer was cut off mid-way: never show half an answer as if it were complete.
        return AskResponse(status="error", code="ERROR", detail="The answer was too long and got cut off.",
                           **{**base, "answer": TOO_LONG})
    if run.stop == "api_error":
        return AskResponse(status="error", code="ERROR", detail="The AI service returned an error.", **base)
    if run.stop == "cancelled":
        return AskResponse(status="error", code="CANCELLED", **base)

    successes = [c for c in run.calls if c.ok]
    primary = next((c for c in reversed(successes) if c.name != "data_coverage"), successes[-1] if successes else None)
    if primary is not None:
        view, rows, columns = ui.table_for(primary.name, primary.input, primary.result.get("data"))
        # The same function called several times (for example hours for two dates): show every result.
        for other in successes:
            if other is not primary and other.name == primary.name and rows is not None:
                _, more, _ = ui.table_for(other.name, other.input, other.result.get("data"))
                rows = [*(more or []), *[r for r in rows if r not in (more or [])]]
        server_caveats = []  # caveats we added ourselves (none in simulated mode)
        return AskResponse(
            status="ok", fn=primary.name, group=TOOLS_BY_NAME[primary.name].group, view=view, data=rows,
            columns=columns, meta=ui.meta_for(primary.result, server_caveats,
                                              loaded_by_day=policies.loaded_by_day(primary.name)), **base,
        )

    if run.calls:
        last = run.calls[-1]
        code = last.code or "UNKNOWN"
        if code == "BAD_INPUT":
            code = "UNKNOWN"
        status = "no_data" if code in NO_DATA_CODES or code == "UNKNOWN" else "error"
        return AskResponse(status=status, code=code, fn=last.name, group=TOOLS_BY_NAME.get(last.name).group
                           if last.name in TOOLS_BY_NAME else None, meta=ui.meta_for(last.result), **base)

    # Claude answered without looking anything up: out of scope, or nothing could answer it.
    return AskResponse(status="no_data", code="UNKNOWN", group="coverage", **base)


async def answer(request: AskRequest, *, is_cancelled: CancelCheck | None = None, client: Any = None) -> AskResponse:
    settings = get_settings()
    ctx = build_context(request.role)
    started = time.perf_counter()

    if client is None and not settings.has_api_key:
        response = AskResponse(
            status="ok",
            answer=(f"[Placeholder] No API key is set, so this is a test answer. "
                    f"You asked about {ctx.restaurant_name}: \"{request.question}\""),
            used_placeholder=True,
            request_id=ctx.request_id,
        )
        qa_log.record(ctx, request.question, response, None, int((time.perf_counter() - started) * 1000), "none",
                      history_turns=len(request.history))
        return response

    run = await run_agent(
        ctx, request.question,
        client=client or get_client(),
        model=settings.model,
        max_steps=settings.agent_max_steps,
        deadline_seconds=settings.agent_deadline_seconds,
        max_tokens=settings.max_answer_tokens,
        is_cancelled=is_cancelled,
        history=request.history,
    )
    response = build_response(ctx, run)
    qa_log.record(ctx, request.question, response, run, int((time.perf_counter() - started) * 1000), settings.model,
                  history_turns=len(request.history))
    return response
