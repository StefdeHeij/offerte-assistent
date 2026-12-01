"""The CI quality gate, tested without calling Claude: it counts every planned run, so a run that
errored or never came back can't make the gate go green, and the smoke set exists."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parent.parent / "evals"
sys.path.insert(0, str(EVALS))
spec = importlib.util.spec_from_file_location("run_eval", EVALS / "run_eval.py")
run_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval)

CASES = [{"id": f"c{i}"} for i in range(5)]


def write(tmp_path, rows) -> Path:
    path = tmp_path / "results.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def row(case: str, rep: int, passed: bool, status: str = "ok", sha: str = "s") -> dict:
    return {"prompt_id": case, "rep": rep, "status": status, "grade": {"pass": passed}, "harness_sha": sha}


def test_gate_passes_at_the_threshold(tmp_path):
    rows = [row(c["id"], r, True) for c in CASES for r in range(2)]
    rows[0] = row("c0", 0, False)  # 9 of 10
    ok, verdict = run_eval.gate(write(tmp_path, rows), CASES, 2, "s", 0.9)
    assert ok and "9 of 10" in verdict and "PASSED" in verdict


def test_gate_fails_below_the_threshold(tmp_path):
    rows = [row(c["id"], r, c["id"] not in ("c0",)) for c in CASES for r in range(2)]  # 8 of 10
    ok, verdict = run_eval.gate(write(tmp_path, rows), CASES, 2, "s", 0.9)
    assert not ok and "FAILED" in verdict


def test_missing_and_unscored_runs_count_as_failures(tmp_path):
    rows = [row(c["id"], 0, True) for c in CASES]  # rep 1 never came back (API down)
    rows[1] = row("c1", 0, False, status="truncated")
    ok, verdict = run_eval.gate(write(tmp_path, rows), CASES, 2, "s", 0.5)
    assert not ok and "4 of 10" in verdict  # 4 passed, 6 missing or unscored


def test_rows_from_an_older_harness_or_an_extra_rep_do_not_count(tmp_path):
    rows = [row(c["id"], 0, True, sha="old") for c in CASES] + [row(c["id"], 5, True) for c in CASES]
    ok, verdict = run_eval.gate(write(tmp_path, rows), CASES, 1, "s", 0.1)
    assert not ok and "0 of 5" in verdict


def test_a_rejudged_row_replaces_the_earlier_one(tmp_path):
    rows = [row("c0", 0, False), row("c0", 0, True)]
    ok, _ = run_eval.gate(write(tmp_path, rows), CASES[:1], 1, "s", 1.0)
    assert ok


def test_no_planned_runs_never_passes(tmp_path):
    ok, _ = run_eval.gate(write(tmp_path, []), [], 2, "s", 0.0)
    assert not ok


def test_smoke_cases_exist_and_cover_every_code_check():
    cases = {c["id"]: c for c in json.loads((EVALS / "cases.json").read_text(encoding="utf-8"))["cases"]}
    assert set(run_eval.SMOKE) <= cases.keys()
    smoke = [cases[i]["expect"] for i in run_eval.SMOKE]
    assert {e["status"] for e in smoke} == {"vragen", "compleet"}
    assert any(e.get("quantities") for e in smoke)
    assert any(e.get("aanvraag") for e in smoke)
    assert any(e.get("visit") for e in smoke)
    assert any(e["spoed"] for e in smoke)


@pytest.mark.parametrize("verdict", [None, "Quality gate PASSED: 16 of 16 planned runs pass (100%), minimum 90%"])
def test_job_summary(verdict):
    record = {
        "variant": "ci-smoke",
        "kind": "partial",
        "cases": 8,
        "cases_total": 30,
        "reps": 2,
        "model": "claude-opus-5-5",
        "prompt_version": "abc",
        "git_commit": "123",
        "scores": {"pass": {"passed": 16, "n": 16, "rate": 1.0, "lo": 0.8, "hi": 1.0}},
        "cost_usd": {"total": 0.3, "per_request": 0.019},
        "latency_s": {"p50": 5.0, "p95": 8.0},
        "truncated": 0,
        "refusals": 0,
        "errors": 0,
    }
    md = run_eval.report.run_markdown(record, verdict)
    assert "| All checks pass | 16/16 (100%) |" in md
    assert (verdict or "Quality gate") in md if verdict else "Quality gate" not in md
    assert "No run recorded" in run_eval.report.run_markdown(None, verdict)


def test_a_run_the_judge_could_not_grade_fails_the_full_gate(tmp_path):
    """If the judge can't sign in, its checks are None and "pass" rests on the code checks alone.
    The full gate must count that run as failed; the smoke gate (no judge) must not care."""
    unjudged = row("c0", 0, True) | {"grade": {"pass": True, "toon": None}}
    judged = row("c1", 0, True) | {"grade": {"pass": True, "toon": True}}
    path = write(tmp_path, [unjudged, judged])
    ok, verdict = run_eval.gate(path, CASES[:2], 1, "s", 1.0, use_judge=True)
    assert not ok and "1 of 2" in verdict
    assert run_eval.gate(path, CASES[:2], 1, "s", 1.0, use_judge=False)[0]


def github_actions(monkeypatch):
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://token.example/request?api-version=2.0")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "runner-secret")
    monkeypatch.setenv("ANTHROPIC_FEDERATION_RULE_ID", "fdrl_test")
    monkeypatch.setenv("ANTHROPIC_ORGANIZATION_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setenv("ANTHROPIC_SERVICE_ACCOUNT_ID", "")  # an unset repository variable is empty


def test_github_identity_token_is_fresh_and_for_anthropic(monkeypatch):
    """Each sign-in asks GitHub for a new token (the issuer accepts each token only once)."""
    import io
    import urllib.request

    github_actions(monkeypatch)
    seen = []

    def fake_urlopen(request, timeout):
        seen.append((request.full_url, request.get_header("Authorization")))
        return io.BytesIO(json.dumps({"value": f"jwt-{len(seen)}"}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert [run_eval.github_identity_token(), run_eval.github_identity_token()] == ["jwt-1", "jwt-2"]
    url, auth = seen[0]
    assert url == "https://token.example/request?api-version=2.0&audience=https%3A%2F%2Fapi.anthropic.com"
    assert auth == "bearer runner-secret"


def test_no_github_sign_in_outside_actions(monkeypatch):
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_URL", raising=False)
    assert run_eval.github_credentials() is None


def test_on_actions_both_clients_sign_in_keyless_and_the_judge_has_one_client(monkeypatch):
    import threading

    github_actions(monkeypatch)
    monkeypatch.setattr(run_eval.llm, "_client", None)
    run_eval.use_github_sign_in()
    # (private SDK attributes: may need updating after an SDK upgrade)
    reply_credentials = run_eval.llm._client.credentials
    assert reply_credentials._identity_token_provider is run_eval.github_identity_token
    assert reply_credentials._service_account_id is None  # empty variable: left out, not sent as ""
    kept = run_eval.llm._client
    run_eval.use_github_sign_in()
    assert run_eval.llm._client is kept  # a working client is kept
    run_eval.llm._client = None  # dropped after a refused token
    run_eval.use_github_sign_in()
    assert run_eval.llm._client.credentials._identity_token_provider is run_eval.github_identity_token

    monkeypatch.setattr(run_eval, "_judge_client", None)
    clients = []
    threads = [threading.Thread(target=lambda: clients.append(run_eval.judge_client())) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(clients) == 4 and len({id(c) for c in clients}) == 1
    assert clients[0].credentials._identity_token_provider is run_eval.github_identity_token
