from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from offerte_assistent import main
from offerte_assistent.config import Settings
from offerte_assistent.fallback import DONE, INTRO, NOTE, QUESTIONS, CircuitBreaker, fallback_reply, in_fallback
from offerte_assistent.limits import Budget
from offerte_assistent.llm import ClaudeUnavailable

QUESTION = dict(QUESTIONS)


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


# ---------------------------------------------------------------- questionnaire


def test_first_turn_explains_and_skips_the_question_already_answered():
    reply = fallback_reply([user("Mijn cv-ketel doet het niet")])
    assert reply["antwoord"] == f"{INTRO} {QUESTION['naam']}"
    assert reply["status"] == "vragen"
    assert reply["aanvraag"]["samenvatting"] == "Mijn cv-ketel doet het niet"
    assert reply["aanvraag"]["notities_voor_installateur"] == NOTE
    assert reply["regels"] == []


def test_full_questionnaire_collects_the_request():
    history = [
        user("Mijn cv-ketel doet het niet"),
        assistant(f"{INTRO} {QUESTION['naam']}"),
        user("Petra de Vries"),
        assistant(QUESTION["adres"]),
        user("Kerkstraat 5, 1234 AB Utrecht"),
        assistant(QUESTION["contact"]),
        user("petra@example.nl"),
    ]
    reply = fallback_reply(history)
    assert reply["status"] == "compleet"
    assert reply["antwoord"] == DONE
    request = reply["aanvraag"]
    assert (request["naam"], request["adres"]) == ("Petra de Vries", "Kerkstraat 5, 1234 AB Utrecht")
    assert (request["email"], request["telefoon"]) == ("petra@example.nl", "")


def test_phone_number_goes_in_telefoon():
    history = [user("lek"), assistant(f"{INTRO} {QUESTION['naam']}"), user("Ali")]
    history += [assistant(QUESTION["adres"]), user("Dorp 1"), assistant(QUESTION["contact"])]
    request = fallback_reply([*history, user("06-12345678")])["aanvraag"]
    assert (request["telefoon"], request["email"]) == ("06-12345678", "")
    request = fallback_reply([*history, user("06-12345678 of ali@example.nl")])["aanvraag"]
    assert (request["telefoon"], request["email"]) == ("06-12345678", "ali@example.nl")


def test_claude_asking_the_same_question_does_not_start_the_questionnaire():
    history = [user("Mijn kraan lekt"), assistant("Vervelend! Wat is uw naam?"), user("Jan")]
    assert not in_fallback(history)
    reply = fallback_reply(history)
    assert reply["antwoord"].startswith(INTRO)
    assert reply["aanvraag"]["naam"] == ""  # the answer to Claude isn't taken as a questionnaire answer


@pytest.mark.parametrize("greeting", ["hallo", "Goedemiddag!", "hoi hoi"])
def test_bare_greeting_is_not_a_job_description(greeting):
    reply = fallback_reply([user(greeting)])
    assert reply["antwoord"] == f"{INTRO} {QUESTION['samenvatting']}"
    history = [user(greeting), assistant(reply["antwoord"]), user("De afvoer van het bad is verstopt")]
    second = fallback_reply(history)
    assert second["aanvraag"]["samenvatting"] == "De afvoer van het bad is verstopt"
    assert second["antwoord"] == QUESTION["naam"]


def test_messages_after_the_end_go_to_the_notes_and_spoed_is_noticed():
    history = [
        user("Lekkage onder de gootsteen"),
        assistant(f"{INTRO} {QUESTION['naam']}"),
        user("Jan"),
        assistant(QUESTION["adres"]),
        user("Dorp 1"),
        assistant(QUESTION["contact"]),
        user("0612345678"),
        assistant(DONE),
        user("Het is wel spoed!"),
    ]
    reply = fallback_reply(history)
    assert reply["status"] == "compleet"
    assert reply["aanvraag"]["spoed"] is True
    assert "Later bericht van de klant: Het is wel spoed!" in reply["aanvraag"]["notities_voor_installateur"]


def test_fallback_after_some_ai_turns_does_not_repeat_the_intro_later():
    history = [user("Kraan lekt"), assistant("Waar in huis is het?"), user("Keuken")]
    first = fallback_reply(history)
    assert first["antwoord"].startswith(INTRO)
    assert first["aanvraag"]["samenvatting"] == "Kraan lekt / Keuken"  # all it told Claude
    history += [assistant(first["antwoord"]), user("Jan")]
    second = fallback_reply(history)
    assert second["antwoord"] == QUESTION["adres"]
    assert in_fallback(history)


def test_long_answers_are_capped():
    reply = fallback_reply([user("x" * 5000)])
    assert len(reply["aanvraag"]["samenvatting"]) == 1000


# ---------------------------------------------------------------- circuit breaker


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_breaker_opens_after_threshold_and_tries_again_after_cooldown():
    clock = Clock()
    breaker = CircuitBreaker(threshold=3, cooldown=60, clock=clock)
    assert [breaker.failure() for _ in range(3)] == [False, False, True]
    assert breaker.state == "open"
    assert not breaker.allow()
    clock.now += 60
    assert breaker.allow()  # one trial call
    assert not breaker.allow()  # but only one at a time
    breaker.success()
    assert breaker.state == "closed"
    assert breaker.allow()


