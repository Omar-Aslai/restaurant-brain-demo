"""The web server for the restaurant brain.

The frontend sends an owner's question to POST /ask with {question, restaurant_id, role}.
This file receives it, hands it to the brain, and sends back the structured answer
the chat screen renders (frontend/README.md, "Hooking up the real /ask").

Run from the backend folder:  uvicorn app.main:app --reload --port 8000
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from .brain import ConfigError, answer
from .config import get_settings
from .contracts import AskRequest, AskResponse
from .jsonutil import dumps
from .tools import TOOLS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

settings = get_settings()
log = logging.getLogger("brain.main")

# Opening a connection to a hosted PostgreSQL database takes a second or more (TLS through its pooler). Open a few
# when the server starts so the first owner question doesn't spend its 3-second budget on it.
WARM_CONNECTIONS = 3


def _warm_database() -> None:
    from sqlalchemy import text

    from memory.db import engine

    connections = [engine.connect() for _ in range(WARM_CONNECTIONS)]
    for connection in connections:
        connection.execute(text("SELECT 1"))
        connection.close()  # back to the pool, still open


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.data_backend == "db":
        try:
            _warm_database()
        except Exception:  # noqa: BLE001 - a cold start is slower, not broken
            log.exception("could not open database connections at startup")
    yield


app = FastAPI(title="Restaurant Brain", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.frontend_origins),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    """Lets anyone check that the server is running, and in which mode."""
    return {
        "status": "ok",
        "data_backend": settings.data_backend,
        "model": settings.model,
        "has_api_key": settings.has_api_key,
        "tools": len(TOOLS),
        "simulated_today": settings.simulated_today.isoformat() if settings.data_backend == "simulated" and settings.simulated_today else None,
    }


@app.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest, request: Request) -> Response:
    """Answers one owner question about one restaurant."""
    try:
        result = await answer(body, is_cancelled=request.is_disconnected)
    except ConfigError as exc:
        return JSONResponse(status_code=500, content={"status": "error", "code": "CONFIG", "answer": str(exc)})
    # Money stays exact (1240.00, never 1240.0000001): see jsonutil.py.
    return Response(content=dumps(result.model_dump()), media_type="application/json")
