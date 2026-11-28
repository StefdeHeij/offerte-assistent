import json
import logging
import sys
from decimal import Decimal
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from offerte_assistent import llm, main
from offerte_assistent.config import Settings
from offerte_assistent.logs import JsonFormatter, request_id

SECRET = "Jan Jansen, Dorpsstraat 1, 06-12345678"


def as_json(record: logging.LogRecord) -> dict:
    return json.loads(JsonFormatter().format(record))


def test_formatter_writes_one_json_object_with_extra_fields():
    token = request_id.set("abc123")
    try:
        record = logging.getLogger("x").makeRecord("x", logging.WARNING, __file__, 1, "hello %s", ("world",), None)
    finally:
        request_id.reset(token)
    record.duration_ms = 12
    entry = as_json(record)  # formatted after the request ended: the ID is still there
    assert entry["severity"] == "WARNING"
    assert entry["message"] == "hello world"
    assert entry["duration_ms"] == 12
    assert entry["request_id"] == "abc123"
    assert entry["time"].endswith("Z")


def test_formatter_includes_exception():
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    assert "ValueError: boom" in as_json(record)["exception"]


def test_every_response_has_a_request_id():
    r = TestClient(main.app).get("/api/info")
    assert len(r.headers["X-Request-ID"]) == 16


def test_requests_are_logged_without_customer_text(caplog):
    caplog.set_level(logging.INFO)
    TestClient(main.app).post(
        "/api/chat", json={"gesprek_id": "test-gesprek-1", "berichten": [{"role": "user", "content": SECRET}]}
    )
    lines = [as_json(r) for r in caplog.records]
    assert any(e.get("path") == "/api/chat" and e.get("status") == 200 for e in lines)
    assert any(e["message"] == "chat turn" for e in lines)
    assert all(e.get("request_id") for e in lines if e["logger"] == "offerte_assistent")
    assert SECRET not in json.dumps(lines)


def test_healthz_is_not_logged_when_ok(caplog):
    caplog.set_level(logging.INFO)
    TestClient(main.app).get("/healthz")
    assert not any(getattr(r, "path", None) == "/healthz" for r in caplog.records)


def api_error(status: int) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status, request=request, headers={"request-id": "req_123"})
    # The SDK's error text can echo the request: simulate that with customer text.
    return anthropic.APIStatusError(f"invalid input: {SECRET}", response=response, body=None)


class FakeMessages:
    def __init__(self, errors=()):
        self.kwargs = None
        self.calls = 0
        self.errors = list(errors)  # raised by the first calls, in order

    def create(self, **kwargs):
        self.kwargs = kwargs
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        text = json.dumps({"antwoord": "Dag", "status": "vragen", "aanvraag": {}, "regels": [], "bezoekmomenten": []})
        return SimpleNamespace(
            model=llm.MODEL,
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1200, output_tokens=150),
            content=[SimpleNamespace(type="text", text=text)],
        )


@pytest.fixture
def fake_claude(monkeypatch):
    messages = FakeMessages()
    monkeypatch.setattr(llm, "_client", SimpleNamespace(beta=SimpleNamespace(messages=messages)))
    return messages


def test_claude_call_is_capped_and_logged(fake_claude, catalog, caplog):
    caplog.set_level(logging.INFO)
    reply = llm.ai_reply([{"role": "user", "content": SECRET}], catalog)
    assert reply["antwoord"] == "Dag"
    assert fake_claude.kwargs["max_tokens"] == llm.MAX_TOKENS
    entry = next(as_json(r) for r in caplog.records if r.getMessage() == "claude call")
    assert entry["input_tokens"] == 1200
    assert entry["output_tokens"] == 150
    assert SECRET not in json.dumps(entry)


def test_client_has_timeout_and_no_sdk_retries(monkeypatch, catalog):
    created = {}

    class FakeAnthropic:
        api_key = "test-key"
        auth_token = credentials = None

        def __init__(self, **kwargs):
            created.update(kwargs)
            self.beta = SimpleNamespace(messages=FakeMessages())

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(anthropic, "Anthropic", FakeAnthropic)
    llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    assert created == {"timeout": llm.TIMEOUT, "max_retries": 0}


def use_fake(monkeypatch, messages):
    monkeypatch.setattr(llm, "_client", SimpleNamespace(beta=SimpleNamespace(messages=messages)))
    monkeypatch.setattr(llm, "RETRY_DELAY", 0)


@pytest.mark.parametrize("status", [429, 500, 529])
def test_temporary_error_is_retried_once(monkeypatch, catalog, status):
    messages = FakeMessages(errors=[api_error(status)])
    use_fake(monkeypatch, messages)
    assert llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)["antwoord"] == "Dag"
    assert messages.calls == 2


def test_connection_error_is_retried(monkeypatch, catalog):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    messages = FakeMessages(errors=[anthropic.APITimeoutError(request=request)])
    use_fake(monkeypatch, messages)
    llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    assert messages.calls == 2


def test_gives_up_after_two_attempts(monkeypatch, catalog):
    messages = FakeMessages(errors=[api_error(529), api_error(529), api_error(529)])
    use_fake(monkeypatch, messages)
    with pytest.raises(llm.ClaudeUnavailable):
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    assert messages.calls == llm.ATTEMPTS


def test_permanent_error_is_not_retried(monkeypatch, catalog):
    messages = FakeMessages(errors=[api_error(400)])
    use_fake(monkeypatch, messages)
    with pytest.raises(llm.ClaudeUnavailable):
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    assert messages.calls == 1


def test_api_failure_logs_no_customer_text(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    use_fake(monkeypatch, FakeMessages(errors=[api_error(400)]))
    monkeypatch.setattr(main, "settings", Settings(mode="live"))
    r = TestClient(main.app).post(
        "/api/chat", json={"gesprek_id": "test-gesprek-1", "berichten": [{"role": "user", "content": SECRET}]}
    )
    assert r.status_code == 200  # answered by the questionnaire
    lines = [as_json(rec) for rec in caplog.records]
    assert any(e["message"] == "fallback questionnaire" for e in lines)
    failed = next(e for e in lines if e["message"] == "claude call failed")
    assert failed["status_code"] == 400
    assert failed["api_request_id"] == "req_123"
    assert SECRET not in json.dumps(lines)


def test_unhandled_error_keeps_request_id(monkeypatch, caplog):
    caplog.set_level(logging.INFO)

    def crash(*_):
        raise RuntimeError("boom")

    monkeypatch.setattr(main, "calculate_quote", crash)
    r = TestClient(main.app, raise_server_exceptions=False).post(
        "/api/chat", json={"gesprek_id": "test-gesprek-1", "berichten": [{"role": "user", "content": "hallo"}]}
    )
    assert r.status_code == 500
    rid = r.headers["X-Request-ID"]
    logged = [as_json(rec) for rec in caplog.records if rec.name == "offerte_assistent"]
    assert logged and all(e["request_id"] == rid for e in logged)


def test_uvicorn_access_log_is_off():
    assert logging.getLogger("uvicorn.access").disabled
    assert logging.getLogger("anthropic").level == logging.WARNING


def test_amounts_are_logged_as_numbers():
    record = logging.getLogger("x").makeRecord("x", logging.INFO, __file__, 1, "cost", (), None)
    record.cost_usd = Decimal("0.014")
    assert as_json(record)["cost_usd"] == 0.014
