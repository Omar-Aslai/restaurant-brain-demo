"""The agent loop: Claude <-> tools until Claude has an answer.

    question -> Claude (with system prompt + tools)
             -> Claude asks for one or more functions
             -> we run them (executor.run_tool) and send the results back
             -> repeat until Claude answers in text, or a limit is hit

Limits, so one question can never run forever or cost too much:
  - max_steps: at most this many Claude calls per question
  - deadline: the whole loop must finish within this many seconds (the chat screen gives up at 8)
  - is_cancelled: checked before every Claude call; stops early if the user left

The `client` argument is anything with an async `messages.create(...)` like
anthropic.AsyncAnthropic. Tests pass a fake one, so the loop runs without an API key.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from .contracts import AgentRun, RequestContext, ToolCall
from .executor import run_tool
from .jsonutil import dumps
from .prompts import build_system_prompt
from .tools import claude_tools

log = logging.getLogger("brain.agent")

CancelCheck = Callable[[], Awaitable[bool]]

FALLBACK_TIMEOUT = "I couldn't get that right now, please try again."
FALLBACK_ERROR = "Something went wrong on our side. Please try again."
TOO_LONG = "That answer came out too long. Could you ask about something more specific?"


def _block(block: Any, key: str, default: Any = None) -> Any:
    return block.get(key, default) if isinstance(block, dict) else getattr(block, key, default)


def _text_of(content: list[Any]) -> str:
    return "".join(_block(b, "text", "") for b in content if _block(b, "type") == "text").strip()


# Earlier chat messages sent with a follow-up question. Only the answer text is kept, never
# earlier tool results, so a long chat stays fast and cheap.
HISTORY_MAX_TURNS = 6        # the last 3 questions and their answers
HISTORY_MAX_CHARS = 2000     # per message; longer ones are cut, keeping the start
NO_ANSWER = "(No answer was shown for this question.)"
# Stands in for the answer to a question the owner interrupted. The prompt ("Earlier messages")
# tells Claude how to read it: the next message usually corrects or replaces that question.
INTERRUPTED = "(Not answered: the owner sent a new message before this was answered.)"


def history_messages(history: list[Any] | None) -> list[dict[str, Any]]:
    """Turns the chat screen's history into messages Claude accepts.

    Claude needs user and assistant turns alternating, starting with the user, and the
    new question is appended as the next user turn, so the history must end with an
    assistant turn. The chat screen can break those rules (a question whose request
    failed, or that the owner interrupted, has no answer), so this repairs them instead
    of rejecting the request.
    """
    turns: list[dict[str, str]] = []
    last_interrupted = False  # was the most recent question interrupted?

    def fill_answer() -> None:
        turns.append({"role": "assistant", "content": INTERRUPTED if last_interrupted else NO_ANSWER})

    for item in history or []:
        role, content = _block(item, "role"), str(_block(item, "content", "") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        if len(content) > HISTORY_MAX_CHARS:
            content = content[:HISTORY_MAX_CHARS].rstrip() + " [...]"
        if turns and turns[-1]["role"] == role:
            if role == "user":  # a question that got no answer, then another question
                fill_answer()
            else:  # two answers in a row: keep both as one turn
                turns[-1]["content"] += "\n\n" + content
                continue
        turns.append({"role": role, "content": content})
        if role == "user":
            last_interrupted = bool(_block(item, "interrupted", False))
    if turns and turns[-1]["role"] == "user":
        fill_answer()
    turns = turns[-HISTORY_MAX_TURNS:]
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return turns


async def run_agent(
    ctx: RequestContext,
    question: str,
    *,
    client: Any,
    model: str,
    max_steps: int = 5,
    deadline_seconds: float = 7.5,
    max_tokens: int = 700,
    is_cancelled: CancelCheck | None = None,
    history: list[Any] | None = None,
) -> AgentRun:
    started = time.monotonic()
    run = AgentRun(answer="")
    system = [{"type": "text", "text": build_system_prompt(ctx), "cache_control": {"type": "ephemeral"}}]
    tools = claude_tools()
    messages: list[dict[str, Any]] = [*history_messages(history), {"role": "user", "content": question}]

    def time_left() -> float:
        return deadline_seconds - (time.monotonic() - started)

    while run.steps < max_steps:
        if is_cancelled is not None and await is_cancelled():
            run.stop, run.answer = "cancelled", ""
            return run
        remaining = time_left()
        if remaining < 1.0:
            run.stop, run.answer = "deadline", FALLBACK_TIMEOUT
            return run

        try:
            response = await asyncio.wait_for(
                client.messages.create(
                    model=model, max_tokens=max_tokens, system=system, tools=tools, messages=messages,
                ),
                timeout=remaining,
            )
        except asyncio.TimeoutError:
            run.stop, run.answer = "deadline", FALLBACK_TIMEOUT
            return run
        except Exception as exc:  # noqa: BLE001 - API errors become a clean answer, not a 500
            log.exception("Claude API call failed (request %s)", ctx.request_id)
            run.stop, run.answer, run.error = "api_error", FALLBACK_ERROR, f"{type(exc).__name__}: {exc}"
            return run

        run.steps += 1
        usage = _block(response, "usage")
        if usage is not None:
            run.input_tokens += int(_block(usage, "input_tokens", 0) or 0)
            run.output_tokens += int(_block(usage, "output_tokens", 0) or 0)

        content = list(_block(response, "content", []) or [])
        stop_reason = _block(response, "stop_reason")
        tool_uses = [b for b in content if _block(b, "type") == "tool_use"]

        if stop_reason != "tool_use" or not tool_uses:
            run.answer = _text_of(content)
            run.stop = stop_reason if stop_reason in ("refusal", "max_tokens") else "end_turn"
            if not run.answer:
                run.answer = FALLBACK_ERROR if stop_reason != "refusal" else "I can't help with that."
            return run

        # Run every function Claude asked for this turn, in parallel.
        calls: list[ToolCall] = await asyncio.gather(*[
            run_tool(ctx, _block(b, "id"), _block(b, "name"), _block(b, "input") or {}) for b in tool_uses
        ])
        run.calls.extend(calls)
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": dumps(call.result), "is_error": not call.ok}
            for call in calls
        ]})

    run.stop = "max_steps"
    run.answer = FALLBACK_TIMEOUT
    return run
