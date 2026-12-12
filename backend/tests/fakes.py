"""A scripted stand-in for anthropic.AsyncAnthropic, so the agent loop can be tested offline."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any


def text(answer: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=answer)], stop_reason=stop_reason,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20))


def tool(*calls: tuple[str, dict[str, Any]]) -> SimpleNamespace:
    blocks = [SimpleNamespace(type="tool_use", id=f"toolu_{i}", name=name, input=args) for i, (name, args) in enumerate(calls)]
    return SimpleNamespace(content=blocks, stop_reason="tool_use", usage=SimpleNamespace(input_tokens=100, output_tokens=20))


class FakeClient:
    """Returns the scripted responses in order and records what the agent sent."""

    def __init__(self, *responses: Any, delay: float = 0.0, error: Exception | None = None):
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.delay = delay
        self.error = error
        self.messages = self

    async def create(self, **kwargs: Any) -> Any:
        self.requests.append({**kwargs, "messages": list(kwargs.get("messages", []))})  # snapshot
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.responses.pop(0)
