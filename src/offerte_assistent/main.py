"""Web app: serves the demo page and the chat API.

Run locally:  uv run uvicorn offerte_assistent.main:app --reload
"""

import logging
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from .catalog import load_catalog
from .config import load_settings
from .llm import ai_reply
from .logs import request_id, setup_logging
from .mock import mock_reply
from .pricing import calculate_quote

STATIC = Path(__file__).parent / "static"
MAX_MESSAGES = 30  # only the most recent turns are sent to the model
MAX_CHARS = 4000  # per message
UNAVAILABLE = "De assistent is even niet bereikbaar."

setup_logging()
log = logging.getLogger("offerte_assistent")

settings = load_settings()
catalog = load_catalog()
app = FastAPI(title="Offerte-assistent", docs_url=None, redoc_url=None)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Give every request an ID and log one line per request (without the client IP)."""
    rid = uuid.uuid4().hex[:16]
    token = request_id.set(rid)
    start = time.perf_counter()
    status = 500
    try:
        try:
            response = await call_next(request)
        except Exception:
            # Caught here, not in an exception handler: those run outside this middleware,
            # where the request ID is already gone.
            log.exception("unhandled error")
            response = JSONResponse(status_code=500, content={"fout": UNAVAILABLE})
        status = response.status_code
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        # Docker calls /healthz every 30 seconds; only log it when it fails.
        if request.url.path != "/healthz" or status != 200:
            log.info(
                "%s %s %s",
                request.method,
                request.url.path,
                status,
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - start) * 1000),
                },
            )
        request_id.reset(token)


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    berichten: list[Message]


# The frontend shows the "fout" field, so every error response uses that shape.
@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"fout": "Ongeldig verzoek"})


@app.exception_handler(StarletteHTTPException)
async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    message = "Niet gevonden" if exc.status_code == 404 else "Verzoek niet mogelijk"
    return JSONResponse(status_code=exc.status_code, content={"fout": message})


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
async def healthz() -> dict:
    # async: answered on the event loop, so it still responds when every worker
    # thread is busy waiting for Claude.
    return {"status": "ok", "modus": settings.mode}


@app.get("/api/info")
def info() -> dict:
    return {
        "bedrijfsnaam": catalog.company_name,
        "modus": "live" if settings.mode == "live" else "demo",
        "artikelen": catalog.raw["artikelen"],
        "btw_percentage": catalog.raw["btw_percentage"],
    }


def prepare_messages(messages: list[Message]) -> list[dict]:
    """Keep the most recent turns, cap their length, and start with a customer message."""
    trimmed = [{"role": m.role, "content": m.content[:MAX_CHARS]} for m in messages][-MAX_MESSAGES:]
    while trimmed and trimmed[0]["role"] != "user":
        trimmed.pop(0)
    return trimmed


@app.post("/api/chat")
def chat(body: ChatRequest) -> JSONResponse:
    # A plain (sync) def: FastAPI runs it in a thread pool, so a slow AI call
    # does not block other requests.
    messages = prepare_messages(body.berichten)
    if not messages:
        return JSONResponse(status_code=422, content={"fout": "Geen bericht van de klant"})
    try:
        reply = mock_reply(messages) if settings.mode == "mock" else ai_reply(messages, catalog)
        reply["offerte"] = calculate_quote(reply.get("regels") or [], catalog)
    except Exception:
        log.exception("chat turn failed", extra={"mode": settings.mode, "turns": len(messages)})
        return JSONResponse(status_code=500, content={"fout": UNAVAILABLE})
    log.info(
        "chat turn",
        extra={
            "mode": settings.mode,
            "turns": len(messages),
            "chat_status": reply.get("status"),
            "quote_lines": len(reply["offerte"]["regels"]),
        },
    )
    return JSONResponse(reply)
