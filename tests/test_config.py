import pytest

from offerte_assistent.config import load_settings


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in ("APP_MODE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    for name in ("ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_IDENTITY_TOKEN", "ANTHROPIC_IDENTITY_TOKEN_FILE"):
        monkeypatch.delenv(name, raising=False)
    # An empty config dir, so a real `ant auth login` on this machine can't change the outcome.
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))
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


@pytest.fixture
def config_dir(env, tmp_path):
    return tmp_path  # the env fixture already points ANTHROPIC_CONFIG_DIR here


def sign_in(config_dir, profile="default"):
    """The files `ant auth login` writes (with fake content)."""
    for folder, content in (("configs", '{"authentication": {"type": "user_oauth"}}'), ("credentials", "{}")):
        (config_dir / folder).mkdir(exist_ok=True)
        (config_dir / folder / f"{profile}.json").write_text(content)


def test_explicit_live_accepts_an_ant_cli_login(env, config_dir):
    sign_in(config_dir)
    env.setenv("APP_MODE", "live")
    assert load_settings().mode == "live"


def test_login_for_another_profile_does_not_count(env, config_dir):
    sign_in(config_dir, profile="werk")  # not the active profile
    env.setenv("APP_MODE", "live")
    with pytest.raises(ValueError, match="ant auth login"):
        load_settings()
    env.setenv("ANTHROPIC_PROFILE", "werk")  # unless it is selected
    assert load_settings().mode == "live"


def test_cli_login_alone_never_switches_on_live(env, config_dir):
    sign_in(config_dir)
    assert load_settings().mode == "mock"  # paid mode only when asked for
