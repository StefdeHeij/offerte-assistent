"""Web app: serves the demo page and the chat API.

Run locally:  uv run uvicorn offerte_assistent.main:app --reload
"""

import logging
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
from .mock import mock_reply
from .pricing import calculate_quote

STATIC = Path(__file__).parent / "static"
MAX_MESSAGES = 30  # only the most recent turns are sent to the model
MAX_CHARS = 4000  # per message
UNAVAILABLE = "De assistent is even niet bereikbaar."

log = logging.getLogger("offerte_assistent")

settings = load_settings()
catalog = load_catalog()
app = FastAPI(title="Offerte-assistent", docs_url=None, redoc_url=None)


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


@app.exception_handler(Exception)
async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled error", exc_info=exc)
    return JSONResponse(status_code=500, content={"fout": UNAVAILABLE})


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz() -> dict:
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
        log.exception("chat turn failed")
        return JSONResponse(status_code=500, content={"fout": UNAVAILABLE})
    return JSONResponse(reply)
