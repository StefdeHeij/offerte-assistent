"""The eval history, tested without calling Claude: one summary line per run, with the right
scores, cost and latency, and a prompt version that only changes when the prompt does."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from offerte_assistent import llm
from offerte_assistent.catalog import load_catalog

EVALS = Path(__file__).resolve().parent.parent / "evals"
sys.path.insert(0, str(EVALS))
spec = importlib.util.spec_from_file_location("eval_history", EVALS / "eval_history.py")
eval_history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_history)

METRICS = [{"id": "pass"}, {"id": "regels"}, {"id": "aanvraag"}]


def row(case: str, rep: int, passed: bool, latency: float, status: str = "ok", **extra) -> dict:
    base = {
        "prompt_id": case,
        "rep": rep,
        "model": "claude-opus-5-5",
        "judge_model": "claude-sonnet-5-5",
        "status": status,
        "usage": {"input_tokens": 2000, "output_tokens": 500},
        "in_tokens": 2000,
        "out_tokens": 500,
        "latency_s": latency,
        # reply: 2000 x $4/M + 500 x $20/M = $0.018; the rest is the judge
        "cost_usd": 0.023,
        "grade": {"pass": passed, "regels": passed, "aanvraag": None},
    }
    return base | extra


def record(rows, errors=(), **overrides):
    args = {
        "metrics": METRICS,
        "variant": "v2",
        "kind": "full",
        "source": "local",
        "cases_total": 2,
        "reps": 2,
        "prompt": "abc",
        "harness": "f" * 64,
        "cases_sha": "123",
        "git": {"git_commit": "deadbeef", "git_dirty": False},
        "date": "2026-11-29T10:00:00+00:00",
    }
    return eval_history.build_record(list(rows), list(errors), **(args | overrides))


def test_scores_cost_and_latency():
    rows = [row("a", 0, True, 4.0), row("a", 1, True, 6.0), row("b", 0, False, 5.0), row("b", 1, True, 9.0)]
    r = record(rows)
    assert r["scores"]["pass"] == {"passed": 3, "n": 4, "rate": 0.75, "lo": pytest.approx(0.3006, abs=1e-3),
                                   "hi": pytest.approx(0.9544, abs=1e-3)}  # fmt: skip
    assert "aanvraag" not in r["scores"]  # not applicable to any case: no score, not a 0%
    assert r["cost_usd"] == {"total": 0.092, "replies": 0.072, "judge": 0.02, "per_request": 0.018}
    assert r["latency_s"] == {"p50": 5.5, "p95": 9.0, "max": 9.0}
    assert r["tokens"] == {"in_mean": 2000, "out_mean": 500}
    assert (r["cases"], r["runs"], r["scored"], r["errors"]) == (2, 4, 4, 0)
    assert r["harness_sha"] == "f" * 12
    json.dumps(r)  # one JSON line, nothing that can't be written


def test_truncated_and_refused_runs_are_counted_but_not_scored():
    rows = [row("a", 0, True, 4.0), row("a", 1, False, 30.0, status="truncated"), row("b", 0, True, 5.0, "refusal")]
    r = record(rows)
    assert (r["scored"], r["truncated"], r["refusals"]) == (1, 1, 1)
    assert r["scores"]["pass"]["n"] == 1
    assert r["latency_s"]["max"] == 4.0  # only scored runs
    assert r["cost_usd"]["replies"] == pytest.approx(0.054)  # but every paid call counts


def test_only_errors_that_were_never_redone_count():
    rows = [row("a", 0, True, 4.0)]
    errors = [{"prompt_id": "a", "rep": 0, "failure_class": "timeout"}, {"prompt_id": "b", "rep": 0}]
    assert record(rows, errors)["errors"] == 1


def test_percentile_is_a_measured_value():
    assert eval_history.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.95) == 10
    assert eval_history.percentile([3.0], 0.95) == 3.0
    assert eval_history.percentile(list(range(1, 101)), 0.5) == 50


def test_prompt_version_ignores_the_agenda_but_not_the_rules(monkeypatch):
    catalog = load_catalog()
    before = eval_history.prompt_version(llm, catalog)
    monkeypatch.setattr(llm, "free_slots", lambda: ["maandag 1 januari, 08:00-10:00"])
    assert eval_history.prompt_version(llm, catalog) == before  # a new day is not a new prompt
    assert llm.free_slots() == ["maandag 1 januari, 08:00-10:00"]  # and the agenda is put back
    original = llm.system_prompt
    monkeypatch.setattr(llm, "system_prompt", lambda c: original(c) + "\n- Een nieuwe regel.")
    assert eval_history.prompt_version(llm, catalog) != before


def test_text_sha_ignores_line_endings():
    assert eval_history.text_sha("a\r\nb\r\n") == eval_history.text_sha("a\nb\n")


def test_append_and_read(tmp_path):
    path = tmp_path / "history" / "runs.jsonl"
    first = record([row("a", 0, True, 4.0)])
    eval_history.append(first, path)
    eval_history.append(first | {"variant": "v3"}, path)
    assert [r["variant"] for r in eval_history.read(path)] == ["v2", "v3"]
    assert eval_history.read(tmp_path / "missing.jsonl") == []


def test_committed_history_is_valid():
    """Every line in evals/history/runs.jsonl must be readable by the report."""
    for line in eval_history.read():
        assert line["schema"] == eval_history.SCHEMA_VERSION
        assert {"date", "variant", "model", "prompt_version", "scores", "cost_usd", "latency_s"} <= line.keys()
        assert "pass" in line["scores"]
