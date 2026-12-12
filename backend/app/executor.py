"""Runs one tool call safely. This is the "server wrapper" the Memory team's spec asks for.

For every call it:
  1. checks the tool exists and Claude's inputs match its schema (BAD_INPUT if not)
  2. checks the caller's role (NOT_ALLOWED for owner-only tools)
  3. supplies the hidden arguments: session, restaurant_id, server_meta, coverage_check, weekday_number
  4. enforces the 3-second timeout (TIMEOUT)
  5. turns the query layer's exceptions into the six standard error codes
  6. removes phone numbers and emails from review text

It never raises. Whatever happens, Claude gets an {ok, ...} envelope back.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from contextlib import contextmanager
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from memory.queries import (
    CoveragePolicyUnresolved,
    QueryInputError,
    QueryMetadataNotConfigured,
    QueryPolicyNotConfigured,
    RestaurantNotFound,
)

from . import policies
from .config import get_settings
from .contracts import RequestContext, ToolCall
from .tools import TOOLS_BY_NAME, resolve_function

log = logging.getLogger("brain.executor")

_VALIDATORS = {
    name: Draft202012Validator(spec.input_schema, format_checker=FormatChecker())
    for name, spec in TOOLS_BY_NAME.items()
}

PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def failure(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}, "meta": {}}


# Shown to Claude when something is wrong on our side. The owner hears "I couldn't
# get that right now", which is true, and the real reason goes to the server log.
_SERVER_PROBLEM = failure("TIMEOUT", "The data could not be retrieved right now.")


@contextmanager
def _session(data_backend: str):
    if data_backend == "simulated":
        yield None
        return
    from sqlalchemy import text

    from memory.db import SessionLocal  # imported lazily: it needs DATABASE_URL

    session = SessionLocal()
    try:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text(f"SET LOCAL statement_timeout = {int(get_settings().tool_timeout_seconds * 1000)}"))
        yield session
    finally:
        session.rollback()
        session.close()


def _call_sync(ctx: RequestContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    spec = TOOLS_BY_NAME[name]
    fn = resolve_function(name, ctx.data_backend)
    with _session(ctx.data_backend) as session:
        hidden: dict[str, Any] = {"server_meta": policies.server_meta(name, ctx.now, session, ctx.restaurant_id)}
        if spec.needs_coverage:
            hidden["coverage_check"] = policies.coverage_check_for(name, ctx.now)
        if spec.needs_weekday:
            hidden["weekday_number"] = policies.weekday_number
        return fn(session, ctx.restaurant_id, **args, **hidden)


def _redact_reviews(result: dict[str, Any]) -> dict[str, Any]:
    """Spec section 16: review text has no verified contact-detail redaction yet, so we do it here."""
    if not result.get("ok"):
        return result
    changed = False
    for row in result.get("data") or []:
        text = row.get("text")
        if isinstance(text, str):
            clean = EMAIL.sub("[email removed]", PHONE.sub("[phone removed]", text))
            if len(clean) > 500:
                clean = clean[:500] + "..."
            changed = changed or clean != text
            row["text"] = clean
    if changed:
        meta = result.setdefault("meta", {})
        meta["caveats"] = [*meta.get("caveats", []), "Contact details in review text were removed."]
    return result


async def run_tool(ctx: RequestContext, call_id: str, name: str, args: Any) -> ToolCall:
    started = time.perf_counter()
    args = dict(args) if isinstance(args, dict) else {}

    def done(result: dict[str, Any], internal: str | None = None) -> ToolCall:
        if internal:
            log.error("tool %s failed on the server side: %s (request %s)", name, internal, ctx.request_id)
        return ToolCall(call_id, name, args, result, int((time.perf_counter() - started) * 1000), internal)

    spec = TOOLS_BY_NAME.get(name)
    if spec is None:
        return done(failure("BAD_INPUT", f"There is no function named {name!r}."))

    problems = sorted(_VALIDATORS[name].iter_errors(args), key=lambda e: list(e.path))
    if problems:
        details = "; ".join(f"{'.'.join(map(str, p.path)) or 'input'}: {p.message}" for p in problems[:5])
        return done(failure("BAD_INPUT", f"Invalid inputs ({details}). Fix them and try again."))

    if ctx.role not in spec.roles:
        return done(failure("NOT_ALLOWED", "This information is only available to the owner."))

    timeout = get_settings().tool_timeout_seconds
    try:
        result = await asyncio.wait_for(asyncio.to_thread(_call_sync, ctx, name, args), timeout=timeout)
    except asyncio.TimeoutError:
        return done(failure("TIMEOUT", f"The query took longer than {timeout:g} seconds."))
    except QueryPolicyNotConfigured as exc:
        if "change metric" in str(exc):
            return done(failure("BAD_INPUT", "Sorting by change is not available yet. Sort by quantity or revenue."))
        return done(_SERVER_PROBLEM, f"policy not configured: {exc}")
    except CoveragePolicyUnresolved as exc:
        return done(_SERVER_PROBLEM, f"coverage unknown: {exc}")
    except QueryInputError as exc:
        if str(exc).startswith(("restaurant_id", "Restaurant timezone")):
            return done(_SERVER_PROBLEM, f"bad server scope: {exc}")
        return done(failure("BAD_INPUT", str(exc)))
    except (RestaurantNotFound, QueryMetadataNotConfigured, TypeError) as exc:
        return done(_SERVER_PROBLEM, f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - a broken tool must not break the request
        log.exception("unexpected error in tool %s", name)
        return done(_SERVER_PROBLEM, f"{type(exc).__name__}: {exc}")

    if not isinstance(result, dict) or "ok" not in result:
        return done(_SERVER_PROBLEM, "function returned something that is not a response envelope")
    if name == "review_summary":
        result = _redact_reviews(result)
    return done(result)
