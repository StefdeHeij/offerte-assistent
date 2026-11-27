"""The installer's price list (data/prijslijst.json).

Domain data stays in Dutch: it is what the installer and their customers read.
"""

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

DATA_FILE = Path(__file__).parent / "data" / "prijslijst.json"


@dataclass(frozen=True)
class Item:
    code: str
    description: str
    unit: str
    price: Decimal


@dataclass(frozen=True)
class Catalog:
    company_name: str
    city: str
    vat_percentage: Decimal
    items: dict[str, Item]
    raw: dict  # the file as-is, for the /api/info endpoint


def load_catalog(path: Path = DATA_FILE) -> Catalog:
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = {
        a["code"]: Item(a["code"], a["omschrijving"], a["eenheid"], Decimal(str(a["prijs"])))
        for a in raw["artikelen"]
    }
    return Catalog(
        company_name=raw["bedrijfsnaam"],
        city=raw["plaats"],
        vat_percentage=Decimal(str(raw["btw_percentage"])),
        items=items,
        raw=raw,
    )
