import pytest

from offerte_assistent.config import load_settings


@pytest.fixture
def env(monkeypatch):
    for name in ("APP_MODE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_defaults_to_mock_without_credentials(env):
    assert load_settings().mode == "mock"


def test_defaults_to_live_with_credentials(env):
    env.setenv("ANTHROPIC_API_KEY", "test-key")
    assert load_settings().mode == "live"


def test_explicit_mock_wins_over_credentials(env):
    env.setenv("ANTHROPIC_API_KEY", "test-key")
    env.setenv("APP_MODE", "Mock")
    assert load_settings().mode == "mock"


def test_typo_in_mode_stops_startup(env):
    env.setenv("ANTHROPIC_API_KEY", "test-key")
    env.setenv("APP_MODE", "moch")
    with pytest.raises(ValueError):
        load_settings()


def test_live_without_credentials_stops_startup(env):
    env.setenv("APP_MODE", "live")
    with pytest.raises(ValueError):
        load_settings()
