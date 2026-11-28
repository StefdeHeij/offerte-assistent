import json
import threading
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from offerte_assistent import fallback, limits, llm, main
from offerte_assistent.config import Settings, load_settings
from offerte_assistent.limits import Budget, RateLimiter, client_key, cost_usd

CHAT = {"gesprek_id": "test-gesprek-1", "berichten": [{"role": "user", "content": "hallo"}]}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


# ---------------------------------------------------------------- cost


def test_cost_uses_list_prices():
    # 1,000 input tokens at $4/MTok + 500 output tokens at $20/MTok
    assert cost_usd(1000, 500) == Decimal("0.014")


# ---------------------------------------------------------------- rate limiter


def test_rate_limit_per_minute_then_window_slides():
    clock = Clock()
    limiter = RateLimiter(per_minute=3, per_day=100, clock=clock)
    assert [limiter.check("a") for _ in range(3)] == [None, None, None]
    assert limiter.check("a") == 61  # wait until the first request is a minute old
    assert limiter.check("b") is None  # other clients are not affected
    clock.now += 61
    assert limiter.check("a") is None


def test_rate_limit_per_day():
    clock = Clock()
    limiter = RateLimiter(per_minute=100, per_day=5, clock=clock)
    for _ in range(5):
        assert limiter.check("a") is None
        clock.now += 120
    assert limiter.check("a") > 60
    clock.now += 86_400
    assert limiter.check("a") is None


def test_refused_requests_do_not_count():
    clock = Clock()
    limiter = RateLimiter(per_minute=1, per_day=100, clock=clock)
    limiter.check("a")
    for _ in range(10):
        limiter.check("a")  # refused
    clock.now += 61
    assert limiter.check("a") is None


def test_retry_after_covers_the_longest_full_window():
    clock = Clock()
    limiter = RateLimiter(per_minute=1, per_day=1, clock=clock)
    limiter.check("a")
    assert limiter.check("a") > 86_000  # the day limit decides, not the minute


@pytest.mark.parametrize(("per_minute", "per_day"), [(0, 100), (10, 0)])
def test_zero_limit_is_refused(per_minute, per_day):
    with pytest.raises(ValueError):
        RateLimiter(per_minute, per_day)


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),  # same customer, same key
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("unknown", "unknown"),
    ],
)
def test_client_key(address, key):
    assert client_key(address) == key


def test_rate_limiter_forgets_oldest_clients(monkeypatch):
    monkeypatch.setattr(limits, "MAX_TRACKED", 3)
    limiter = RateLimiter(per_minute=1, per_day=1)
    for client in "abcd":
        limiter.check(client)
    assert list(limiter.hits) == ["b", "c", "d"]


# ---------------------------------------------------------------- budget


def test_conversation_cap():
    budget = Budget(per_conversation=Decimal("0.10"), per_day=Decimal("5"))
    assert budget.reserve("g1", Decimal("0.06")) is None
    budget.settle("g1", Decimal("0.06"), Decimal("0.04"))  # the real cost was lower
    assert budget.conversations["g1"] == Decimal("0.04")
    assert budget.reserve("g1", Decimal("0.06")) is None
    budget.settle("g1", Decimal("0.06"), Decimal("0.06"))
    assert budget.reserve("g1", Decimal("0.06")) == "conversation"
    assert budget.reserve("g2", Decimal("0.06")) is None


def test_day_cap_and_reset_next_day():
    day = [date(2026, 11, 28)]
    budget = Budget(per_conversation=Decimal("1"), per_day=Decimal("0.20"), today=lambda: day[0])
    budget.reserve("g1", Decimal("0.15"))
    assert budget.reserve("g2", Decimal("0.10")) == "day"
    day[0] = date(2026, 11, 29)
    assert budget.reserve("g2", Decimal("0.10")) is None


def test_settle_after_midnight_never_goes_negative():
    day = [date(2026, 11, 28)]
    budget = Budget(per_conversation=Decimal("1"), per_day=Decimal("1"), today=lambda: day[0])
    budget.reserve("g1", Decimal("0.50"))
    day[0] = date(2026, 11, 29)
    spend = budget.settle("g1", Decimal("0.50"), Decimal("0.01"))
    assert spend.today == Decimal(0)


