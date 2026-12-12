"""
AI chat data verification file. Frontend must give that backend requires.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Role = Literal["owner", "manager", "platform_internal"]


@dataclass(frozen=True)
class RequestContext:
    """Everything the server knows about one /ask request. Built server-side only."""

    request_id: str
    restaurant_id: str          # UUID string; from server config, never from the request body
    restaurant_name: str
    timezone: str
    today: date                 # restaurant-local date
    now: datetime               # restaurant-local, timezone-aware
    role: Role
    data_backend: str           # "simulated" or "db"


@dataclass
class ToolCall:
    """One function call Claude asked for, and what came back."""

    id: str
    name: str
    input: dict[str, Any]
    result: dict[str, Any]          # the {ok, data, meta} or {ok: false, error, meta} envelope
    elapsed_ms: int = 0
    internal_error: str | None = None   # server-side bug or policy problem; logged, never shown to Claude

    @property
    def ok(self) -> bool:
        return bool(self.result.get("ok"))

    @property
    def code(self) -> str | None:
        return None if self.ok else (self.result.get("error") or {}).get("code")


@dataclass
class AgentRun:
    answer: str
    calls: list[ToolCall] = field(default_factory=list)
    stop: str = "end_turn"          # end_turn | max_steps | deadline | cancelled | api_error | refusal | max_tokens
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None


# ------------------------------------------------------------------ HTTP ----

class ChatTurn(BaseModel):
    """One earlier message in the chat, sent so follow-up questions make sense."""
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)
    # True on a question the owner interrupted by sending a new message before it was answered.
    interrupted: bool = False


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    restaurant_id: str | None = None   # accepted for compatibility; the server decides the restaurant
    role: str = "owner"
    # Earlier messages, oldest first, without the current question. Optional: a request without
    # it is answered as a fresh question. The server keeps only the most recent few (agent.py).
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


class AnswerMeta(BaseModel):
    period: str = ""
    source: str = ""
    as_of: str = ""
    stale: bool | str = False
    note: str | None = None


class AskResponse(BaseModel):
    status: Literal["ok", "no_data", "error"]
    code: str | None = None
    answer: str
    detail: str | None = None
    fn: str | None = None
    group: str | None = None
    view: str | None = None
    data: list[dict[str, Any]] | None = None
    columns: list[dict[str, Any]] | None = None
    meta: AnswerMeta | None = None
    followups: list[str] | None = None
    used_placeholder: bool = False
    functions_called: list[str] = Field(default_factory=list)
    request_id: str | None = None