def test_failed_trial_opens_the_circuit_again():
    clock = Clock()
    breaker = CircuitBreaker(threshold=1, cooldown=60, clock=clock)
    breaker.failure()
    clock.now += 60
    assert breaker.allow()
    breaker.failure()
    assert breaker.state == "open"
    assert not breaker.allow()


def test_success_resets_the_failure_count():
    breaker = CircuitBreaker(threshold=2)
    breaker.failure()
    breaker.success()
    breaker.failure()
    assert breaker.state == "closed"


# ---------------------------------------------------------------- through the API


def chat(conversation="test-gesprek-1", history=None):
    body = {"gesprek_id": conversation, "berichten": history or [user("Mijn kraan lekt")]}
    return TestClient(main.app).post("/api/chat", json=body)


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(main, "settings", Settings(mode="live"))
    calls = []

    def set_ai(behaviour):
        def fake(messages, catalog, on_cost=None):
            calls.append(messages)
            if isinstance(behaviour, Exception):
                raise behaviour
            on_cost(Decimal("0.02"))
            return {"antwoord": "AI", "status": "vragen", "aanvraag": {}, "regels": [], "bezoekmomenten": []}

        monkeypatch.setattr(main, "ai_reply", fake)

    set_ai.calls = calls
    return set_ai


def test_api_down_opens_circuit_and_customers_get_the_questionnaire_at_once(live):
    live(ClaudeUnavailable("APIConnectionError (status None)"))
    for i in range(3):
        assert chat(f"gesprek-{i:04d}").json()["antwoord"].startswith(INTRO)
    assert main.breaker.state == "open"
    assert len(live.calls) == 3
    assert chat("gesprek-9999").json()["antwoord"].startswith(INTRO)
    assert len(live.calls) == 3  # circuit open: Claude was not called


def test_questionnaire_is_finished_even_when_claude_is_back(live):
    live(None)
    history = [user("Kraan lekt"), assistant(f"{INTRO} {QUESTION['naam']}"), user("Jan")]
    assert chat(history=history).json()["antwoord"] == QUESTION["adres"]
    assert live.calls == []


def test_budget_cap_switches_to_questionnaire_without_calling_claude(live, monkeypatch):
    monkeypatch.setattr(main, "budget", Budget(per_conversation=Decimal("5"), per_day=Decimal("0.01")))
    live(None)
    reply = chat().json()
    assert reply["antwoord"].startswith(INTRO)
    assert reply["offerte"]["totaal"] == 0
    assert live.calls == []


def test_unusable_reply_does_not_open_the_circuit(live):
    live(ValueError("invalid JSON"))
    for i in range(5):
        chat(f"gesprek-{i:04d}")
    assert main.breaker.state == "closed"


def test_open_circuit_releases_the_budget_reservation(live):
    live(ClaudeUnavailable("x"))
    for i in range(3):
        chat(f"gesprek-{i:04d}")
    chat("gesprek-9999")  # circuit open: reserved, then released
    assert main.budget.spent_today == Decimal(0)


def test_half_open_trial_through_the_api(live, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(main, "breaker", CircuitBreaker(threshold=1, cooldown=60, clock=lambda: clock[0]))
    live(ClaudeUnavailable("x"))
    chat("gesprek-0001")
    assert main.breaker.state == "open"
    live(None)
    assert chat("gesprek-0002").json()["antwoord"].startswith(INTRO)  # still open: no call
    calls = len(live.calls)
    clock[0] = 60
    assert chat("gesprek-0003").json()["antwoord"] == "AI"  # the trial call succeeds
    assert len(live.calls) == calls + 1
    assert main.breaker.state == "closed"


def test_budget_refusal_does_not_touch_the_breaker(live, monkeypatch):
    monkeypatch.setattr(main, "budget", Budget(per_conversation=Decimal("5"), per_day=Decimal("0")))
    live(None)
    for i in range(5):
        chat(f"gesprek-{i:04d}")
    assert (main.breaker.state, main.breaker.failures) == ("closed", 0)


def test_mock_mode_never_uses_the_questionnaire():
    reply = chat().json()
    assert not reply["antwoord"].startswith(INTRO)
    assert reply["offerte"]["regels"]


def test_missing_api_key_counts_as_unavailable(monkeypatch, catalog):
    import anthropic

    from offerte_assistent import llm

    def no_key(**_):
        raise anthropic.AnthropicError("no key")

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(anthropic, "Anthropic", no_key)
    with pytest.raises(ClaudeUnavailable):
        llm.ai_reply([user("hallo")], catalog)


@pytest.mark.parametrize("error", ["CredentialsError", "WorkloadIdentityError"])
def test_sign_in_problem_counts_as_unavailable(monkeypatch, catalog, error):
    import anthropic
    from anthropic.lib.credentials import WorkloadIdentityError

    from offerte_assistent import llm

    exc = anthropic.CredentialsError("expired") if error == "CredentialsError" else WorkloadIdentityError("x")

    def create(**_):
        raise exc

    monkeypatch.setattr(llm, "_client", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    with pytest.raises(ClaudeUnavailable):
        llm.ai_reply([user("hallo")], catalog)


def test_no_credentials_at_all_counts_as_unavailable(monkeypatch, catalog):
    import anthropic

    from offerte_assistent import llm

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(
        anthropic, "Anthropic", lambda **_: SimpleNamespace(api_key=None, auth_token=None, credentials=None)
    )
    with pytest.raises(ClaudeUnavailable):
        llm.ai_reply([user("hallo")], catalog)
