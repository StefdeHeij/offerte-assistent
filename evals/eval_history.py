"""Eval history: one summary line per eval run, kept in git, so quality, cost and speed can be
followed over time and tied to a model, a prompt version and a commit.

The raw replies and traces stay in evals/runs/ (not in git): they are large and only needed to
dig into one run. A history line is small and contains no conversation text.

Every run of run_eval.py appends a line (pilot runs excepted). Runs from before the history
existed can be added once from their local results:

  uv run python evals/eval_history.py backfill --variant baseline --commit d7c5723
"""

import argparse
import hashlib
import importlib.util
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
sys.path.insert(0, str(REPO / "src"))

from offerte_assistent.catalog import load_catalog  # noqa: E402
from offerte_assistent.limits import cost_usd  # noqa: E402

HISTORY = ROOT / "history" / "runs.jsonl"
SCHEMA_VERSION = 1
# Stands in for the agenda when hashing the prompt: the free moments change every day,
# the instructions don't, and only a change to the instructions is a new prompt version.
AGENDA_PLACEHOLDER = "<vrije momenten>"


# ---------------------------------------------------------------- versions


def prompt_version(llm_module, catalog) -> str:
    """Short hash of what the model is told: the system prompt (with a fixed agenda) and the
    reply schema. A comment or a retry change in llm.py doesn't change it; a reworded rule does."""
    original = llm_module.free_slots
    llm_module.free_slots = lambda: [AGENDA_PLACEHOLDER]
    try:
        text = llm_module.system_prompt(catalog)
    finally:
        llm_module.free_slots = original
    blob = text + "\n" + json.dumps(llm_module.REPLY_SCHEMA, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def text_sha(text: str) -> str:
    """Short hash of a text file's content, the same with Windows or Unix line endings."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode()).hexdigest()[:12]


def git_state() -> dict:
    """The commit under test and whether the working tree had uncommitted changes."""
    # In CI the checkout is clean by definition. On a pull request GITHUB_SHA is a temporary merge
    # commit that can't be looked up later, so the workflow passes the PR's own commit.
    if sha := os.environ.get("EVAL_GIT_COMMIT") or os.environ.get("GITHUB_SHA"):
        return {"git_commit": sha[:12], "git_dirty": False}
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--", "src", "evals", ":(exclude)evals/history"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return {"git_commit": None, "git_dirty": None}
    return {"git_commit": commit, "git_dirty": bool(dirty)}


# ---------------------------------------------------------------- the record


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile: always a value that was actually measured."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def wilson(passed: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval for a pass rate. With 44 runs, 100% still means "at least ~92%"."""
    if not n:
        return 0.0, 0.0
    p = passed / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def build_record(
    rows: list[dict],
    errors: list[dict],
    *,
    metrics: list[dict],
    variant: str,
    kind: str,
    source: str,
    cases_total: int,
    reps: int,
    prompt: str,
    harness: str,
    cases_sha: str,
    git: dict,
    date: str | None = None,
    wall_s: float | None = None,
) -> dict:
    """One history line from the result rows of one run (all graded by the same harness)."""
    scored = [r for r in rows if r["status"] == "ok"]
    done = {(r["prompt_id"], r["rep"]) for r in rows}
    # An error that a later restart redid successfully doesn't count; one that is still open does.
    open_errors = {(e["prompt_id"], e["rep"]) for e in errors} - done

    scores = {}
    for metric in metrics:
        values = [r["grade"][metric["id"]] for r in scored if r["grade"].get(metric["id"]) is not None]
        if values:
            passed = sum(values)
            lo, hi = wilson(passed, len(values))
            scores[metric["id"]] = {
                "passed": passed,
                "n": len(values),
                "rate": round(passed / len(values), 4),
                "lo": round(lo, 4),
                "hi": round(hi, 4),
            }

    reply_cost = sum((cost_usd(r["usage"]["input_tokens"], r["usage"]["output_tokens"]) for r in rows), Decimal(0))
    total_cost = sum((Decimal(str(r["cost_usd"])) for r in rows), Decimal(0))
    latencies = [r["latency_s"] for r in scored]
    models = sorted({r["model"] for r in rows})
    judges = sorted({r["judge_model"] for r in rows if r.get("judge_model")})
    return {
        "schema": SCHEMA_VERSION,
        "date": date or datetime.now(UTC).isoformat(timespec="seconds"),
        "variant": variant,
        "kind": kind,  # full | partial | rejudge
        "source": source,  # local | ci | backfill
        **git,
        "model": ", ".join(models) or None,
        "judge_model": ", ".join(judges) or None,
        "prompt_version": prompt,
        "harness_sha": harness[:12],
        "cases_sha": cases_sha,
        "cases": len({r["prompt_id"] for r in rows}),
        "cases_total": cases_total,
        "reps": reps,
        "runs": len(rows),
        "scored": len(scored),
        "truncated": sum(r["status"] == "truncated" for r in rows),
        "refusals": sum(r["status"] == "refusal" for r in rows),
        "errors": len(open_errors),
        "scores": scores,
        "cost_usd": {
            "total": round(float(total_cost), 4),
            "replies": round(float(reply_cost), 4),
            "judge": round(float(total_cost - reply_cost), 4),
            "per_request": round(float(reply_cost) / len(rows), 5) if rows else None,
        },
        "tokens": {
            "in_mean": round(statistics.mean(r["in_tokens"] for r in rows)) if rows else None,
            "out_mean": round(statistics.mean(r["out_tokens"] for r in rows)) if rows else None,
        },
        "latency_s": {
            "p50": round(statistics.median(latencies), 2) if latencies else None,
            "p95": round(percentile(latencies, 0.95), 2) if latencies else None,
            "max": round(max(latencies), 2) if latencies else None,
        },
        "wall_s": round(wall_s) if wall_s is not None else None,
    }


def append(record: dict, path: Path = HISTORY) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read(path: Path = HISTORY) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------- backfill


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def llm_at(commit: str):
    """llm.py as it was at `commit`, loaded as a module of the current package (for its prompt)."""
    source = _git("show", f"{commit}:src/offerte_assistent/llm.py")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "llm.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(f"offerte_assistent._llm_{commit}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def backfill(variant: str, commit: str, path: Path) -> dict:
    """Add a run that was done before the history existed, from its local results. The prompt
    version and cases hash come from `commit`, the commit the run was made for; the date is
    that commit's date (the runs were done just before it)."""
    sys.path.insert(0, str(ROOT))
    import run_eval  # noqa: PLC0415  (imported here: it is a script with heavy imports)

    rows = run_eval.read_rows(run_eval.RUNS / variant / "results.jsonl")
    if not rows:
        sys.exit(f"No results for {variant!r} in {run_eval.RUNS / variant}")
    harnesses = {r.get("harness_sha") for r in rows}
    if len(harnesses) != 1:
        sys.exit(f"{variant}: rows from {len(harnesses)} harness versions; expected one")
    cases = json.loads(_git("show", f"{commit}:evals/cases.json"))["cases"]
    errors = run_eval.read_rows(run_eval.RUNS / variant / "errors.jsonl")
    record = build_record(
        rows,
        errors,
        metrics=run_eval.METRICS,
        variant=variant,
        kind="full" if len({r["prompt_id"] for r in rows}) == len(cases) else "partial",
        source="backfill",
        cases_total=len(cases),
        reps=1 + max(r["rep"] for r in rows),
        prompt=prompt_version(llm_at(commit), load_catalog()),
        harness=harnesses.pop() or "",
        cases_sha=text_sha(_git("show", f"{commit}:evals/cases.json")),
        git={"git_commit": _git("rev-parse", "--short=12", commit).strip(), "git_dirty": False},
        date=_git("show", "-s", "--format=%cI", commit).strip(),
    )
    append(record, path)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    fill = sub.add_parser("backfill", help="add an earlier local run to the history")
    fill.add_argument("--variant", required=True)
    fill.add_argument("--commit", required=True, help="the commit the run was made for")
    fill.add_argument("--history", type=Path, default=HISTORY)
    args = parser.parse_args()
    record = backfill(args.variant, args.commit, args.history)
    print(json.dumps(record, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
