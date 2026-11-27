from datetime import date

from offerte_assistent.mock import mock_reply

CUSTOMER_TURNS = [
    "Mijn keukenkraan lekt",
    "In de keuken, sinds vorige week, een Grohe",
    "Jan Jansen, Dorpsstraat 1, 3511 AB Utrecht",
    "06-12345678",
]


def conversation(turns: int) -> list[dict]:
    messages = []
    for text in CUSTOMER_TURNS[:turns]:
        messages.append({"role": "user", "content": text})
        messages.append({"role": "assistant", "content": "..."})
    return messages[:-1]  # end with the customer's message


def test_first_turn_asks_follow_up_questions():
    reply = mock_reply(conversation(1))
    assert reply["status"] == "vragen"
    assert reply["aanvraag"]["samenvatting"] == CUSTOMER_TURNS[0]


def test_third_turn_parses_name_and_address():
    reply = mock_reply(conversation(3), today=date(2026, 11, 27))
    assert reply["aanvraag"]["naam"] == "Jan Jansen"
    assert reply["aanvraag"]["adres"] == "Dorpsstraat 1, 3511 AB Utrecht"
    assert len(reply["bezoekmomenten"]) == 3


def test_fourth_turn_completes_the_request():
    reply = mock_reply(conversation(4))
    assert reply["status"] == "compleet"
    assert reply["aanvraag"]["telefoon"] == "06-12345678"
    assert {r["code"] for r in reply["regels"]} == {"VOORRIJ", "KRAAN-KEUKEN", "MATERIAAL"}
