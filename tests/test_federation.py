import io
from types import SimpleNamespace

import anthropic
import pytest

from offerte_assistent import federation, llm
from offerte_assistent.config import load_settings

FEDERATION = {
    "K_SERVICE": "offerte-assistent",
    "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_test",
    "ANTHROPIC_ORGANIZATION_ID": "00000000-0000-0000-0000-000000000000",
    "ANTHROPIC_SERVICE_ACCOUNT_ID": "svac_test",
}


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in [*FEDERATION, "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "APP_MODE"]:
        monkeypatch.delenv(name, raising=False)
    for name in ("ANTHROPIC_IDENTITY_TOKEN", "ANTHROPIC_IDENTITY_TOKEN_FILE", "ANTHROPIC_WORKSPACE_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path))  # no real `ant` sign-in
    return monkeypatch


def on_cloud_run(env):
    for name, value in FEDERATION.items():
        env.setenv(name, value)


def test_configured_only_on_cloud_run_with_settings(env):
    assert not federation.configured()
    on_cloud_run(env)
    assert federation.configured()
    env.delenv("K_SERVICE")  # same settings on a laptop: not used
    assert not federation.configured()


def test_token_file_is_left_to_the_sdk(env):
    on_cloud_run(env)
    env.setenv("ANTHROPIC_IDENTITY_TOKEN_FILE", "/var/run/token")
    assert not federation.configured()


def test_identity_token_comes_from_the_metadata_server(monkeypatch):
    seen = {}

    def fake_open(request, timeout):
        seen["url"], seen["header"], seen["timeout"] = request.full_url, request.get_header("Metadata-flavor"), timeout
        return io.BytesIO(b"eyJhbGciOi.token\n")

    fake_opener = SimpleNamespace(open=fake_open)
    monkeypatch.setattr(federation.urllib.request, "build_opener", lambda *_: fake_opener)
    assert federation.google_identity_token() == "eyJhbGciOi.token"
    assert seen["url"].startswith(federation.METADATA_URL)
    assert "audience=https%3A%2F%2Fapi.anthropic.com" in seen["url"]
    assert "format=full" in seen["url"]  # the e-mail claim the federation rule matches
    assert seen["header"] == "Google"


def unreachable_metadata(monkeypatch):
    def fail(*_, **__):
        raise OSError("no route")

    monkeypatch.setattr(federation.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fail))


def test_metadata_server_failure_is_an_anthropic_error(monkeypatch):
    unreachable_metadata(monkeypatch)
    with pytest.raises(anthropic.AnthropicError):
        federation.google_identity_token()


def test_failing_sign_in_reaches_the_app_as_claude_unavailable(env, catalog, monkeypatch):
    """End to end with the real SDK client, offline: the sign-in fails before any request is sent."""
    on_cloud_run(env)
    unreachable_metadata(monkeypatch)
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(llm, "RETRY_DELAY", 0)
    with pytest.raises(llm.ClaudeUnavailable):
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)


def test_client_uses_federation_on_cloud_run(env, catalog, monkeypatch):
    on_cloud_run(env)
    created = {}

    def fake_anthropic(**kwargs):
        created.update(kwargs)
        raise anthropic.AnthropicError("stop here")  # only the construction is under test

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic)
    with pytest.raises(llm.ClaudeUnavailable):
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    from anthropic.lib.credentials import WorkloadIdentityCredentials

    credentials = created["credentials"]
    assert isinstance(credentials, WorkloadIdentityCredentials)
    # (private SDK attributes: may need updating after an SDK upgrade)
    assert credentials._federation_rule_id == "fdrl_test"
    assert credentials._identity_token_provider is federation.google_identity_token


class Stop(Exception):
    """Raised by fakes to end a test right after the part under test."""


def test_client_without_federation_gets_no_explicit_credentials(env, catalog, monkeypatch):
    created = {}

    def fake_anthropic(**kwargs):
        created.update(kwargs)
        return SimpleNamespace(api_key="k", auth_token=None, credentials=None)

    def stop(**_):
        raise Stop

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic)
    monkeypatch.setattr(llm, "_create", stop)
    with pytest.raises(Stop):
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    assert "credentials" not in created


def test_parallel_first_requests_share_one_client(env, catalog, monkeypatch):
    """Each client refreshes the sign-in on its own, and a rotating `ant` refresh token works only
    once: parallel first requests must not each build a client (in the evals, 4 of 8 failed)."""
    import threading
    import time

    created = []

    def slow_anthropic(**_):
        created.append(1)
        time.sleep(0.05)  # wide enough for the other threads to arrive while this one builds
        return SimpleNamespace(api_key="k", auth_token=None, credentials=None)

    def stop(**_):
        raise Stop

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(anthropic, "Anthropic", slow_anthropic)
    monkeypatch.setattr(llm, "_create", stop)

    outcomes = []

    def turn():
        try:
            llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
        except BaseException as exc:  # noqa: BLE001  (an error in a thread doesn't fail the test by itself)
            outcomes.append(type(exc))

    threads = [threading.Thread(target=turn) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes == [Stop] * 4  # every turn got as far as the API call
    assert len(created) == 1


def test_refused_token_makes_the_next_request_sign_in_again(catalog, monkeypatch):
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    refused = anthropic.AuthenticationError("bad token", response=httpx.Response(401, request=request), body=None)

    def create(**_):
        raise refused

    monkeypatch.setattr(llm, "_client", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    with pytest.raises(llm.ClaudeUnavailable):
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    assert llm._client is None  # rebuilt, with a fresh token cache, on the next turn


def test_a_refused_token_does_not_throw_away_a_newer_client(catalog, monkeypatch):
    """Another request may already have built a new client; a late failure of the old one
    must not reset that new one."""
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    refused = anthropic.AuthenticationError("bad token", response=httpx.Response(401, request=request), body=None)
    newer = SimpleNamespace(name="newer")

    def create(**_):
        llm._client = newer  # meanwhile, another request rebuilt the client
        raise refused

    monkeypatch.setattr(llm, "_client", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    with pytest.raises(llm.ClaudeUnavailable):
        llm.ai_reply([{"role": "user", "content": "hallo"}], catalog)
    assert llm._client is newer


def test_live_mode_accepts_federation_on_cloud_run(env):
    on_cloud_run(env)
    env.setenv("APP_MODE", "live")
    assert load_settings().mode == "live"
