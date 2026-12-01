"""The eval report, tested without calling Claude: it renders from the history, and the
committed REPORT.md matches the committed history (run evals/report.py after changing it)."""

import importlib.util
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parent.parent / "evals"
sys.path.insert(0, str(EVALS))
spec = importlib.util.spec_from_file_location("report", EVALS / "report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def run(variant: str, rate: float, kind: str = "full", prompt: str = "p1", **extra) -> dict:
    passed = round(rate * 44)
    return {
        "schema": 1,
        "date": "2026-11-28T12:00:00+01:00",
        "variant": variant,
        "kind": kind,
        "source": "local",
        "git_commit": "abc123",
        "git_dirty": False,
        "model": "claude-opus-5-5",
        "judge_model": "claude-sonnet-5-5",
        "prompt_version": prompt,
        "harness_sha": "h",
        "cases_sha": "c",
        "cases": 22,
        "cases_total": 22,
        "reps": 2,
        "runs": 44,
        "scored": 44,
        "truncated": 0,
        "refusals": 0,
        "errors": 0,
        "scores": {"pass": {"passed": passed, "n": 44, "rate": passed / 44, "lo": 0.85, "hi": 1.0}},
        "cost_usd": {"total": 1.0, "replies": 0.8, "judge": 0.2, "per_request": 0.0182},
        "tokens": {"in_mean": 2350, "out_mean": 441},
        "latency_s": {"p50": 4.5, "p95": 8.8, "max": 9.6},
        "wall_s": 60,
    } | extra


def test_markdown_compares_the_last_two_full_runs():
    runs = [run("baseline", 42 / 44, prompt="p0"), run("v1", 1.0), run("v1", 0.5, kind="partial")]
    md = report.markdown(runs)
    assert "## Latest full run: v1" in md
    assert "**44 of 44 pass (100%)**" in md
    assert "| All checks pass | 44/44 (100%) | 42/44 (95.5%) |" in md
    assert "The prompt changed since baseline" in md
    assert md.count("| partial |") == 1  # listed, but not the run compared against


def test_markdown_warns_when_the_cases_changed():
    md = report.markdown([run("v1", 1.0), run("v2", 1.0, cases_sha="other")])
    assert "The cases changed since v1" in md


def test_empty_history():
    assert "No full runs yet." in report.markdown([])
    assert "No full runs yet." in report.page([], 0.9)


def test_html_has_charts_tooltips_and_table():
    page = report.page([run("baseline", 42 / 44), run("v1", 1.0)], 0.9)
    assert page.count("<svg") == 3
    assert "gate 90%" in page
    assert page.count('class="hit"') == 6  # one hover column per run, per chart
    assert "<table>" in page


def test_html_escapes_text_from_the_history():
    page = report.page([run("<script>", 1.0)], 0.9)
    assert "<script>\n" not in page.split("<main>")[1].split("</main>")[0]
    assert "&lt;script&gt;" in page


def test_committed_report_is_up_to_date():
    expected = report.markdown(report.eval_history.read())
    assert report.MARKDOWN.read_text(encoding="utf-8") == expected, "run: uv run python evals/report.py"
