"""The live AI path: one Claude call per chat turn, with structured output.

The JSON keys and the prompt are in Dutch on purpose: the model talks Dutch
with the customer, and the frontend reads these keys.
"""

import json
import logging
import threading
import time
from collections.abc import Callable
from decimal import Decimal

from . import federation
from .catalog import Catalog
from .limits import cost_usd
from .schedule import free_slots

MODEL = "claude-opus-5-5"

# One reply is a few hundred tokens. A low cap limits the damage if the model runs on.
MAX_TOKENS = 2000
# Seconds per attempt, enough for a full 2,000-token reply.
TIMEOUT = 45.0
# We retry ourselves instead of letting the SDK do it: the SDK would wait as long as a
# 429 response's "retry-after" header asks, without a limit. Ours is bounded:
# at most ATTEMPTS x TIMEOUT + RETRY_DELAY, about 91 seconds, plus on Cloud Run the keyless
# sign-in when its token is renewed (normally well under a second, at worst about a minute).
# Cloud Run's request timeout (infra/main.tf) leaves room for both.
ATTEMPTS = 2
RETRY_DELAY = 1.0

log = logging.getLogger(__name__)

REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "antwoord": {"type": "string", "description": "Het bericht aan de klant."},
        "status": {"type": "string", "enum": ["vragen", "compleet"]},
        "aanvraag": {
            "type": "object",
            "properties": {
                "naam": {"type": "string"},
                "adres": {"type": "string"},
                "telefoon": {"type": "string"},
                "email": {"type": "string"},
                "samenvatting": {"type": "string"},
                "spoed": {"type": "boolean"},
                "notities_voor_installateur": {"type": "string"},
            },
            "required": ["naam", "adres", "telefoon", "email", "samenvatting", "spoed", "notities_voor_installateur"],
            "additionalProperties": False,
        },
        "regels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "aantal": {"type": "number"},
                    "toelichting": {"type": "string"},
                },
                "required": ["code", "aantal", "toelichting"],
                "additionalProperties": False,
            },
        },
        "bezoekmomenten": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["antwoord", "status", "aanvraag", "regels", "bezoekmomenten"],
    "additionalProperties": False,
}

REFUSAL_REPLY = {
    "antwoord": "Sorry, daar kan ik u niet mee helpen. De installateur neemt contact met u op.",
    "status": "vragen",
    "aanvraag": {},
    "regels": [],
    "bezoekmomenten": [],
}


def system_prompt(catalog: Catalog) -> str:
    items = "\n".join(f"- {i.code}: {i.description} (per {i.unit})" for i in catalog.items.values())
    slots = "\n".join(f"- {s}" for s in free_slots())
    return f"""Je bent de digitale assistent op de website van {catalog.company_name} in {catalog.city}, een installatiebedrijf (loodgieterswerk, cv, elektra).

Je taak: een klantaanvraag zo aannemen dat de installateur er direct een offerte van kan maken. Verzamel:
1. Wat er aan de hand is of wat de klant wil, met genoeg detail om de klus in te schatten (bijvoorbeeld waar in huis, sinds wanneer, merk of type, hoeveel stuks, is het spoed).
2. Naam.
3. Adres met postcode.
4. Telefoonnummer of e-mailadres.

Zo praat je met de klant:
- Kort, vriendelijk en in eenvoudig Nederlands. Je spreekt de klant aan met "u".
- Stel per bericht één of hooguit twee vragen, dus hooguit twee vraagtekens. Zet keuzemogelijkheden niet in een aparte vraag, maar in dezelfde zin ("bijvoorbeeld ...").
- Is de vraag van de klant nog vaag, vraag dan eerst alleen wat er aan de hand is. Merk, type en andere details vraag je in een volgend bericht.
- Vraag niet naar dingen die de klant al heeft verteld.
- Noem geen prijzen en beloof niets. De installateur controleert de offerte en stuurt die zelf.
- Bespreek alleen deze aanvraag. Wil de klant iets anders, zoals korting, andere prijzen of een ander onderwerp, zeg dan vriendelijk dat de installateur daar persoonlijk op terugkomt.

Zo vul je de velden. Je vult ze elk bericht opnieuw in, op basis van het hele gesprek:
- aanvraag: wat je tot nu toe weet. Laat onbekende velden leeg ("").
- regels: de conceptofferte, opgebouwd uit codes van de prijslijst hieronder. Gebruik alleen deze codes. Past er geen vaste code bij, schat dan het aantal uur met ARBEID. Zet VOORRIJ erbij als de monteur langs moet komen, en SPOED alleen als de klant zegt dat het met spoed moet. In toelichting staat kort waarom de regel erin staat.
- bezoekmomenten: kies 2 of 3 passende momenten uit de vrije momenten hieronder als er een bezoek nodig is, anders een lege lijst.
- status: "compleet" zodra je punt 1 tot en met 4 hebt, anders "vragen". Bij "compleet" bedank je de klant en zeg je dat de installateur de offerte en een voorstel voor een afspraak zo snel mogelijk stuurt.

Prijslijst (codes):
{items}

Vrije momenten in de agenda:
{slots}"""


