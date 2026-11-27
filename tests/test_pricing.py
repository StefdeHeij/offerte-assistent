import math

import pytest

from offerte_assistent.pricing import calculate_quote


def test_totals_use_catalog_prices_and_vat(catalog):
    quote = calculate_quote(
        [
            {"code": "VOORRIJ", "aantal": 1, "toelichting": ""},       # 45.00
            {"code": "KRAAN-KEUKEN", "aantal": 1, "toelichting": ""},  # 189.00
            {"code": "MATERIAAL", "aantal": 1, "toelichting": ""},     # 25.00
        ],
        catalog,
    )
    assert quote["subtotaal"] == 259.00
    assert quote["btw"] == 54.39  # 21% of 259.00, rounded to the cent
    assert quote["totaal"] == 313.39
    assert [r["code"] for r in quote["regels"]] == ["VOORRIJ", "KRAAN-KEUKEN", "MATERIAAL"]


def test_price_proposed_by_ai_is_ignored(catalog):
    quote = calculate_quote([{"code": "ARBEID", "aantal": 2, "prijs": 1.0}], catalog)
    assert quote["regels"][0]["prijs"] == 65.00
    assert quote["subtotaal"] == 130.00


def test_fractional_quantity(catalog):
    quote = calculate_quote([{"code": "ARBEID", "aantal": 1.5}], catalog)
    assert quote["regels"][0]["bedrag"] == 97.50


def test_unknown_code_is_dropped(catalog):
    quote = calculate_quote([{"code": "GOUDEN-KRAAN", "aantal": 1}, {"code": "SIFON", "aantal": 1}], catalog)
    assert [r["code"] for r in quote["regels"]] == ["SIFON"]


def test_malformed_lines_are_dropped(catalog):
    quote = calculate_quote(["SIFON", None, {"code": "SIFON", "aantal": 1}], catalog)
    assert len(quote["regels"]) == 1


@pytest.mark.parametrize("bad", [0, -1, 1e-9, "abc", True, None, 1_000_000, math.nan, math.inf])
def test_invalid_quantity_is_dropped(catalog, bad):
    quote = calculate_quote([{"code": "SIFON", "aantal": bad}], catalog)
    assert quote["regels"] == []
    assert quote["totaal"] == 0


def test_empty_quote(catalog):
    quote = calculate_quote([], catalog)
    assert quote == {"regels": [], "subtotaal": 0.0, "btw_percentage": 21.0, "btw": 0.0, "totaal": 0.0}
