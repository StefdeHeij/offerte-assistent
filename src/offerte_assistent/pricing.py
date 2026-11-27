"""Quote calculation. Prices always come from the catalog, never from the AI.

The AI only proposes lines (a catalog code, a quantity and a short reason).
This module looks up the price and does the arithmetic with Decimal, so
amounts are exact to the cent.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .catalog import Catalog

CENT = Decimal("0.01")
MIN_QUANTITY = Decimal("0.01")  # anything smaller would be priced at 0.00
MAX_QUANTITY = Decimal("1000")  # anything above this is a mistake, not a real job


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _quantity(value) -> Decimal | None:
    """A valid quantity, or None if the line should be dropped."""
    if isinstance(value, bool):
        return None
    try:
        qty = Decimal(str(value))
    except InvalidOperation:
        return None
    if not qty.is_finite() or qty < MIN_QUANTITY or qty > MAX_QUANTITY:
        return None
    return qty


def calculate_quote(lines: list[dict], catalog: Catalog) -> dict:
    """Turn proposed lines into a priced quote. Unknown codes and bad quantities are dropped."""
    priced, subtotal = [], Decimal("0")
    for line in lines:
        if not isinstance(line, dict):
            continue
        item = catalog.items.get(str(line.get("code", "")))
        qty = _quantity(line.get("aantal", 1))
        if item is None or qty is None:
            continue
        amount = _money(qty * item.price)
        subtotal += amount
        priced.append(
            {
                "code": item.code,
                "omschrijving": item.description,
                "eenheid": item.unit,
                "aantal": float(qty),
                "prijs": float(item.price),
                "bedrag": float(amount),
                "toelichting": str(line.get("toelichting", "")),
            }
        )
    vat = _money(subtotal * catalog.vat_percentage / 100)
    return {
        "regels": priced,
        "subtotaal": float(subtotal),
        "btw_percentage": float(catalog.vat_percentage),
        "btw": float(vat),
        "totaal": float(subtotal + vat),
    }