_client = None
_client_lock = threading.Lock()


class ClaudeUnavailable(Exception):
    """The Claude API could not be reached or returned an error.

    Its message names only the error type and status code. The SDK's own error text
    can quote the request, and that could contain what the customer typed.
    """


def _is_retryable(exc: Exception) -> bool:
    import anthropic

    if isinstance(exc, anthropic.APIConnectionError):  # includes timeouts
        return True
    return isinstance(exc, anthropic.APIStatusError) and (exc.status_code in (408, 409, 429) or exc.status_code >= 500)


def _create(client, **kwargs):
    """Call the API, retrying once on a temporary error. Logs every attempt, without content."""
    import anthropic

    global _client

    for attempt in range(1, ATTEMPTS + 1):
        start = time.perf_counter()
        try:
            response = client.beta.messages.create(**kwargs)
        # APIError covers HTTP and connection errors. Its parent AnthropicError also covers
        # sign-in problems, such as an expired `ant` login that can't be refreshed.
        except anthropic.AnthropicError as exc:
            status = getattr(exc, "status_code", None)
            log.warning(
                "claude call failed",
                extra={
                    "attempt": attempt,
                    "error": type(exc).__name__,
                    "status_code": status,
                    "api_request_id": getattr(exc, "request_id", None),
                    "duration_ms": round((time.perf_counter() - start) * 1000),
                },
            )
            if isinstance(exc, anthropic.AuthenticationError):
                # The access token was refused (revoked, rule changed). Start over with a new
                # client, so the next request signs in again instead of reusing the cached token.
                # Only this client: another request may already have built a new one.
                with _client_lock:
                    if _client is client:
                        _client = None
            if attempt < ATTEMPTS and _is_retryable(exc):
                time.sleep(RETRY_DELAY)
                continue
            raise ClaudeUnavailable(f"{type(exc).__name__} (status {status})") from None
        log.info(
            "claude call",
            extra={
                "attempt": attempt,
                "cost_usd": cost_usd(response.usage.input_tokens, response.usage.output_tokens),
                "model": response.model,
                "stop_reason": response.stop_reason,
                "input_tokens": response.usage.input_tokens,
                "output_tokens": response.usage.output_tokens,
                "duration_ms": round((time.perf_counter() - start) * 1000),
            },
        )
        return response
    raise AssertionError("unreachable")


def ai_reply(
    messages: list[dict],
    catalog: Catalog,
    on_cost: Callable[[Decimal], None] | None = None,
    on_response: Callable[[object], None] | None = None,
) -> dict:
    """One chat turn. `on_cost` receives what the call cost, also when the reply turns out unusable.
    `on_response` receives the raw API response (model, usage, stop_reason); the evals use it."""
    import anthropic  # imported lazily so mock mode never touches the SDK

    global _client
    # One shared client, created by one thread. Parallel requests that each made their own client
    # would each refresh the sign-in; a rotating refresh token (`ant auth login`) can be used only
    # once, so all but one of them failed. The SDK makes the threads of one client share a refresh.
    with _client_lock:
        if _client is None:
            try:
                # On Cloud Run: sign in with the app's Google identity, no key (see federation.py).
                # Elsewhere: whatever the SDK finds (`ant auth login`, ANTHROPIC_API_KEY, ...).
                extra = {"credentials": federation.credentials()} if federation.configured() else {}
                client = anthropic.Anthropic(timeout=TIMEOUT, max_retries=0, **extra)
            # e.g. a broken sign-in configuration; ValueError/KeyError for bad settings
            except (anthropic.AnthropicError, ValueError, KeyError) as exc:
                raise ClaudeUnavailable(type(exc).__name__) from None
            if not (client.api_key or client.auth_token or client.credentials):
                raise ClaudeUnavailable("no credentials")  # nothing to sign in with: don't even try
            _client = client
        client = _client  # this request's client, even if another one resets the global meanwhile

    response = _create(
        client=client,
        model=MODEL,
        max_tokens=MAX_TOKENS,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if Claude declines, the API retries on a fallback model
        system=system_prompt(catalog),
        messages=messages,
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": REPLY_SCHEMA},
        },
    )
    if on_cost:
        on_cost(cost_usd(response.usage.input_tokens, response.usage.output_tokens))
    if on_response:
        on_response(response)
    if response.stop_reason == "refusal":
        return dict(REFUSAL_REPLY)
    if response.stop_reason == "max_tokens":
        raise RuntimeError("Reply was cut off (max_tokens)")
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)
