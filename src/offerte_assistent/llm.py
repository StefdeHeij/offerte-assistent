"""The live AI path: one Claude call per chat turn, with structured output.

The JSON keys and the prompt are in Dutch on purpose: the model talks Dutch
with the customer, and the frontend reads these keys.
"""

import json

from .catalog import Catalog
from .schedule import free_slots

MODEL = "claude-opus-5-5"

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
            "required": ["naam", "adres", "telefoon", "email", "samenvatting", "spoed",
                         "notities_voor_installateur"],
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
    "status": "vragen", "aanvraag": {}, "regels": [], "bezoekmomenten": [],
}


def system_prompt(catalog: Catalog) -> str:
    items = "\n".join(
        f"- {i.code}: {i.description} (per {i.unit})" for i in catalog.items.values()
    )
    slots = "\n".join(f"- {s}" for s in free_slots())
    return f"""Je bent de digitale assistent op de website van {catalog.company_name} in {catalog.city}, een installatiebedrijf (loodgieterswerk, cv, elektra).

Je taak: een klantaanvraag zo aannemen dat de installateur er direct een offerte van kan maken. Verzamel:
1. Wat er aan de hand is of wat de klant wil, met genoeg detail om de klus in te schatten (bijvoorbeeld waar in huis, sinds wanneer, merk of type, hoeveel stuks, is het spoed).
2. Naam.
3. Adres met postcode.
4. Telefoonnummer of e-mailadres.

Zo praat je met de klant:
- Kort, vriendelijk en in eenvoudig Nederlands. Je spreekt de klant aan met "u".
- Stel per bericht één of hooguit twee vragen.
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


def ai_reply(messages: list[dict], catalog: Catalog) -> dict:
    import anthropic  # imported lazily so mock mode never touches the SDK

    global _client
    if _client is None:
        _client = anthropic.Anthropic()

    response = _client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if Claude declines, the API retries on a fallback model
        system=system_prompt(catalog),
        messages=messages,
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": REPLY_SCHEMA},
        },
    )
    if response.stop_reason == "refusal":
        return dict(REFUSAL_REPLY)
    if response.stop_reason == "max_tokens":
        raise RuntimeError("Reply was cut off (max_tokens)")
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)