def test_parallel_requests_cannot_overshoot_the_cap():
    budget = Budget(per_conversation=Decimal("1"), per_day=Decimal("1"))
    results = []
    threads = [
        threading.Thread(target=lambda c=f"g{i}": results.append(budget.reserve(c, Decimal("0.30")))) for i in range(10)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(None) == 3  # 3 x 0.30 fits in 1.00, a 4th would not
    assert budget.spent_today == Decimal("0.90")


# ---------------------------------------------------------------- client address


def request_from(peer: str, forwarded: str | None):
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    from starlette.requests import Request

    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


@pytest.mark.parametrize(
    ("hops", "forwarded", "expected"),
    [
        (0, "6.6.6.6", "10.0.0.1"),  # no proxy trusted: the header is ignored
        (1, "203.0.113.7", "203.0.113.7"),
        (1, "6.6.6.6, 203.0.113.7", "203.0.113.7"),  # a forged entry on the left is ignored
        (1, None, "10.0.0.1"),
    ],
)
def test_client_address(monkeypatch, hops, forwarded, expected):
    monkeypatch.setattr(main, "settings", Settings(mode="mock", trusted_proxy_hops=hops))
    assert main.client_address(request_from("10.0.0.1", forwarded)) == expected


def test_forged_extra_forwarded_header_is_ignored(monkeypatch):
    from starlette.requests import Request

    monkeypatch.setattr(main, "settings", Settings(mode="mock", trusted_proxy_hops=1))
    headers = [(b"x-forwarded-for", b"6.6.6.6"), (b"x-forwarded-for", b"203.0.113.7")]
    request = Request({"type": "http", "headers": headers, "client": ("10.0.0.1", 1234)})
    assert main.client_address(request) == "203.0.113.7"


# ---------------------------------------------------------------- API


def test_chat_is_rate_limited(monkeypatch):
    monkeypatch.setattr(main, "rate_limiter", RateLimiter(per_minute=2, per_day=100))
    client = TestClient(main.app)
    assert [client.post("/api/chat", json=CHAT).status_code for _ in range(2)] == [200, 200]
    r = client.post("/api/chat", json=CHAT)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    assert r.json() == {"fout": main.TOO_MANY}


@pytest.mark.parametrize("gesprek_id", [None, "", "kort", "a b c d e f g h", "x" * 65])
def test_conversation_id_is_required_and_checked(gesprek_id):
    body = {"berichten": CHAT["berichten"]} | ({} if gesprek_id is None else {"gesprek_id": gesprek_id})
    assert TestClient(main.app).post("/api/chat", json=body).status_code == 422


def fake_ai_costing(amount):
    def fake(messages, catalog, on_cost=None):
        on_cost(Decimal(amount))
        return {"antwoord": "ok", "status": "vragen", "aanvraag": {}, "regels": [], "bezoekmomenten": []}

    return fake


def test_cost_is_tracked_and_cap_stops_the_conversation(monkeypatch):
    estimate = main.worst_case_cost(CHAT["berichten"])  # about $0.05
    monkeypatch.setattr(main, "settings", Settings(mode="live"))
    monkeypatch.setattr(main, "budget", Budget(per_conversation=estimate * 2, per_day=Decimal("5")))
    monkeypatch.setattr(main, "ai_reply", fake_ai_costing("0.03"))
    client = TestClient(main.app)
    assert client.post("/api/chat", json=CHAT).status_code == 200
    assert main.budget.conversations["test-gesprek-1"] == Decimal("0.03")  # the real cost, not the estimate
    for _ in range(10):
        if client.post("/api/chat", json=CHAT).json()["antwoord"].startswith(fallback.INTRO):
            break
    assert main.budget.conversations["test-gesprek-1"] <= estimate * 2
    assert client.post("/api/chat", json=CHAT).json()["antwoord"].startswith(fallback.INTRO)
    other = CHAT | {"gesprek_id": "test-gesprek-2"}
    assert client.post("/api/chat", json=other).json()["antwoord"] == "ok"  # other conversations still get Claude


def test_failed_call_releases_its_reservation(monkeypatch):
    def broken(*_):
        raise RuntimeError("API down")

    monkeypatch.setattr(main, "settings", Settings(mode="live"))
    monkeypatch.setattr(main, "ai_reply", broken)
    assert TestClient(main.app).post("/api/chat", json=CHAT).status_code == 200  # the questionnaire answers
    assert main.budget.spent_today == Decimal(0)


@pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal", "end_turn"])
def test_unusable_reply_is_still_paid_for(monkeypatch, catalog, stop_reason):
    response = SimpleNamespace(
        model=llm.MODEL,
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=1000, output_tokens=500),
        content=[SimpleNamespace(type="text", text="geen json")],
    )
    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=lambda **_: response)))
    monkeypatch.setattr(llm, "_client", fake)
    paid = []
    try:
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog, paid.append)
    except (RuntimeError, json.JSONDecodeError):
        pass
    assert paid == [Decimal("0.014")]


def test_mock_mode_has_no_budget(monkeypatch):
    monkeypatch.setattr(main, "budget", Budget(per_conversation=Decimal("0"), per_day=Decimal("0")))
    assert TestClient(main.app).post("/api/chat", json=CHAT).status_code == 200


# ---------------------------------------------------------------- config


def test_limits_come_from_environment(monkeypatch):
    monkeypatch.setenv("APP_MODE", "mock")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "5")
    monkeypatch.setenv("MAX_COST_PER_DAY_USD", "2.50")
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    s = load_settings()
    assert (s.rate_per_minute, s.rate_per_day) == (5, 100)
    assert s.max_cost_per_day == Decimal("2.50")
    assert s.trusted_proxy_hops == 1


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("RATE_LIMIT_PER_MINUTE", "tien"),
        ("RATE_LIMIT_PER_MINUTE", "-1"),
        ("RATE_LIMIT_PER_MINUTE", "1.5"),
        ("RATE_LIMIT_PER_DAY", "0"),
        ("MAX_COST_PER_DAY_USD", "NaN"),
        ("MAX_COST_PER_DAY_USD", "Infinity"),
        ("MAX_COST_PER_CONVERSATION_USD", "-0.01"),
    ],
)
def test_bad_limit_stops_startup(monkeypatch, name, value):
    monkeypatch.setenv("APP_MODE", "mock")
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        load_settings()


def test_cloud_run_trusts_one_proxy_by_default(monkeypatch):
    monkeypatch.setenv("APP_MODE", "mock")
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    monkeypatch.delenv("K_SERVICE", raising=False)
    assert load_settings().trusted_proxy_hops == 0
    monkeypatch.setenv("K_SERVICE", "offerte-assistent")
    assert load_settings().trusted_proxy_hops == 1
