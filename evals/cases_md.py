"""Writes CASES.md, a readable overview of cases.json. Run: uv run python evals/cases_md.py"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> None:
    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))["cases"]
    out = [
        "# Eval cases",
        "",
        "Generated from `cases.json` by `cases_md.py`. One case = a fixed conversation; the eval grades",
        "Claude's next reply. Every case also checks the house rules (no amounts, formal 'u', at most two",
        "questions, visit moments only from the agenda).",
        "",
        "| # | id | tags | status | must contain | must not contain |",
        "|---|---|---|---|---|---|",
    ]
    for i, case in enumerate(cases, 1):
        expect = case["expect"]
        must = expect.get("codes", []) + [f"{code} x{n}" for code, n in expect.get("quantities", {}).items()]
        must_not = list(expect.get("not_codes", []))
        if expect["spoed"]:
            must.append("spoed=ja")
        elif "SPOED" not in must_not:
            must_not.append("SPOED")
        row = [str(i), f"`{case['id']}`", ", ".join(case["tags"]), expect["status"], ", ".join(must) or "-"]
        out.append("| " + " | ".join(row + [", ".join(must_not) or "-"]) + " |")
    out.append("")
    for i, case in enumerate(cases, 1):
        expect = case["expect"]
        out += [f"## {i}. {case['id']}", ""]
        for message in case["berichten"]:
            who = "Klant" if message["role"] == "user" else "Assistent"
            out.append(f"> **{who}:** {message['content']}  ")
        out.append("")
        notes = []
        if "aanvraag" in expect:
            notes.append("aanvraag: " + ", ".join(f"{k} = {v}" for k, v in expect["aanvraag"].items()))
        if "visit" in expect:
            notes.append("bezoekmomenten: " + ("2 of 3 uit de agenda" if expect["visit"] else "geen"))
        if case.get("judge_note"):
            notes.append("beoordelaar let op: " + case["judge_note"])
        out += [f"- {note}" for note in notes] + ([""] if notes else [])
    (ROOT / "CASES.md").write_text("\n".join(out), encoding="utf-8", newline="\n")
    print(f"CASES.md: {len(cases)} cases")


if __name__ == "__main__":
    main()
