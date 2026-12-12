"""Settings, read once from the environment (or the repo-root .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")


# Limits. These are fixed in code, not read from .env.
# The chat screen gives up after 8 seconds, so keep the deadline under that.
AGENT_DEADLINE_SECONDS = 7.5    # whole /ask request budget
AGENT_MAX_STEPS = 5             # max Claude calls per question
TOOL_TIMEOUT_SECONDS = 3.0      # per function (spec: 3 seconds)
MAX_ANSWER_TOKENS = 1500


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str | None
    model: str
    data_backend: str               # "simulated" or "db"
    restaurant_id: str | None       # server-side restaurant scope (db mode); never taken from the request
    restaurant_name: str            # db mode; simulated mode uses the simulated restaurant
    restaurant_timezone: str        # db mode; simulated mode uses the simulated restaurant
    simulated_today: date | None    # pin "today" in simulated mode so "last week" has data
    agent_deadline_seconds: float   # whole /ask request budget; the UI gives up at 8s
    agent_max_steps: int            # max Claude calls per question
    tool_timeout_seconds: float     # per function (spec: 3 seconds)
    max_answer_tokens: int
    frontend_origins: tuple[str, ...]
    qa_log_path: Path
    coverage_policy: str            # db mode only: "run_log" (default) or "assume_covered" (local testing)

    @property
    def has_api_key(self) -> bool:
        return bool(self.anthropic_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    backend = os.getenv("DATA_BACKEND", "simulated").strip().lower()
    sim_today = os.getenv("SIMULATED_TODAY", "2026-12-03").strip()
    origins = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
    return Settings(
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        model=os.getenv("CLAUDE_MODEL", "claude-haiku-5-5"),
        data_backend=backend if backend in ("simulated", "db") else "simulated",
        restaurant_id=os.getenv("RESTAURANT_ID") or None,
        restaurant_name=os.getenv("RESTAURANT_NAME", "your restaurant"),
        restaurant_timezone=os.getenv("RESTAURANT_TIMEZONE", "America/Los_Angeles"),
        simulated_today=date.fromisoformat(sim_today) if sim_today and sim_today.lower() != "real" else None,
        agent_deadline_seconds=AGENT_DEADLINE_SECONDS,
        agent_max_steps=AGENT_MAX_STEPS,
        tool_timeout_seconds=TOOL_TIMEOUT_SECONDS,
        max_answer_tokens=MAX_ANSWER_TOKENS,
        frontend_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
        qa_log_path=Path(os.getenv("QA_LOG_PATH", REPO_ROOT / "backend" / "logs" / "qa_log.jsonl")),
        coverage_policy=os.getenv("COVERAGE_POLICY", "run_log").strip().lower(),
    )
