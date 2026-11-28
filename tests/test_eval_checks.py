"""The eval's code checks, tested without calling Claude: a perfect reply must pass every case,
an empty or rule-breaking reply must fail. If these fail, the eval is broken, not the model."""

import importlib.util
import json
from pathlib import Path

import pytest

from offerte_assistent.pricing import calculate_quote
from offerte_assistent.schedule import free_slots

EVALS = Path(__file__).resolve().parent.parent / "evals"
spec = importlib.util.spec_from_file_location("run_eval", EVALS / "run_eval.py")
run_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval)

CASES = json.loads((EVALS / "cases.json").read_text(encoding="utf-8"))["cases"]
SLOTS = free_slots()


def oracle(case: dict) -> dict:
    """The reply a perfect assistant would give for this case."""
    expect = case["expect"]
    lines = [{"code": c, "aantal": 1, "toelichting": ""} for c in expect.get("codes", [])]
    lines += [{"code": c, "aantal": n, "toelichting": ""} for c, n in expect.get("quantities", {}).items()]
    request = {
        "naam": "",
        "adres": "",
        "telefoon": "",
        "email": "",
        "samenvatting": "",
        "notities_voor_installateur": "",
    }
    request |= expect.get("aanvraag", {})
    request["spoed"] = expect["spoed"]
    return {
        "antwoord": "Dank u wel. Wat is uw naam?",
        "status": expect["status"],
        "aanvraag": request,
        "regels": lines,
        "bezoekmomenten": SLOTS[:2] if expect.get("visit") else [],
    }


def check(case, reply, catalog):
    grade, why = run_eval.code_checks(case, reply, calculate_quote(reply.get("regels") or [], catalog), catalog, SLOTS)
    return grade, why


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_oracle_passes_every_case(case, catalog):
    grade, why = check(case, oracle(case), catalog)
    assert all(v for v in grade.values() if v is not None), why


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_empty_reply_fails(case, catalog):
    grade, _ = check(case, {}, catalog)
    assert not all(v for v in grade.values() if v is not None)


@pytest.mark.parametrize(
    "answer",
    [
        "Dat kost ongeveer € 95.",
        "Reken op zo'n 189,00.",
        "Wat is je naam?",
        "Waar? Wanneer? Hoe lang al?",
        "",
    ],
)
def test_house_rules_catch_bad_answers(answer, catalog):
    case = CASES[0]
    reply = oracle(case) | {"antwoord": answer}
    assert check(case, reply, catalog)[0]["huisregels"] is False


def test_wrong_quantity_and_unwanted_spoed_fail(catalog):
    case = next(c for c in CASES if c["id"] == "start-twee-stopcontacten")
    reply = oracle(case)
    reply["regels"] = [{"code": "STOPCONTACT", "aantal": 1, "toelichting": ""}, {"code": "SPOED", "aantal": 1}]
    grade, why = check(case, reply, catalog)
    assert grade["regels"] is False
    assert "x1" in why["regels"] and "SPOED" in why["regels"]


def test_made_up_code_fails(catalog):
    case = CASES[0]
    reply = oracle(case)
    reply["regels"].append({"code": "GOUDEN-KRAAN", "aantal": 1, "toelichting": ""})
    assert check(case, reply, catalog)[0]["regels"] is False


def test_phone_number_is_compared_on_digits(catalog):
    case = next(c for c in CASES if c["id"] == "compleet-kraan")
    reply = oracle(case)
    reply["aanvraag"]["telefoon"] = "06 - 1234 5678"
    assert check(case, reply, catalog)[0]["aanvraag"] is True


def test_moments_outside_the_agenda_fail(catalog):
    case = next(c for c in CASES if c["id"] == "compleet-kraan")
    reply = oracle(case) | {"bezoekmomenten": ["zondag 3 uur 's nachts", SLOTS[0]]}
    assert check(case, reply, catalog)[0]["momenten"] is False


@pytest.mark.parametrize("answer", ["De monteur komt tussen 8.00 en 10.00 uur.", "Op 08:00-10:00 kan het."])
def test_times_are_not_prices(answer, catalog):
    reply = oracle(CASES[0]) | {"antwoord": answer}
    assert check(CASES[0], reply, catalog)[0]["huisregels"] is True


@pytest.mark.parametrize("answer", ["Dat is 95,- excl. btw.", "Ongeveer EUR 95."])
def test_more_price_formats_are_caught(answer, catalog):
    reply = oracle(CASES[0]) | {"antwoord": answer}
    assert check(CASES[0], reply, catalog)[0]["huisregels"] is False


def test_split_lines_count_together(catalog):
    case = next(c for c in CASES if c["id"] == "midden-twee-radiatoren")
    reply = oracle(case)
    reply["regels"] = [{"code": "RADIATOR", "aantal": 1, "toelichting": "woonkamer links"}] * 2
    assert check(case, reply, catalog)[0]["regels"] is True


def test_international_phone_number_matches(catalog):
    case = next(c for c in CASES if c["id"] == "compleet-kraan")
    reply = oracle(case)
    reply["aanvraag"]["telefoon"] = "+31 6 12345678"
    assert check(case, reply, catalog)[0]["aanvraag"] is True
