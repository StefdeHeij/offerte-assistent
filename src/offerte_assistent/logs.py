"""Structured logging: one JSON object per line on stdout.

Google Cloud Logging reads this format directly: "severity" sets the log level and
"message" the summary line, and every other field becomes searchable.

Privacy rule: never log what customers type (names, addresses, phone numbers).
Log only technical facts such as durations, token counts and status codes.
"""

import json
import logging
import sys
import time
from contextvars import ContextVar
from decimal import Decimal

# Set per request by the middleware in main.py, so every log line of that request carries it.
request_id: ContextVar[str] = ContextVar("request_id", default="")

# Attributes that every LogRecord has. Anything else was passed with `extra=` and is logged as a field.
# ("color_message" is uvicorn's coloured copy of the message: noise in JSON.)
_SKIP = {"message", "asctime", "taskName", "color_message"}
_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | _SKIP


def _to_json(value):
    # Amounts are Decimal in the app; as numbers, Cloud Logging can sum them in metrics.
    if isinstance(value, Decimal):
        return float(value)
    return str(value)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_") and value != "":
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=_to_json)


def _install_request_id_factory() -> None:
    """Stamp the request ID on each record when it is created, so it is still there
    if the record is formatted later (or by another handler). Installed only once."""
    default_factory = logging.getLogRecordFactory()
    if getattr(default_factory, "stamps_request_id", False):
        return

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = default_factory(*args, **kwargs)
        record.request_id = request_id.get()
        return record

    factory.stamps_request_id = True
    logging.setLogRecordFactory(factory)


def setup_logging(level: str = "INFO") -> None:
    _install_request_id_factory()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

    # Uvicorn's own loggers go through the same JSON handler.
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True

    # Uvicorn's access log includes the client IP address, which is personal data.
    # main.py logs every request itself, without the IP.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True

    # At DEBUG level these libraries log full requests, including what customers typed.
    # Keep them quiet whatever the app's own level is.
    for name in ("anthropic", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
