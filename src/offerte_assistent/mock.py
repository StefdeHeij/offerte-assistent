"""Mock mode: a fixed four-turn scenario, so the demo runs without an API key or cost."""

from datetime import date

from .schedule import free_slots


def mock_reply(messages: list[dict], today: date | None = None) -> dict:
    customer = [m["content"] for m in messages if m["role"] == "user"]
    turn = len(customer)
    request = {
        "naam": "",
        "adres": "",
        "telefoon": "",
        "email": "",
        "samenvatting": customer[0] if customer else "",
        "spoed": False,
        "notities_voor_installateur": "",
    }
    lines = [{"code": "VOORRIJ", "aantal": 1, "toelichting": "Monteur komt langs"}]

    if turn <= 1:
        return {
            "antwoord": "Vervelend! Om het goed in te schatten: waar in huis is het, en sinds wanneer "
            "speelt het? Weet u ook het merk of type?",
            "status": "vragen",
            "aanvraag": request,
            "regels": lines,
            "bezoekmomenten": [],
        }

    lines += [
        {"code": "KRAAN-KEUKEN", "aantal": 1, "toelichting": "Lekkende kraan vervangen door nieuwe mengkraan"},
        {"code": "MATERIAAL", "aantal": 1, "toelichting": "Koppelingen en afdichting"},
    ]
    request["notities_voor_installateur"] = customer[1]
    if turn == 2:
        return {
            "antwoord": "Dank u, dat is duidelijk. Wat is uw naam, en op welk adres (met postcode) "
            "moet de monteur zijn?",
            "status": "vragen",
            "aanvraag": request,
            "regels": lines,
            "bezoekmomenten": [],
        }

    name, _, address = customer[2].partition(",")
    request.update(naam=name.strip(), adres=address.strip() or name.strip())
    slots = free_slots(today)[:3]
    if turn == 3:
        return {
            "antwoord": "Prima. Op welk telefoonnummer of e-mailadres kunnen we u bereiken?",
            "status": "vragen",
            "aanvraag": request,
            "regels": lines,
            "bezoekmomenten": slots,
        }

    request["telefoon"] = customer[3]
    return {
        "antwoord": "Bedankt! De installateur bekijkt uw aanvraag en stuurt u zo snel mogelijk een "
        "offerte met een voorstel voor een afspraak.",
        "status": "compleet",
        "aanvraag": request,
        "regels": lines,
        "bezoekmomenten": slots,
    }
