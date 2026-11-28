"""Fallback without AI: a fixed questionnaire, plus a circuit breaker that decides when to use it.

When Claude can't be used (the API is down, a spending cap is reached, or the reply is
unusable), the chat continues with a few fixed questions. The installer still gets the
request on the dashboard, only without a draft quote. Like the mock, the questionnaire is
stateless: it works out where it is from the conversation history.
"""

import re
import threading
import time

INTRO = (
    "Onze digitale assistent is even niet beschikbaar. Ik stel u een paar korte vragen, "
    "dan neemt de installateur zo snel mogelijk contact met u op."
)
QUESTIONS = (
    ("samenvatting", "Waarmee kunnen we u helpen? Beschrijf kort wat er aan de hand is."),
    ("naam", "Wat is uw naam?"),
    ("adres", "Wat is uw adres, met postcode?"),
    ("contact", "Op welk telefoonnummer of e-mailadres kunnen we u bereiken?"),
)
DONE = "Dank u wel! De installateur heeft uw aanvraag en neemt zo snel mogelijk contact met u op."
NOTE = "Aangenomen met de vaste vragenlijst, zonder AI. Controleer de aanvraag en stel de offerte zelf op."
MAX_ANSWER = 1000  # characters kept per answer


GREETINGS = {"hallo", "hoi", "hey", "hi", "dag", "beste", "goedemorgen", "goedemiddag", "goedenavond", "goedendag"}
EMAIL = re.compile(r"[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+")


def _start(messages: list[dict]) -> int | None:
    """Index of the message that started the questionnaire (the only one with the INTRO)."""
    for i, m in enumerate(messages):
        if m["role"] == "assistant" and m["content"].startswith(INTRO):
            return i
    return None


def in_fallback(messages: list[dict]) -> bool:
    """True once the questionnaire has started. It then finishes, even if the AI is back."""
    return _start(messages) is not None


def _question(text: str) -> str | None:
    """Which question an assistant message of the questionnaire asked. Matches whole
    messages only, so a question Claude happens to word the same way doesn't count."""
    text = text.removeprefix(INTRO).strip()
    for field, question in QUESTIONS:
        if text == question:
            return field
    return None


def _says_something(text: str) -> bool:
    """False for a bare greeting like "Hallo!" that says nothing about the job."""
    words = re.findall(r"\w+", text.lower())
    return any(w not in GREETINGS for w in words)


def fallback_reply(messages: list[dict]) -> dict:
    start = _start(messages)
    before = messages if start is None else messages[:start]
    after = [] if start is None else messages[start:]

    answers: dict[str, str] = {}
    finished_at = None
    for i, (previous, message) in enumerate(zip(after, after[1:], strict=False)):
        if previous["role"] == "assistant" and message["role"] == "user":
            if previous["content"] == DONE:
                finished_at = i + 1
                break
            if field := _question(previous["content"]):
                answers[field] = message["content"].strip()[:MAX_ANSWER]

    # Everything the customer said before the questionnaire (often to Claude) describes the job.
    # A bare greeting doesn't: then the first question asks for it.
    earlier = " / ".join(m["content"].strip() for m in before if m["role"] == "user" and m["content"].strip())
    if not answers.get("samenvatting") and _says_something(earlier):
        answers["samenvatting"] = earlier[:MAX_ANSWER]

    # Messages after the questionnaire was finished go to the installer as notes.
    later = [m["content"].strip() for m in after[finished_at:] if m["role"] == "user"] if finished_at else []
    notes = NOTE + "".join(f"\nLater bericht van de klant: {t[:MAX_ANSWER]}" for t in later)

    # "06-12345678 of jan@example.nl": the e-mail address to email, the rest to telefoon.
    contact = answers.get("contact", "")
    email = match.group() if (match := EMAIL.search(contact)) else ""
    phone = " ".join(w for w in EMAIL.sub("", contact).split() if w.lower() not in ("of", "en")).strip(" ,;/")
    customer_text = " ".join(m["content"] for m in messages if m["role"] == "user").lower()
    request = {
        "naam": answers.get("naam", ""),
        "adres": answers.get("adres", ""),
        "telefoon": phone,
        "email": email,
        "samenvatting": answers.get("samenvatting", ""),
        "spoed": "spoed" in customer_text,
        "notities_voor_installateur": notes,
    }

    missing = [question for field, question in QUESTIONS if not answers.get(field)]
    if missing:
        text = missing[0] if start is not None else f"{INTRO} {missing[0]}"
        status = "vragen"
    else:
        text, status = DONE, "compleet"
    return {"antwoord": text, "status": status, "aanvraag": request, "regels": [], "bezoekmomenten": []}


class CircuitBreaker:
    """Stops calling an API that keeps failing.

    closed:    calls go through. After `threshold` failures in a row it opens.
    open:      no calls for `cooldown` seconds; the fallback answers straight away,
               so customers don't each wait for a timeout.
    half-open: after the cooldown one trial call goes through. Success closes the
               circuit, failure opens it again.
    """

    def __init__(self, threshold: int = 3, cooldown: float = 60.0, clock=time.monotonic):
        self.threshold = threshold
        self.cooldown = cooldown
        self.clock = clock
        self.failures = 0
        self.opened_at: float | None = None
        self.trial_running = False
        self.lock = threading.Lock()

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half-open" if self.clock() - self.opened_at >= self.cooldown else "open"

    def allow(self) -> bool:
        with self.lock:
            state = self.state
            if state == "closed":
                return True
            if state == "half-open" and not self.trial_running:
                self.trial_running = True
                return True
            return False

    # A slow call that started before the circuit opened can still report afterwards and
    # close or reopen it. That is normal for a simple breaker and harmless here.

    def success(self) -> bool:
        """Record a working call. Returns True if this closed an open circuit."""
        with self.lock:
            was_open = self.opened_at is not None
            self.failures, self.opened_at, self.trial_running = 0, None, False
            return was_open

    def failure(self) -> bool:
        """Record a failure. Returns True if this opened the circuit."""
        with self.lock:
            was_open = self.opened_at is not None
            self.failures += 1
            self.trial_running = False
            if was_open or self.failures >= self.threshold:
                self.opened_at = self.clock()
                return not was_open
            return False
