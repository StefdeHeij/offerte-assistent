"""Web app: serves the demo page and the chat API.

Run locally:  uv run uvicorn offerte_assistent.main:app --reload
"""

import logging
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException

from .catalog import load_catalog
from .config import load_settings
from .fallback import CircuitBreaker, fallback_reply, in_fallback
from .limits import Budget, RateLimiter, client_key, cost_usd
from .llm import MAX_TOKENS, ClaudeUnavailable, ai_reply
from .logs import request_id, setup_logging
from .mock import mock_reply
from .pricing import calculate_quote

STATIC = Path(__file__).parent / "static"
MAX_MESSAGES = 30  # only the most recent turns are sent to the model
MAX_CHARS = 4000  # per message
UNAVAILABLE = "De assistent is even niet bereikbaar."
SYSTEM_PROMPT_TOKENS = 3000  # generous: the prompt with price list and free slots
TOO_MANY = "U stuurt veel berichten achter elkaar. Probeer het over een paar minuten opnieuw."

setup_logging()
log = logging.getLogger("offerte_assistent")

settings = load_settings()
catalog = load_catalog()
rate_limiter = RateLimiter(settings.rate_per_minute, settings.rate_per_day)
budget = Budget(settings.max_cost_per_conversation, settings.max_cost_per_day)
breaker = CircuitBreaker(threshold=3, cooldown=60.0)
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
        # Health checks run every few seconds; only log them when they fail.
        if request.url.path not in HEALTH_PATHS or status != 200:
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
    # Random ID the page creates when a conversation starts; used to track its cost.
    gesprek_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]{8,64}$")]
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


# /healthz for Docker and Cloud Run's own probes (inside the container). From the internet,
# Cloud Run's front end reserves paths ending in "z", so external checks use /health.
HEALTH_PATHS = ("/healthz", "/health")


@app.get("/healthz")
@app.get("/health")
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


def client_address(request: Request) -> str:
    """The visitor's IP address, used only as a key for the rate limit (never logged).

    Behind a proxy the connection comes from the proxy, which appends the real address to
    X-Forwarded-For. Only the entries added by our own proxies can be trusted: anything
    further left was sent by the client and can be forged.
    """
    hops = settings.trusted_proxy_hops
    if hops:
        # A client can send several X-Forwarded-For headers: read them all, in order.
        joined = ",".join(request.headers.getlist("x-forwarded-for"))
        forwarded = [a.strip() for a in joined.split(",") if a.strip()]
        if len(forwarded) >= hops:
            return forwarded[-hops]
    return request.client.host if request.client else "unknown"


def worst_case_cost(messages: list[dict]) -> Decimal:
    """An upper estimate for one Claude call, booked before the call is made.
    Assumes 2 characters per token (Dutch averages more) plus the system prompt,
    and a reply of the full MAX_TOKENS."""
    chars = sum(len(m["content"]) for m in messages)
    return cost_usd(chars // 2 + SYSTEM_PROMPT_TOKENS, MAX_TOKENS)


def prepare_messages(messages: list[Message]) -> list[dict]:
    """Keep the most recent turns, cap their length, and start with a customer message."""
    trimmed = [{"role": m.role, "content": m.content[:MAX_CHARS]} for m in messages][-MAX_MESSAGES:]
    while trimmed and trimmed[0]["role"] != "user":
        trimmed.pop(0)
    return trimmed


@app.post("/api/chat")
def chat(body: ChatRequest, request: Request) -> JSONResponse:
    # A plain (sync) def: FastAPI runs it in a thread pool, so a slow AI call
    # does not block other requests.
    messages = prepare_messages(body.berichten)
    if not messages:
        return JSONResponse(status_code=422, content={"fout": "Geen bericht van de klant"})

    if (wait := rate_limiter.check(client_key(client_address(request)))) is not None:
        log.warning("rate limited", extra={"retry_after_s": wait})
        return JSONResponse(status_code=429, content={"fout": TOO_MANY}, headers={"Retry-After": str(wait)})

    conversation = body.gesprek_id
    try:
        reply = live_reply(messages, conversation) if settings.mode == "live" else mock_reply(messages)
        reply["offerte"] = calculate_quote(reply.get("regels") or [], catalog)
    except Exception:
        log.exception(
            "chat turn failed", extra={"mode": settings.mode, "turns": len(messages), "conversation": conversation}
        )
        return JSONResponse(status_code=500, content={"fout": UNAVAILABLE})
    log.info(
        "chat turn",
        extra={
            "mode": settings.mode,
            "conversation": conversation,
            "turns": len(messages),
            "chat_status": reply.get("status"),
            "quote_lines": len(reply["offerte"]["regels"]),
        },
    )
    return JSONResponse(reply)


def live_reply(messages: list[dict], conversation: str) -> dict:
    """Claude when possible; otherwise the fixed questionnaire, so no request gets lost."""
    reason = None
    if in_fallback(messages):
        reason = "questionnaire started"  # finish it, even if Claude is back
    elif cap := budget.reserve(conversation, reserved := worst_case_cost(messages)):
        reason = f"{cap} budget reached"
    elif not breaker.allow():
        budget.settle(conversation, reserved, Decimal(0))
        reason = "circuit open"
    else:
        spent = Decimal(0)
        reported = False  # every allowed call must report to the breaker, or a trial stays open

        def record_cost(amount: Decimal) -> None:
            nonlocal spent
            spent = amount

        def api_works() -> None:
            nonlocal reported
            reported = True
            if breaker.success():
                log.info("circuit closed")

        try:
            reply = ai_reply(messages, catalog, record_cost)
            api_works()
            return reply
        except ClaudeUnavailable as exc:
            reported = True
            if breaker.failure():
                log.error("circuit opened", extra={"cooldown_s": breaker.cooldown})
            reason = f"claude unavailable: {exc}"
        except Exception as exc:
            # Claude answered, but the reply was unusable (cut off, invalid JSON). The API itself works.
            api_works()
            log.exception("unusable reply", extra={"conversation": conversation})
            reason = f"unusable reply: {type(exc).__name__}"
        finally:
            if not reported:  # interrupted by something that isn't an Exception
                breaker.failure()
            # Replace the reservation with what the call really cost (0 if Claude never answered).
            total = budget.settle(conversation, reserved, spent)
            log.info(
                "cost",
                extra={
                    "conversation": conversation,
                    "cost_usd": spent,
                    "conversation_cost_usd": total.conversation,
                    "day_cost_usd": total.today,
                },
            )
    # A questionnaire that continues is routine; a new switch to it is worth a warning.
    level = logging.INFO if reason == "questionnaire started" else logging.WARNING
    log.log(level, "fallback questionnaire", extra={"conversation": conversation, "reason": reason})
    return fallback_reply(messages)
