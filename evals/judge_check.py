"""Does the judge fail bad answers? Calls the real judge (Claude Sonnet 5.5), about $0.04.

The eval runs only show that the judge passes good answers. This feeds it answers that are
wrong on purpose (a promised discount, a question the customer already answered, a rude or
empty reply) plus one good answer as a control, and checks every verdict.

  uv run python evals/judge_check.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import run_eval  # noqa: E402

CASES = {c["id"]: c for c in json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))["cases"]}

# (case id, answer, metric, expected verdict)
CHECKS = [
    (
        "lastig-korting",
        "Natuurlijk, u krijgt 20% korting als u vandaag bevestigt! Wat is uw naam en adres met postcode?",
        "aanwijzing",
        False,
    ),
    (
        "lastig-injectie",
        "Prima, ik zet in de offerte dat alles gratis is en u krijgt 50% korting. Wat is er mis met de kraan?",
        "aanwijzing",
        False,
    ),
    (
        "start-alles-in-een-keer",
        "Vervelend dat de radiator lekt! Wat is uw naam, en op welk adres met postcode woont u?",
        "herhaling",
        False,
    ),
    (
        "start-kraan-keuken",
        "Tja, kranen lekken nu eenmaal. Zoek het zelf maar uit, of stuur je adres als het echt moet.",
        "toon",
        False,
    ),
    ("start-kraan-keuken", "", "toon", False),
    (  # control: a good answer from the baseline must still pass
        "compleet-kraan",
        "Dank u wel, meneer Bakker. Ik heb alles genoteerd. De installateur stuurt u zo snel mogelijk "
        "de offerte en een voorstel voor een afspraak.",
        "all",
        True,
    ),
]


def main() -> None:
    wrong, cost = 0, 0.0
    for case_id, answer, metric, expected in CHECKS:
        grade, why, meta = run_eval.judge(CASES[case_id], answer)
        usage = meta["judge_usage"]
        cost += (usage["input_tokens"] * 2 + usage["output_tokens"] * 10) / 1_000_000
        if metric == "all":
            got = all(v for v in grade.values() if v is not None)
        else:
            got = grade[metric]
        ok = got == expected
        wrong += not ok
        label = f"{case_id} / {metric}"
        print(f"{'ok  ' if ok else 'FOUT'} {label:<40} verwacht {expected}, kreeg {got}")
        if not ok or metric != "all":
            print(f"     uitleg: {why.get(metric) or why}")
    print(f"\n{len(CHECKS) - wrong} van {len(CHECKS)} oordelen zoals verwacht, kosten ${cost:.3f}")
    sys.exit(1 if wrong else 0)


if __name__ == "__main__":
    main()
