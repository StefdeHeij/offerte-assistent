import os

import pytest

# Tests never call the real API: force mock mode before the app module is imported.
os.environ["APP_MODE"] = "mock"

from offerte_assistent.catalog import load_catalog  # noqa: E402


@pytest.fixture(scope="session")
def catalog():
    return load_catalog()


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    """Every test starts with empty rate-limit and budget counters and a closed circuit."""
    from offerte_assistent import main
    from offerte_assistent.limits import Budget, RateLimiter

    monkeypatch.setattr(main, "rate_limiter", RateLimiter(main.settings.rate_per_minute, main.settings.rate_per_day))
    monkeypatch.setattr(main, "budget", Budget(main.settings.max_cost_per_conversation, main.settings.max_cost_per_day))

    from offerte_assistent.fallback import CircuitBreaker

    monkeypatch.setattr(main, "breaker", CircuitBreaker())
